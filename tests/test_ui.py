"""UI 통합 테스트 (offscreen). 대화상자는 자동 응답하도록 패치한다."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import datetime  # noqa: E402

import pytest  # noqa: E402
from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QMessageBox  # noqa: E402

from app.timeutil import KST  # noqa: E402


class Clock:
    def __init__(self, v):
        self.value = v

    def __call__(self):
        return self.value


def dt(h, m=0):
    return datetime(2026, 10, 21, h, m, tzinfo=KST)


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture
def ui(qapp, db, monkeypatch):
    from app.controller import AppController
    from app.main_window import MainWindow
    from app.schedule_popup import SchedulePopup
    from app.task_manager import TaskManager
    from app.widget import FloatingWidget

    messages = []
    for name in ("information", "warning", "critical"):
        monkeypatch.setattr(QMessageBox, name, staticmethod(lambda *a, _n=name, **k: messages.append((_n, a[2] if len(a) > 2 else ""))))
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes))

    clock = Clock(dt(8, 30))
    manager = TaskManager(db, clock=clock)
    c = AppController(db, manager)
    c.main_window = MainWindow(c)
    c.popup = SchedulePopup(c)
    c.widget = FloatingWidget(c, c.popup)
    c.widget.show()
    yield c, clock, messages
    c.quitting = True
    for w in (c.popup, c.widget, c.main_window):
        w.close()
        w.deleteLater()
    qapp.processEvents()


def test_week_and_month_checklists(ui, qapp):
    c, _, _ = ui
    w = c.main_window
    assert [w.week_table.item(r, 2).text() for r in range(w.week_table.rowCount())] == [
        "투입률 작성", "진도보고 작성", "주간보고",
    ]
    assert [w.month_table.item(r, 2).text() for r in range(w.month_table.rowCount())] == [
        "월간보고 PPT 작성", "도서구매", "간식/문구용품 신청",
    ]
    assert "완료 0/3" in w.week_box.title()
    task_id = w.week_table.item(0, 0).data(Qt.ItemDataRole.UserRole)
    w.week_table.item(0, 0).setCheckState(Qt.CheckState.Checked)
    qapp.processEvents()
    assert c.manager.get_task(task_id).done
    assert "완료 1/3" in w.week_box.title()


def test_delete_selected_task_hides_it_and_keeps_history(ui, qapp):
    c, clock, _ = ui
    w = c.main_window
    assert not w.footer_buttons["delete"].isEnabled()
    w.week_table.selectRow(0)
    qapp.processEvents()
    assert w.footer_buttons["delete"].isEnabled()
    task_id = w.week_table.item(0, 0).data(Qt.ItemDataRole.UserRole)
    w.footer_buttons["delete"].click()
    qapp.processEvents()
    assert c.manager.get_task(task_id).removed
    assert all(t.id != task_id for t in c.manager.tasks("2026-10-19"))
    assert w.week_table.rowCount() == 2
    c.manager._checklist_stamp = None
    c.manager.ensure_checklists()
    c.changed.emit()
    qapp.processEvents()
    assert all(t.id != task_id for t in c.manager.tasks("2026-10-19"))
    assert w.week_table.rowCount() == 2


def test_meeting_hide_removes_popups(ui):
    c, _, _ = ui
    c.main_window.footer_buttons["meeting"].click()
    assert c.meeting_hidden()
    assert not c.widget.isVisible()
    c.popup.show_for(c.widget)
    assert not c.popup.isVisible()
    c.set_meeting_hidden(False)
    assert c.widget.isVisible()


def test_hover_does_not_open_timeline(ui, qapp):
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QEnterEvent

    c, _, _ = ui
    point = QPointF(5, 5)
    qapp.sendEvent(c.widget, QEnterEvent(point, point, point))
    qapp.processEvents()
    assert not c.popup.isVisible()
    assert c.widget.width() == 260
    c.show_schedule()
    assert c.popup.isVisible()


def test_buttons_before_clock_in(ui):
    c, _, _ = ui
    w = c.main_window
    assert w.btn_clock_in.isEnabled()
    assert not w.btn_clock_out.isEnabled()
    assert not w.btn_edit_in.isEnabled()
    for key in ("urgent", "add", "unassigned", "routine", "meeting", "settings"):
        assert w.footer_buttons[key].isEnabled(), key


def test_clock_in_button_creates_schedule_and_syncs_widget(ui):
    c, clock, _ = ui
    w = c.main_window
    clock.value = dt(9, 0)
    w.btn_clock_in.click()
    assert w.table.rowCount() == len(c.manager.tasks())
    assert not w.btn_clock_in.isEnabled()
    assert w.btn_clock_out.isEnabled()
    clock.value = dt(9, 15)
    c.widget.refresh()
    assert c.widget.lbl_title.text() == "메일 확인 및 답장"
    assert c.widget.lbl_headline.text() == "지금 해야 하는 일"


def test_complete_from_table_updates_widget_and_popup(ui, qapp):
    c, clock, _ = ui
    clock.value = dt(9, 0)
    c.manager.clock_in()
    c.changed.emit()
    clock.value = dt(9, 5)
    w = c.main_window
    item = w.table.item(0, 0)
    item.setCheckState(Qt.CheckState.Checked)
    qapp.processEvents()
    assert c.manager.tasks()[0].done
    c.popup.show_for(c.widget)
    assert f"완료 1/{len(c.manager.tasks())}" in "".join(
        lbl.text() for lbl in c.popup.body.findChildren(type(c.popup.title))
    )


def test_popup_checkbox_completes_task(ui, qapp):
    from PySide6.QtWidgets import QCheckBox

    c, clock, _ = ui
    clock.value = dt(9, 0)
    c.manager.clock_in()
    c.changed.emit()
    c.popup.show_for(c.widget)
    boxes = c.popup.body.findChildren(QCheckBox)
    assert len(boxes) == len(c.manager.tasks())
    boxes[2].setChecked(True)
    qapp.processEvents()
    assert c.manager.tasks()[2].done
    assert "✔ 완료" in w_text(c.main_window, 2)


def w_text(window, row):
    return window.table.item(row, 0).text()


def test_popup_hide_logic(ui, qapp, monkeypatch):
    from app import schedule_popup

    c, _, _ = ui
    c.popup.show_for(c.widget)
    assert c.popup.isVisible()
    monkeypatch.setattr(schedule_popup.QCursor, "pos", staticmethod(lambda: c.popup.frameGeometry().center()))
    c.popup.schedule_hide()
    c.popup._maybe_hide()
    assert c.popup.isVisible()
    monkeypatch.setattr(schedule_popup.QCursor, "pos", staticmethod(lambda: QPoint(-5000, -5000)))
    c.popup.btn_pin.setChecked(True)
    c.popup._maybe_hide()
    assert c.popup.isVisible()
    c.popup.btn_pin.setChecked(False)
    c.popup._maybe_hide()
    assert not c.popup.isVisible()


def test_widget_flags_and_right_click(ui, qapp):
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QMouseEvent

    c, _, _ = ui
    flags = c.widget.windowFlags()
    assert flags & Qt.WindowType.WindowStaysOnTopHint
    assert flags & Qt.WindowType.FramelessWindowHint
    assert not c.main_window.isVisible()
    ev = QMouseEvent(QMouseEvent.Type.MouseButtonPress, QPointF(10, 10), QPointF(10, 10),
                     Qt.MouseButton.RightButton, Qt.MouseButton.RightButton, Qt.KeyboardModifier.NoModifier)
    c.widget.mousePressEvent(ev)
    assert c.main_window.isVisible()
    first = c.main_window
    c.widget.mousePressEvent(ev)
    assert c.main_window is first


def test_main_close_hides_instead_of_quit(ui):
    c, _, _ = ui
    c.show_main()
    c.main_window.close()
    assert not c.main_window.isVisible()
    assert c.widget.isVisible()


def test_widget_position_saved_and_corrected(ui):
    c, _, _ = ui
    c.widget.move(40, 30)
    c.widget.save_position()
    assert c.db.get_setting("widget_pos") == "40,30"
    c.widget.move(-10000, -10000)
    c.widget.ensure_on_screen()
    avail = QApplication.primaryScreen().availableGeometry()
    assert avail.intersects(c.widget.frameGeometry())


def test_unassigned_dialog_and_settings_single_instance(ui, monkeypatch):
    from app import dialogs

    c, _, _ = ui
    shown = []
    monkeypatch.setattr(dialogs.UnassignedDialog, "exec", lambda self: shown.append(self) or 0)
    c.main_window.footer_buttons["unassigned"].click()
    assert shown
    c.main_window.footer_buttons["settings"].click()
    first = c._settings_dialog
    assert first is not None and first.isVisible()
    c.main_window.footer_buttons["settings"].click()
    assert c._settings_dialog is first
    first.reject()
    c.main_window.footer_buttons["routine"].click()
    assert c._routine_dialog is not None and c._routine_dialog.table.rowCount() == 8
    assert c._routine_dialog.weekly_table.rowCount() == 3
    assert c._routine_dialog.monthly_table.rowCount() == 3
    c._routine_dialog.reject()


def test_task_dialog_project_dropdown(qapp, db):
    from app.dialogs import TaskDialog
    from app.routine_settings_dialog import RoutineSettingsDialog
    from app.task_manager import TaskManager

    db.save_projects(["Y-KNOT"])
    dlg = RoutineSettingsDialog(TaskManager(db))
    assert dlg.tabs.tabText(dlg.tabs.count() - 1) == "프로젝트"
    dlg.project_name.setText("SERA")
    dlg._add_project()
    db.save_projects(dlg.project_names())
    dlg.close()
    assert db.project_names() == ["Y-KNOT", "SERA"]

    task_dlg = TaskDialog(None, "add", projects=db.project_names())
    assert [task_dlg.project.itemText(i) for i in range(task_dlg.project.count())] == ["선택 안 함", "Y-KNOT", "SERA"]
    assert task_dlg.values()["project"] is None
    task_dlg.project.setCurrentIndex(2)
    assert task_dlg.values()["project"] == "SERA"
    task_dlg.close()


def test_add_task_buttons(ui, monkeypatch):
    from app import dialogs

    c, clock, messages = ui

    def fake_exec(self):
        self.name.setText("긴급 장애 대응" if self.mode == "urgent" else "보고서 검토")
        self.minutes.setValue(30)
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(dialogs.TaskDialog, "exec", fake_exec)
    c.main_window.footer_buttons["add"].click()
    assert any(t.name == "보고서 검토" for t in c.manager.tasks())
    clock.value = dt(9, 0)
    c.manager.clock_in()
    c.changed.emit()
    clock.value = dt(10, 0)
    c.main_window.footer_buttons["urgent"].click()
    urgent = next(t for t in c.manager.tasks() if t.name == "긴급 장애 대응")
    assert urgent.source == "urgent" and urgent.start == dt(10, 0)
    assert any("재배치" not in m[1] and "시간이 바뀐 기존 업무" in m[1] for m in messages)


def test_export_from_settings_can_pick_an_earlier_day(ui, tmp_path, monkeypatch):
    from PySide6.QtCore import QDate

    from app.settings_dialog import SettingsDialog

    c, clock, _ = ui
    assert "daily" not in c.main_window.footer_buttons
    clock.value = dt(9, 0)
    c.manager.clock_in()
    dlg = SettingsDialog(c.db, c.manager, controller=c)
    dlg.export_kind.setCurrentIndex(0)
    dlg.export_date.setDate(QDate(2026, 10, 20))
    assert dlg.export_period.text() == "2026-10-20 (화)"
    dlg.export_kind.setCurrentIndex(1)
    assert dlg.export_period.text() == "2026-10-19 ~ 2026-10-25"
    target = tmp_path / "past.txt"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(lambda *a, **k: (str(target), "")))
    dlg.export_kind.setCurrentIndex(0)
    dlg._export_report()
    text = target.read_text(encoding="utf-8")
    assert "2026-10-20" in text
    assert "2026-10-21" not in text
    dlg.close()
