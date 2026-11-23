"""시간표 엔진 재현용 디버그 스크립트: 임시 DB에서 시나리오를 실행하고 결과를 출력한다."""
from __future__ import annotations

import sys
import tempfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.task_manager import TaskManager  # noqa: E402
from app.timeutil import KST  # noqa: E402
from database.db import Database  # noqa: E402


class Clock:
    def __init__(self, v):
        self.value = v

    def __call__(self):
        return self.value


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    h, m = (int(x) for x in (sys.argv[1] if len(sys.argv) > 1 else "18:43").split(":"))
    tmp = Path(tempfile.mkdtemp())
    db = Database(tmp / "d.db", backups_dir=tmp / "b")
    clock = Clock(datetime(2026, 10, 21, h, m, tzinfo=KST))
    tm = TaskManager(db, clock=clock)
    tm.clock_in()
    tm.set_done(tm.tasks()[0].id, True)
    for i in range(3):
        tm.add_task(f"대형 업무 {i + 1}", 240)
    for t in tm.tasks():
        print(f"{t.time_range:<15} p{t.priority} {t.status:<10} {t.name}  {t.unassigned_reason or ''}")
    db.close()


if __name__ == "__main__":
    main()
