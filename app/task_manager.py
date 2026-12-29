"""출퇴근, 업무, 재배치, 현재 업무 판정 (Qt 비의존)."""
from __future__ import annotations

import calendar
import logging
import sqlite3
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Callable

from app.schedule_engine import Block, EngineTask, ScheduleResult, build_schedule
from app.timeutil import KST, date_str, fmt_hm, from_iso, now_kst, to_iso, to_kst
from database.db import Database

log = logging.getLogger(__name__)

STATUS_LABELS = {
    "planned": "예정",
    "in_progress": "진행 중",
    "done": "완료",
    "on_hold": "보류",
    "unassigned": "미배정",
}
SOURCE_LABELS = {
    "routine": "기본 루틴",
    "google_calendar": "Google Calendar",
    "manual": "직접 등록",
    "urgent": "긴급",
}
PRIORITY_LABELS = {1: "1 긴급", 2: "2 높음", 3: "3 보통", 4: "4 낮음", 5: "5 매우 낮음"}

EDITABLE_FIELDS = {
    "task_name",
    "description",
    "planned_start",
    "planned_end",
    "estimated_minutes",
    "actual_start",
    "actual_end",
    "deadline",
    "priority",
    "status",
    "actual_notes",
    "result_notes",
    "delay_reason",
    "memo",
    "project_name",
    "is_time_locked",
    "category",
}
SCHEDULE_FIELDS = {"planned_start", "planned_end", "estimated_minutes", "priority", "status", "is_time_locked", "deadline"}
GOOGLE_OWNED_FIELDS = {"task_name", "description", "planned_start", "planned_end", "estimated_minutes", "is_time_locked"}
MANUAL_ORDER_BASE = 500


class TaskError(Exception):
    """사용자에게 그대로 보여줄 수 있는 업무 처리 오류."""


class AlreadyClockedIn(TaskError):
    def __init__(self, session: "Session") -> None:
        super().__init__("오늘 출근 기록이 이미 있습니다.")
        self.session = session


@dataclass
class Session:
    id: int
    work_date: str
    clock_in: datetime | None
    clock_out: datetime | None
    notes: str | None

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> "Session":
        return cls(row["id"], row["work_date"], from_iso(row["clock_in"]), from_iso(row["clock_out"]), row["notes"])


@dataclass
class TaskView:
    id: int
    work_date: str
    name: str
    description: str | None
    start: datetime | None
    end: datetime | None
    minutes: int
    actual_start: datetime | None
    actual_end: datetime | None
    completed_at: datetime | None
    deadline: datetime | None
    priority: int
    status: str
    actual_notes: str | None
    result_notes: str | None
    delay_reason: str | None
    memo: str | None
    project: str | None
    category: str | None
    source: str
    template_id: int | None
    external_event_id: str | None
    locked: bool
    sort_order: int
    unassigned_reason: str | None
    routine_type: str | None = None
    target_date: str | None = None
    user_modified: bool = False
    removed: bool = False

    @classmethod
    def from_row(cls, r: sqlite3.Row) -> "TaskView":
        return cls(
            r["id"], r["work_date"], r["task_name"], r["description"], from_iso(r["planned_start"]),
            from_iso(r["planned_end"]), r["estimated_minutes"], from_iso(r["actual_start"]),
            from_iso(r["actual_end"]), from_iso(r["completed_at"]), from_iso(r["deadline"]), r["priority"],
            r["status"], r["actual_notes"], r["result_notes"], r["delay_reason"], r["memo"], r["project_name"],
            r["category"], r["source_type"], r["template_id"], r["external_event_id"], bool(r["is_time_locked"]),
            r["sort_order"], r["unassigned_reason"], r["routine_type"], r["target_date"],
            bool(r["user_modified"]), bool(r["is_removed"]),
        )

    @property
    def routine_label(self) -> str:
        return {"daily": "매일", "weekly": "매주", "monthly": "매월"}.get(self.routine_type or "", "")

    @property
    def done(self) -> bool:
        return self.status == "done"

    @property
    def is_meeting(self) -> bool:
        return self.source == "google_calendar" or self.category == "meeting"

    @property
    def time_range(self) -> str:
        if not self.start:
            return "시간 미정"
        return f"{fmt_hm(self.start)} ~ {fmt_hm(self.end)}"

    def actual_minutes(self) -> int | None:
        if self.actual_start and self.actual_end and self.actual_end > self.actual_start:
            return int((self.actual_end - self.actual_start).total_seconds() // 60)
        return None


@dataclass
class WidgetStatus:
    state: str  # before | working | free | finished | empty
    headline: str
    title: str
    detail: str = ""
    current_task_id: int | None = None
    current_ids: list[int] = field(default_factory=list)
    delayed: int = 0
    unassigned: int = 0
    conflicts: int = 0


class TaskManager:
    def __init__(self, db: Database, clock: Callable[[], datetime] = now_kst) -> None:
        self.db = db
        self.clock = clock

    # ------------------------------------------------------------ 공통
    def now(self) -> datetime:
        return to_kst(self.clock()).replace(microsecond=0)

    def today(self) -> date:
        return self.now().date()

    def workday_minutes(self) -> int:
        return max(60, self.db.get_int("workday_minutes", 480))

    @staticmethod
    def _d(d: date | str | None) -> str:
        if d is None:
            raise ValueError("date required")
        return d if isinstance(d, str) else date_str(d)

    def _log_task(self, conn: sqlite3.Connection, task_id: int, action: str, prev: Any, new: Any) -> None:
        conn.execute(
            "INSERT INTO task_logs(task_id, action_type, previous_value, new_value, log_time) VALUES (?,?,?,?,?)",
            (task_id, action, None if prev is None else str(prev), None if new is None else str(new), to_iso(self.now())),
        )

    def _log_session(self, conn: sqlite3.Connection, sid: int, action: str, prev: Any, new: Any, reason: str | None = None) -> None:
        conn.execute(
            "INSERT INTO work_session_logs(session_id, action_type, previous_value, new_value, reason, log_time) "
            "VALUES (?,?,?,?,?,?)",
            (sid, action, prev, new, reason, to_iso(self.now())),
        )

    # ------------------------------------------------------------ 출퇴근
    def session(self, d: date | str | None = None) -> Session | None:
        row = self.db.query_one("SELECT * FROM work_sessions WHERE work_date=?", (self._d(d or self.today()),))
        return Session.from_row(row) if row else None

    def day_bounds(self, session: Session) -> tuple[datetime, datetime] | None:
        if not session or not session.clock_in:
            return None
        return session.clock_in, session.clock_in + timedelta(minutes=self.workday_minutes())

    def clock_in(self, now: datetime | None = None) -> Session:
        now = to_kst(now) if now else self.now()
        wd = date_str(now.date())
        existing = self.session(wd)
        if existing and existing.clock_in:
            raise AlreadyClockedIn(existing)
        iso = to_iso(now)
        with self.db.transaction() as conn:
            if existing:
                conn.execute("UPDATE work_sessions SET clock_in=?, updated_at=? WHERE id=?", (iso, iso, existing.id))
                sid = existing.id
            else:
                sid = conn.execute(
                    "INSERT INTO work_sessions(work_date, clock_in, created_at, updated_at) VALUES (?,?,?,?)",
                    (wd, iso, iso, iso),
                ).lastrowid
            self._log_session(conn, sid, "clock_in", None, iso)
            self._ensure_day(now.date(), now, conn)
        log.info("출근 기록: %s", iso)
        self.reschedule(wd, now=now, reflow_past=True)
        return self.session(wd)  # type: ignore[return-value]

    def ensure_checklists(self, today: date | None = None) -> int:
        """이번 주 매주 업무와 이번 달 매월 업무를 체크리스트용으로 준비한다.

        출근 전에도 목록이 보이도록 만든다. 매일 업무는 출근 시각이 있어야 하므로 여기서 만들지 않는다.
        이미 같은 날짜에 만든 업무는 다시 만들지 않는다.
        """
        today = today or self.today()
        stamp_row = self.db.query_one("SELECT MAX(updated_at) FROM task_templates")
        stamp = (date_str(today), stamp_row[0] if stamp_row else None)
        if stamp == getattr(self, "_checklist_stamp", None):
            return 0
        week_start, week_end = self.week_bounds(today)
        month_start, month_end = self.month_bounds(today)
        created = 0
        reschedule_days: list[date] = []
        with self.db.transaction() as conn:
            day = week_start
            while day <= week_end:
                session = conn.execute(
                    "SELECT clock_in, clock_out FROM work_sessions WHERE work_date=?", (date_str(day),)
                ).fetchone()
                clock_in = from_iso(session["clock_in"]) if session and session["clock_in"] else None
                made = self._ensure_day(day, clock_in, conn, kinds={"weekly"}, require_clock_in=False)
                created += made
                if made and clock_in and not session["clock_out"]:
                    reschedule_days.append(day)
                day += timedelta(days=1)
            day = month_start
            while day <= month_end:
                made = self._ensure_day(day, None, conn, kinds={"monthly"})
                created += made
                day += timedelta(days=1)
        for day in reschedule_days:
            self.reschedule(day)
        self._checklist_stamp = stamp
        return created

    @staticmethod
    def week_bounds(today: date) -> tuple[date, date]:
        start = today - timedelta(days=today.weekday())
        return start, start + timedelta(days=6)

    @staticmethod
    def month_bounds(today: date) -> tuple[date, date]:
        last = calendar.monthrange(today.year, today.month)[1]
        return today.replace(day=1), today.replace(day=last)

    def period_tasks(self, start: date, end: date, routine_type: str) -> list[TaskView]:
        return [t for t in self.tasks_between(start, end) if t.routine_type == routine_type]

    def ensure_due(self, today: date | None = None) -> int:
        """이번 달의 지난 월간 루틴을 채우고, 출근한 날이면 매일/매주 루틴도 채운다."""
        today = today or self.today()
        with self.db.transaction() as conn:
            created = self._ensure_monthly_until(today, conn)
            session = conn.execute("SELECT * FROM work_sessions WHERE work_date=?", (date_str(today),)).fetchone()
            if session and session["clock_in"] and not session["clock_out"]:
                created += self._ensure_day(today, from_iso(session["clock_in"]), conn)
        return created

    def _ensure_monthly_until(self, today: date, conn: sqlite3.Connection) -> int:
        created = 0
        first = today.replace(day=1)
        day = first
        while day <= today:
            created += self._ensure_day(day, None, conn, kinds={"monthly"})
            day += timedelta(days=1)
        return created

    def _ensure_day(
        self,
        day: date,
        clock_in: datetime | None,
        conn: sqlite3.Connection,
        kinds: set[str] | None = None,
        require_clock_in: bool = True,
    ) -> int:
        kinds = set(kinds or {"daily", "weekly", "monthly"})
        if clock_in is None:
            kinds.discard("daily")
            if require_clock_in:
                kinds.discard("weekly")
        templates = conn.execute(
            "SELECT * FROM task_templates WHERE enabled=1 ORDER BY sort_order, id"
        ).fetchall()
        created = 0
        for template in templates:
            if not self._template_applies(template, day, kinds):
                continue
            if self._already_generated(conn, template["id"], day):
                continue
            self._insert_routine_task(conn, template, day, clock_in)
            created += 1
        return created

    @staticmethod
    def _template_applies(template: sqlite3.Row, day: date, kinds: set[str]) -> bool:
        kind = template["recurrence"] or "daily"
        if kind not in kinds:
            return False
        if kind == "weekly":
            return template["weekday"] == day.weekday()
        if kind == "monthly":
            month_day = template["month_day"]
            if month_day is None:
                return False
            last = calendar.monthrange(day.year, day.month)[1]
            if int(month_day) > last:
                return False
            return day.day == int(month_day)
        return kind == "daily"

    @staticmethod
    def _already_generated(conn: sqlite3.Connection, template_id: int, day: date) -> bool:
        row = conn.execute(
            "SELECT 1 FROM routine_generations WHERE template_id=? AND target_date=?",
            (template_id, date_str(day)),
        ).fetchone()
        return row is not None

    def _insert_routine_task(
        self, conn: sqlite3.Connection, template: sqlite3.Row, day: date, clock_in: datetime | None
    ) -> int:
        start, end = self._planned_bounds(template, clock_in, day)
        iso = to_iso(self.now())
        wd = date_str(day)
        kind = template["recurrence"] or "daily"
        task_id = conn.execute(
            """INSERT INTO tasks(work_date, task_name, description, planned_start, planned_end,
                   estimated_minutes, priority, status, memo, category, source_type, template_id,
                   routine_type, target_date, sort_order, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,'planned',?,?,'routine',?,?,?,?,?,?)""",
            (wd, template["task_name"], template["description"], to_iso(start), to_iso(end),
             template["duration_minutes"], template["priority"], template["memo"], template["category"],
             template["id"], kind, wd, template["sort_order"] * 10, iso, iso),
        ).lastrowid
        conn.execute(
            "INSERT INTO routine_generations(template_id, target_date, task_id, created_at) VALUES (?,?,?,?)",
            (template["id"], wd, task_id, iso),
        )
        self._log_task(conn, task_id, "create", None, kind)
        return int(task_id)

    def _planned_bounds(
        self, template: sqlite3.Row | dict, clock_in: datetime | None, day: date
    ) -> tuple[datetime | None, datetime | None]:
        mode = template["start_mode"] or "relative"
        if mode == "flex" or (mode == "relative" and clock_in is None):
            return None, None
        anchor = clock_in or datetime(day.year, day.month, day.day, tzinfo=KST)
        start = self._template_start(template, anchor)
        return start, start + timedelta(minutes=int(template["duration_minutes"]))

    def restart_day(self, now: datetime | None = None, reason: str = "재시작") -> Session:
        """오늘 출근 시각을 지금으로 다시 설정하고 퇴근 기록을 해제한다. 업무 기록은 유지."""
        now = to_kst(now) if now else self.now()
        wd = date_str(now.date())
        s = self.session(wd)
        if not s or not s.clock_in:
            return self.clock_in(now)
        iso = to_iso(now)
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE work_sessions SET clock_in=?, clock_out=NULL, updated_at=? WHERE id=?", (iso, iso, s.id)
            )
            self._log_session(conn, s.id, "restart", to_iso(s.clock_in), iso, reason)
            if s.clock_out:
                self._log_session(conn, s.id, "clock_out_cleared", to_iso(s.clock_out), None, reason)
            self._ensure_day(now.date(), now, conn)
        self.reschedule(wd, now=now, reflow_past=True)
        return self.session(wd)  # type: ignore[return-value]

    def edit_clock_in(self, new_time: datetime, reason: str, d: date | str | None = None) -> Session:
        new_time = to_kst(new_time)
        wd = self._d(d or new_time.date())
        s = self.session(wd)
        if not s or not s.clock_in:
            raise TaskError("수정할 출근 기록이 없습니다.")
        if new_time.date().isoformat() != wd:
            raise TaskError("출근 시각은 같은 날짜 안에서만 수정할 수 있습니다.")
        if s.clock_out and new_time >= s.clock_out:
            raise TaskError("출근 시각은 퇴근 시각보다 빨라야 합니다.")
        if new_time > self.now():
            raise TaskError("미래 시각으로 출근 시각을 지정할 수 없습니다.")
        if not reason.strip():
            raise TaskError("수정 사유를 입력하세요.")
        iso = to_iso(new_time)
        with self.db.transaction() as conn:
            conn.execute("UPDATE work_sessions SET clock_in=?, updated_at=? WHERE id=?", (iso, to_iso(self.now()), s.id))
            self._log_session(conn, s.id, "edit_clock_in", to_iso(s.clock_in), iso, reason.strip())
        if not s.clock_out:
            self.reschedule(wd, now=new_time, reflow_past=True)
        return self.session(wd)  # type: ignore[return-value]

    def clock_out(self, now: datetime | None = None) -> dict:
        now = to_kst(now) if now else self.now()
        wd = date_str(now.date())
        s = self.session(wd)
        if not s or not s.clock_in:
            raise TaskError("오늘 출근 기록이 없어 퇴근을 기록할 수 없습니다.")
        if s.clock_out:
            raise TaskError("이미 퇴근이 기록되어 있습니다.")
        if now < s.clock_in:
            raise TaskError("퇴근 시각이 출근 시각보다 빠릅니다.")
        iso = to_iso(now)
        with self.db.transaction() as conn:
            conn.execute("UPDATE work_sessions SET clock_out=?, updated_at=? WHERE id=?", (iso, iso, s.id))
            self._log_session(conn, s.id, "clock_out", None, iso)
        log.info("퇴근 기록: %s", iso)
        return self.summary(wd)

    def session_logs(self, d: date | str) -> list[sqlite3.Row]:
        s = self.session(d)
        if not s:
            return []
        return self.db.query("SELECT * FROM work_session_logs WHERE session_id=? ORDER BY id", (s.id,))

    # ------------------------------------------------------------ 업무
    def get_task(self, task_id: int) -> TaskView:
        row = self.db.query_one("SELECT * FROM tasks WHERE id=?", (task_id,))
        if not row:
            raise TaskError("업무를 찾을 수 없습니다.")
        return TaskView.from_row(row)

    def tasks(self, d: date | str | None = None) -> list[TaskView]:
        rows = self.db.query(
            """SELECT * FROM tasks WHERE work_date=? AND is_removed=0
               ORDER BY planned_start IS NULL, planned_start, sort_order, id""",
            (self._d(d or self.today()),),
        )
        return [TaskView.from_row(r) for r in rows]

    def tasks_between(self, start: date, end: date) -> list[TaskView]:
        rows = self.db.query(
            """SELECT * FROM tasks WHERE work_date BETWEEN ? AND ? AND is_removed=0
               ORDER BY work_date, planned_start IS NULL, planned_start, sort_order, id""",
            (date_str(start), date_str(end)),
        )
        return [TaskView.from_row(r) for r in rows]

    def sessions_between(self, start: date, end: date) -> dict[str, Session]:
        rows = self.db.query(
            "SELECT * FROM work_sessions WHERE work_date BETWEEN ? AND ?", (date_str(start), date_str(end))
        )
        return {r["work_date"]: Session.from_row(r) for r in rows}

    def all_day_events(self, d: date | str | None = None) -> list[str]:
        """표시만 하고 시간을 막지 않는 Google 종일 일정."""
        if not self.db.get_bool("gcal_show_all_day"):
            return []
        rows = self.db.query(
            "SELECT title FROM schedule_blocks WHERE work_date=? AND is_active=1 AND is_all_day=1 ORDER BY id",
            (self._d(d or self.today()),),
        )
        return [r["title"] for r in rows]

    def unassigned(self, d: date | str | None = None) -> list[TaskView]:
        return [t for t in self.tasks(d) if t.status == "unassigned"]

    def add_task(
        self,
        name: str,
        minutes: int,
        *,
        priority: int = 3,
        memo: str | None = None,
        description: str | None = None,
        project: str | None = None,
        urgent: bool = False,
        deadline: datetime | None = None,
        fixed_start: datetime | None = None,
        is_meeting: bool = False,
        work_date: date | str | None = None,
        now: datetime | None = None,
    ) -> TaskView:
        name = (name or "").strip()
        if not name:
            raise TaskError("업무명을 입력하세요.")
        if not isinstance(minutes, int) or minutes < 5 or minutes > 24 * 60:
            raise TaskError("예상 소요시간은 5분 이상 1440분 이하로 입력하세요.")
        if priority not in PRIORITY_LABELS:
            raise TaskError("우선순위는 1~5 사이여야 합니다.")
        now = to_kst(now) if now else self.now()
        wd = self._d(work_date or (fixed_start.date() if fixed_start else now.date()))
        start = to_kst(fixed_start) if fixed_start else None
        end = start + timedelta(minutes=minutes) if start else None
        source = "urgent" if urgent else "manual"
        iso = to_iso(self.now())
        with self.db.transaction() as conn:
            tid = conn.execute(
                """INSERT INTO tasks(work_date, task_name, description, planned_start, planned_end,
                       estimated_minutes, deadline, priority, status, memo, project_name, category,
                       source_type, is_time_locked, sort_order, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,'planned',?,?,?,?,?,0,?,?)""",
                (wd, name, description, to_iso(start), to_iso(end), minutes, to_iso(deadline), priority,
                 memo, project, "meeting" if is_meeting else None, source, 1 if start else 0, iso, iso),
            ).lastrowid
            conn.execute("UPDATE tasks SET sort_order=? WHERE id=?", (MANUAL_ORDER_BASE + tid, tid))
            self._log_task(conn, tid, "create", None, source)
        self.reschedule(wd, now=now)
        return self.get_task(tid)

    def update_task(self, task_id: int, now: datetime | None = None, **fields: Any) -> TaskView:
        unknown = set(fields) - EDITABLE_FIELDS
        if unknown:
            raise TaskError(f"수정할 수 없는 항목입니다: {', '.join(sorted(unknown))}")
        current = self.db.query_one("SELECT * FROM tasks WHERE id=?", (task_id,))
        if not current:
            raise TaskError("업무를 찾을 수 없습니다.")
        values: dict[str, Any] = {}
        for key, value in fields.items():
            if isinstance(value, datetime):
                value = to_iso(value)
            elif isinstance(value, bool):
                value = 1 if value else 0
            elif isinstance(value, str):
                value = value.strip() or None if key != "task_name" else value.strip()
            if current["source_type"] == "google_calendar" and key in GOOGLE_OWNED_FIELDS:
                continue  # Google 원본을 따른다
            values[key] = value
        if "task_name" in values and not values["task_name"]:
            raise TaskError("업무명을 입력하세요.")
        if "estimated_minutes" in values and not (5 <= int(values["estimated_minutes"]) <= 1440):
            raise TaskError("예상 소요시간은 5분 이상 1440분 이하로 입력하세요.")
        if "status" in values and values["status"] not in STATUS_LABELS:
            raise TaskError("올바르지 않은 업무 상태입니다.")
        a_start = values.get("actual_start", current["actual_start"])
        a_end = values.get("actual_end", current["actual_end"])
        if a_start and a_end and from_iso(a_end) < from_iso(a_start):
            raise TaskError("실제 종료 시각이 실제 시작 시각보다 빠릅니다.")
        p_start = values.get("planned_start", current["planned_start"])
        if "planned_start" in values and values["planned_start"]:
            minutes = int(values.get("estimated_minutes", current["estimated_minutes"]))
            values.setdefault("planned_end", to_iso(from_iso(p_start) + timedelta(minutes=minutes)))
            values.setdefault("is_time_locked", 1)
        if values.get("status") == "done" and current["status"] != "done":
            values["completed_at"] = to_iso(to_kst(now) if now else self.now())
        elif "status" in values and values["status"] != "done" and current["status"] == "done":
            values["completed_at"] = None

        changed = {k: v for k, v in values.items() if current[k] != v}
        if not changed:
            return TaskView.from_row(current)
        changed["user_modified"] = 1
        changed["updated_at"] = to_iso(self.now())
        with self.db.transaction() as conn:
            sets = ", ".join(f"{k}=?" for k in changed)
            conn.execute(f"UPDATE tasks SET {sets} WHERE id=?", (*changed.values(), task_id))
            for k, v in changed.items():
                if k != "updated_at":
                    self._log_task(conn, task_id, f"update:{k}", current[k], v)
        if SCHEDULE_FIELDS & set(changed):
            self.reschedule(current["work_date"], now=now)
        return self.get_task(task_id)

    def set_done(self, task_id: int, done: bool, now: datetime | None = None) -> TaskView:
        task = self.get_task(task_id)
        if done == task.done:
            return task
        now = to_kst(now) if now else self.now()
        iso = to_iso(now)
        if done:
            new_status = "done"
        elif task.start:
            new_status = "planned"
        else:
            new_status = "unassigned" if self.session(task.work_date) else "planned"
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE tasks SET status=?, completed_at=?, updated_at=? WHERE id=?",
                (new_status, iso if done else None, iso, task_id),
            )
            self._log_task(conn, task_id, "complete" if done else "uncomplete", task.status, new_status)
        if not task.start:
            self.reschedule(task.work_date, now=now)
        return self.get_task(task_id)

    def remove_from_day(self, task_id: int) -> bool:
        """해당 날짜의 업무만 목록에서 뺀다. 기록과 루틴 템플릿은 남기고, 같은 날 다시 만들지 않는다."""
        task = self.get_task(task_id)
        if task.removed:
            return True
        iso = to_iso(self.now())
        with self.db.transaction() as conn:
            conn.execute("UPDATE tasks SET is_removed=1, updated_at=? WHERE id=?", (iso, task_id))
            self._log_task(conn, task_id, "remove_from_day", task.status, "removed")
        self.reschedule(task.work_date)
        return True

    # ------------------------------------------------------------ 재배치
    def _template_offsets(self) -> dict[int, sqlite3.Row]:
        return {r["id"]: r for r in self.db.query("SELECT id, relative_start_offset, start_mode FROM task_templates")}

    @staticmethod
    def _template_start(template: sqlite3.Row | dict, clock_in: datetime) -> datetime:
        minutes = int(template["relative_start_offset"])
        mode = template["start_mode"] if template["start_mode"] else "relative"
        if mode == "fixed":
            return clock_in.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(minutes=minutes)
        return clock_in + timedelta(minutes=minutes)

    # ------------------------------------------------------------ 루틴 템플릿
    def templates(self, enabled_only: bool = False) -> list[sqlite3.Row]:
        sql = "SELECT * FROM task_templates"
        if enabled_only:
            sql += " WHERE enabled=1"
        return self.db.query(sql + " ORDER BY sort_order, id")

    def validate_templates(
        self, items: list[dict], workday_minutes: int, clock_in_minutes: int = 9 * 60
    ) -> tuple[list[str], list[str]]:
        """(오류, 경고) 목록을 반환한다. 오류가 있으면 저장하지 않는다.

        겹침 경고는 clock_in_minutes(기본 09:00)를 출근 시각으로 가정해 계산한다.
        시각 고정 항목은 0시 기준 시각으로, 출근 후 항목은 출근 시각에 더해 비교한다.
        """
        errors: list[str] = []
        warnings: list[str] = []
        active = []
        for i, it in enumerate(items, 1):
            name = (it.get("task_name") or "").strip()
            if not name:
                errors.append(f"{i}행: 업무명을 입력하세요.")
            if not (1 <= int(it["duration_minutes"]) <= 1440):
                errors.append(f"{i}행({name}): 소요시간은 1~1440분이어야 합니다.")
            if int(it["relative_start_offset"]) < 0 or int(it["relative_start_offset"]) >= 24 * 60:
                errors.append(f"{i}행({name}): 시작 시각은 00:00~23:59 범위여야 합니다.")
            mode = it.get("start_mode") or "relative"
            recurrence = it.get("recurrence") or "daily"
            if mode not in ("relative", "fixed", "flex"):
                errors.append(f"{i}행({name}): 시작 기준이 올바르지 않습니다.")
            if recurrence not in ("daily", "weekly", "monthly"):
                errors.append(f"{i}행({name}): 반복 유형이 올바르지 않습니다.")
            if recurrence == "weekly" and it.get("weekday") not in range(7):
                errors.append(f"{i}행({name}): 실행 요일을 선택하세요.")
            if recurrence == "monthly":
                try:
                    month_day = int(it.get("month_day"))
                except (TypeError, ValueError):
                    month_day = 0
                if not 1 <= month_day <= 31:
                    errors.append(f"{i}행({name}): 실행 날짜는 1일부터 31일까지입니다.")
                else:
                    import calendar as _calendar
                    from datetime import date as _date
                    ref = it.get("_ref_date") or _date.today()
                    last = _calendar.monthrange(ref.year, ref.month)[1]
                    if month_day > last:
                        warnings.append(
                            f"'{name}'은(는) {ref.month}월에 {month_day}일이 없어 이번 달에는 만들지 않습니다. "
                            "날짜는 자동으로 옮기지 않습니다."
                        )
            if int(it["priority"]) not in PRIORITY_LABELS:
                errors.append(f"{i}행({name}): 우선순위는 1~5여야 합니다.")
            if it.get("enabled"):
                active.append(it)

        def span(it: dict) -> tuple[int, int] | None:
            mode = it.get("start_mode") or "relative"
            if mode == "flex":
                return None
            start = int(it["relative_start_offset"])
            if mode != "fixed":
                start += clock_in_minutes
            return start, start + int(it["duration_minutes"])

        timed = [it for it in active if span(it) is not None]
        timed.sort(key=lambda x: span(x)[0])  # type: ignore[index]
        day_end = clock_in_minutes + workday_minutes
        for a, b in zip(timed, timed[1:]):
            a_start, a_end = span(a)  # type: ignore[misc]
            b_start, _b_end = span(b)  # type: ignore[misc]
            if a_end > b_start:
                warnings.append(
                    f"'{a['task_name']}'와 '{b['task_name']}' 시간이 겹칩니다. "
                    "시각 고정 업무는 그대로 두고, 출근 후 업무는 뒤로 밀려 배치됩니다."
                )
        for it in timed:
            start, end = span(it)  # type: ignore[misc]
            if (it.get("start_mode") or "relative") == "fixed":
                if end <= clock_in_minutes or start >= day_end:
                    warnings.append(
                        f"'{it['task_name']}' 고정 시각이 오늘 일정 운영 시간 밖에 있습니다."
                    )
            elif end > day_end:
                warnings.append(
                    f"'{it['task_name']}'이(가) 일정 운영 시간({workday_minutes}분)을 넘어갑니다. 미배정될 수 있습니다."
                )
        if sum(1 for it in active if it.get("category") == "lunch") > 1:
            warnings.append("점심시간 분류가 2개 이상입니다.")
        return errors, warnings

    def save_templates(self, items: list[dict], workday_minutes: int | None = None) -> None:
        """루틴 템플릿을 저장한다. items 에 없는 기존 템플릿은 삭제한다(이미 생성된 업무 기록은 유지)."""
        wm = workday_minutes or self.workday_minutes()
        errors, _ = self.validate_templates(items, wm)
        if errors:
            raise TaskError("\n".join(errors))
        iso = to_iso(self.now())
        ordered = sorted(items, key=lambda x: (int(x["relative_start_offset"]), x.get("sort_order", 0)))
        keep_ids = {int(it["id"]) for it in items if it.get("id")}
        with self.db.transaction() as conn:
            existing = {r[0] for r in conn.execute("SELECT id FROM task_templates")}
            for tid in existing - keep_ids:
                conn.execute("DELETE FROM task_templates WHERE id=?", (tid,))
            for order, it in enumerate(ordered):
                mode = it.get("start_mode") or "relative"
                recurrence = it.get("recurrence") or "daily"
                weekday = it.get("weekday") if recurrence == "weekly" else None
                month_day = int(it["month_day"]) if recurrence == "monthly" and it.get("month_day") not in (None, "") else None
                memo = (it.get("memo") or "").strip() or None
                values = (
                    it["task_name"].strip(), (it.get("description") or "").strip() or None,
                    int(it["duration_minutes"]), int(it["relative_start_offset"]), int(it["priority"]),
                    it.get("category") or "routine", mode, recurrence, weekday, month_day, memo,
                    1 if it.get("enabled") else 0, order,
                )
                if it.get("id") and int(it["id"]) in existing:
                    conn.execute(
                        """UPDATE task_templates SET task_name=?, description=?, duration_minutes=?,
                               relative_start_offset=?, priority=?, category=?, start_mode=?, recurrence=?,
                               weekday=?, month_day=?, memo=?, enabled=?, sort_order=?, updated_at=? WHERE id=?""",
                        (*values, iso, int(it["id"])),
                    )
                else:
                    conn.execute(
                        """INSERT INTO task_templates(task_name, description, duration_minutes,
                               relative_start_offset, priority, category, start_mode, recurrence, weekday,
                               month_day, memo, enabled, sort_order, created_at, updated_at)
                           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (*values, iso, iso),
                    )
            if workday_minutes:
                conn.execute(
                    """INSERT INTO app_settings(setting_key, setting_value, updated_at) VALUES ('workday_minutes', ?, ?)
                       ON CONFLICT(setting_key) DO UPDATE SET setting_value=excluded.setting_value,
                       updated_at=excluded.updated_at""",
                    (str(int(workday_minutes)), iso),
                )
        log.info("루틴 템플릿 저장: %d개", len(items))

    def apply_templates_today(self, now: datetime | None = None) -> int:
        """변경된 루틴을 오늘 시간표의 '아직 시작하지 않은' 루틴 업무에 반영한다.

        완료/진행 중/보류/사용자 고정 업무와 이미 시작 시각이 지난 업무는 바꾸지 않는다.
        새로 추가된 템플릿은 오늘 업무로 추가하고, 삭제·비활성화된 템플릿의 업무는 보존한다.
        """
        now = to_kst(now) if now else self.now()
        wd = date_str(now.date())
        s = self.session(wd)
        if not s or not s.clock_in or s.clock_out:
            return 0
        templates = {r["id"]: r for r in self.templates(enabled_only=True)}
        tasks = [t for t in self.tasks(wd) if t.source == "routine"]
        linked = {t.template_id for t in tasks}
        iso = to_iso(self.now())
        changed = 0
        with self.db.transaction() as conn:
            for t in tasks:
                tpl = templates.get(t.template_id) if t.template_id else None
                movable = (
                    t.status in ("planned", "unassigned")
                    and not t.locked
                    and not t.user_modified
                    and not (t.start and t.start < now)
                )
                if not tpl or not movable:
                    continue
                new = (tpl["task_name"], tpl["description"], tpl["duration_minutes"], tpl["priority"],
                       tpl["category"], tpl["sort_order"] * 10)
                old = (t.name, t.description, t.minutes, t.priority, t.category, t.sort_order)
                if new != old:
                    conn.execute(
                        """UPDATE tasks SET task_name=?, description=?, estimated_minutes=?, priority=?,
                               category=?, sort_order=?, updated_at=? WHERE id=?""",
                        (*new, iso, t.id),
                    )
                    self._log_task(conn, t.id, "template_update", str(old), str(new))
                    changed += 1
            changed += self._ensure_day(now.date(), s.clock_in, conn)
        self.reschedule(wd, now=now)
        return changed

    def _blocks(self, wd: str) -> list[Block]:
        rows = self.db.query(
            "SELECT * FROM schedule_blocks WHERE work_date=? AND is_active=1 AND is_all_day=0", (wd,)
        )
        return [Block(r["id"], r["title"], from_iso(r["start_time"]), from_iso(r["end_time"])) for r in rows]

    def reschedule(self, d: date | str, now: datetime | None = None, reflow_past: bool = False) -> ScheduleResult | None:
        wd = self._d(d)
        s = self.session(wd)
        bounds = self.day_bounds(s) if s else None
        if not bounds or (s and s.clock_out):
            return None
        day_start, day_end = bounds
        now = to_kst(now) if now else self.now()
        offsets = self._template_offsets()
        tasks = self.tasks(wd)
        engine_tasks = []
        for t in tasks:
            start, end = t.start, t.end
            if reflow_past and t.status in ("planned", "unassigned") and not t.locked and t.source != "google_calendar":
                start = end = None
            meta = offsets.get(t.template_id) if t.source == "routine" and t.template_id else None
            fixed_clock = None
            earliest = None
            if meta is not None:
                mode = meta["start_mode"] or "relative"
                if mode == "fixed":
                    fixed_clock = int(meta["relative_start_offset"])
                elif mode == "relative":
                    earliest = int(meta["relative_start_offset"])
            engine_tasks.append(
                EngineTask(
                    id=t.id, name=t.name, minutes=t.minutes, status=t.status, start=start, end=end,
                    locked=t.locked, source=t.source, category=t.category, priority=t.priority,
                    deadline=t.deadline, order=t.sort_order,
                    earliest_offset=earliest,
                    fixed_clock_minutes=fixed_clock,
                )
            )
        result = build_schedule(day_start, day_end, now, engine_tasks, self._blocks(wd))
        by_id = {t.id: t for t in tasks}
        iso_now = to_iso(self.now())
        with self.db.transaction() as conn:
            for tid, p in result.placements.items():
                t = by_id[tid]
                new = (to_iso(p.start), to_iso(p.end), p.status, p.reason)
                old = (to_iso(t.start), to_iso(t.end), t.status, t.unassigned_reason)
                if new == old:
                    continue
                conn.execute(
                    "UPDATE tasks SET planned_start=?, planned_end=?, status=?, unassigned_reason=?, updated_at=? WHERE id=?",
                    (*new, iso_now, tid),
                )
                self._log_task(conn, tid, "reschedule", f"{old[0]}~{old[1]} {old[2]}", f"{new[0]}~{new[1]} {new[2]}")
        if result.unassigned_ids:
            log.info("미배정 업무 %d건 (%s)", len(result.unassigned_ids), wd)
        return result

    # ------------------------------------------------------------ 상태 조회
    def conflicts(self, d: date | str | None = None) -> list[tuple[TaskView | str, TaskView | str]]:
        wd = self._d(d or self.today())
        items: list[tuple[datetime, datetime, Any]] = [
            (t.start, t.end, t) for t in self.tasks(wd)
            if t.start and t.end and t.status not in ("done", "on_hold", "unassigned")
        ]
        items += [(b.start, b.end, b.title) for b in self._blocks(wd)]
        found = []
        for i in range(len(items)):
            for j in range(i + 1, len(items)):
                a, b = items[i], items[j]
                if a[0] < b[1] and b[0] < a[1]:
                    found.append((a[2], b[2]))
        return found

    def conflict_ids(self, d: date | str | None = None) -> set[int]:
        ids = set()
        for a, b in self.conflicts(d):
            for x in (a, b):
                if isinstance(x, TaskView):
                    ids.add(x.id)
        return ids

    def summary(self, d: date | str | None = None) -> dict:
        wd = self._d(d or self.today())
        tasks = self.tasks(wd)
        done = [t for t in tasks if t.done]
        return {
            "work_date": wd,
            "session": self.session(wd),
            "total": len(tasks),
            "done": done,
            "incomplete": [t for t in tasks if not t.done and t.status != "unassigned"],
            "unassigned": [t for t in tasks if t.status == "unassigned"],
        }

    def status_at(self, now: datetime | None = None) -> WidgetStatus:
        now = to_kst(now) if now else self.now()
        wd = date_str(now.date())
        s = self.session(wd)
        tasks = self.tasks(wd)
        unassigned = sum(1 for t in tasks if t.status == "unassigned")

        if not s or not s.clock_in:
            waiting = sum(1 for t in tasks if not t.done and not t.start)
            return WidgetStatus(
                "before", "", "출근 전 — 출근 버튼을 눌러 시작하세요",
                f"출근 후 배정할 업무 {waiting}건" if waiting else "", unassigned=unassigned,
            )
        if s.clock_out:
            return WidgetStatus("finished", "", "오늘 업무 종료", f"퇴근 {fmt_hm(s.clock_out)}", unassigned=unassigned)

        _, day_end = self.day_bounds(s)  # type: ignore[misc]
        active = [t for t in tasks if t.start and t.end and t.status not in ("done", "on_hold", "unassigned")]
        delayed = sum(1 for t in active if t.end <= now and t.status in ("planned", "in_progress"))  # type: ignore[operator]
        conflicts = len(self.conflicts(wd))
        common = dict(delayed=delayed, unassigned=unassigned, conflicts=conflicts)

        current = [t for t in active if t.start <= now < t.end]  # type: ignore[operator]
        current.sort(key=lambda t: (
            0 if t.is_meeting else 1 if t.source == "urgent" else 2 if t.status == "in_progress" else 3,
            t.priority, t.start,
        ))
        if current:
            top = current[0]
            detail = top.time_range
            if len(current) > 1:
                detail += f"  · 겹치는 일정 {len(current) - 1}건"
            return WidgetStatus("working", "지금 해야 하는 일", top.name, detail, top.id, [t.id for t in current], **common)
        if now >= day_end:
            return WidgetStatus("finished", "", "오늘 업무 종료", "일정 운영 시간이 끝났습니다. 퇴근을 기록하세요.", **common)
        if not tasks:
            return WidgetStatus("empty", "", "오늘 등록된 업무가 없습니다", "업무 추가로 할 일을 등록하세요.", **common)
        upcoming = sorted((t for t in active if t.start > now), key=lambda t: t.start)  # type: ignore[operator]
        if upcoming:
            nxt = upcoming[0]
            return WidgetStatus("free", "", "현재 여유 시간", f"다음 업무: {nxt.name} ({fmt_hm(nxt.start)})", **common)
        return WidgetStatus("free", "", "현재 여유 시간", "남은 예정 업무가 없습니다.", **common)
