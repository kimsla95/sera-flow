"""가장자리 메모 3칸과 회의 중 숨기기."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication, QWidget

from app.controller import AppController
from app.memo_panel import MemoBoard
from app.task_manager import TaskManager


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def _has_emoji_color(image) -> bool:
    found = 0
    for y in range(image.height()):
        for x in range(image.width()):
            color = image.pixelColor(x, y)
            if abs(color.red() - color.green()) > 18 or abs(color.green() - color.blue()) > 18:
                found += 1
                if found >= 30:
                    return True
    return False


def test_three_colored_memos_save_and_hide_for_meeting(qapp, db):
    controller = AppController(db, TaskManager(db))
    board = MemoBoard(controller)
    controller.memos = board
    widget = QWidget()
    widget.setFixedSize(360, 80)
    widget.move(80, 30)
    widget.show()
    controller.widget = widget
    board.show_tabs()
    qapp.processEvents()
    assert [note.color_name for note in board.notes] == ["핑크", "노랑", "파랑"]
    assert all(note.isVisible() and not note.expanded for note in board.notes)
    tops = [note.mapToGlobal(note.rect().topLeft()) for note in board.notes]
    assert tops[0].y() == tops[1].y() == tops[2].y()
    assert tops[0].x() < tops[1].x() < tops[2].x()
    assert board.strip.frameGeometry().top() == widget.frameGeometry().bottom()

    assert all("\n" not in note.label.text() for note in board.notes)
    assert all(note.width() > note.height() for note in board.notes)
    assert board.strip.add_btn.isVisible()

    board.notes[0].editor.setPlainText("회의 전에 볼 것 😀")
    board.notes[0].save()
    assert db.memo_text(1) == "회의 전에 볼 것 😀"
    assert board.notes[0].label.text() == "회의 전에 볼 것 😀"
    assert "Segoe UI Emoji" in board.notes[0].editor.font().families()
    collapsed_width = board.strip.width()
    board.expand(1)
    qapp.processEvents()
    assert _has_emoji_color(board.notes[0].editor.grab().toImage())
    screen = QGuiApplication.screenAt(widget.frameGeometry().center()) or QGuiApplication.primaryScreen()
    assert board.strip.frameGeometry().bottom() == screen.availableGeometry().bottom()
    assert board.strip.width() == max(widget.width(), collapsed_width)
    board.collapse_all()
    assert board.strip.height() < 120

    board.add_slot()
    qapp.processEvents()
    assert [note.slot for note in board.notes] == [1, 2, 3, 4]
    assert board.notes[3].color_name == "민트"
    assert db.memo_text(4) == ""
    board.notes[3].editor.setPlainText("추가 메모")
    board.notes[3].save()
    board.remove_slot(4)
    assert [note.slot for note in board.notes] == [1, 2, 3]
    assert db.memo_text(4) == ""

    controller.set_meeting_hidden(True)
    assert all(not note.isVisible() for note in board.notes)
    controller.set_meeting_hidden(False)
    assert all(note.isVisible() for note in board.notes)
    assert db.memo_text(1) == "회의 전에 볼 것 😀"

    board.hide_all()
    widget.close()
