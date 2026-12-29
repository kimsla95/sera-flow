"""시스템 트레이 아이콘과 메뉴."""
from __future__ import annotations

from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from app import APP_NAME
from app.icons import app_icon


class TrayManager:
    def __init__(self, controller) -> None:
        self.controller = controller
        self.icon = QSystemTrayIcon(app_icon())
        self.icon.setToolTip(APP_NAME)
        self.menu = QMenu()
        self.act_main = self.menu.addAction("전체 업무 화면 열기", controller.show_main)
        self.menu.addSeparator()
        self.act_in = self.menu.addAction("출근", controller.clock_in)
        self.act_out = self.menu.addAction("퇴근", controller.clock_out)
        self.act_schedule = self.menu.addAction("오늘 업무 보기", controller.show_schedule)
        self.act_widget = self.menu.addAction("위젯 표시/숨기기", controller.toggle_widget)
        self.act_meeting = self.menu.addAction("회의 중 화면 숨기기", controller.toggle_meeting_hidden)
        self.act_meeting.setCheckable(True)
        self.menu.addAction("설정", controller.open_settings)
        self.menu.addSeparator()
        self.menu.addAction("종료", controller.quit)
        self.menu.aboutToShow.connect(self.refresh)
        self.icon.setContextMenu(self.menu)
        self.icon.activated.connect(self._activated)

    @staticmethod
    def available() -> bool:
        return QSystemTrayIcon.isSystemTrayAvailable()

    def show(self) -> None:
        self.icon.show()

    def hide(self) -> None:
        self.icon.hide()

    def refresh(self) -> None:
        s = self.controller.manager.session()
        clocked_in = bool(s and s.clock_in)
        working = clocked_in and not s.clock_out
        self.act_in.setEnabled(not working)
        self.act_out.setEnabled(working)
        self.act_meeting.setChecked(self.controller.meeting_hidden())

    def show_message(self, title: str, text: str) -> None:
        if self.icon.isVisible():
            self.icon.showMessage(title, text, app_icon(), 5000)

    def _activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (QSystemTrayIcon.ActivationReason.DoubleClick, QSystemTrayIcon.ActivationReason.Trigger):
            self.controller.show_main()
