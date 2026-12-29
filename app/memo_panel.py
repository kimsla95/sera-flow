"""위젯 바로 아래에 붙는 메모 탭.

기본 3칸이고, + 버튼으로 칸을 더 만들 수 있다.
탭은 위젯과 같이 흰 카드에 왼쪽 색 띠가 있고, 이름은 가로로 보인다.
탭을 누르면 그 아래에 메모가 펼쳐진다. 내용은 이 PC에만 저장된다.
"""
from __future__ import annotations

import ctypes
import logging
import os
import sys
from pathlib import Path

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtGui import QFont, QFontDatabase, QGuiApplication
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

log = logging.getLogger(__name__)

# 왼쪽 색 띠. 칸이 늘어나면 이 순서로 다시 돈다.
PALETTE = (
    ("핑크", "#e85d8c"),
    ("노랑", "#d4a017"),
    ("파랑", "#3b82c4"),
    ("민트", "#1a9b7a"),
    ("보라", "#7c5cbf"),
    ("주황", "#e07a2f"),
)
TAB_HEIGHT = 36
GAP = 6
LABEL_MAX = 140
TOPMOST_INTERVAL_MS = 1500
HWND_TOPMOST = -1
SWP_FLAGS = 0x0001 | 0x0002 | 0x0010 | 0x0200  # NOSIZE | NOMOVE | NOACTIVATE | NOOWNERZORDER


def color_for(slot: int) -> tuple[str, str]:
    return PALETTE[(int(slot) - 1) % len(PALETTE)]


_emoji_fonts_ready = False


def ensure_emoji_fonts() -> None:
    """Windows 색 이모지 글꼴은 Qt가 자동으로 못 읽는 경우가 있어 직접 등록한다."""
    global _emoji_fonts_ready
    if _emoji_fonts_ready:
        return
    _emoji_fonts_ready = True
    fonts = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    for name in ("seguiemj.ttf", "seguisym.ttf"):
        path = fonts / name
        if not path.is_file():
            continue
        font_id = QFontDatabase.addApplicationFont(str(path))
        if font_id < 0:
            log.warning("이모지 글꼴을 열지 못했습니다: %s", path.name)


def emoji_font(point_size: int, *, bold: bool = False) -> QFont:
    ensure_emoji_fonts()
    font = QFont()
    font.setFamilies(["Malgun Gothic", "맑은 고딕", "Segoe UI Emoji", "Segoe UI Symbol"])
    font.setPointSize(point_size)
    font.setBold(bold)
    return font


class EmojiPlainTextEdit(QPlainTextEdit):
    """스타일시트가 글꼴을 덮어써도 이모지 글꼴은 다시 붙인다."""

    def __init__(self) -> None:
        super().__init__(None)
        self._applying_font = False
        self.apply_emoji_font()

    def apply_emoji_font(self) -> None:
        if self._applying_font:
            return
        self._applying_font = True
        font = emoji_font(11)
        self.setFont(font)
        self.document().setDefaultFont(font)
        self._applying_font = False

    def event(self, event) -> bool:  # noqa: N802
        result = super().event(event)
        if event.type() in (QEvent.Type.StyleChange, QEvent.Type.Polish):
            self.apply_emoji_font()
        return result


def _first_line(text: str) -> str:
    for line in text.splitlines():
        if line.strip():
            return line.strip()
    return ""


class EdgeMemo(QWidget):
    def __init__(self, board: "MemoBoard", slot: int, body: str) -> None:
        super().__init__(None)
        self.board = board
        self.slot = slot
        self.color_name, self.accent = color_for(slot)
        self.expanded = False
        self.setObjectName("memoTab")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedHeight(TAB_HEIGHT)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("클릭하면 메모가 열립니다. 오른쪽 클릭하면 이 칸을 삭제합니다.")
        self.label = QLabel(self)
        self.label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 0, 12, 0)
        layout.addWidget(self.label)
        self.editor = EmojiPlainTextEdit()
        self.editor.setPlaceholderText("메모를 입력하세요. 첫 줄이 탭 이름이 됩니다. 이모지도 넣을 수 있습니다.")
        self.editor.setPlainText(body)
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.timeout.connect(self.save)
        self.editor.textChanged.connect(self._on_text)
        self.refresh_label()
        self.apply_style()

    def refresh_label(self) -> None:
        text = _first_line(self.editor.toPlainText()) or self.color_name
        shown = self.label.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, LABEL_MAX)
        self.label.setText(shown)
        text_w = min(self.label.fontMetrics().horizontalAdvance(text), LABEL_MAX)
        self.setFixedWidth(max(72, text_w + 32))

    def apply_style(self) -> None:
        border = self.accent if self.expanded else "#9aa4ae"
        self.setStyleSheet(
            f"#memoTab {{ background:#ffffff; border:1px solid {border};"
            f" border-left:5px solid {self.accent}; border-radius:8px; }}"
            "QLabel { color:#1b1f24; font-size:10pt; font-weight:bold; background:transparent; border:none; }"
        )
        self.editor.setStyleSheet(
            "QPlainTextEdit { background:#ffffff; color:#1b1f24;"
            f" border:1px solid #9aa4ae; border-left:5px solid {self.accent};"
            " border-radius:8px; padding:8px; font-size:11pt; }"
        )
        self.label.setFont(emoji_font(10, bold=True))
        self.editor.apply_emoji_font()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if self.board.controller.db.get_bool("meeting_hidden"):
            event.accept()
            return
        if event.button() == Qt.MouseButton.RightButton:
            self.board.confirm_remove(self.slot)
        elif event.button() == Qt.MouseButton.LeftButton:
            if self.expanded:
                self.board.collapse_all()
            else:
                self.board.expand(self.slot)
        event.accept()

    def _on_text(self) -> None:
        self.refresh_label()
        self.board._fit()
        self._save_timer.start(400)

    def save(self) -> None:
        self._save_timer.stop()
        try:
            self.board.controller.db.save_memo(self.slot, self.editor.toPlainText())
        except Exception:
            log.exception("메모 저장 실패")


class AddMemoButton(QWidget):
    def __init__(self, board: "MemoBoard") -> None:
        super().__init__(None)
        self.board = board
        self.setObjectName("memoAdd")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedSize(TAB_HEIGHT, TAB_HEIGHT)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("메모 칸 추가")
        label = QLabel("+")
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(label)
        self.setStyleSheet(
            "#memoAdd { background:#ffffff; border:1px solid #9aa4ae; border-radius:8px; }"
            "QLabel { color:#1b1f24; font-size:14pt; font-weight:bold; background:transparent; border:none; }"
        )

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and not self.board.controller.db.get_bool("meeting_hidden"):
            self.board.add_slot()
        event.accept()


class MemoStrip(QWidget):
    def __init__(self, board: "MemoBoard") -> None:
        super().__init__(None)
        self.board = board
        self.setWindowTitle("Workflow by sera 메모")
        self.setWindowFlags(
            Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(4)
        self.row = QHBoxLayout()
        self.row.setContentsMargins(0, 0, 0, 0)
        self.row.setSpacing(GAP)
        self.add_btn = AddMemoButton(board)
        self.row.addWidget(self.add_btn)
        self.row.addStretch(1)
        root.addLayout(self.row)
        self.stack = QStackedWidget()
        self.stack.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.stack.hide()
        root.addWidget(self.stack, 1)

    def add_note(self, note: EdgeMemo) -> None:
        self.row.insertWidget(self.row.count() - 2, note)
        self.stack.addWidget(note.editor)

    def content_width(self) -> int:
        widths = []
        for index in range(self.row.count()):
            widget = self.row.itemAt(index).widget()
            if widget is None:
                continue
            widget.adjustSize()
            widths.append(max(widget.sizeHint().width(), widget.minimumWidth(), widget.width()))
        if not widths:
            return TAB_HEIGHT
        return sum(widths) + GAP * (len(widths) - 1)

    def fit(self, width: int, expanded: bool) -> None:
        tabs_w = self.content_width()
        full = max(width, tabs_w)
        self.stack.setVisible(expanded)
        self.stack.setFixedWidth(full)
        self.setFixedWidth(full if expanded else tabs_w)
        if not expanded:
            self.release_height()
            self.adjustSize()

    def release_height(self) -> None:
        self.setMinimumHeight(0)
        self.setMaximumHeight(16777215)

    def stretch_down(self, height: int) -> None:
        gap = self.layout().spacing()
        self.setFixedHeight(max(TAB_HEIGHT + gap + 48, height))


class MemoBoard:
    def __init__(self, controller) -> None:
        ensure_emoji_fonts()
        self.controller = controller
        self.strip = MemoStrip(self)
        self.notes: list[EdgeMemo] = []
        slots = controller.db.memo_slots()
        if not slots:
            for slot in (1, 2, 3):
                controller.db.save_memo(slot, "")
            slots = controller.db.memo_slots()
        for slot, body in slots:
            self._attach(slot, body)
        app = QGuiApplication.instance()
        if app is not None:
            for screen in QGuiApplication.screens():
                screen.availableGeometryChanged.connect(self.place_all)
            app.screenAdded.connect(self._watch_screen)
            app.screenRemoved.connect(lambda *_: self.place_all())
            app.primaryScreenChanged.connect(lambda *_: self.place_all())
        self._topmost_timer = QTimer(self.strip)
        self._topmost_timer.setInterval(TOPMOST_INTERVAL_MS)
        self._topmost_timer.timeout.connect(self.keep_on_top)
        self._topmost_timer.start()

    def keep_on_top(self) -> None:
        """다른 프로그램이 항상-위로 올라와도 메모를 다시 맨 위에 둔다.
        메뉴나 확인창이 열려 있을 때는 그 창을 가리지 않도록 건너뛴다.
        """
        if not self.strip.isVisible():
            return
        if QApplication.activePopupWidget() is not None or QApplication.activeModalWidget() is not None:
            return
        if sys.platform != "win32":
            self.strip.raise_()
            return
        try:
            ctypes.windll.user32.SetWindowPos(
                ctypes.c_void_p(int(self.strip.winId())), ctypes.c_void_p(HWND_TOPMOST), 0, 0, 0, 0, SWP_FLAGS
            )
        except Exception:
            log.exception("메모 최상단 고정 실패")

    def _watch_screen(self, screen) -> None:
        screen.availableGeometryChanged.connect(self.place_all)
        self.place_all()

    def _attach(self, slot: int, body: str) -> EdgeMemo:
        note = EdgeMemo(self, slot, body)
        self.notes.append(note)
        self.strip.add_note(note)
        return note

    def add_slot(self) -> EdgeMemo:
        slot = self.controller.db.add_memo_slot()
        note = self._attach(slot, "")
        self.expand(slot)
        return note

    def confirm_remove(self, slot: int) -> None:
        if len(self.notes) <= 1:
            self._front_notice("메모 칸은 하나 이상 남겨 둡니다.")
            return
        if self._front_question("이 메모 칸을 삭제할까요?\n내용은 되살릴 수 없습니다."):
            self.remove_slot(slot)

    def _front_box(self, text: str) -> QMessageBox:
        # 메모 창은 항상 위인 도구 창이라, 그 자식으로 띄우면 확인창이 뒤에 가려지고 화면이 멈춘다.
        box = QMessageBox()
        box.setWindowTitle("메모 칸 삭제")
        box.setText(text)
        box.setWindowFlags(
            Qt.WindowType.Dialog
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowTitleHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        box.setWindowModality(Qt.WindowModality.ApplicationModal)
        return box

    def _front_notice(self, text: str) -> None:
        box = self._front_box(text)
        box.setIcon(QMessageBox.Icon.Information)
        box.setStandardButtons(QMessageBox.StandardButton.Ok)
        self._exec_in_front(box)

    def _front_question(self, text: str) -> bool:
        box = self._front_box(text)
        box.setIcon(QMessageBox.Icon.Question)
        box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        box.setDefaultButton(QMessageBox.StandardButton.No)
        return self._exec_in_front(box) == QMessageBox.StandardButton.Yes

    def _exec_in_front(self, box: QMessageBox) -> int:
        QTimer.singleShot(0, lambda: (box.raise_(), box.activateWindow()))
        return box.exec()

    def remove_slot(self, slot: int) -> None:
        note = next((item for item in self.notes if item.slot == slot), None)
        if note is None or len(self.notes) <= 1:
            return
        was_open = note.expanded
        note.save()
        self.notes.remove(note)
        self.strip.row.removeWidget(note)
        self.strip.stack.removeWidget(note.editor)
        note.hide()
        note.editor.deleteLater()
        note.deleteLater()
        try:
            self.controller.db.delete_memo(slot)
        except Exception:
            log.exception("메모 칸 삭제 실패")
        if was_open:
            self.collapse_all()
        else:
            self._fit()

    def expand(self, slot: int) -> None:
        chosen = None
        for note in self.notes:
            note.expanded = note.slot == slot
            note.apply_style()
            if note.expanded:
                chosen = note
        if chosen is None:
            return
        self.strip.stack.setCurrentWidget(chosen.editor)
        self.strip.show()
        self._fit()
        self.strip.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, False)
        chosen.editor.setFocus()

    def collapse_all(self) -> None:
        for note in self.notes:
            note.expanded = False
            note.save()
            note.apply_style()
        self._fit()
        self.strip.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

    def show_tabs(self) -> None:
        if self.controller.db.get_bool("meeting_hidden"):
            return
        self.collapse_all()
        self.strip.show()
        self.place_all()

    def hide_all(self) -> None:
        for note in self.notes:
            note.save()
        self.strip.hide()

    def place_all(self) -> None:
        if not self.strip.isVisible() or getattr(self, "_placing", False):
            return
        self._placing = True
        try:
            self._place_strip()
        finally:
            self._placing = False

    def _place_strip(self) -> None:
        widget = self.controller.widget
        strip = self.strip
        if widget is not None:
            geo = widget.frameGeometry()
            x, y = geo.left(), geo.bottom()
            screen = QGuiApplication.screenAt(geo.center()) or QGuiApplication.primaryScreen()
        else:
            screen = QGuiApplication.primaryScreen()
            if screen is None:
                return
            avail = screen.availableGeometry()
            x = avail.left() + max(0, (avail.width() - strip.width()) // 2)
            y = avail.top() + 88
        if screen is not None:
            avail = screen.availableGeometry()
            if any(note.expanded for note in self.notes):
                strip.stretch_down(avail.bottom() - y + 1)
            x = max(avail.left(), min(x, avail.right() - strip.width() + 1))
        strip.move(x, y)
        self.lift_popup()

    def lift_popup(self) -> None:
        """일정 팝업과 위젯을 올린 뒤 메모를 맨 위에 둔다.

        stackUnder는 항상-위 속성을 풀어 메모가 일반 창 뒤로 숨는다.
        """
        popup = getattr(self.controller, "popup", None)
        widget = self.controller.widget
        if popup is not None and popup.isVisible():
            popup.raise_()
        if widget is not None and widget.isVisible():
            widget.raise_()
        if self.strip.isVisible():
            self.strip.raise_()
            self.keep_on_top()

    def save_all(self) -> None:
        for note in self.notes:
            note.save()

    def _anchor_width(self) -> int:
        widget = self.controller.widget
        if widget is not None and widget.width() > 0:
            return widget.width()
        return 320

    def _fit(self) -> None:
        self.strip.fit(self._anchor_width(), any(note.expanded for note in self.notes))
        self.place_all()
