"""Workflow by sera 진입점.

실행 시 최상단 위젯을 기본으로 표시하고, 전체 업무 화면은 숨긴 상태로 시작한다.
"""
from __future__ import annotations

import logging
import sys

from PySide6.QtWidgets import QApplication, QMessageBox

from app import APP_NAME, APP_VERSION, paths
from app.logging_setup import setup_logging
from database.db import Database, DatabaseError

log = logging.getLogger("workflow8")


def _excepthook(exc_type, exc, tb) -> None:
    log.critical("처리되지 않은 오류", exc_info=(exc_type, exc, tb))


def main() -> int:
    log_file = setup_logging(paths.logs_dir())
    log.info("%s v%s 시작 (로그: %s)", APP_NAME, APP_VERSION, log_file)
    sys.excepthook = _excepthook

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setQuitOnLastWindowClosed(False)

    from app.single_instance import SingleInstance

    instance = SingleInstance()
    if not instance.try_acquire():
        log.info("이미 실행 중인 %s에 표시 요청 후 종료", APP_NAME)
        return 0

    from app.icons import app_icon
    from app.styles import APP_STYLESHEET

    app.setStyleSheet(APP_STYLESHEET)
    app.setWindowIcon(app_icon())

    try:
        db = Database()
    except DatabaseError as exc:
        QMessageBox.critical(None, APP_NAME, str(exc))
        instance.release()
        return 1
    except Exception:
        log.exception("DB 초기화 실패")
        QMessageBox.critical(
            None, APP_NAME, f"데이터베이스를 열지 못했습니다.\n자세한 내용은 로그를 확인하세요.\n{log_file}"
        )
        instance.release()
        return 1

    from app import autostart

    autostart.apply_default(db)

    from app.controller import AppController
    from app.memo_panel import MemoBoard
    from app.main_window import MainWindow
    from app.schedule_popup import SchedulePopup
    from app.task_manager import TaskManager
    from app.widget import FloatingWidget
    from notifications.tray_manager import TrayManager

    manager = TaskManager(db)
    try:
        manager.ensure_due()
    except Exception:
        log.exception("반복 루틴 생성 실패")
    session = manager.session()
    if session and session.clock_in and not session.clock_out:
        try:
            manager.reschedule(session.work_date)
        except Exception:
            log.exception("시작 시 시간표 재계산 실패")
    controller = AppController(db, manager)
    controller.main_window = MainWindow(controller)
    controller.popup = SchedulePopup(controller)
    controller.widget = FloatingWidget(controller, controller.popup)
    if TrayManager.available():
        controller.tray = TrayManager(controller)
        controller.tray.show()

    def on_activated() -> None:
        if controller.memos is not None:
            controller.memos.show_tabs()
        controller.widget.show()
        controller.widget.ensure_on_screen()
        controller.show_main()

    instance.activated.connect(on_activated)

    controller.memos = MemoBoard(controller)
    if db.get_bool("meeting_hidden"):
        # 회의 숨기기를 켠 채 꺼졌다면, 다시 켰을 때 아무 창도 안 보이게 된다.
        db.set_setting("meeting_hidden", False)
        log.info("지난 실행의 회의 중 숨기기를 해제하고 시작")
    show_widget = db.get_bool("widget_enabled")
    controller.memos.show_tabs()
    if show_widget:
        controller.widget.show()
    if db.get_bool("show_main_on_start") or (not show_widget and controller.tray is None):
        controller.show_main()

    controller.gcal.start_auto()
    code = app.exec()
    controller.gcal.shutdown()
    controller.memos.save_all()
    controller.widget.save_position()
    db.close()
    instance.release()
    log.info("%s 종료", APP_NAME)
    return code


if __name__ == "__main__":
    sys.exit(main())
