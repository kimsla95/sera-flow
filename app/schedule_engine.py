"""시간표 엔진 (DB/Qt에 의존하지 않는 순수 로직).

규칙
- 고정 항목: 완료, 진행 중, 사용자 고정(is_time_locked), Google Calendar 일정,
  이미 시작 시각이 지난 미완료 업무, 시각 고정 루틴(점심은 11:30~12:30), 차단 일정(schedule_blocks).
- 보류(on_hold) 업무는 배치하지 않고 시간도 바꾸지 않는다.
- 유동 업무는 [max(now, 출근), 일정 종료] 구간의 빈 시간에 순서대로 배치한다.
  긴급 업무가 먼저, 업무 정리(wrapup)가 마지막이다.
- 루틴 업무는 설정된 출근 기준 시작 오프셋(earliest_offset)보다 앞당겨 배치하지 않는다.
- 루틴의 집중 업무(category=focus)는 탄력 업무다. 구체 업무를 먼저 배치한 뒤
  남은 빈 시간을 채우며, 최소 15분까지 줄어든다.
- 뒤에 배치될 더 높은 우선순위 업무의 시간을 먼저 확보한다.
- 배치하지 못한 업무는 삭제하지 않고 미배정(unassigned)과 사유를 반환한다.
- 고정 항목끼리 겹치면 충돌로 보고한다(어느 쪽도 삭제하지 않음).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

MIN_ELASTIC_MINUTES = 15
FAR_FUTURE = datetime.max.replace(year=9000)


@dataclass
class EngineTask:
    id: int
    name: str
    minutes: int
    status: str = "planned"
    start: datetime | None = None
    end: datetime | None = None
    locked: bool = False
    source: str = "manual"
    category: str | None = None
    priority: int = 3
    deadline: datetime | None = None
    order: int = 0
    lunch_offset: int | None = None
    earliest_offset: int | None = None
    fixed_clock_minutes: int | None = None

    @property
    def elastic(self) -> bool:
        return self.source == "routine" and self.category == "focus"


@dataclass
class Block:
    id: int
    title: str
    start: datetime
    end: datetime


@dataclass
class Placement:
    start: datetime | None
    end: datetime | None
    status: str
    reason: str | None = None


@dataclass
class Conflict:
    first: str
    second: str
    start: datetime
    end: datetime


@dataclass
class ScheduleResult:
    placements: dict[int, Placement] = field(default_factory=dict)
    conflicts: list[Conflict] = field(default_factory=list)

    @property
    def unassigned_ids(self) -> list[int]:
        return [tid for tid, p in self.placements.items() if p.status == "unassigned"]


def _overlap(a_start: datetime, a_end: datetime, b_start: datetime, b_end: datetime) -> bool:
    return a_start < b_end and b_start < a_end


def free_intervals(
    occupied: list[tuple[datetime, datetime]], start: datetime, end: datetime
) -> list[tuple[datetime, datetime]]:
    result = []
    cursor = start
    for o_start, o_end in sorted(occupied):
        if o_end <= cursor:
            continue
        if o_start >= end:
            break
        if o_start > cursor:
            result.append((cursor, min(o_start, end)))
        cursor = max(cursor, o_end)
        if cursor >= end:
            break
    if cursor < end:
        result.append((cursor, end))
    return result


def _minutes(a: datetime, b: datetime) -> int:
    return int((b - a).total_seconds() // 60)


def _sort_key(task: EngineTask) -> tuple:
    if task.source == "urgent":
        return (0, task.priority, task.deadline or FAR_FUTURE, task.order, task.id)
    if task.category == "wrapup":
        return (2, task.order, task.priority, task.id)
    return (1, task.order, task.priority, task.id)


def clock_time(day: datetime, minutes_from_midnight: int) -> datetime:
    midnight = day.replace(hour=0, minute=0, second=0, microsecond=0)
    return midnight + timedelta(minutes=minutes_from_midnight)


def classify(task: EngineTask, now: datetime) -> str:
    """'fixed' | 'clock' | 'flex' | 'skip'"""
    if task.status == "on_hold":
        return "skip"
    if task.status == "done":
        return "fixed" if task.start and task.end else "skip"
    if task.status == "in_progress" or task.locked or (task.source == "google_calendar" and task.category != "all_day"):
        return "fixed" if task.start and task.end else "flex"
    if task.fixed_clock_minutes is not None and task.status in ("planned", "unassigned"):
        return "clock"
    if task.start and task.end and task.start < now and task.status == "planned":
        return "fixed"
    return "flex"


def build_schedule(
    day_start: datetime,
    day_end: datetime,
    now: datetime,
    tasks: list[EngineTask],
    blocks: list[Block] | None = None,
) -> ScheduleResult:
    result = ScheduleResult()
    blocks = blocks or []
    fixed: list[tuple[datetime, datetime, str, bool]] = []  # start, end, label, counts_for_conflict
    flex: list[EngineTask] = []

    for block in blocks:
        fixed.append((block.start, block.end, block.title, True))

    for task in tasks:
        kind = classify(task, now)
        if kind == "skip":
            continue
        if kind == "fixed":
            fixed.append((task.start, task.end, task.name, task.status != "done"))  # type: ignore[arg-type]
        elif kind == "clock":
            start = clock_time(day_start, task.fixed_clock_minutes or 0)
            end = start + timedelta(minutes=task.minutes)
            result.placements[task.id] = Placement(start, end, "planned")
            fixed.append((start, end, task.name, True))
        else:
            flex.append(task)

    live = [f for f in fixed if f[3]]
    for i in range(len(live)):
        for j in range(i + 1, len(live)):
            a, b = live[i], live[j]
            if _overlap(a[0], a[1], b[0], b[1]):
                result.conflicts.append(Conflict(a[2], b[2], max(a[0], b[0]), min(a[1], b[1])))

    occupied = [(f[0], f[1]) for f in fixed]
    base = max(now, day_start)
    ordered = sorted(flex, key=_sort_key)
    concrete = [t for t in ordered if not t.elastic and t.category != "all_day"]
    elastic = [t for t in ordered if t.elastic]
    all_day = [t for t in ordered if t.category == "all_day"]

    def start_from(task: EngineTask, cursor: datetime) -> datetime:
        if task.earliest_offset is not None:
            return max(cursor, day_start + timedelta(minutes=task.earliest_offset))
        return cursor

    def fits_all(occ: list[tuple[datetime, datetime]], cursor: datetime, pending: list[EngineTask]) -> bool:
        occ = list(occ)
        for t in pending:
            slot = next(
                (s for s in free_intervals(occ, start_from(t, cursor), day_end) if _minutes(*s) >= t.minutes), None
            )
            if slot is None:
                return False
            end = slot[0] + timedelta(minutes=t.minutes)
            occ.append((slot[0], end))
            cursor = end
        return True

    # 1차: 구체 업무를 순서대로 배치. 뒤에 올 더 높은 우선순위 업무가 들어갈 자리는 남긴다.
    cursor = base
    for index, task in enumerate(concrete):
        slots = [s for s in free_intervals(occupied, start_from(task, cursor), day_end) if _minutes(*s) > 0]
        candidates = [s for s in slots if _minutes(*s) >= task.minutes]
        if not candidates:
            reason = (
                "오늘 일정 종료 시각까지 남은 시간이 없습니다."
                if not slots
                else f"{task.minutes}분 연속으로 비어 있는 시간이 일정 종료 전까지 없습니다."
            )
            result.placements[task.id] = Placement(None, None, "unassigned", reason)
            continue
        higher = [t for t in concrete[index + 1 :] if t.priority < task.priority]
        chosen = None
        for slot in candidates:
            end = slot[0] + timedelta(minutes=task.minutes)
            if not higher or fits_all(occupied + [(slot[0], end)], end, higher):
                chosen = (slot[0], end)
                break
        if chosen is None:
            result.placements[task.id] = Placement(
                None, None, "unassigned", "우선순위가 더 높은 업무에 남은 시간을 먼저 배정했습니다."
            )
            continue
        result.placements[task.id] = Placement(chosen[0], chosen[1], "planned")
        occupied.append(chosen)
        cursor = chosen[1]

    # 2차: 종일 일정은 구체 업무를 배치한 뒤 남은 빈 시간에 넣는다(최소 15분).
    for task in all_day:
        slot = next(
            (s for s in free_intervals(occupied, base, day_end) if _minutes(*s) >= MIN_ELASTIC_MINUTES),
            None,
        )
        if slot is None:
            result.placements[task.id] = Placement(
                None, None, "unassigned", "다른 업무와 고정 일정으로 남은 시간이 부족합니다."
            )
            continue
        end = slot[0] + timedelta(minutes=min(task.minutes, _minutes(*slot)))
        result.placements[task.id] = Placement(slot[0], end, "planned")
        occupied.append((slot[0], end))

    # 3차: 탄력 업무(루틴 집중 업무)는 남은 빈 시간을 채운다(최소 15분).
    for task in elastic:
        slot = next(
            (s for s in free_intervals(occupied, start_from(task, base), day_end) if _minutes(*s) >= MIN_ELASTIC_MINUTES),
            None,
        )
        if slot is None:
            result.placements[task.id] = Placement(
                None, None, "unassigned", "다른 업무와 고정 일정으로 남은 시간이 부족합니다."
            )
            continue
        end = slot[0] + timedelta(minutes=min(task.minutes, _minutes(*slot)))
        result.placements[task.id] = Placement(slot[0], end, "planned")
        occupied.append((slot[0], end))

    return result
