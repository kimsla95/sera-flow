"""Google Calendar 일정 해석, 필터, DB 반영 (Qt 비의존)."""
from __future__ import annotations

import json
import logging
import re
import sqlite3
import threading
from dataclasses import dataclass, field
from datetime import date, datetime, time as dtime, timedelta
from html import unescape
from typing import Any, Callable
from zoneinfo import ZoneInfo

from app import google_auth
from app.google_auth import AuthStore, GoogleCalendarError, ReauthRequired
from app.task_manager import MANUAL_ORDER_BASE, TaskManager
from app.timeutil import KST, date_str, from_iso, to_iso, to_kst

log = logging.getLogger(__name__)

SOURCE = "google_calendar"
FETCH_DAYS = 2  # 오늘과 내일. 자정이 지나면 다음 동기화 전에도 오늘 일정을 채운다.
IGNORED_TYPES = {"workingLocation", "birthday"}
KEEP_STATUSES = ("done", "in_progress")
ALL_DAY_MINUTES = 30
NEEDS_LOGIN = "reauth"
OK = "ok"


@dataclass
class FetchResult:
    calendars: list[dict]
    selected: list[str]
    events: dict[str, list[dict]]
    start: datetime
    end: datetime
    token: dict | None = field(default=None, repr=False)


@dataclass
class SyncSummary:
    added: int = 0
    updated: int = 0
    removed: int = 0

    @property
    def changed(self) -> bool:
        return bool(self.added or self.updated or self.removed)


def midnight(d: date) -> datetime:
    return datetime.combine(d, dtime(0, 0), tzinfo=KST)


def account_of(calendars: list[dict]) -> str:
    return next((c["id"] for c in calendars if c.get("primary")), "")


_TODAY_SQL = """SELECT * FROM google_calendar_events
               WHERE (is_all_day=0 AND end_time > ? AND start_time < ?)
                  OR (is_all_day=1 AND end_date > ? AND start_date <= ?)
                  OR (is_all_day=0 AND start_time >= ? AND start_time < ?)"""


def _today_params(day: date) -> tuple:
    start, end, wd = to_iso(midnight(day)), to_iso(midnight(day + timedelta(days=1))), date_str(day)
    return (start, end, wd, wd, start, end)


def resolve_selection(calendars: list[dict], selected: list[str] | None) -> list[str]:
    """None(첫 연동)이면 기본 캘린더. 없어진 캘린더는 뺀다. 기본 캘린더가 앞에 온다."""
    if selected is None:
        return [c["id"] for c in calendars if c.get("primary")]
    return [c["id"] for c in calendars if c["id"] in selected]


# ------------------------------------------------------------ 조회 (백그라운드)
def fetch(token: dict, selected: list[str] | None, day: date, client_factory: Callable[[dict], Any] | None = None,
          previous: tuple[str, list[str]] | None = None) -> FetchResult:
    client = (client_factory or google_auth.CalendarClient)(token)
    try:
        calendars = client.calendars()
        if not calendars:
            raise GoogleCalendarError("접근할 수 있는 Google 캘린더가 없습니다.")
        if previous and previous[0] and previous[0] == account_of(calendars):
            selected = previous[1]
        chosen = resolve_selection(calendars, selected)
        start, end = midnight(day), midnight(day + timedelta(days=FETCH_DAYS))
        events = {cid: client.events(cid, start, end) for cid in chosen}
        return FetchResult(calendars, chosen, events, start, end, client.token())
    finally:
        client.close()


def connect_and_fetch(store: AuthStore, cancel: threading.Event, day: date, previous: tuple[str, list[str]] | None = None) -> FetchResult:
    """previous=(계정, 선택 캘린더): 같은 계정으로 다시 로그인하면 선택을 유지한다."""
    config = store.client_config()
    if config is None:
        raise GoogleCalendarError("OAuth 클라이언트 파일을 먼저 선택하세요.")
    return fetch(google_auth.login(config, cancel), None, day, previous=previous)


def sync_fetch(store: AuthStore, selected: list[str], day: date) -> FetchResult:
    token = store.load_token()
    if token is None:
        raise ReauthRequired()
    return fetch(token, selected, day)


# ------------------------------------------------------------ 해석과 필터
def plain_text(value: str | None) -> str | None:
    if not value:
        return None
    text = re.sub(r"(?i)<br\s*/?>|</(p|div|li)>", "\n", value)
    text = unescape(re.sub(r"<[^>]+>", "", text)).strip()
    return text or None


def _parse_time(part: dict) -> datetime | None:
    raw = part.get("dateTime")
    if not raw:
        return None
    dt = datetime.fromisoformat(raw)
    if dt.tzinfo is None and part.get("timeZone"):
        try:
            dt = dt.replace(tzinfo=ZoneInfo(part["timeZone"]))
        except Exception:
            pass
    return to_kst(dt)


def parse_event(raw: dict, calendar_id: str, account: str) -> dict | None:
    event_id = raw.get("id")
    if not event_id:
        return None
    primary = bool(account) and calendar_id.casefold() == account.casefold()

    def is_me(person: dict | None) -> bool:
        if not person:
            return False
        email = (person.get("email") or "").casefold()
        if account and email == account.casefold():
            return True
        # 공유 캘린더의 self 는 '그 캘린더'를 뜻하므로 기본 캘린더에서만 믿는다.
        return primary and bool(person.get("self"))

    start, end = raw.get("start") or {}, raw.get("end") or {}
    status = raw.get("status") or "confirmed"
    all_day = "date" in start
    s_dt = e_dt = None
    s_date = e_date = None
    try:
        if all_day:
            first = date.fromisoformat(start["date"])
            last = date.fromisoformat(end["date"]) if end.get("date") else first + timedelta(days=1)
            s_date, e_date = date_str(first), date_str(max(last, first + timedelta(days=1)))
        else:
            s_dt, e_dt = _parse_time(start), _parse_time(end)
    except ValueError:
        log.warning("시각을 해석할 수 없는 Google 일정 건너뜀")
        return None
    if not all_day and (s_dt is None or e_dt is None) and status != "cancelled":
        return None

    attendees = [
        {k: a[k] for k in ("email", "displayName", "responseStatus", "self", "organizer", "optional") if k in a}
        for a in raw.get("attendees") or [] if not a.get("resource")
    ]
    me = next((a for a in attendees if is_me(a)), None)
    event_type = raw.get("eventType") or "default"
    owner = (
        is_me(raw.get("organizer"))
        or is_me(raw.get("creator"))
        or bool(me and me.get("organizer"))
        or (primary and (not attendees or event_type == "fromGmail"))
    )
    response = (me or {}).get("responseStatus") or ("needsAction" if me else None)
    title = " ".join((raw.get("summary") or "").split()) or "(제목 없음)"
    return {
        "calendar_id": calendar_id,
        "google_event_id": event_id,
        "recurring_event_id": raw.get("recurringEventId"),
        "title": title,
        "description": plain_text(raw.get("description")),
        "start_time": to_iso(s_dt),
        "end_time": to_iso(e_dt),
        "start_date": s_date,
        "end_date": e_date,
        "original_timezone": start.get("timeZone"),
        "is_all_day": int(all_day),
        "status": status,
        "attendees_json": json.dumps(attendees, ensure_ascii=False),
        "user_response_status": response,
        "is_owner": int(owner),
        "event_type": event_type,
        "html_link": raw.get("htmlLink"),
        "etag": raw.get("etag"),
    }


def _has_attendees(ev: Any) -> bool:
    try:
        return bool(json.loads(ev["attendees_json"] or "[]"))
    except ValueError:
        return True


def judge(ev: Any, only_mine: bool, only_accepted: bool) -> tuple[bool, str]:
    if ev["status"] == "cancelled":
        return False, "취소된 일정"
    if ev["event_type"] in IGNORED_TYPES:
        return False, "근무 위치·생일 일정"
    if not ev["is_all_day"] and (not ev["start_time"] or not ev["end_time"] or ev["end_time"] <= ev["start_time"]):
        return False, "시간이 없는 일정"
    response = ev["user_response_status"]
    owner = bool(ev["is_owner"])
    if response == "declined":
        return False, "참석 거절"
    # 선택한 공유 캘린더에 참석자 없이 올라온 일정은 그 캘린더 구성원 공용으로 본다.
    no_guests = response is None and (owner or not _has_attendees(ev))
    if only_mine and not (response or no_guests):
        return False, "내 일정 아님"
    if only_accepted and response != "accepted" and not no_guests:
        return False, "수락하지 않은 일정"
    return True, "통과"


# ------------------------------------------------------------ DB 반영
class CalendarSync:
    def __init__(self, manager: TaskManager) -> None:
        self.manager = manager
        self.db = manager.db

    def _json_list(self, key: str) -> list:
        try:
            value = json.loads(self.db.get_setting(key) or "[]")
        except ValueError:
            return []
        return value if isinstance(value, list) else []

    @property
    def enabled(self) -> bool:
        return self.db.get_bool("gcal_enabled")

    @property
    def needs_login(self) -> bool:
        return self.db.get_setting("gcal_last_sync_status") == NEEDS_LOGIN

    def account(self) -> str:
        return self.db.get_setting("gcal_account") or ""

    def calendars(self) -> list[dict]:
        return self._json_list("gcal_calendars")

    def selected(self) -> list[str]:
        return self._json_list("gcal_selected_calendars")

    def set_selected(self, ids: list[str]) -> None:
        self.db.set_setting("gcal_selected_calendars", json.dumps(ids))

    def today_counts(self) -> tuple[int, dict[str, int]]:
        """(필터를 통과한 오늘 일정 수, 사유별 제외 건수). 취소된 일정과 고르지 않은 캘린더는 세지 않는다."""
        selected = set(self.selected())
        passed: set[str] = set()
        excluded: dict[str, str] = {}
        for row in self.db.query(_TODAY_SQL + " ORDER BY id", _today_params(self.manager.today())):
            if row["calendar_id"] not in selected or row["status"] == "cancelled":
                continue
            if row["filter_passed"]:
                passed.add(row["google_event_id"])
            elif row["filter_reason"]:
                excluded.setdefault(row["google_event_id"], row["filter_reason"])
        reasons: dict[str, int] = {}
        for eid, reason in excluded.items():
            if eid not in passed:
                reasons[reason] = reasons.get(reason, 0) + 1
        return len(passed), reasons

    def record_error(self, exc: Exception) -> None:
        status = NEEDS_LOGIN if isinstance(exc, ReauthRequired) else str(exc)
        self.db.set_setting("gcal_last_sync_status", status)

    def apply(self, result: FetchResult, connected: bool = False) -> SyncSummary:
        iso = to_iso(self.manager.now())
        account = account_of(result.calendars)
        selected = result.selected if connected else resolve_selection(result.calendars, self.selected())
        with self.db.transaction() as conn:
            seen: set[tuple[str, str]] = set()
            for cid, items in result.events.items():
                for raw in items:
                    ev = parse_event(raw, cid, account)
                    if ev is None:
                        continue
                    seen.add((cid, ev["google_event_id"]))
                    if ev["status"] == "cancelled" and not (ev["start_time"] or ev["start_date"]):
                        conn.execute(
                            "UPDATE google_calendar_events SET status='cancelled', updated_at=? "
                            "WHERE calendar_id=? AND google_event_id=?", (iso, cid, ev["google_event_id"]))
                        continue
                    cols = list(ev)
                    updates = ", ".join(f"{c}=excluded.{c}" for c in cols[2:])
                    conn.execute(
                        f"""INSERT INTO google_calendar_events({', '.join(cols)}, last_synced_at, created_at, updated_at)
                            VALUES ({', '.join('?' * (len(cols) + 3))})
                            ON CONFLICT(calendar_id, google_event_id) DO UPDATE SET {updates},
                            last_synced_at=excluded.last_synced_at, updated_at=excluded.updated_at""",
                        (*ev.values(), iso, iso, iso),
                    )
            # 조회 범위 안에 있었는데 응답에 없으면 삭제되었거나 다른 날로 옮겨진 일정이다.
            stale = conn.execute(
                """SELECT id, calendar_id, google_event_id FROM google_calendar_events
                   WHERE status != 'cancelled' AND ((is_all_day=0 AND end_time > ? AND start_time < ?)
                      OR (is_all_day=1 AND end_date > ? AND start_date < ?))""",
                (to_iso(result.start), to_iso(result.end), date_str(result.start.date()), date_str(result.end.date())),
            ).fetchall()
            for row in stale:
                if row["calendar_id"] in result.events and (row["calendar_id"], row["google_event_id"]) not in seen:
                    conn.execute("UPDATE google_calendar_events SET status='cancelled', updated_at=? WHERE id=?",
                                 (iso, row["id"]))
            for key, value in (
                ("gcal_enabled", "1"), ("gcal_account", account),
                ("gcal_calendars", json.dumps(result.calendars, ensure_ascii=False)),
                ("gcal_selected_calendars", json.dumps(selected)),
                ("gcal_last_sync_at", iso), ("gcal_last_sync_status", OK),
            ):
                self._put(conn, key, value, iso)
            summary = self._materialize(conn, selected)
        self._reschedule(summary)
        log.info("Google Calendar 동기화: 추가 %d, 변경 %d, 제외 %d", summary.added, summary.updated, summary.removed)
        return summary

    @staticmethod
    def _put(conn: sqlite3.Connection, key: str, value: str, iso: str) -> None:
        conn.execute(
            """INSERT INTO app_settings(setting_key, setting_value, updated_at) VALUES (?,?,?)
               ON CONFLICT(setting_key) DO UPDATE SET setting_value=excluded.setting_value,
               updated_at=excluded.updated_at""", (key, value, iso))

    def refresh_today(self) -> SyncSummary:
        """저장된 일정에 현재 필터를 다시 적용한다. 네트워크를 쓰지 않는다."""
        if not self.enabled:
            return SyncSummary()
        with self.db.transaction() as conn:
            summary = self._materialize(conn, resolve_selection(self.calendars(), self.selected()))
        self._reschedule(summary)
        return summary

    def disconnect(self) -> None:
        iso = to_iso(self.manager.now())
        with self.db.transaction() as conn:
            summary = self._materialize(conn, [])
            # 공유받은 일정의 사본은 지운다. 완료한 업무 기록(tasks)은 남는다.
            conn.execute("DELETE FROM google_calendar_events")
            conn.execute("DELETE FROM schedule_blocks WHERE source_type=?", (SOURCE,))
            for key, value in (("gcal_enabled", "0"), ("gcal_account", ""), ("gcal_calendars", "[]"),
                               ("gcal_selected_calendars", "[]"), ("gcal_last_sync_at", ""),
                               ("gcal_last_sync_status", "")):
                self._put(conn, key, value, iso)
        self._reschedule(summary)

    def _reschedule(self, summary: SyncSummary) -> None:
        if summary.changed:
            self.manager.reschedule(self.manager.today())

    def _materialize(self, conn: sqlite3.Connection, selected: list[str]) -> SyncSummary:
        day = self.manager.today()
        wd = date_str(day)
        day_start, day_end = midnight(day), midnight(day + timedelta(days=1))
        iso = to_iso(self.manager.now())
        only_mine = self.db.get_bool("gcal_only_my_events")
        only_accepted = self.db.get_bool("gcal_only_accepted")
        rank = {cid: i for i, cid in enumerate(selected)}

        rows = conn.execute(_TODAY_SQL, _today_params(day)).fetchall()
        timed: dict[str, sqlite3.Row] = {}
        all_day: dict[str, sqlite3.Row] = {}
        for row in sorted(rows, key=lambda r: rank.get(r["calendar_id"], len(rank))):
            if row["calendar_id"] not in rank:
                passed, reason = False, "선택하지 않은 캘린더"
            else:
                passed, reason = judge(row, only_mine, only_accepted)
            if (int(passed), reason) != (row["filter_passed"], row["filter_reason"]):
                conn.execute("UPDATE google_calendar_events SET filter_passed=?, filter_reason=? WHERE id=?",
                             (int(passed), reason, row["id"]))
            if passed:
                # 같은 회의가 여러 캘린더에 있으면 같은 id 를 갖는다.
                (all_day if row["is_all_day"] else timed).setdefault(row["google_event_id"], row)

        summary = SyncSummary()
        conn.execute("DELETE FROM schedule_blocks WHERE source_type=? AND work_date=?", (SOURCE, wd))
        place_all_day = self.db.get_bool("gcal_show_all_day")
        wanted = dict(timed)
        if place_all_day:
            wanted.update(all_day)

        existing = {
            r["external_event_id"]: r for r in conn.execute(
                "SELECT * FROM tasks WHERE work_date=? AND source_type=? ORDER BY id", (wd, SOURCE))
        }
        for eid, ev in wanted.items():
            if ev["is_all_day"]:
                new = {
                    "task_name": ev["title"] or "(제목 없음)",
                    "description": ev["description"],
                    "estimated_minutes": ALL_DAY_MINUTES,
                    "category": "all_day",
                    "is_time_locked": 0,
                }
                old = existing.get(eid)
                if old is not None and (old["user_modified"] or old["is_time_locked"]):
                    new = {k: new[k] for k in ("task_name", "description", "category")}
                self._upsert_google_task(conn, summary, existing, eid, new, wd, iso)
                continue
            start = max(from_iso(ev["start_time"]), day_start)  # type: ignore[type-var]
            end = min(from_iso(ev["end_time"]), day_end)  # type: ignore[type-var]
            self._upsert_google_task(conn, summary, existing, eid, {
                "task_name": ev["title"] or "(제목 없음)",
                "description": ev["description"],
                "planned_start": to_iso(start),
                "planned_end": to_iso(end),
                "estimated_minutes": max(1, int((end - start).total_seconds() // 60)),
                "is_time_locked": 1,
            }, wd, iso)

        for eid, old in existing.items():
            if eid in wanted or old["is_removed"] or old["status"] in KEEP_STATUSES:
                continue
            conn.execute("UPDATE tasks SET is_removed=1, sync_hidden=1, updated_at=? WHERE id=?", (iso, old["id"]))
            self.manager._log_task(conn, old["id"], "gcal:hide", old["status"], "removed")
            summary.removed += 1
        return summary

    def _upsert_google_task(self, conn, summary, existing, eid, new, wd, iso) -> None:
        old = existing.get(eid)
        if old is None:
            tid = conn.execute(
                f"""INSERT INTO tasks({', '.join(new)}, work_date, priority, status, source_type,
                        external_event_id, sort_order, created_at, updated_at)
                    VALUES ({', '.join('?' * len(new))}, ?, 2, 'planned', ?, ?, ?, ?, ?)""",
                (*new.values(), wd, SOURCE, eid, MANUAL_ORDER_BASE, iso, iso),
            ).lastrowid
            self.manager._log_task(conn, tid, "create", None, SOURCE)
            summary.added += 1
            return
        if old["status"] in KEEP_STATUSES or (old["is_removed"] and not old["sync_hidden"]):
            return
        if old["sync_hidden"]:
            new = {**new, "is_removed": 0, "sync_hidden": 0}
        diff = {k: v for k, v in new.items() if old[k] != v}
        if not diff:
            return
        sets = ", ".join(f"{k}=?" for k in diff)
        conn.execute(f"UPDATE tasks SET {sets}, updated_at=? WHERE id=?", (*diff.values(), iso, old["id"]))
        for k, v in diff.items():
            self.manager._log_task(conn, old["id"], f"gcal:{k}", old[k], v)
        if old["sync_hidden"]:
            summary.added += 1
        else:
            summary.updated += 1
