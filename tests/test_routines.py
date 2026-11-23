"""Daily / Weekly / Monthly 루틴 생성 테스트. 2026-10-19 월, 21 수, 22 목."""
from datetime import datetime

import pytest

from app.task_manager import TaskManager
from app.timeutil import KST
from database.db import Database


class Clock:
    def __init__(self, value):
        self.value = value

    def __call__(self):
        return self.value


def dt(h, m=0, day=21):
    return datetime(2026, 10, day, h, m, tzinfo=KST)


@pytest.fixture
def clock():
    return Clock(dt(9, 0))


@pytest.fixture
def tm(db, clock):
    return TaskManager(db, clock=clock)


def _named(tm, name, day="2026-10-21"):
    return next(t for t in tm.tasks(day) if t.name == name)


def test_daily_relative_to_clock_in_and_recalculated(tm, clock):
    mail = [r for r in tm.templates() if r["task_name"] == "메일 확인 및 답장"]
    assert len(mail) == 1 and mail[0]["relative_start_offset"] == 10
    for row in tm.templates():
        if row["task_name"] != "투입률/유트랙 작성":
            tm.db.conn.execute("UPDATE task_templates SET enabled=0 WHERE id=?", (row["id"],))
    clock.value = dt(9, 17)
    tm.clock_in()
    track = _named(tm, "투입률/유트랙 작성")
    assert track.routine_type == "daily"
    assert track.start == dt(9, 47) and track.end == dt(10, 17)
    clock.value = dt(9, 20)
    tm.edit_clock_in(dt(8, 0), "출근 시각 정정")
    track = _named(tm, "투입률/유트랙 작성")
    assert track.start == dt(8, 30) and track.end == dt(9, 0)


def test_weekly_monday_wednesday_and_thursday_fixed(tmp_path):
    for day, hour, name, start in (
        (19, 9, "투입률 작성", None),
        (21, 9, "진도보고 작성", None),
        (22, 9, "주간보고", dt(13, 0, 22)),
    ):
        clock = Clock(dt(hour, 0, day))
        db = Database(tmp_path / f"{day}.db", backups_dir=tmp_path / "b")
        manager = TaskManager(db, clock=clock)
        manager.clock_in()
        task = _named(manager, name, f"2026-10-{day:02d}")
        assert task.routine_type == "weekly"
        if start is None:
            assert task.start is not None or task.status == "unassigned"
        else:
            assert task.start == start and task.end == dt(14, 0, 22)
            assert task.locked is False
        db.close()


def test_thursday_widget_shows_weekly_report_before_it_starts(tmp_path):
    clock = Clock(dt(9, 0, 22))
    db = Database(tmp_path / "thu.db", backups_dir=tmp_path / "b")
    tm = TaskManager(db, clock=clock)
    for row in tm.templates():
        if row["task_name"] != "주간보고":
            db.set_setting("x", "1")
            tm.db.conn.execute("UPDATE task_templates SET enabled=0 WHERE id=?", (row["id"],))
    tm.clock_in()
    clock.value = dt(12, 50, 22)
    status = tm.status_at()
    assert status.state == "free"
    assert "주간보고" in status.detail and "13:00" in status.detail
    db.close()


def test_monthly_dates_and_catchup_without_clock_in(tm, clock):
    clock.value = dt(9, 0, 20)
    created = tm.ensure_due()
    assert created == 3
    assert _named(tm, "월간보고 PPT 작성", "2026-10-01").routine_type == "monthly"
    assert _named(tm, "도서구매", "2026-10-14").work_date == "2026-10-14"
    supplies = _named(tm, "간식/문구용품 신청", "2026-10-20")
    assert supplies.target_date == "2026-10-20"
    again = tm.ensure_due()
    assert again == 0
    assert tm.db.query_one("SELECT COUNT(*) FROM tasks WHERE task_name='도서구매'")[0] == 1


def test_monthly_skips_missing_day_and_keeps_weekend(tmp_path):
    clock = Clock(datetime(2026, 2, 28, 9, 0, tzinfo=KST))
    db = Database(tmp_path / "feb.db", backups_dir=tmp_path / "b")
    tm = TaskManager(db, clock=clock)
    tm.db.conn.execute(
        """INSERT INTO task_templates(task_name, duration_minutes, relative_start_offset, priority,
               category, start_mode, recurrence, month_day, enabled, sort_order, created_at, updated_at)
           VALUES ('말일 시험', 30, 0, 3, 'routine', 'flex', 'monthly', 31, 1, 50, 'x', 'x')"""
    )
    tm.ensure_due()
    assert tm.db.query_one("SELECT COUNT(*) FROM tasks WHERE task_name='말일 시험'")[0] == 0
    errors, warnings = tm.validate_templates(
        [{
            "task_name": "말일 시험", "duration_minutes": 30, "relative_start_offset": 0, "priority": 3,
            "start_mode": "flex", "recurrence": "monthly", "month_day": 31, "enabled": 1, "_ref_date": clock.value.date(),
        }],
        480,
    )
    assert not errors
    assert any("31일" in w for w in warnings)
    db.close()


def test_no_duplicate_and_completed_task_survives_template_edit(tm, clock):
    clock.value = dt(9, 0, 22)
    tm.clock_in()
    report = _named(tm, "주간보고", "2026-10-22")
    tm.set_done(report.id, True)
    items = [dict(r) for r in tm.templates()]
    edited = next(i for i in items if i["task_name"] == "주간보고")
    edited["task_name"] = "주간보고 수정본"
    tm.save_templates(items, 480)
    tm.apply_templates_today()
    assert tm.get_task(report.id).name == "주간보고"
    assert tm.get_task(report.id).done
    before = tm.db.query_one("SELECT COUNT(*) FROM tasks WHERE template_id=?", (edited["id"],))[0]
    tm.ensure_due()
    after = tm.db.query_one("SELECT COUNT(*) FROM tasks WHERE template_id=?", (edited["id"],))[0]
    assert before == after == 1


def test_disabled_routine_is_not_generated_later(tm, clock):
    row = next(r for r in tm.templates() if r["task_name"] == "투입률 작성")
    tm.db.conn.execute("UPDATE task_templates SET enabled=0 WHERE id=?", (row["id"],))
    clock.value = dt(9, 0, 19)
    tm.clock_in()
    assert all(t.name != "투입률 작성" for t in tm.tasks("2026-10-19"))
    tm.db.conn.execute("UPDATE task_templates SET enabled=1 WHERE id=?", (row["id"],))
    clock.value = dt(9, 0, 26)
    tm.clock_in(dt(9, 0, 26))
    assert any(t.name == "투입률 작성" for t in tm.tasks("2026-10-26"))


def test_fixed_weekly_conflicts_with_meeting_and_is_not_moved(tm, clock):
    clock.value = dt(9, 0, 22)
    tm.clock_in()
    meeting = tm.add_task("임원 회의", 90, fixed_start=dt(12, 30, 22), is_meeting=True)
    report = _named(tm, "주간보고", "2026-10-22")
    assert report.start == dt(13, 0, 22)
    assert meeting.id in tm.conflict_ids("2026-10-22")
    assert report.id in tm.conflict_ids("2026-10-22")


def test_remove_from_day_keeps_history_and_does_not_recreate(tm, clock):
    clock.value = dt(9, 0)
    tm.clock_in()
    task = _named(tm, "투입률/유트랙 작성")
    tm.remove_from_day(task.id)
    assert all(t.id != task.id for t in tm.tasks())
    assert tm.db.query_one(
        "SELECT COUNT(*) FROM task_logs WHERE task_id=? AND action_type='remove_from_day'", (task.id,)
    )[0] == 1
    assert tm.db.query_one("SELECT is_removed FROM tasks WHERE id=?", (task.id,))[0] == 1
    tm.ensure_due()
    assert all(t.name != "투입률/유트랙 작성" for t in tm.tasks())
    assert tm.db.query_one("SELECT COUNT(*) FROM tasks WHERE task_name='투입률/유트랙 작성'")[0] == 1


def test_week_and_month_checklists_without_clock_in(tm, clock):
    clock.value = dt(9, 0, 22)
    created = tm.ensure_checklists()
    assert created == 6
    week = tm.period_tasks(*tm.week_bounds(clock.value.date()), "weekly")
    month = tm.period_tasks(*tm.month_bounds(clock.value.date()), "monthly")
    assert [t.name for t in week] == ["투입률 작성", "진도보고 작성", "주간보고"]
    assert [t.work_date for t in week] == ["2026-10-19", "2026-10-21", "2026-10-22"]
    assert week[2].start == dt(13, 0, 22)
    assert [t.name for t in month] == ["월간보고 PPT 작성", "도서구매", "간식/문구용품 신청"]
    assert all(t.routine_type != "daily" for t in week + month)
    assert tm.ensure_checklists() == 0
    assert tm.db.query_one("SELECT COUNT(*) FROM tasks WHERE task_name='주간보고'")[0] == 1


def test_unassigned_routine_is_kept(tm, clock):
    clock.value = dt(9, 0)
    tm.clock_in()
    for i in range(3):
        tm.add_task(f"큰 업무 {i}", 240)
    names = {t.name for t in tm.tasks()}
    assert "투입률/유트랙 작성" in names
    assert tm.unassigned()
