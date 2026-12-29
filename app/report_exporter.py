"""일일/주간/월간 TXT 보고서 생성.

- 실제로 완료 처리하지 않은 업무는 완료로 표시하지 않는다.
- 실제 시작/종료 기록이 없으면 소요시간은 '기록 없음'으로 표시한다(예상 시간으로 대체하지 않음).
- 기간 내 기록이 없는 날짜는 '업무 기록 없음'으로 표시한다.
"""
from __future__ import annotations

import calendar
import logging
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

from app.task_manager import SOURCE_LABELS, STATUS_LABELS, TaskManager, TaskView
from app.timeutil import fmt_hm, now_kst

log = logging.getLogger(__name__)

WEEKDAYS = ["월", "화", "수", "목", "금", "토", "일"]
LINE = "=" * 60


class ReportError(Exception):
    pass


def week_range(d: date) -> tuple[date, date]:
    start = d - timedelta(days=d.weekday())
    return start, start + timedelta(days=6)


def month_range(d: date) -> tuple[date, date]:
    last = calendar.monthrange(d.year, d.month)[1]
    return d.replace(day=1), d.replace(day=last)


def default_filename(kind: str, d: date) -> str:
    if kind == "daily":
        return f"Workflow by sera_일일업무_{d:%Y%m%d}.txt"
    if kind == "weekly":
        iso = d.isocalendar()
        return f"Workflow by sera_주간업무_{iso.year}-W{iso.week:02d}.txt"
    if kind == "monthly":
        return f"Workflow by sera_월간업무_{d:%Y-%m}.txt"
    raise ValueError(kind)


def period_for(kind: str, d: date) -> tuple[date, date]:
    if kind == "daily":
        return d, d
    if kind == "weekly":
        return week_range(d)
    if kind == "monthly":
        return month_range(d)
    raise ValueError(kind)


def _day_label(d: date) -> str:
    return f"{d.isoformat()} ({WEEKDAYS[d.weekday()]})"


def _duration_text(t: TaskView) -> str:
    minutes = t.actual_minutes()
    return f"{minutes}분" if minutes is not None else "기록 없음"


def _indent(label: str, text: str | None) -> list[str]:
    if not text:
        return []
    lines = text.strip().splitlines()
    out = [f"    {label}: {lines[0]}"]
    out += [f"    {' ' * (len(label) + 2)}{line}" for line in lines[1:]]
    return out


def _day_section(d: date, session, tasks: list[TaskView]) -> list[str]:
    out = [f"----- {_day_label(d)} -----"]
    if not session and not tasks:
        out.append("업무 기록 없음")
        return out
    if session and session.clock_in:
        clock_out = fmt_hm(session.clock_out) if session.clock_out else "기록 없음"
        out.append(f"출근 {fmt_hm(session.clock_in)} / 퇴근 {clock_out}")
    else:
        out.append("출근 기록 없음")
    if session and session.notes:
        out += _indent("근무 메모", session.notes)

    scheduled = [t for t in tasks if t.status != "unassigned"]
    out.append("[예정 업무]")
    if scheduled:
        for t in scheduled:
            out.append(f"  {t.time_range:<15} {t.name} [{SOURCE_LABELS.get(t.source, t.source)}] - {STATUS_LABELS[t.status]}")
    else:
        out.append("  없음")

    done = [t for t in tasks if t.done]
    out.append("[완료 업무]")
    if done:
        for t in done:
            done_at = f"완료 {fmt_hm(t.completed_at)}" if t.completed_at else "완료"
            project = f" / 프로젝트: {t.project}" if t.project else ""
            out.append(f"  - {t.name} ({done_at}, 실제 소요: {_duration_text(t)}{project})")
            out += _indent("수행 내용", t.actual_notes)
            out += _indent("결과/특이사항", t.result_notes)
            out += _indent("지연 사유", t.delay_reason)
            out += _indent("메모", t.memo)
    else:
        out.append("  없음")

    incomplete = [t for t in tasks if not t.done and t.status != "unassigned"]
    out.append("[미완료 업무]")
    if incomplete:
        for t in incomplete:
            out.append(f"  - {t.name} (상태: {STATUS_LABELS[t.status]}, 실제 소요: {_duration_text(t)})")
            out += _indent("수행 내용", t.actual_notes)
            out += _indent("결과/특이사항", t.result_notes)
            out += _indent("지연 사유", t.delay_reason)
            out += _indent("메모", t.memo)
    else:
        out.append("  없음")

    unassigned = [t for t in tasks if t.status == "unassigned"]
    out.append("[미배정 업무]")
    if unassigned:
        for t in unassigned:
            out.append(f"  - {t.name} (예상 {t.minutes}분)")
            out += _indent("사유", t.unassigned_reason)
            out += _indent("메모", t.memo)
    else:
        out.append("  없음")
    return out


def build_report(manager: TaskManager, kind: str, ref: date) -> str:
    start, end = period_for(kind, ref)
    title = {"daily": "일일 업무 기록", "weekly": "주간 업무 보고서", "monthly": "월간 업무 보고서"}[kind]
    sessions = manager.sessions_between(start, end)
    tasks = manager.tasks_between(start, end)
    by_day: dict[str, list[TaskView]] = defaultdict(list)
    for t in tasks:
        by_day[t.work_date].append(t)

    period = _day_label(start) if start == end else f"{_day_label(start)} ~ {_day_label(end)}"
    out = [LINE, f"Workflow by sera {title}", f"기간: {period}", f"생성: {now_kst():%Y-%m-%d %H:%M} (Asia/Seoul)", LINE, ""]

    done_n = sum(1 for t in tasks if t.done)
    unassigned_n = sum(1 for t in tasks if t.status == "unassigned")
    worked = sum(1 for s in sessions.values() if s.clock_in)
    out += [
        "[요약]",
        f"- 출근 기록일: {worked}일",
        f"- 전체 업무: {len(tasks)}건 / 완료: {done_n}건 / 미완료: {len(tasks) - done_n - unassigned_n}건 / 미배정: {unassigned_n}건",
        "",
    ]

    day = start
    while day <= end:
        key = day.isoformat()
        out += _day_section(day, sessions.get(key), by_day.get(key, []))
        out.append("")
        day += timedelta(days=1)

    out.append("[프로젝트별 업무 내역]")
    projects: dict[str, list[TaskView]] = defaultdict(list)
    for t in tasks:
        projects[t.project or "(프로젝트 미지정)"].append(t)
    if not tasks:
        out.append("  기록 없음")
    for name in sorted(projects, key=lambda n: (n == "(프로젝트 미지정)", n)):
        items = projects[name]
        out.append(f"- {name}: 완료 {sum(1 for t in items if t.done)}건 / 전체 {len(items)}건")
        for t in items:
            out.append(f"    · {t.work_date} {t.name} ({STATUS_LABELS[t.status]})")
    out.append("")
    return "\n".join(out)


def write_report(path: Path | str, text: str) -> Path:
    target = Path(path)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    except OSError as exc:
        log.exception("보고서 저장 실패: %s", target)
        raise ReportError(f"보고서를 저장하지 못했습니다.\n{target}\n({exc.strerror or exc})") from exc
    log.info("보고서 저장: %s", target.name)
    return target
