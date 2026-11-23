"""항상 위에 표시되는 작은 데스크톱 위젯.

- 왼쪽 드래그: 이동 (위치는 설정에 저장)
- 마우스 올리기: 오늘의 시간대별 업무 목록 팝업
- 오른쪽 클릭: 전체 업무 화면 열기
- ≡ 버튼: 메뉴 (전체 업무 화면, 출근/퇴근, 오늘의 일정, 설정, 위치 초기화, 종료)
"""
from __future__ import annotations

import logging

from PySide6.QtCore import QPoint, QRect, Qt, QTimer
from PySide6.QtGui import QGuiApplication, QMouseEvent
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QMenu, QToolButton, QVBoxLayout, QWidget

from app.styles import ACCENT, WARN

log = logging.getLogger(__name__)
WIDTH = 360

STATE_COLORS = {
    "working": ACCENT,
    "free": "#1a7f37",
    "before": "#57606a",
    "finished": "#57606a",
    "empty": "#57606a",
}


class FloatingWidget(QWidget):
    def __init__(self, controller, popup) -> None:
        super().__init__(None)
        self.controller = controller
        self.popup = popup
        self._drag_offset: QPoint | None = None
        self._dragged = False
        self.setWindowTitle("SERA Flow 위젯")
        self.setWindowFlags(
            Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedWidth(WIDTH)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.frame = QFrame()
        self.frame.setObjectName("widgetFrame")
        outer.addWidget(self.frame)
        layout = QVBoxLayout(self.frame)
        layout.setContentsMargins(12, 8, 8, 10)
        layout.setSpacing(2)

        top = QHBoxLayout()
        self.lbl_clock = QLabel()
        self.lbl_clock.setStyleSheet("font-size:10.5pt; font-weight:bold; color:#1b1f24;")
        top.addWidget(self.lbl_clock)
        top.addStretch(1)
        self.lbl_badges = QLabel()
        self.lbl_badges.setStyleSheet(f"color:{WARN}; font-size:9pt; font-weight:bold;")
        top.addWidget(self.lbl_badges)
        self.btn_menu = QToolButton()
        self.btn_menu.setText("≡")
        self.btn_menu.setToolTip("메뉴")
        self.btn_menu.setAutoRaise(True)
        self.btn_menu.setStyleSheet("font-size:12pt; padding:0 4px;")
        self.btn_menu.clicked.connect(self._show_menu)
        top.addWidget(self.btn_menu)
        layout.addLayout(top)

        self.lbl_headline = QLabel()
        self.lbl_headline.setStyleSheet("color:#57606a; font-size:9pt;")
        layout.addWidget(self.lbl_headline)
        self.lbl_title = QLabel()
        self.lbl_title.setWordWrap(True)
        layout.addWidget(self.lbl_title)
        self.lbl_detail = QLabel()
        self.lbl_detail.setWordWrap(True)
        self.lbl_detail.setStyleSheet("color:#57606a; font-size:9pt;")
        layout.addWidget(self.lbl_detail)
        self.setToolTip("마우스를 올리면 오늘 일정, 오른쪽 클릭하면 전체 업무 화면")

        self.menu = QMenu(self)
        self.act_main = self.menu.addAction("전체 업무 화면 열기", controller.show_main)
        self.menu.addSeparator()
        self.act_in = self.menu.addAction("출근", lambda: controller.clock_in(None))
        self.act_out = self.menu.addAction("퇴근", lambda: controller.clock_out(None))
        self.act_schedule = self.menu.addAction("오늘의 일정 보기", controller.show_schedule)
        self.act_meeting = self.menu.addAction("회의 중 화면 숨기기", controller.toggle_meeting_hidden)
        self.act_meeting.setCheckable(True)
        self.menu.addAction("설정", lambda: controller.open_settings(None))
        self.menu.addAction("위젯 위치 초기화", self.reset_position)
        self.menu.addSeparator()
        self.menu.addAction("종료", controller.quit)

        self._clock_timer = QTimer(self)
        self._clock_timer.timeout.connect(self._tick)
        self._clock_timer.start(1000)
        self._seconds = 0
        controller.changed.connect(self.refresh)
        controller.tick.connect(self.refresh)
        screen_signals = QGuiApplication.instance()
        screen_signals.screenAdded.connect(lambda *_: QTimer.singleShot(500, self.ensure_on_screen))
        screen_signals.screenRemoved.connect(lambda *_: QTimer.singleShot(500, self.ensure_on_screen))
        screen_signals.primaryScreenChanged.connect(lambda *_: QTimer.singleShot(500, self.ensure_on_screen))
        for screen in QGuiApplication.screens():
            screen.availableGeometryChanged.connect(lambda *_: QTimer.singleShot(500, self.ensure_on_screen))

        self._apply_state_style("before")
        self._tick()
        self.refresh()
        self.restore_position()

    # ------------------------------------------------------------ 표시
    def _apply_state_style(self, state: str) -> None:
        color = STATE_COLORS.get(state, ACCENT)
        self.frame.setStyleSheet(
            f"#widgetFrame {{ background:#ffffff; border:1px solid #9aa4ae; border-left:5px solid {color};"
            " border-radius:8px; }"
        )
        size = "14pt" if state == "working" else "12pt"
        self.lbl_title.setStyleSheet(f"font-size:{size}; font-weight:bold; color:#1b1f24;")

    def _tick(self) -> None:
        now = self.controller.manager.now()
        self.lbl_clock.setText(f"현재 시각 {now:%H:%M:%S}")
        self._seconds += 1
        if self._seconds % 15 == 0:
            self.refresh()

    def refresh(self) -> None:
        try:
            st = self.controller.manager.status_at()
        except Exception:
            log.exception("위젯 상태 계산 실패")
            self.lbl_headline.setText("")
            self.lbl_title.setText("상태를 불러오지 못했습니다")
            self.lbl_detail.setText("로그를 확인하세요.")
            return
        self._apply_state_style(st.state)
        self.lbl_headline.setText(st.headline)
        self.lbl_headline.setVisible(bool(st.headline))
        self.lbl_title.setText(st.title)
        self.lbl_detail.setText(st.detail)
        self.lbl_detail.setVisible(bool(st.detail))
        badges = []
        if st.delayed:
            badges.append(f"지연 {st.delayed}")
        if st.unassigned:
            badges.append(f"미배정 {st.unassigned}")
        if st.conflicts:
            badges.append(f"충돌 {st.conflicts}")
        self.lbl_badges.setText(" · ".join(badges))
        self.adjustSize()
        self._sync_memos()

    def _show_menu(self) -> None:
        s = self.controller.manager.session()
        working = bool(s and s.clock_in and not s.clock_out)
        self.act_in.setEnabled(not working)
        self.act_out.setEnabled(working)
        self.act_meeting.setChecked(self.controller.meeting_hidden())
        if not self.popup.pinned:
            self.popup.hide()
        self.menu.exec(self.btn_menu.mapToGlobal(self.btn_menu.rect().bottomLeft()))

    # ------------------------------------------------------------ 마우스
    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            self._dragged = False
        elif event.button() == Qt.MouseButton.RightButton:
            self.controller.show_main()
        event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            self._dragged = True
            if self.popup.isVisible():
                self.popup.reposition()
        event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._drag_offset is not None:
            self._drag_offset = None
            if self._dragged:
                self.ensure_on_screen()
                self.save_position()
        event.accept()

    def enterEvent(self, event) -> None:  # noqa: N802
        if not self.controller.meeting_hidden():
            self.popup.show_for(self)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self.popup.schedule_hide()
        super().leaveEvent(event)

    def moveEvent(self, event) -> None:  # noqa: N802
        if self.popup.isVisible():
            self.popup.reposition()
        self._sync_memos()
        super().moveEvent(event)

    def _sync_memos(self) -> None:
        memos = getattr(self.controller, "memos", None)
        if memos is not None:
            memos.place_all()

    # ------------------------------------------------------------ 위치
    def default_position(self) -> QPoint:
        avail = QGuiApplication.primaryScreen().availableGeometry()
        return QPoint(avail.left() + (avail.width() - WIDTH) // 2, avail.top() + 8)

    def restore_position(self) -> None:
        raw = self.controller.db.get_setting("widget_pos") or ""
        pos = None
        try:
            x, y = (int(v) for v in raw.split(","))
            pos = QPoint(x, y)
        except ValueError:
            pass
        self.move(pos or self.default_position())
        self.ensure_on_screen()

    def save_position(self) -> None:
        try:
            p = self.pos()
            self.controller.db.set_setting("widget_pos", f"{p.x()},{p.y()}")
        except Exception:
            log.exception("위젯 위치 저장 실패")

    def reset_position(self) -> None:
        self.move(self.default_position())
        self.save_position()

    def ensure_on_screen(self) -> None:
        """위젯이 어떤 화면에도 충분히 보이지 않으면 가장 가까운 화면 안으로 옮긴다."""
        self.adjustSize()
        geo = QRect(self.pos(), self.size())
        screens = QGuiApplication.screens()
        if not screens:
            return
        best = max(screens, key=lambda s: s.availableGeometry().intersected(geo).width() * s.availableGeometry().intersected(geo).height())
        visible = best.availableGeometry().intersected(geo)
        if visible.width() * visible.height() >= geo.width() * geo.height() * 0.9:
            return
        screen = QGuiApplication.screenAt(geo.center()) or best
        avail = screen.availableGeometry()
        if visible.isEmpty():
            screen = QGuiApplication.primaryScreen()
            avail = screen.availableGeometry()
        x = max(avail.left(), min(geo.left(), avail.right() - geo.width()))
        y = max(avail.top(), min(geo.top(), avail.bottom() - geo.height()))
        self.move(x, y)
        self.save_position()
        self._sync_memos()
