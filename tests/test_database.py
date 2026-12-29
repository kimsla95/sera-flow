import shutil
import sqlite3
from pathlib import Path

import pytest

from database.db import DEFAULT_SETTINGS, DEFAULT_TEMPLATES, MIGRATIONS_DIR, Database, DatabaseError

EXPECTED_TABLES = {
    "work_sessions",
    "work_session_logs",
    "task_templates",
    "tasks",
    "schedule_blocks",
    "task_logs",
    "google_calendar_events",
    "app_settings",
    "edge_memos",
    "projects",
}


def _tables(db):
    return {r[0] for r in db.query("SELECT name FROM sqlite_master WHERE type='table'")}


def test_fresh_db_creates_schema(db):
    assert EXPECTED_TABLES <= _tables(db)
    assert db.schema_version == db.target_version >= 1
    assert db.query_one("PRAGMA foreign_keys")[0] == 1


def test_default_settings_and_templates(db):
    for key, value in DEFAULT_SETTINGS.items():
        assert db.get_setting(key) == value
    assert db.get_bool("gcal_only_my_events") is True
    assert db.get_bool("gcal_only_accepted") is False
    assert db.get_int("gcal_sync_interval_minutes") == 5
    rows = db.query("SELECT task_name, duration_minutes FROM task_templates ORDER BY sort_order")
    names = [r["task_name"] for r in rows]
    original = [r for r in rows if r["task_name"] in {t[0] for t in DEFAULT_TEMPLATES}]
    assert len(original) == len(DEFAULT_TEMPLATES)
    assert sum(r["duration_minutes"] for r in original) == 480
    assert names.count("메일 확인 및 답장") == 1
    assert "투입률/유트랙 작성" in names
    assert "주간보고" in names
    assert "월간보고 PPT 작성" in names


def test_reopen_preserves_data_and_does_not_reseed(tmp_path):
    path = tmp_path / "keep.db"
    db1 = Database(path, backups_dir=tmp_path / "b")
    now = "2026-10-21T09:17:00+09:00"
    with db1.transaction() as c:
        c.execute(
            "INSERT INTO work_sessions(work_date, clock_in, created_at, updated_at) VALUES (?,?,?,?)",
            ("2026-10-21", now, now, now),
        )
        c.execute("DELETE FROM task_templates WHERE category='lunch'")
    db1.set_setting("gcal_only_accepted", True)
    db1.close()

    db2 = Database(path, backups_dir=tmp_path / "b")
    assert db2.query_one("SELECT clock_in FROM work_sessions")[0] == now
    assert db2.get_bool("gcal_only_accepted") is True
    assert db2.query_one("SELECT COUNT(*) FROM task_templates WHERE category='lunch'")[0] == 0
    assert db2.query_one("SELECT COUNT(*) FROM task_templates WHERE task_name='주간보고'")[0] == 1
    assert db2.query_one("SELECT COUNT(*) FROM task_templates")[0] == len(DEFAULT_TEMPLATES) - 1 + 7
    assert not (tmp_path / "b").exists() or not any((tmp_path / "b").iterdir())
    db2.close()


def test_unique_google_event(db):
    now = "2026-10-21T09:00:00+09:00"
    sql = (
        "INSERT INTO google_calendar_events(calendar_id, google_event_id, created_at, updated_at) "
        "VALUES (?,?,?,?)"
    )
    db.conn.execute(sql, ("primary", "evt1", now, now))
    db.conn.execute(sql, ("other", "evt1", now, now))
    with pytest.raises(sqlite3.IntegrityError):
        db.conn.execute(sql, ("primary", "evt1", now, now))


def test_foreign_key_and_task_check_constraints(db):
    now = "2026-10-21T09:00:00+09:00"
    with pytest.raises(sqlite3.IntegrityError):
        db.conn.execute(
            "INSERT INTO task_logs(task_id, action_type, log_time) VALUES (9999, 'x', ?)", (now,)
        )
    with pytest.raises(sqlite3.IntegrityError):
        db.conn.execute(
            "INSERT INTO tasks(work_date, task_name, status, created_at, updated_at) VALUES (?,?,?,?,?)",
            ("2026-10-21", "t", "invalid", now, now),
        )


def test_transaction_rolls_back_on_error(db):
    with pytest.raises(RuntimeError):
        with db.transaction() as c:
            c.execute(
                "INSERT INTO work_sessions(work_date, created_at, updated_at) VALUES ('2026-10-22','x','x')"
            )
            raise RuntimeError("boom")
    assert db.query_one("SELECT COUNT(*) FROM work_sessions")[0] == 0


def _migrations_copy(tmp_path):
    mig = tmp_path / "migrations"
    shutil.copytree(MIGRATIONS_DIR, mig)
    return mig


def test_migration_backup_and_apply(tmp_path):
    mig = _migrations_copy(tmp_path)
    backups = tmp_path / "backups"
    path = tmp_path / "m.db"
    db1 = Database(path, migrations_dir=mig, backups_dir=backups)
    base = db1.schema_version
    db1.set_setting("marker", "keep-me")
    db1.close()

    (mig / f"{base + 1:04d}_add_col.sql").write_text(
        "ALTER TABLE work_sessions ADD COLUMN test_col TEXT;", encoding="utf-8"
    )
    db2 = Database(path, migrations_dir=mig, backups_dir=backups)
    assert db2.schema_version == base + 1
    assert "test_col" in {r[1] for r in db2.query("PRAGMA table_info(work_sessions)")}
    assert db2.get_setting("marker") == "keep-me"
    assert db2.last_backup is not None and db2.last_backup.exists()
    bk = sqlite3.connect(db2.last_backup)
    assert bk.execute("PRAGMA user_version").fetchone()[0] == base
    assert bk.execute("SELECT setting_value FROM app_settings WHERE setting_key='marker'").fetchone()[0] == "keep-me"
    bk.close()
    db2.close()


def test_failed_migration_rolls_back(tmp_path):
    mig = _migrations_copy(tmp_path)
    path = tmp_path / "f.db"
    db1 = Database(path, migrations_dir=mig, backups_dir=tmp_path / "b")
    base = db1.schema_version
    db1.close()

    (mig / f"{base + 1:04d}_broken.sql").write_text(
        "ALTER TABLE work_sessions ADD COLUMN good_col TEXT;\nTHIS IS NOT SQL;", encoding="utf-8"
    )
    with pytest.raises(DatabaseError):
        Database(path, migrations_dir=mig, backups_dir=tmp_path / "b")

    conn = sqlite3.connect(path)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == base
    assert "good_col" not in {r[1] for r in conn.execute("PRAGMA table_info(work_sessions)")}
    conn.close()


def test_legacy_db_without_version_is_preserved(tmp_path):
    path = tmp_path / "legacy.db"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE legacy_notes(id INTEGER PRIMARY KEY, body TEXT)")
    conn.execute("INSERT INTO legacy_notes(body) VALUES ('old record')")
    conn.commit()
    conn.close()

    db = Database(path, backups_dir=tmp_path / "b")
    assert db.query_one("SELECT body FROM legacy_notes")[0] == "old record"
    assert EXPECTED_TABLES <= _tables(db)
    assert db.last_backup is not None and db.last_backup.exists()
    db.close()


def test_project_names_keep_order_and_skip_duplicates(db):
    db.save_projects([" SERA ", "Y-KNOT", "sera", "", "  "])
    assert db.project_names() == ["SERA", "Y-KNOT"]
    db.save_projects(["Y-KNOT", "내부"])
    assert db.project_names() == ["Y-KNOT", "내부"]


def test_default_paths_use_data_dir(isolated_data_dir):
    from app import paths

    assert paths.db_path().parent == isolated_data_dir
    assert paths.db_path().name == "Workflow by sera.db"
    assert paths.auth_dir().parent == isolated_data_dir


def test_legacy_data_folder_is_moved(tmp_path, monkeypatch):
    from app import paths

    monkeypatch.delenv("WORKFLOW8_DATA_DIR", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    paths._resolved_data_dir = None
    legacy = tmp_path / "SERA Flow"
    (legacy / "logs").mkdir(parents=True)
    (legacy / "SERA Flow.db").write_bytes(b"db")
    (legacy / "logs" / "SERA Flow.log").write_text("old", encoding="utf-8")
    (legacy / "backups").mkdir()
    (legacy / "backups" / "SERA Flow_20261229_v8.db").write_bytes(b"bak")
    assert paths.db_path() == tmp_path / "Workflow by sera" / "Workflow by sera.db"
    assert paths.db_path().read_bytes() == b"db"
    assert (tmp_path / "Workflow by sera" / "logs" / "Workflow by sera.log").read_text(encoding="utf-8") == "old"
    assert (tmp_path / "Workflow by sera" / "backups" / "Workflow by sera_20261229_v8.db").read_bytes() == b"bak"
    assert not legacy.exists()


def test_legacy_data_used_when_move_fails(tmp_path, monkeypatch):
    from app import paths

    monkeypatch.delenv("WORKFLOW8_DATA_DIR", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    paths._resolved_data_dir = None
    legacy = tmp_path / "SERA Flow"
    legacy.mkdir()
    (legacy / "SERA Flow.db").write_bytes(b"db")

    def fail_rename(self, target):
        raise OSError("locked")

    monkeypatch.setattr(Path, "rename", fail_rename)
    assert paths.db_path() == legacy / "SERA Flow.db"
    assert paths.db_path().read_bytes() == b"db"
    assert not (tmp_path / "Workflow by sera" / "Workflow by sera.db").exists()


def test_log_masking():
    from app.logging_setup import mask_sensitive

    text = mask_sensitive(
        'token=ya29.abcDEF123 refresh_token: "1//0gabcdefghijklmn" user someone@company.com Bearer xyz.123'
    )
    assert "abcDEF123" not in text
    assert "0gabcdefghijklmn" not in text
    assert "someone@company.com" not in text
    assert "xyz.123" not in text
