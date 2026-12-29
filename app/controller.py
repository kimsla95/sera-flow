"""앱 전체 동작을 한 곳에서 처리한다. 메인 창, 위젯, 팝업, 트레이가 같은 컨트롤러를 공유하므로
한 화면의 변경이 changed 시그널로 다른 화면에 즉시 반영된다."""
from __future__ import annotations

import logging
from datetime import date
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QObject, QStandardPaths, QTimer, Signal
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox, QWidget

from app import APP_NAME
from app.dialogs import ClockInEditDialog, TaskDialog, UnassignedDialog
from app.gcal_service import GoogleCalendarService
from app.google_auth import GoogleCalendarError
from app.report_exporter import ReportError, build_report, default_filename, write_report
from app.task_manager import AlreadyClockedIn, TaskError, TaskManager
from app.timeutil import fmt_hm
from database.db import Database, DatabaseError

log = logging.getLogger(__name__)


class AppController(QObject):
    changed = Signal()  # 업무/출퇴근 데이터 변경
    tick = Signal()  # 30초마다: 현재 업무 판정 갱신용
    settings_changed = Signal()

    def __init__(self, db: Database, manager: TaskManager) -> None:
        super().__init__()
        self.db = db
        self.manager = manager
        self.main_window: Any = None
        self.widget: Any = None
        self.popup: Any = None
        self.tray: Any = None
        self.quitting = False
        self.memos: Any = None
        self._settings_dialog: QWidget | None = None
        self._routine_dialog: QWidget | None = None
        self._parked: list[Any] = []
        self._last_day = manager.today()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._on_tick)
        self._timer.start(30_000)
        self.gcal = GoogleCalendarService(manager, self)
        self.gcal.data_changed.connect(self.changed.emit)
        self.gcal.failed.connect(self._on_gcal_failed)

    def _on_gcal_failed(self, message: str, manual: bool) -> None:
        dialog = self._settings_dialog
        parent = dialog if dialog is not None and dialog.isVisible() else self._parent(None)
        if manual:
            QMessageBox.warning(parent, "Google Calendar", message)
        elif self.tray is not None:
            self.tray.show_message("Google Calendar", message + " (설정 → Google Calendar 연동)")

    def gcal_action(self, parent: QWidget | None = None) -> None:
        """전체 화면의 버튼: 연동되어 있으면 동기화, 아니면 연동 설정을 연다."""
        if self.gcal.connected() and not self.gcal.sync.needs_login:
            self.gcal.sync_now(manual=True)
            return
        self.open_settings(parent)
        dlg = self._settings_dialog
        if dlg is not None:
            dlg.tabs.setCurrentIndex(dlg.google_tab_index)  # type: ignore[attr-defined]

    # ------------------------------------------------------------ 공통
    def _on_tick(self) -> None:
        today = self.manager.today()
        if today != self._last_day:
            self._last_day = today
            self.changed.emit()
            self.gcal.day_changed()
        self.gcal.poll()
        self.tick.emit()

    def _parent(self, parent: QWidget | None) -> QWidget | None:
        if parent is not None:
            return parent
        if self.main_window is not None and self.main_window.isVisible():
            return self.main_window
        return None

    def run(self, parent: QWidget | None, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        try:
            return fn(*args, **kwargs)
        except (TaskError, ReportError, DatabaseError, GoogleCalendarError) as exc:
            QMessageBox.warning(self._parent(parent), APP_NAME, str(exc))
        except Exception:
            log.exception("처리 중 오류: %s", getattr(fn, "__name__", fn))
            QMessageBox.critical(
                self._parent(parent), APP_NAME, "작업을 처리하지 못했습니다.\n자세한 내용은 로그 파일을 확인하세요."
            )
        return None

    def _snapshot(self, wd: str) -> dict[int, tuple]:
        return {t.id: (t.start, t.end, t.status) for t in self.manager.tasks(wd)}

    def _impact_text(self, before: dict[int, tuple], wd: str, new_id: int | None = None) -> str:
        moved = unassigned = 0
        for t in self.manager.tasks(wd):
            if t.id == new_id or t.id not in before:
                continue
            if before[t.id] != (t.start, t.end, t.status):
                if t.status == "unassigned" and before[t.id][2] != "unassigned":
                    unassigned += 1
                else:
                    moved += 1
        return f"시간이 바뀐 기존 업무: {moved}건\n새로 미배정된 업무: {unassigned}건"

    def is_clocked_in(self) -> bool:
        s = self.manager.session()
        return bool(s and s.clock_in)

    # ------------------------------------------------------------ 출퇴근
    def clock_in(self, parent: QWidget | None = None) -> None:
        parent = self._parent(parent)
        try:
            session = self.manager.clock_in()
        except AlreadyClockedIn as exc:
            self._handle_duplicate_clock_in(parent, exc.session)
            return
        except (TaskError, DatabaseError) as exc:
            QMessageBox.warning(parent, APP_NAME, str(exc))
            return
        except Exception:
            log.exception("출근 처리 실패")
            QMessageBox.critical(parent, APP_NAME, "출근을 기록하지 못했습니다. 로그를 확인하세요.")
            return
        self.changed.emit()
        unassigned = len(self.manager.unassigned())
        end = self.manager.day_bounds(session)[1]  # type: ignore[index]
        msg = f"출근 {fmt_hm(session.clock_in)} 기록 완료.\n오늘 일정 운영 종료 예상: {fmt_hm(end)}"
        if unassigned:
            msg += f"\n미배정 업무 {unassigned}건이 있습니다."
        if self.tray:
            self.tray.show_message("출근 기록", msg)
        else:
            QMessageBox.information(parent, APP_NAME, msg)

    def _handle_duplicate_clock_in(self, parent: QWidget | None, session) -> None:
        box = QMessageBox(parent)
        box.setWindowTitle("출근 기록 확인")
        out = f"\n퇴근 기록: {fmt_hm(session.clock_out)}" if session.clock_out else ""
        box.setText(f"오늘 출근 기록이 이미 있습니다.\n출근 시각: {fmt_hm(session.clock_in)}{out}\n\n어떻게 할까요?")
        b_edit = box.addButton("출근 시각 수정", QMessageBox.ButtonRole.AcceptRole)
        b_restart = box.addButton("지금 시각으로 다시 시작", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton("취소", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        clicked = box.clickedButton()
        if clicked is b_edit:
            self.edit_clock_in(parent)
        elif clicked is b_restart:
            if self.run(parent, self.manager.restart_day, reason="사용자 재시작") is not None:
                self.changed.emit()

    def edit_clock_in(self, parent: QWidget | None = None) -> None:
        parent = self._parent(parent)
        s = self.manager.session()
        if not s or not s.clock_in:
            QMessageBox.information(parent, APP_NAME, "오늘 출근 기록이 없습니다.")
            return
        dlg = ClockInEditDialog(parent, s.clock_in)
        if dlg.exec() and self.run(parent, self.manager.edit_clock_in, dlg.new_time(), dlg.reason.text()) is not None:
            self.changed.emit()

    def clock_out(self, parent: QWidget | None = None) -> None:
        parent = self._parent(parent)
        s = self.manager.session()
        if not s or not s.clock_in or s.clock_out:
            QMessageBox.information(parent, APP_NAME, "출근 상태가 아니어서 퇴근을 기록할 수 없습니다.")
            return
        pending = [t for t in self.manager.tasks() if not t.done and t.status != "unassigned"]
        question = "퇴근을 기록할까요?"
        if pending:
            question += f"\n\n아직 완료하지 않은 업무가 {len(pending)}건 있습니다. (기록은 그대로 보존됩니다)"
        if QMessageBox.question(parent, "퇴근", question) != QMessageBox.StandardButton.Yes:
            return
        summary = self.run(parent, self.manager.clock_out)
        if summary is None:
            return
        self.changed.emit()
        s = summary["session"]
        lines = [
            f"출근 {fmt_hm(s.clock_in)} / 퇴근 {fmt_hm(s.clock_out)}",
            f"전체 업무 {summary['total']}건 · 완료 {len(summary['done'])}건 · 미완료 {len(summary['incomplete'])}건 · 미배정 {len(summary['unassigned'])}건",
        ]
        if summary["incomplete"]:
            lines.append("\n[미완료 업무]")
            lines += [f"· {t.name}" for t in summary["incomplete"][:15]]
        if summary["unassigned"]:
            lines.append("\n[미배정 업무]")
            lines += [f"· {t.name}" for t in summary["unassigned"][:15]]
        QMessageBox.information(parent, "오늘 업무 요약", "\n".join(lines))

    # ------------------------------------------------------------ 업무
    def add_task(self, parent: QWidget | None = None, urgent: bool = False) -> None:
        parent = self._parent(parent)
        s = self.manager.session()
        clocked = bool(s and s.clock_in and not s.clock_out)
        dlg = TaskDialog(parent, "urgent" if urgent else "add", clocked_in=clocked, projects=self.db.project_names())
        if not dlg.exec():
            return
        v = dlg.values()
        wd = self.manager.today().isoformat()
        before = self._snapshot(wd)
        kwargs: dict[str, Any] = dict(priority=v["priority"], memo=v["memo"], project=v["project"])
        if urgent:
            kwargs.update(urgent=True, deadline=v["deadline"])
        else:
            kwargs.update(description=v["description"], fixed_start=v["fixed_start"], is_meeting=v["is_meeting"])
        task = self.run(parent, self.manager.add_task, v["name"], v["minutes"], **kwargs)
        if task is None:
            return
        self.changed.emit()
        if not clocked:
            QMessageBox.information(parent, APP_NAME, f"'{task.name}' 업무를 등록했습니다.\n출근하면 시간표에 반영됩니다.")
            return
        placed = f"배정 시간: {task.time_range}" if task.status != "unassigned" else f"미배정: {task.unassigned_reason}"
        QMessageBox.information(
            parent, APP_NAME, f"'{task.name}' 업무를 등록했습니다.\n{placed}\n\n{self._impact_text(before, wd, task.id)}"
        )

    def edit_task(self, task_id: int, parent: QWidget | None = None) -> None:
        parent = self._parent(parent)
        task = self.run(parent, self.manager.get_task, task_id)
        if task is None:
            return
        dlg = TaskDialog(parent, "edit", task, clocked_in=self.is_clocked_in(), projects=self.db.project_names())
        if not dlg.exec():
            return
        if dlg.remove_requested:
            if QMessageBox.question(
                parent, APP_NAME, "이 날짜의 업무를 목록에서 제거할까요?\n반복 루틴과 이미 기록된 이력은 남습니다."
            ) != QMessageBox.StandardButton.Yes:
                return
            if self.run(parent, self.manager.remove_from_day, task_id) is not None:
                self.changed.emit()
            return
        if self.run(parent, self.manager.update_task, task_id, **dlg.edit_fields()) is not None:
            self.changed.emit()

    def delete_task(self, task_id: int, parent: QWidget | None = None) -> None:
        parent = self._parent(parent)
        task = self.run(parent, self.manager.get_task, task_id)
        if task is None:
            return
        if QMessageBox.question(
            parent,
            "업무 삭제",
            f"'{task.name}' 업무를 삭제할까요?\n"
            "이 날짜의 목록에서만 빠지고 수행 기록은 남습니다.\n"
            + (
                "Google Calendar의 원본 일정은 삭제되지 않으며, 다음 동기화 때도 다시 나타나지 않습니다."
                if task.source == "google_calendar"
                else "반복 루틴은 삭제되지 않으며, 같은 날 다시 만들어지지 않습니다."
            ),
        ) != QMessageBox.StandardButton.Yes:
            return
        if self.run(parent, self.manager.remove_from_day, task_id) is not None:
            self.changed.emit()

    def set_done(self, task_id: int, done: bool, parent: QWidget | None = None) -> None:
        self.run(parent, self.manager.set_done, task_id, done)
        self.changed.emit()

    def show_unassigned(self, parent: QWidget | None = None) -> None:
        parent = self._parent(parent)
        tasks = self.run(parent, self.manager.unassigned)
        if tasks is None:
            return
        UnassignedDialog(parent, tasks, self.is_clocked_in()).exec()

    # ------------------------------------------------------------ 보고서
    def export_report(self, kind: str, parent: QWidget | None = None, ref: date | None = None, path: str | None = None) -> Path | None:
        parent = self._parent(parent)
        ref = ref or self.manager.today()
        text = self.run(parent, build_report, self.manager, kind, ref)
        if text is None:
            return None
        if path is None:
            folder = self.db.get_setting("last_export_dir") or QStandardPaths.writableLocation(
                QStandardPaths.StandardLocation.DocumentsLocation
            )
            title = {"daily": "일일 업무 내보내기", "weekly": "주간 보고서 내보내기", "monthly": "월간 보고서 내보내기"}[kind]
            path, _ = QFileDialog.getSaveFileName(
                parent, title, str(Path(folder) / default_filename(kind, ref)), "텍스트 파일 (*.txt)"
            )
            if not path:
                return None
        target = self.run(parent, write_report, path, text)
        if target is None:
            return None
        self.run(parent, self.db.set_setting, "last_export_dir", str(Path(target).parent))
        empty = "업무 기록 없음" in text and "전체 업무: 0건" in text
        note = "\n(해당 기간에 업무 기록이 없어 '업무 기록 없음'으로 저장했습니다.)" if empty else ""
        QMessageBox.information(parent, APP_NAME, f"보고서를 저장했습니다.\n{target}{note}")
        return target

    # ------------------------------------------------------------ 창
    def _raise(self, dlg: QWidget) -> None:
        if dlg.isMinimized():
            dlg.showNormal()
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    def open_settings(self, parent: QWidget | None = None) -> None:
        if self._settings_dialog is not None:
            self._raise(self._settings_dialog)
            return
        from app.settings_dialog import SettingsDialog

        dlg = SettingsDialog(self.db, self.manager, self._parent(parent), controller=self)
        dlg.saved.connect(self.settings_changed.emit)
        dlg.open_routine.connect(lambda: self.open_routine_settings(dlg))
        dlg.finished.connect(lambda _: setattr(self, "_settings_dialog", None))
        self._settings_dialog = dlg
        self._raise(dlg)

    def open_routine_settings(self, parent: QWidget | None = None) -> None:
        if self._routine_dialog is not None:
            self._raise(self._routine_dialog)
            return
        from app.routine_settings_dialog import RoutineSettingsDialog

        dlg = RoutineSettingsDialog(self.manager, self._parent(parent))
        dlg.saved.connect(self.changed.emit)
        dlg.saved.connect(self._on_routine_saved)
        dlg.finished.connect(lambda _: setattr(self, "_routine_dialog", None))
        self._routine_dialog = dlg
        self._raise(dlg)

    def _on_routine_saved(self) -> None:
        if self._settings_dialog is not None:
            self._settings_dialog.refresh_routine_summary()  # type: ignore[attr-defined]

    def meeting_hidden(self) -> bool:
        return self.db.get_bool("meeting_hidden")

    def set_meeting_hidden(self, hidden: bool) -> None:
        """회의 중에는 위젯, 일정 팝업, 메모를 화면에서 모두 뺀다. 트레이는 남긴다."""
        already = self.db.get_bool("meeting_hidden")
        self.db.set_setting("meeting_hidden", hidden)
        if hidden:
            if self.popup is not None:
                self.popup.pinned = False
                self.popup.hide()
            for window in (self.widget, self.main_window, self._settings_dialog, self._routine_dialog):
                if window is not None and window.isVisible():
                    self._parked.append(window)
                    window.hide()
            if self.memos is not None:
                self.memos.hide_all()
            return
        if not already:
            return
        if self.memos is not None:
            self.memos.show_tabs()
        for window in self._parked:
            window.show()
        self._parked.clear()
        if self.widget is not None and self.db.get_bool("widget_enabled"):
            self.widget.show()
            if hasattr(self.widget, "ensure_on_screen"):
                self.widget.ensure_on_screen()

    def toggle_meeting_hidden(self) -> None:
        self.set_meeting_hidden(not self.meeting_hidden())

    def show_main(self) -> None:
        if self.main_window is None:
            return
        if self.meeting_hidden():
            self.set_meeting_hidden(False)
        if self.popup is not None and not self.popup.pinned:
            self.popup.hide()
        self.main_window.refresh()
        self.main_window.show_fitted()

    def show_schedule(self) -> None:
        if self.meeting_hidden():
            self.set_meeting_hidden(False)
        if self.popup is not None and self.widget is not None:
            self.widget.show()
            self.popup.show_pinned(self.widget)

    def toggle_widget(self) -> None:
        if self.widget is None:
            return
        if self.meeting_hidden():
            self.set_meeting_hidden(False)
            return
        if self.widget.isVisible():
            self.widget.hide()
            if self.popup:
                self.popup.hide()
            if self.memos is not None:
                self.memos.hide_all()
        else:
            self.widget.show()
            self.widget.ensure_on_screen()
            if self.memos is not None:
                self.memos.show_tabs()

    def reset_widget_position(self) -> None:
        if self.widget is not None:
            self.widget.show()
            self.widget.reset_position()

    def on_main_closed(self) -> None:
        if self.widget is not None and not self.widget.isVisible() and self.tray is None:
            self.widget.show()

    def quit(self) -> None:
        self.quitting = True
        self.gcal.shutdown()
        if self.memos is not None:
            self.memos.save_all()
        if self.widget is not None:
            self.widget.save_position()
        if self.tray is not None:
            self.tray.hide()
        QApplication.quit()
