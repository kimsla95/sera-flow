"""대화상자/팝업 렌더링 스크린샷 (레이아웃 잘림 확인용).

사용법: WORKFLOW8_DATA_DIR=임시폴더 python tools/dialog_shots.py 출력폴더
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app.controller import AppController  # noqa: E402
from app.dialogs import TaskDialog, UnassignedDialog  # noqa: E402
from app.main_window import MainWindow  # noqa: E402
from app.routine_settings_dialog import RoutineSettingsDialog  # noqa: E402
from app.schedule_popup import SchedulePopup  # noqa: E402
from app.settings_dialog import SettingsDialog  # noqa: E402
from app.styles import APP_STYLESHEET  # noqa: E402
from app.task_manager import TaskManager  # noqa: E402
from app.widget import FloatingWidget  # noqa: E402
from database.db import Database  # noqa: E402


def main() -> int:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT
    out.mkdir(parents=True, exist_ok=True)
    app = QApplication(sys.argv)
    app.setStyleSheet(APP_STYLESHEET)
    db = Database()
    manager = TaskManager(db)
    c = AppController(db, manager)
    c.main_window = MainWindow(c)
    c.popup = SchedulePopup(c)
    c.widget = FloatingWidget(c, c.popup)

    def save(widget, name):
        widget.show()
        QTest.qWait(250)
        widget.grab().save(str(out / name))
        print("screenshot:", out / name)
        widget.hide()

    save(RoutineSettingsDialog(manager), "10_routine_settings.png")
    settings = SettingsDialog(db, manager, controller=c)
    save(settings, "11_settings_general.png")
    settings.tabs.setCurrentIndex(3)
    save(settings, "12_settings_google.png")
    save(TaskDialog(None, "urgent", clocked_in=True), "13_urgent_dialog.png")
    save(TaskDialog(None, "add", clocked_in=False), "14_add_dialog.png")

    s = manager.session()
    if not s or not s.clock_in:
        manager.clock_in()
    tasks = manager.tasks()
    manager.set_done(tasks[0].id, True)
    for i in range(3):
        manager.add_task(f"대형 업무 {i + 1}", 240)
    c.changed.emit()
    save(UnassignedDialog(None, manager.unassigned(), True), "15_unassigned.png")
    c.widget.show()
    c.popup.show_for(c.widget)
    QTest.qWait(300)
    c.popup.grab().save(str(out / "16_popup_states.png"))
    c.widget.grab().save(str(out / "17_widget_badges.png"))
    print("screenshot:", out / "16_popup_states.png")
    db.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
