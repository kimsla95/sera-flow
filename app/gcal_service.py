"""Google Calendar 동기화를 백그라운드에서 실행하고 결과를 UI 스레드에서 반영한다."""
from __future__ import annotations

import logging
import threading
from datetime import timedelta
from typing import Any, Callable

from PySide6.QtCore import QObject, Qt, Signal, Slot

from app import google_calendar as gc
from app.google_auth import AuthStore, GoogleCalendarError, LoginCancelled, ReauthRequired
from app.timeutil import fmt_hm, from_iso

log = logging.getLogger(__name__)


class GoogleCalendarService(QObject):
    state_changed = Signal()
    data_changed = Signal()
    failed = Signal(str, bool)  # 메시지, 사용자가 직접 실행했는지
    _done = Signal(object)

    def __init__(self, manager, parent: QObject | None = None, store: AuthStore | None = None) -> None:
        super().__init__(parent)
        self.manager = manager
        self.db = manager.db
        self.sync = gc.CalendarSync(manager)
        self.store = store or AuthStore()
        self.busy: str | None = None  # connect | sync
        self.auto = False
        self._cancel = threading.Event()
        self._closed = False
        self._last_try = None
        self._pending = False
        self._all_day = manager.all_day_events()
        self._done.connect(self._finish, Qt.ConnectionType.QueuedConnection)

    # ------------------------------------------------------------ 상태
    def connected(self) -> bool:
        return self.sync.enabled

    def sync_text(self) -> str:
        if self.busy == "connect":
            return "브라우저에서 로그인 중…"
        if self.busy == "sync":
            return "동기화 중…"
        if not self.connected():
            return "연동 안 됨"
        if self.sync.needs_login:
            return "다시 로그인 필요"
        status = self.db.get_setting("gcal_last_sync_status") or ""
        last = from_iso(self.db.get_setting("gcal_last_sync_at"))
        when = ""
        if last:
            when = fmt_hm(last) if last.date() == self.manager.today() else f"{last:%m/%d %H:%M}"
        if status and status != gc.OK:
            return f"동기화 실패: {status}" + (f" (마지막 성공 {when})" if when else "")
        return f"{when} 동기화됨" if when else "동기화 전"

    def counts_text(self, detail: bool = False) -> str:
        if not self.connected() or not self.db.get_setting("gcal_last_sync_at"):
            return ""
        if not self.sync.selected():
            return "선택한 캘린더 없음"
        passed, reasons = self.sync.today_counts()
        text = f"오늘 일정 {passed}건"
        excluded = sum(reasons.values())
        if excluded:
            text += f" · 필터 제외 {excluded}건"
        if detail and reasons:
            text += " (" + ", ".join(f"{k} {n}건" for k, n in reasons.items()) + ")"
        return text

    def status_line(self, detail: bool = False) -> str:
        counts = self.counts_text(detail)
        return f"{self.sync_text()}\n{counts}" if counts else self.sync_text()

    def has_error(self) -> bool:
        status = self.db.get_setting("gcal_last_sync_status") or ""
        return self.connected() and not self.busy and status not in ("", gc.OK)

    # ------------------------------------------------------------ 실행
    def _start(self, kind: str, fn: Callable[[], gc.FetchResult], manual: bool) -> bool:
        if self.busy or self._closed:
            return False
        self.busy = kind
        self._last_try = self.manager.now()
        self.state_changed.emit()

        def work() -> None:
            try:
                outcome: tuple[Any, Any] = (fn(), None)
            except Exception as exc:
                if not isinstance(exc, GoogleCalendarError):
                    log.error("Google Calendar 작업 오류: %s", type(exc).__name__)
                outcome = (None, exc)
            if not self._closed:
                try:
                    self._done.emit((kind, manual, *outcome))
                except RuntimeError:
                    pass

        threading.Thread(target=work, name="gcal-sync", daemon=True).start()
        return True

    def connect_account(self) -> bool:
        if self.busy:
            return False
        self._cancel = cancel = threading.Event()
        day = self.manager.today()
        previous = (self.sync.account(), self.sync.selected()) if self.connected() else None
        return self._start("connect", lambda: gc.connect_and_fetch(self.store, cancel, day, previous), True)

    def cancel_login(self) -> None:
        self._cancel.set()

    def sync_now(self, manual: bool = True) -> bool:
        if not self.connected():
            return False
        if self.busy == "sync" and not manual:
            self._pending = True
        day, selected = self.manager.today(), self.sync.selected()
        return self._start("sync", lambda: gc.sync_fetch(self.store, selected, day), manual)

    @Slot(object)
    def _finish(self, payload) -> None:
        if self._closed:
            return
        kind, manual, result, error = payload
        self.busy = None
        if kind == "connect" and error is None and self._cancel.is_set():
            error = LoginCancelled()
        summary = gc.SyncSummary()
        try:
            if error is None:
                if result.token:
                    self.store.save_token(result.token)
                summary = self.sync.apply(result, connected=kind == "connect")
        except Exception as exc:
            log.exception("Google Calendar 반영 실패")
            error = exc
        message = None
        if isinstance(error, LoginCancelled):
            pass
        elif error is not None:
            known = error if isinstance(error, GoogleCalendarError) else GoogleCalendarError(
                "Google Calendar 동기화 중 오류가 발생했습니다.")
            message = str(known)
            log.warning("Google Calendar %s 실패: %s", kind, message)
            if kind == "sync":
                self.sync.record_error(known)
            if not manual and not isinstance(known, ReauthRequired):
                message = None  # 자동 동기화의 일시적 오류는 상태로만 알린다
        self.state_changed.emit()
        if error is None and (summary.changed or kind == "connect" or manual or self.manager.all_day_events() != self._all_day):
            self.data_changed.emit()
        self._all_day = self.manager.all_day_events()
        if message:
            self.failed.emit(message, manual)
        if self._pending:
            self._pending = False
            self.sync_now(manual=False)

    def disconnect_account(self) -> None:
        if self.busy:
            return
        self.store.clear_token()
        self.sync.disconnect()
        self._all_day = []
        self.state_changed.emit()
        self.data_changed.emit()

    # ------------------------------------------------------------ 자동 동기화
    def start_auto(self) -> None:
        self.auto = True
        self.day_changed()

    def day_changed(self) -> None:
        if not self.connected():
            return
        self._apply_local()
        if self._auto_allowed():
            self.sync_now(manual=False)

    def _auto_allowed(self) -> bool:
        return self.auto and self.connected() and self.db.get_bool("gcal_auto_sync") and not self.sync.needs_login

    def poll(self) -> None:
        if self.busy or not self._auto_allowed():
            return
        interval = max(1, self.db.get_int("gcal_sync_interval_minutes", 5))
        now = self.manager.now()
        # 30초 주기의 틱과 겹쳐 한 번 밀리지 않도록 여유를 둔다.
        if self._last_try is None or not (timedelta(0) <= now - self._last_try < timedelta(minutes=interval, seconds=-10)):
            self.sync_now(manual=False)

    def _apply_local(self) -> None:
        try:
            self.sync.refresh_today()
        except Exception:
            log.exception("Google Calendar 일정 반영 실패")
            return
        self._all_day = self.manager.all_day_events()
        self.state_changed.emit()
        self.data_changed.emit()

    def settings_applied(self, calendars_changed: bool, then_sync: bool = False) -> None:
        if not self.connected():
            return
        self._apply_local()
        if then_sync:
            self.sync_now(manual=True)
        elif calendars_changed and not self.sync.needs_login:
            self.sync_now(manual=False)
        else:
            self.state_changed.emit()

    def shutdown(self) -> None:
        self._closed = True
        self._cancel.set()
