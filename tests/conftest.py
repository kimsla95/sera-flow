import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@pytest.fixture(autouse=True)
def isolated_data_dir(tmp_path, monkeypatch):
    """테스트가 실제 사용자 데이터 폴더를 건드리지 않도록 격리한다."""
    data = tmp_path / "userdata"
    monkeypatch.setenv("WORKFLOW8_DATA_DIR", str(data))
    return data


@pytest.fixture
def db(tmp_path):
    from database.db import Database

    database = Database(tmp_path / "test.db", backups_dir=tmp_path / "backups")
    yield database
    database.close()
