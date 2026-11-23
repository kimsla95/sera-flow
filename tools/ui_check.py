"""실제 화면 UI 점검: 실제 마우스 커서를 움직여 위젯/팝업/우클릭 동작을 확인하고 스크린샷을 저장한다.

사용법: WORKFLOW8_DATA_DIR=임시폴더 python tools/ui_check.py 출력폴더
(실행 중 몇 초간 마우스 커서가 자동으로 움직입니다)
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QPoint, Qt, QTimer  # noqa: E402
from PySide6.QtGui import QCursor, QGuiApplication  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from app import paths  # noqa: E402
from app.controller import AppController  # noqa: E402
from app.logging_setup import setup_logging  # noqa: E402
from app.main_window import MainWindow  # noqa: E402
from app.schedule_popup import SchedulePopup  # noqa: E402
from app.styles import APP_STYLESHEET  # noqa: E402
from app.task_manager import TaskManager  # noqa: E402
from app.widget import FloatingWidget  # noqa: E402
from database.db import Database  # noqa: E402


def main() -> int:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT
    out.mkdir(parents=True, exist_ok=True)
    setup_logging(paths.logs_dir())
    app = QApplication(sys.argv)
    app.setStyleSheet(APP_STYLESHEET)
    app.setQuitOnLastWindowClosed(False)
    for name in ("information", "warning", "critical"):
        setattr(QMessageBox, name, staticmethod(lambda *a, **k: print("MSG:", a[2] if len(a) > 2 else a)))

    db = Database()
    manager = TaskManager(db)
    c = AppController(db, manager)
    c.main_window = MainWindow(c)
    c.popup = SchedulePopup(c)
    c.widget = FloatingWidget(c, c.popup)
    c.widget.show()
    original_cursor = QCursor.pos()
    results: list[tuple[str, bool]] = []
    screen = QGuiApplication.primaryScreen()

    def shot(name: str, rect=None) -> None:
        rect = rect or c.widget.frameGeometry()
        pix = screen.grabWindow(0, rect.x(), rect.y(), rect.width(), rect.height())
        pix.save(str(out / name))
        print("screenshot:", out / name)

    def check(name: str, ok: bool) -> None:
        results.append((name, ok))
        print(("PASS " if ok else "FAIL ") + name)

    def wait(ms: int) -> None:
        QTest.qWait(ms)

    def scenario() -> None:
        try:
            wait(500)
            check("위젯 표시 + 항상 위 플래그", c.widget.isVisible() and bool(c.widget.windowFlags() & Qt.WindowType.WindowStaysOnTopHint))
            check("출근 전 안내", "출근 전" in c.widget.lbl_title.text())
            check("메인 창 기본 숨김", not c.main_window.isVisible())
            shot("01_widget_before.png")

            t1 = c.widget.lbl_clock.text()
            wait(1100)
            check("현재 시각 실시간 갱신", c.widget.lbl_clock.text() != t1)

            if not manager.session() or not manager.session().clock_in:
                manager.clock_in()
            manager.add_task("회의 테스트", 30, fixed_start=manager.now().replace(second=0), is_meeting=True)
            c.changed.emit()
            wait(300)
            check("출근 후 현재 업무 표시", c.widget.lbl_title.text() not in ("", "출근 전 — 출근 버튼을 눌러 시작하세요"))
            check("진행 중 회의 우선 표시", c.widget.lbl_title.text() == "회의 테스트")
            shot("02_widget_working.png")

            QCursor.setPos(c.widget.frameGeometry().center())
            wait(700)
            check("마우스 올리면 일정 팝업 표시", c.popup.isVisible())
            pg = c.popup.frameGeometry()
            wg = c.widget.frameGeometry()
            union = wg.united(pg)
            shot("03_hover_popup.png", union.adjusted(-4, -4, 4, 4))

            gap_y = (wg.bottom() + pg.top()) // 2 if pg.top() > wg.bottom() else (pg.bottom() + wg.top()) // 2
            QCursor.setPos(QPoint(wg.center().x(), gap_y))
            wait(150)
            QCursor.setPos(pg.center())
            wait(700)
            check("위젯→팝업 이동 중 팝업 유지", c.popup.isVisible())

            QTest.mouseClick(c.popup.body, Qt.MouseButton.LeftButton)
            wait(300)
            check("팝업 내부 클릭해도 유지", c.popup.isVisible())

            QCursor.setPos(QPoint(wg.center().x(), screen.availableGeometry().bottom() - 5))
            wait(900)
            check("위젯/팝업 벗어나면 팝업 닫힘", not c.popup.isVisible())

            QTest.mouseClick(c.widget, Qt.MouseButton.RightButton, pos=QPoint(40, 20))
            wait(600)
            check("우클릭 시 전체 화면 표시", c.main_window.isVisible())
            first = c.main_window
            QTest.mouseClick(c.widget, Qt.MouseButton.RightButton, pos=QPoint(40, 20))
            wait(300)
            check("우클릭 반복해도 메인 창 1개 재사용", c.main_window is first)

            c.main_window.move(wg.left() - 100, wg.top())
            c.main_window.raise_()
            c.main_window.activateWindow()
            wait(600)
            shot("04_widget_over_main.png", wg.united(c.main_window.frameGeometry()).intersected(screen.availableGeometry()))
            pix = screen.grabWindow(0, wg.x(), wg.y(), wg.width(), wg.height()).toImage()
            own = c.widget.grab().toImage()
            sample = [(12, 10), (wg.width() // 2, wg.height() // 2), (wg.width() - 20, wg.height() - 8)]
            same = sum(
                1 for x, y in sample
                if abs(pix.pixelColor(x, y).lightness() - own.pixelColor(x, y).lightness()) < 40
            )
            check("메인 창 활성화 후에도 위젯이 위에 보임", same >= 2)
            shot("05_main_window.png", c.main_window.frameGeometry())

            c.main_window.close()
            wait(300)
            check("메인 창 닫기 → 숨김(위젯 유지)", not c.main_window.isVisible() and c.widget.isVisible())
        except Exception as exc:  # noqa: BLE001
            import traceback

            traceback.print_exc()
            check(f"예외 없음 ({exc})", False)
        finally:
            QCursor.setPos(original_cursor)
            c.quitting = True
            failed = [n for n, ok in results if not ok]
            print(f"RESULT: {len(results) - len(failed)}/{len(results)} passed")
            app.exit(1 if failed else 0)

    QTimer.singleShot(300, scenario)
    code = app.exec()
    c.widget.save_position()
    db.close()
    return code


if __name__ == "__main__":
    sys.exit(main())
