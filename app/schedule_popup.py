"""위젯 메뉴나 트레이의 '오늘의 일정 보기'로 여는 오늘의 시간대별 업무 목록.

- Qt.Tool 창(Qt.Popup 아님)이라 내부를 클릭해도 닫히지 않는다.
- 위젯/팝업 어느 쪽에도 커서가 없을 때만 지연 후 닫는다. '고정'하면 닫히지 않는다.
"""
from __future__ import annotations

from PySide6.QtCore import QPoint, QRect, Qt, QTimer
from PySide6.QtGui import QCursor, QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from app.styles import CURRENT_BG, DONE_FG, MEETING, WARN
from app.task_manager import STATUS_LABELS, TaskView

HIDE_DELAY_MS = 400
WIDTH = 400


class SchedulePopup(QWidget):
    def __init__(self, controller) -> None:
        super().__init__(None)
        self.controller = controller
        self.anchor: QWidget | None = None
        self.pinned = False
        self.setWindowFlags(
            Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setFixedWidth(WIDTH)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        frame = QFrame()
        frame.setObjectName("popupFrame")
        frame.setStyleSheet("#popupFrame { background:#ffffff; border:1px solid #9aa4ae; border-radius:8px; }")
        outer.addWidget(frame)
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(10, 8, 10, 10)

        head = QHBoxLayout()
        self.title = QLabel()
        self.title.setStyleSheet("font-weight:bold; font-size:11pt;")
        head.addWidget(self.title, 1)
        self.btn_pin = QPushButton("고정")
        self.btn_pin.setCheckable(True)
        self.btn_pin.setToolTip("고정하면 마우스가 벗어나도 목록이 닫히지 않습니다.")
        self.btn_pin.toggled.connect(self._set_pinned)
        self.btn_full = QPushButton("전체 화면")
        self.btn_full.clicked.connect(controller.show_main)
        self.btn_close = QPushButton("닫기")
        self.btn_close.clicked.connect(self.close_popup)
        for b in (self.btn_pin, self.btn_full, self.btn_close):
            b.setStyleSheet("padding:3px 8px;")
            head.addWidget(b)
        layout.addLayout(head)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background:#ffffff; }")
        self.body = QWidget()
        self.body.setObjectName("popupBody")
        self.body.setStyleSheet("#popupBody { background:#ffffff; }")
        self.body_layout = QVBoxLayout(self.body)
        self.body_layout.setContentsMargins(0, 0, 0, 0)
        self.body_layout.setSpacing(2)
        self.scroll.setWidget(self.body)
        layout.addWidget(self.scroll)

        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.setInterval(HIDE_DELAY_MS)
        self._hide_timer.timeout.connect(self._maybe_hide)

        controller.changed.connect(self._refresh_if_visible)
        controller.tick.connect(self._refresh_if_visible)

    # ------------------------------------------------------------ 표시/숨김
    def show_for(self, anchor: QWidget) -> None:
        if self.controller.db.get_bool("meeting_hidden"):
            return
        self.anchor = anchor
        self.cancel_hide()
        self.refresh()
        self.reposition()
        if not self.isVisible():
            self.show()
        self.raise_()
        memos = getattr(self.controller, "memos", None)
        if memos is not None:
            memos.lift_popup()

    def show_pinned(self, anchor: QWidget) -> None:
        self.btn_pin.setChecked(True)
        self.show_for(anchor)

    def close_popup(self) -> None:
        self.btn_pin.setChecked(False)
        self.hide()

    def _set_pinned(self, pinned: bool) -> None:
        self.pinned = pinned
        self.btn_pin.setText("고정 해제" if pinned else "고정")
        if not pinned:
            self.schedule_hide()

    def schedule_hide(self) -> None:
        if not self.pinned and self.isVisible():
            self._hide_timer.start()

    def cancel_hide(self) -> None:
        self._hide_timer.stop()

    def _cursor_inside(self) -> bool:
        pos = QCursor.pos()
        if self.isVisible() and self.frameGeometry().contains(pos):
            return True
        return bool(self.anchor and self.anchor.isVisible() and self.anchor.frameGeometry().contains(pos))

    def _maybe_hide(self) -> None:
        if self.pinned:
            return
        if self._cursor_inside():
            self._hide_timer.start()
            return
        self.hide()

    def enterEvent(self, event) -> None:  # noqa: N802
        self.cancel_hide()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self.schedule_hide()
        super().leaveEvent(event)

    def reposition(self) -> None:
        if not self.anchor:
            return
        self.adjustSize()
        a = self.anchor.frameGeometry()
        screen = QGuiApplication.screenAt(a.center()) or QGuiApplication.primaryScreen()
        avail: QRect = screen.availableGeometry()
        h = min(self.sizeHint().height(), int(avail.height() * 0.8))
        self.resize(WIDTH, h)
        x = a.left() + (a.width() - WIDTH) // 2
        below = a.bottom()
        memos = getattr(self.controller, "memos", None)
        if memos is not None and memos.strip.isVisible() and not any(n.expanded for n in memos.notes):
            below = max(below, memos.strip.frameGeometry().bottom())
        y = below + 2
        if y + h > avail.bottom():
            y = a.top() - h - 2
        x = max(avail.left(), min(x, avail.right() - WIDTH))
        y = max(avail.top(), y)
        self.move(QPoint(x, y))

    # ------------------------------------------------------------ 내용
    def _refresh_if_visible(self) -> None:
        if self.isVisible():
            self.refresh()
            self.reposition()

    def _clear(self) -> None:
        while self.body_layout.count():
            item = self.body_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.deleteLater()

    def _section(self, text: str, color: str = "#57606a") -> None:
        label = QLabel(text)
        label.setStyleSheet(f"color:{color}; font-weight:bold; margin-top:6px;")
        self.body_layout.addWidget(label)

    def _row(self, task: TaskView, current: bool, conflict: bool, now) -> QWidget:
        row = QFrame()
        bg = CURRENT_BG if current else "transparent"
        row.setStyleSheet(f"QFrame {{ background:{bg}; border-radius:4px; }}")
        h = QHBoxLayout(row)
        h.setContentsMargins(4, 3, 4, 3)
        check = QCheckBox()
        check.setChecked(task.done)
        check.setToolTip("완료 처리")
        check.toggled.connect(lambda checked, tid=task.id: self.controller.set_done(tid, checked, self))
        h.addWidget(check)
        time_label = QLabel(task.time_range if task.start else f"예상 {task.minutes}분")
        time_label.setFixedWidth(105)
        h.addWidget(time_label)

        tags = []
        if task.is_meeting:
            tags.append(f"<span style='color:{MEETING}'>[회의]</span>")
        if task.source == "google_calendar":
            tags.append(f"<span style='color:{MEETING}'>[Google]</span>")
        if task.source == "urgent":
            tags.append(f"<span style='color:{WARN}'>[긴급]</span>")
        if task.routine_label:
            tags.append(f"[{task.routine_label}]")
        name = task.name.replace("&", "&amp;").replace("<", "&lt;")
        if task.done:
            text = f"<span style='color:{DONE_FG}; text-decoration:line-through'>{name}</span>"
        elif current:
            text = f"<b>▶ {name}</b>"
        else:
            text = name
        name_label = QLabel(" ".join(tags + [text]))
        name_label.setWordWrap(True)
        name_label.setTextFormat(Qt.TextFormat.RichText)
        h.addWidget(name_label, 1)

        if task.done:
            state, color = "✔ 완료", DONE_FG
        elif conflict:
            state, color = "⚠ 충돌", WARN
        elif task.end and task.end <= now and task.status in ("planned", "in_progress"):
            state, color = "지연", WARN
        elif current:
            state, color = "지금", "#1f6feb"
        else:
            state, color = STATUS_LABELS.get(task.status, task.status), "#57606a"
        st = QLabel(state)
        st.setStyleSheet(f"color:{color}; font-weight:bold;")
        h.addWidget(st)
        for w in (time_label, name_label, st):
            w.setStyleSheet(w.styleSheet() + "background:transparent;")
        return row

    def refresh(self) -> None:
        m = self.controller.manager
        now = m.now()
        self.title.setText(f"오늘의 일정 · {now:%m월 %d일}")
        self._clear()
        try:
            tasks = m.tasks()
            status = m.status_at(now)
            conflict_ids = m.conflict_ids()
        except Exception:
            import logging

            logging.getLogger(__name__).exception("팝업 갱신 실패")
            self._section("일정을 불러오지 못했습니다. 로그를 확인하세요.", WARN)
            return

        scheduled = [t for t in tasks if t.start and t.status != "unassigned"]
        waiting = [t for t in tasks if not t.start and t.status != "unassigned"]
        unassigned = [t for t in tasks if t.status == "unassigned"]
        current = set(status.current_ids)

        if status.state == "before":
            self._section("출근 전입니다. 출근하면 시간표가 생성됩니다.")
        all_day = m.all_day_events()
        if all_day:
            self._section("종일 일정", MEETING)
            label = QLabel(" · ".join(all_day))
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setWordWrap(True)
            label.setStyleSheet(f"color:{MEETING}; background:transparent; padding:2px 4px;")
            self.body_layout.addWidget(label)
        if scheduled:
            done_n = sum(1 for t in scheduled if t.done)
            self._section(f"시간표 (완료 {done_n}/{len(scheduled)})")
            for t in scheduled:
                self.body_layout.addWidget(self._row(t, t.id in current, t.id in conflict_ids, now))
        elif status.state != "before":
            self._section("오늘 시간표에 배정된 업무가 없습니다.")
        if waiting:
            self._section("출근 후 배정 예정")
            for t in waiting:
                self.body_layout.addWidget(self._row(t, False, False, now))
        if unassigned:
            self._section(f"미배정 업무 {len(unassigned)}건", WARN)
            for t in unassigned:
                self.body_layout.addWidget(self._row(t, False, False, now))
                if t.unassigned_reason:
                    reason = QLabel(f"    사유: {t.unassigned_reason}")
                    reason.setWordWrap(True)
                    reason.setStyleSheet("color:#57606a; font-size:9pt;")
                    self.body_layout.addWidget(reason)
        if conflict_ids:
            self._section(f"⚠ 시간이 겹치는 일정이 있습니다 ({len(m.conflicts())}건)", WARN)
        self.body_layout.addStretch(1)
        self.body.adjustSize()
        content = self.body_layout.sizeHint().height()
        height = min(420, max(60, content + 4))
        self.scroll.setMinimumHeight(height)
        self.scroll.setMaximumHeight(height)
        self.scroll.verticalScrollBar().setValue(0)
