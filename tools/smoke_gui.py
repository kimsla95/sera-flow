"""GUI 스모크 테스트: 메인 창을 띄우고 스크린샷을 저장한 뒤 종료한다.

사용법: python tools/smoke_gui.py [출력 PNG 경로]
WORKFLOW8_DATA_DIR 환경변수를 지정하면 임시 데이터 폴더를 사용한다.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app import paths  # noqa: E402
from app.logging_setup import setup_logging  # noqa: E402
from app.main_window import MainWindow  # noqa: E402
from database.db import Database  # noqa: E402


def main() -> int:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "smoke.png"
    setup_logging(paths.logs_dir())
    app = QApplication(sys.argv)
    db = Database()
    window = MainWindow(db)
    window.show()

    def snap() -> None:
        try:
            window.grab().save(str(out))
            print(f"schema=v{db.schema_version} title={window.windowTitle()} clock={window.lbl_clock.text()}")
            print(f"screenshot={out}")
        finally:
            app.quit()

    QTimer.singleShot(1500, snap)
    code = app.exec()
    db.close()
    return code


if __name__ == "__main__":
    sys.exit(main())
