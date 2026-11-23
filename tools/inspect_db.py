"""데이터 폴더의 DB 상태 요약 출력 (출퇴근, 업무 수, 위젯 위치, 스키마 버전)."""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import paths  # noqa: E402


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    path = paths.db_path()
    conn = sqlite3.connect(path)
    print("db:", path)
    print("schema:", conn.execute("PRAGMA user_version").fetchone()[0])
    for row in conn.execute("SELECT work_date, clock_in, clock_out FROM work_sessions ORDER BY work_date"):
        print("session:", row)
    for row in conn.execute("SELECT work_date, status, COUNT(*) FROM tasks GROUP BY work_date, status"):
        print("tasks:", row)
    pos = conn.execute("SELECT setting_value FROM app_settings WHERE setting_key='widget_pos'").fetchone()
    print("widget_pos:", pos[0] if pos else None)
    conn.close()


if __name__ == "__main__":
    main()
