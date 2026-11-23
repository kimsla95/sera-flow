from datetime import datetime, timedelta

import pytest

from app.task_manager import AlreadyClockedIn, TaskError, TaskManager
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
    return Clock(dt(8, 0))


@pytest.fixture
def tm(db, clock):
    return TaskManager(db, clock=clock)


def test_clock_in_generates_schedule(tm, clock):
    clock.value = dt(9, 17)
    s = tm.clock_in()
    assert s.clock_in == dt(9, 17)
    tasks = tm.tasks()
    assert len(tasks) == 9
    assert tasks[0].start == dt(9, 17)
    assert max(t.end for t in tasks) == dt(17, 17)
    lunch = next(t for t in tasks if t.category == "lunch")
    assert lunch.start == dt(11, 30) and lunch.end == dt(12, 30)


def test_duplicate_clock_in_not_overwritten(tm, clock):
    clock.value = dt(9, 0)
    tm.clock_in()
    clock.value = dt(9, 30)
    with pytest.raises(AlreadyClockedIn) as exc:
        tm.clock_in()
    assert exc.value.session.clock_in == dt(9, 0)
    assert tm.session().clock_in == dt(9, 0)
    assert len(tm.tasks()) == 9


def test_edit_clock_in_logs_history(tm, clock):
    clock.value = dt(9, 30)
    tm.clock_in()
    clock.value = dt(9, 35)
    tm.edit_clock_in(dt(9, 0), "버튼을 늦게 누름")
    assert tm.session().clock_in == dt(9, 0)
    logs = tm.session_logs("2026-10-21")
    assert [l["action_type"] for l in logs] == ["clock_in", "edit_clock_in"]
    assert logs[-1]["reason"] == "버튼을 늦게 누름"
    assert tm.tasks()[0].start == dt(9, 0)
    with pytest.raises(TaskError):
        tm.edit_clock_in(dt(9, 10), "  ")


def test_clock_out_and_restart(tm, clock):
    with pytest.raises(TaskError):
        tm.clock_out()
    clock.value = dt(9, 0)
    tm.clock_in()
    first = tm.tasks()[0]
    tm.set_done(first.id, True)
    clock.value = dt(18, 0)
    summary = tm.clock_out()
    assert tm.session().clock_out == dt(18, 0)
    assert len(summary["done"]) == 1
    with pytest.raises(TaskError):
        tm.clock_out()
    clock.value = dt(18, 30)
    tm.restart_day(reason="야근")
    s = tm.session()
    assert s.clock_in == dt(18, 30) and s.clock_out is None
    assert len(tm.tasks()) == 9
    assert tm.get_task(first.id).done


def test_set_done_records_completion(tm, clock):
    clock.value = dt(9, 0)
    tm.clock_in()
    t = tm.tasks()[1]
    clock.value = dt(9, 25)
    done = tm.set_done(t.id, True)
    assert done.status == "done" and done.completed_at == dt(9, 25)
    assert done.actual_start is None and done.actual_end is None
    undone = tm.set_done(t.id, False)
    assert undone.status == "planned" and undone.completed_at is None


def test_task_added_before_clock_in_is_scheduled_after(tm, clock):
    clock.value = dt(8, 0)
    pre = tm.add_task("사전 등록 업무", 30, memo="메모")
    assert pre.start is None and pre.status == "planned"
    urgent = tm.add_task("긴급 대응", 20, urgent=True, priority=1)
    clock.value = dt(9, 0)
    tm.clock_in()
    urgent = tm.get_task(urgent.id)
    pre = tm.get_task(pre.id)
    assert urgent.start == dt(9, 0)
    assert pre.start is not None or pre.status == "unassigned"


def test_urgent_after_clock_in_preserves_done_and_in_progress(tm, clock):
    clock.value = dt(9, 0)
    tm.clock_in()
    tasks = tm.tasks()
    tm.set_done(tasks[0].id, True)
    tm.update_task(tasks[1].id, status="in_progress")
    before0, before1 = tm.get_task(tasks[0].id), tm.get_task(tasks[1].id)
    clock.value = dt(9, 15)
    u = tm.add_task("장애 대응", 60, urgent=True, priority=1)
    assert tm.get_task(tasks[0].id).start == before0.start
    assert tm.get_task(tasks[1].id).start == before1.start
    assert u.start >= dt(9, 15)
    assert u.start == before1.end


def test_unassigned_not_deleted(tm, clock):
    clock.value = dt(9, 0)
    tm.clock_in()
    ids = [tm.add_task(f"큰 업무 {i}", 240).id for i in range(3)]
    unassigned = tm.unassigned()
    assert unassigned
    assert all(t.unassigned_reason for t in unassigned)
    assert all(tm.get_task(i) for i in ids)
    assert len(tm.tasks()) == 12


def test_fixed_meeting_conflict(tm, clock):
    clock.value = dt(9, 0)
    tm.clock_in()
    tm.add_task("회의 A", 60, fixed_start=dt(12, 0), is_meeting=True)
    tm.add_task("회의 B", 60, fixed_start=dt(12, 30), is_meeting=True)
    assert tm.conflicts()
    clock.value = dt(12, 40)
    st = tm.status_at()
    assert st.state == "working" and st.conflicts >= 1
    assert tm.get_task(st.current_task_id).is_meeting


def test_status_states(tm, clock):
    clock.value = dt(8, 0)
    st = tm.status_at()
    assert st.state == "before" and "출근 전" in st.title
    clock.value = dt(9, 0)
    tm.clock_in()
    clock.value = dt(9, 35)
    st = tm.status_at()
    assert st.state == "working" and st.title == "Y-KNOT 운영 모니터링"
    assert st.delayed == 2
    clock.value = dt(17, 30)
    assert tm.status_at().state == "finished"
    tm.clock_out()
    assert tm.status_at().title == "오늘 업무 종료"


def test_status_free_time_and_next_task(tm, clock):
    clock.value = dt(9, 0)
    tm.clock_in()
    first = tm.tasks()[0]
    tm.update_task(first.id, status="on_hold")
    clock.value = dt(9, 5)
    st = tm.status_at()
    assert st.state == "free" and st.title == "현재 여유 시간"
    assert "다음 업무" in st.detail


def test_update_validation_and_logs(tm, clock, db):
    clock.value = dt(9, 0)
    tm.clock_in()
    t = tm.tasks()[2]
    with pytest.raises(TaskError):
        tm.update_task(t.id, actual_start=dt(10), actual_end=dt(9))
    tm.update_task(t.id, actual_notes="점검 완료", delay_reason="장애 대응", project_name="Y-KNOT")
    logs = db.query("SELECT action_type FROM task_logs WHERE task_id=?", (t.id,))
    assert {"update:actual_notes", "update:delay_reason", "update:project_name"} <= {l[0] for l in logs}
    with pytest.raises(TaskError):
        tm.add_task("", 30)
    with pytest.raises(TaskError):
        tm.add_task("x", 1)


def test_user_planned_start_locks_task(tm, clock):
    clock.value = dt(9, 0)
    tm.clock_in()
    t = tm.tasks()[1]
    updated = tm.update_task(t.id, planned_start=dt(15, 0))
    assert updated.locked and updated.start == dt(15, 0) and updated.end == dt(15, 20)
    tm.add_task("긴급", 30, urgent=True, priority=1)
    assert tm.get_task(t.id).start == dt(15, 0)


def test_data_persists_after_restart(tmp_path, clock):
    path = tmp_path / "p.db"
    db1 = Database(path, backups_dir=tmp_path / "b")
    clock.value = dt(9, 0)
    tm1 = TaskManager(db1, clock=clock)
    tm1.clock_in()
    tid = tm1.tasks()[0].id
    tm1.set_done(tid, True)
    db1.set_setting("widget_pos", "100,20")
    db1.close()
    db2 = Database(path, backups_dir=tmp_path / "b")
    tm2 = TaskManager(db2, clock=clock)
    assert tm2.session().clock_in == dt(9, 0)
    assert tm2.get_task(tid).done
    assert db2.get_setting("widget_pos") == "100,20"
    db2.close()


# ---------------------------------------------------------------- 루틴 설정
def _items(tm):
    return [dict(r) for r in tm.templates()]


def test_save_templates_changes_next_clock_in(tm, clock):
    items = _items(tm)
    lunch = next(i for i in items if i["category"] == "lunch")
    lunch["start_mode"] = "fixed"
    lunch["relative_start_offset"] = 12 * 60
    mail = next(i for i in items if i["task_name"] == "메일 확인 및 답장")
    mail["duration_minutes"] = 30
    tm.save_templates(items, 480)
    clock.value = dt(9, 0)
    tm.clock_in()
    tasks = {t.name: t for t in tm.tasks()}
    assert tasks["점심시간"].start == dt(12, 0) and tasks["점심시간"].end == dt(13, 0)
    assert tasks["메일 확인 및 답장"].minutes == 30


def test_default_lunch_is_fixed_clock(tm, clock):
    row = next(r for r in tm.templates() if r["category"] == "lunch")
    assert row["start_mode"] == "fixed"
    assert row["relative_start_offset"] == 11 * 60 + 30
    assert row["duration_minutes"] == 60
    clock.value = dt(8, 10)
    tm.clock_in()
    lunch = next(t for t in tm.tasks() if t.category == "lunch")
    assert lunch.start == dt(11, 30) and lunch.end == dt(12, 30)


def test_template_validation(tm):
    items = _items(tm)
    items[0]["task_name"] = " "
    errors, _ = tm.validate_templates(items, 480)
    assert errors
    with pytest.raises(TaskError):
        tm.save_templates(items, 480)
    items = _items(tm)
    wrap = next(i for i in items if i["category"] == "wrapup")
    wrap["duration_minutes"] = 120
    _, warnings = tm.validate_templates(items, 480)
    assert warnings


def test_add_and_delete_template_keeps_history(tm, clock):
    clock.value = dt(9, 0)
    tm.clock_in()
    old_count = len(tm.tasks())
    items = _items(tm)
    removed = items.pop(1)
    items.append({"id": None, "task_name": "주간 보고 작성", "description": "", "duration_minutes": 30,
                  "relative_start_offset": 300, "priority": 3, "category": "routine", "enabled": 1})
    tm.save_templates(items, 480)
    clock.value = dt(9, 5)
    added = tm.apply_templates_today()
    assert added >= 1
    names = [t.name for t in tm.tasks()]
    assert "주간 보고 작성" in names
    assert removed["task_name"] in names
    assert len(tm.tasks()) == old_count + 1


def test_apply_today_skips_done_and_started(tm, clock):
    clock.value = dt(9, 0)
    tm.clock_in()
    prep = tm.tasks()[0]
    tm.set_done(prep.id, True)
    items = _items(tm)
    items[0]["task_name"] = "변경된 준비"
    tm.save_templates(items, 480)
    clock.value = dt(9, 5)
    tm.apply_templates_today()
    assert tm.get_task(prep.id).name == "오늘 할 일 정리 및 업무 준비"


def test_workday_minutes_setting(tm, clock):
    tm.save_templates(_items(tm), 540)
    assert tm.workday_minutes() == 540
    clock.value = dt(9, 0)
    s = tm.clock_in()
    assert tm.day_bounds(s)[1] == dt(18, 0)
