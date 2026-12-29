from datetime import date, datetime

import pytest

from app.report_exporter import ReportError, build_report, default_filename, period_for, write_report
from app.task_manager import TaskManager
from app.timeutil import KST


def dt(h, m=0, day=21):
    return datetime(2026, 10, day, h, m, tzinfo=KST)


class Clock:
    def __init__(self, v):
        self.value = v

    def __call__(self):
        return self.value


@pytest.fixture
def tm(db):
    return TaskManager(db, clock=Clock(dt(9, 0)))


def test_filenames_and_periods():
    d = date(2026, 10, 21)
    assert default_filename("daily", d) == "Workflow by sera_일일업무_20261021.txt"
    assert default_filename("weekly", d) == "Workflow by sera_주간업무_2026-W43.txt"
    assert default_filename("monthly", d) == "Workflow by sera_월간업무_2026-10.txt"
    assert period_for("weekly", d) == (date(2026, 10, 19), date(2026, 10, 25))
    assert period_for("monthly", d) == (date(2026, 10, 1), date(2026, 10, 31))


def test_empty_daily_report(tm):
    text = build_report(tm, "daily", date(2026, 10, 21))
    assert "업무 기록 없음" in text
    assert "전체 업무: 0건" in text


def test_report_content_is_truthful(tm, tmp_path):
    tm.clock_in()
    tasks = tm.tasks()
    tm.clock.value = dt(9, 30)
    tm.set_done(tasks[0].id, True)
    tm.update_task(tasks[0].id, actual_notes="할 일 정리함", project_name="WorkFlow")
    tm.update_task(tasks[1].id, actual_start=dt(9, 10), actual_end=dt(9, 40), delay_reason="메일 많음")
    tm.set_done(tasks[1].id, True)
    tm.clock.value = dt(18, 0)
    tm.clock_out()

    weekly = build_report(tm, "weekly", date(2026, 10, 21))
    assert "출근 09:00 / 퇴근 18:00" in weekly
    assert "할 일 정리함" in weekly
    assert "실제 소요: 30분" in weekly
    assert "실제 소요: 기록 없음" in weekly
    assert "지연 사유: 메일 많음" in weekly
    assert weekly.count("업무 기록 없음") == 6
    assert "- WorkFlow: 완료 1건 / 전체 1건" in weekly
    done_section = weekly.split("[완료 업무]")[1].split("[미완료 업무]")[0]
    assert "Y-KNOT" not in done_section

    monthly = build_report(tm, "monthly", date(2026, 10, 21))
    assert monthly.count("-----") >= 31 * 2

    path = write_report(tmp_path / "out" / default_filename("weekly", date(2026, 10, 21)), weekly)
    assert path.read_text(encoding="utf-8") == weekly


def test_write_failure(tmp_path):
    blocker = tmp_path / "file.txt"
    blocker.write_text("x", encoding="utf-8")
    with pytest.raises(ReportError):
        write_report(blocker / "sub" / "r.txt", "text")
