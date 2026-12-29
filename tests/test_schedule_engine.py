from datetime import datetime, timedelta

from app.schedule_engine import Block, EngineTask, build_schedule, free_intervals
from app.timeutil import KST


def dt(h, m=0):
    return datetime(2026, 10, 21, h, m, tzinfo=KST)


START = dt(9, 17)
END = START + timedelta(minutes=480)


def routine():
    return [
        EngineTask(1, "준비", 10, source="routine", order=0, earliest_offset=0),
        EngineTask(2, "메일", 20, source="routine", order=10, earliest_offset=10),
        EngineTask(3, "모니터링", 30, source="routine", order=20, earliest_offset=30),
        EngineTask(4, "오전 집중", 90, source="routine", category="focus", order=30, earliest_offset=60),
        EngineTask(5, "점심", 60, source="routine", category="lunch", order=40, fixed_clock_minutes=11 * 60 + 30),
        EngineTask(6, "오후 집중", 210, source="routine", category="focus", order=50, earliest_offset=210),
        EngineTask(7, "정리", 60, source="routine", category="wrapup", order=60, earliest_offset=420, priority=2),
    ]


def test_free_intervals():
    occ = [(dt(10), dt(11)), (dt(10, 30), dt(12))]
    assert free_intervals(occ, dt(9), dt(13)) == [(dt(9), dt(10)), (dt(12), dt(13))]


def test_default_layout_follows_clock_in():
    r = build_schedule(START, END, START, routine())
    p = r.placements
    assert p[1].start == dt(9, 17) and p[1].end == dt(9, 27)
    assert p[2].start == dt(9, 27)
    assert p[3].start == dt(9, 47)
    assert p[4].start == dt(10, 17) and p[4].end == dt(11, 30)
    assert p[5].start == dt(11, 30) and p[5].end == dt(12, 30)
    assert p[6].start == dt(12, 47) and p[6].end == dt(16, 17)
    assert p[7].start == dt(16, 17) and p[7].end == dt(17, 17) == END
    assert not r.unassigned_ids and not r.conflicts


def test_done_task_is_not_moved():
    tasks = routine()
    tasks[0].status = "done"
    tasks[0].start, tasks[0].end = dt(9, 17), dt(9, 27)
    tasks.append(EngineTask(99, "긴급", 30, source="urgent", priority=1))
    r = build_schedule(START, END, START, tasks)
    assert 1 not in r.placements
    assert r.placements[99].start == dt(9, 27)


def test_urgent_reflows_and_focus_shrinks():
    tasks = routine() + [EngineTask(99, "긴급", 60, source="urgent", priority=1)]
    r = build_schedule(START, END, START, tasks)
    p = r.placements
    assert p[99].start == START
    assert p[1].start == dt(10, 17)
    assert p[7].end == END
    assert not r.unassigned_ids
    assert p[5].start == dt(11, 30) and p[5].end == dt(12, 30)


def test_meeting_block_moves_flexible_tasks():
    r = build_schedule(START, END, START, routine(), [Block(1, "회의", dt(9, 30), dt(10, 0))])
    p = r.placements
    for tid, pl in p.items():
        if pl.start:
            assert not (pl.start < dt(10) and dt(9, 30) < pl.end), tid
    assert p[2].start >= dt(10)


def test_unassigned_when_no_room():
    tasks = routine() + [EngineTask(50, f"추가{i}", 120, order=500 + i) for i in range(3)]
    tasks = tasks[:-3] + [EngineTask(50 + i, f"추가{i}", 120, order=500 + i) for i in range(3)]
    r = build_schedule(START, END, START, tasks)
    assert r.unassigned_ids
    for tid in r.unassigned_ids:
        assert r.placements[tid].reason
    placed = [(p.start, p.end) for p in r.placements.values() if p.start]
    assert all(e <= END for _, e in placed)


def test_locked_conflict_reported_not_deleted():
    tasks = routine()
    tasks.append(EngineTask(80, "고정 회의", 60, start=dt(12), end=dt(13), locked=True, category="meeting"))
    r = build_schedule(START, END, START, tasks)
    assert any("고정 회의" in (c.first, c.second) for c in r.conflicts)
    assert 80 not in r.placements


def test_past_planned_tasks_frozen():
    tasks = routine()
    tasks[0].start, tasks[0].end = dt(9, 17), dt(9, 27)
    r = build_schedule(START, END, dt(9, 20), tasks)
    assert 1 not in r.placements
    assert r.placements[2].start >= dt(9, 27)


def test_lunch_stays_at_1130_for_any_clock_in():
    for hour, minute in ((8, 0), (10, 30)):
        start = dt(hour, minute)
        r = build_schedule(start, start + timedelta(minutes=480), start, routine())
        assert r.placements[5].start == dt(11, 30)
        assert r.placements[5].end == dt(12, 30)


def test_higher_priority_wrapup_kept_over_low_priority_manual():
    tasks = routine() + [EngineTask(60 + i, f"대형{i}", 240, priority=3, order=500 + i) for i in range(2)]
    r = build_schedule(START, END, START, tasks)
    assert r.placements[7].status == "planned" and r.placements[7].end <= END
    assert any(r.placements[60 + i].status == "unassigned" for i in range(2))


def test_all_day_uses_time_left_after_fixed_work():
    tasks = routine() + [
        EngineTask(90, "회의", 60, start=dt(10), end=dt(11), locked=True, source="google_calendar"),
        EngineTask(91, "종일", 30, source="google_calendar", category="all_day"),
    ]
    r = build_schedule(START, END, START, tasks)
    placed = r.placements[91]
    assert placed.status == "planned" and placed.end - placed.start <= timedelta(minutes=30)
    assert not (placed.start < dt(11) and dt(10) < placed.end)
    by_id = {t.id: t for t in tasks}
    for tid, p in r.placements.items():
        if tid != 91 and p.start and by_id[tid].category != "focus":
            assert not (p.start < placed.end and placed.start < p.end)


def test_routine_not_earlier_than_offset():
    tasks = [EngineTask(1, "오후 업무", 30, source="routine", order=0, earliest_offset=240)]
    r = build_schedule(START, END, START, tasks)
    assert r.placements[1].start == START + timedelta(minutes=240)
