"""SQLite 연결, 스키마 생성, 마이그레이션, 설정 저장.

- 기존 DB는 절대 초기화하지 않는다. 스키마 버전은 PRAGMA user_version 으로 관리한다.
- 데이터가 있는 DB에 마이그레이션을 적용하기 전에 backups 폴더로 자동 백업한다.
- 각 마이그레이션은 하나의 트랜잭션으로 적용하고 실패 시 롤백한다.
"""
from __future__ import annotations

import logging
import re
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from app import paths
from app.timeutil import now_kst, to_iso

log = logging.getLogger(__name__)

SCHEMA_FILE = paths.resource_path("database", "schema.sql")
MIGRATIONS_DIR = paths.resource_path("database", "migrations")
_MIGRATION_RE = re.compile(r"^(\d{4})_.+\.sql$")

DEFAULT_SETTINGS: dict[str, str] = {
    "notifications_enabled": "1",
    "autostart_enabled": "0",
    "minimize_to_tray": "1",
    "widget_enabled": "1",
    "show_main_on_start": "0",
    "widget_pos": "",
    "last_export_dir": "",
    "workday_minutes": "480",
    "gcal_enabled": "0",
    "gcal_auto_sync": "1",
    "gcal_sync_interval_minutes": "5",
    "gcal_account": "",
    "gcal_calendars": "[]",
    "gcal_selected_calendars": "[]",
    "gcal_only_my_events": "1",
    "gcal_only_accepted": "0",
    "gcal_show_all_day": "1",
    "gcal_last_sync_at": "",
    "gcal_last_sync_status": "",
    "meeting_hidden": "0",
}

# (업무명, 설명, 소요(분), 시작 값(분), 우선순위, 분류, 시작 기준)
# 시작 기준 relative: 출근 시각부터의 경과. fixed: 0시부터의 분(점심 11:30 = 690).
DEFAULT_TEMPLATES: list[tuple[str, str, int, int, int, str, str]] = [
    ("오늘 할 일 정리 및 업무 준비", "오늘 업무 목록과 일정 확인", 10, 0, 2, "routine", "relative"),
    ("메일 확인 및 답장", "수신 메일 확인 및 회신", 20, 10, 2, "routine", "relative"),
    ("Y-KNOT 운영 모니터링", "Y-KNOT 운영 상태 점검", 30, 30, 2, "routine", "relative"),
    ("회의 또는 집중 업무", "오전 회의 참석 또는 집중 업무", 90, 60, 3, "focus", "relative"),
    ("점심시간", "점심 및 휴식. 출근 시각과 관계없이 11:30~12:30", 60, 11 * 60 + 30, 3, "lunch", "fixed"),
    (
        "오후 집중 업무",
        "프롬프트 및 서식지 개발, 데이터 분석, 보고서와 회의자료 작성",
        210,
        210,
        3,
        "focus",
        "relative",
    ),
    ("오늘 업무 정리", "다음 날 업무 정리, 주간 업무 확인, 일정 점검", 60, 420, 2, "wrapup", "relative"),
]

# 이름이나 seed_key 가 이미 있으면 넣지 않는다. 사용자가 고친 값도 덮어쓰지 않는다.
# 메일 확인 및 답장은 기존 매일 루틴과 이름이 같아 여기서는 건너뛴다.
RECURRING_DEFAULTS: list[dict] = [
    {"seed_key": "builtin:daily:input-track", "task_name": "투입률/유트랙 작성", "description": "투입률과 유트랙 작성",
     "duration_minutes": 30, "relative_start_offset": 30, "priority": 3, "category": "routine",
     "start_mode": "relative", "recurrence": "daily", "weekday": None, "month_day": None},
    {"seed_key": "builtin:daily:mail", "task_name": "메일 확인 및 답장", "description": "수신 메일 확인 및 회신",
     "duration_minutes": 20, "relative_start_offset": 60, "priority": 2, "category": "routine",
     "start_mode": "relative", "recurrence": "daily", "weekday": None, "month_day": None},
    {"seed_key": "builtin:weekly:input", "task_name": "투입률 작성", "description": "매주 월요일 투입률 작성",
     "duration_minutes": 30, "relative_start_offset": 0, "priority": 2, "category": "routine",
     "start_mode": "flex", "recurrence": "weekly", "weekday": 0, "month_day": None},
    {"seed_key": "builtin:weekly:progress", "task_name": "진도보고 작성", "description": "매주 수요일 진도보고 작성",
     "duration_minutes": 30, "relative_start_offset": 0, "priority": 2, "category": "routine",
     "start_mode": "flex", "recurrence": "weekly", "weekday": 2, "month_day": None},
    {"seed_key": "builtin:weekly:report", "task_name": "주간보고", "description": "매주 목요일 13:00 주간보고",
     "duration_minutes": 60, "relative_start_offset": 13 * 60, "priority": 2, "category": "routine",
     "start_mode": "fixed", "recurrence": "weekly", "weekday": 3, "month_day": None},
    {"seed_key": "builtin:monthly:ppt", "task_name": "월간보고 PPT 작성", "description": "매월 1일 월간보고 PPT 작성",
     "duration_minutes": 60, "relative_start_offset": 0, "priority": 2, "category": "routine",
     "start_mode": "flex", "recurrence": "monthly", "weekday": None, "month_day": 1},
    {"seed_key": "builtin:monthly:books", "task_name": "도서구매", "description": "매월 14일 도서구매",
     "duration_minutes": 30, "relative_start_offset": 0, "priority": 3, "category": "routine",
     "start_mode": "flex", "recurrence": "monthly", "weekday": None, "month_day": 14},
    {"seed_key": "builtin:monthly:supplies", "task_name": "간식/문구용품 신청", "description": "매월 20일 간식과 문구용품 신청",
     "duration_minutes": 30, "relative_start_offset": 0, "priority": 3, "category": "routine",
     "start_mode": "flex", "recurrence": "monthly", "weekday": None, "month_day": 20},
]


class DatabaseError(Exception):
    """사용자에게 보여줄 수 있는 DB 오류."""


def _list_migrations(migrations_dir: Path) -> list[tuple[int, Path]]:
    if not migrations_dir.exists():
        return []
    found = []
    for file in migrations_dir.iterdir():
        m = _MIGRATION_RE.match(file.name)
        if m:
            found.append((int(m.group(1)), file))
    found.sort()
    versions = [v for v, _ in found]
    if len(versions) != len(set(versions)):
        raise DatabaseError("마이그레이션 파일 번호가 중복되었습니다.")
    return found


class Database:
    def __init__(
        self,
        path: Path | str | None = None,
        *,
        schema_file: Path | None = None,
        migrations_dir: Path | None = None,
        backups_dir: Path | None = None,
    ) -> None:
        self.path = Path(path) if path else paths.db_path()
        self.schema_file = schema_file or SCHEMA_FILE
        self.migrations_dir = migrations_dir or MIGRATIONS_DIR
        self._backups_dir = backups_dir
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = self._connect()
        self.last_backup: Path | None = None
        self.initialize()

    # ------------------------------------------------------------------ 연결
    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 10000")
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
        return conn

    def close(self) -> None:
        try:
            self.conn.close()
        except sqlite3.Error:
            log.exception("DB 종료 중 오류")

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        try:
            self.conn.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as exc:
            log.exception("트랜잭션 시작 실패")
            raise DatabaseError("데이터베이스가 다른 작업에 사용 중입니다. 잠시 후 다시 시도하세요.") from exc
        try:
            yield self.conn
        except BaseException:
            self.conn.execute("ROLLBACK")
            raise
        else:
            try:
                self.conn.execute("COMMIT")
            except sqlite3.Error as exc:
                self.conn.execute("ROLLBACK")
                log.exception("커밋 실패")
                raise DatabaseError("데이터를 저장하지 못했습니다. 로그를 확인하세요.") from exc

    def query(self, sql: str, params: tuple | dict = ()) -> list[sqlite3.Row]:
        return self.conn.execute(sql, params).fetchall()

    def query_one(self, sql: str, params: tuple | dict = ()) -> sqlite3.Row | None:
        return self.conn.execute(sql, params).fetchone()

    # ------------------------------------------------------------ 스키마/버전
    @property
    def schema_version(self) -> int:
        return int(self.conn.execute("PRAGMA user_version").fetchone()[0])

    @property
    def target_version(self) -> int:
        migrations = _list_migrations(self.migrations_dir)
        return max([1] + [v for v, _ in migrations])

    def initialize(self) -> None:
        current = self.schema_version
        pending = [(v, f) for v, f in _list_migrations(self.migrations_dir) if v > max(current, 1)]

        if current > 0 and pending:
            self.last_backup = self.backup(reason=f"v{current}")

        if current == 0:
            if self._has_user_tables():
                # user_version 이 없는 기존 DB: 데이터 보존을 위해 백업 후 IF NOT EXISTS 로만 생성
                self.last_backup = self.backup(reason="v0")
            self._apply_script(self.schema_file.read_text(encoding="utf-8"), 1, "schema.sql")
            current = 1

        for version, file in pending:
            if version <= current:
                continue
            self._apply_script(file.read_text(encoding="utf-8"), version, file.name)
            current = version

        self._seed_defaults()

    def _has_user_tables(self) -> bool:
        row = self.conn.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        ).fetchone()
        return row[0] > 0

    def _apply_script(self, script: str, version: int, name: str) -> None:
        log.info("스키마 적용: %s -> v%d", name, version)
        try:
            self.conn.executescript(f"BEGIN;\n{script}\nPRAGMA user_version = {int(version)};\nCOMMIT;")
        except sqlite3.Error as exc:
            if self.conn.in_transaction:
                self.conn.execute("ROLLBACK")
            log.exception("마이그레이션 실패: %s", name)
            raise DatabaseError(
                f"데이터베이스 업데이트({name})에 실패했습니다. 기존 데이터는 변경되지 않았습니다."
            ) from exc

    def backup(self, reason: str = "manual") -> Path:
        target_dir = self._backups_dir or paths.backups_dir()
        target_dir.mkdir(parents=True, exist_ok=True)
        stamp = now_kst().strftime("%Y%m%d_%H%M%S")
        from app import APP_ID

        target = target_dir / f"{APP_ID}_{stamp}_{reason}.db"
        n = 1
        while target.exists():
            target = target_dir / f"{APP_ID}_{stamp}_{reason}_{n}.db"
            n += 1
        dest = sqlite3.connect(target)
        try:
            self.conn.backup(dest)
        finally:
            dest.close()
        log.info("DB 백업 생성: %s", target.name)
        return target

    def _seed_defaults(self) -> None:
        now = to_iso(now_kst())
        with self.transaction() as conn:
            conn.executemany(
                "INSERT OR IGNORE INTO app_settings(setting_key, setting_value, updated_at) VALUES (?, ?, ?)",
                [(k, v, now) for k, v in DEFAULT_SETTINGS.items()],
            )
            seeded = conn.execute(
                "SELECT setting_value FROM app_settings WHERE setting_key='templates_seeded'"
            ).fetchone()
            if seeded is None:
                count = conn.execute("SELECT COUNT(*) FROM task_templates").fetchone()[0]
                if count == 0:
                    conn.executemany(
                        """INSERT INTO task_templates(task_name, description, duration_minutes,
                               relative_start_offset, priority, category, start_mode, enabled, sort_order,
                               created_at, updated_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?)""",
                        [(*t, i, now, now) for i, t in enumerate(DEFAULT_TEMPLATES)],
                    )
                conn.execute(
                    "INSERT INTO app_settings(setting_key, setting_value, updated_at) VALUES ('templates_seeded', '1', ?)",
                    (now,),
                )
            self._seed_recurring_defaults(conn, now)

    def _seed_recurring_defaults(self, conn: sqlite3.Connection, now: str) -> None:
        """기본 반복 루틴을 한 번만 넣는다. 같은 이름이나 같은 seed_key 가 있으면 건너뛴다."""
        names = {r[0] for r in conn.execute("SELECT task_name FROM task_templates")}
        keys = {r[0] for r in conn.execute("SELECT seed_key FROM task_templates WHERE seed_key IS NOT NULL")}
        order = conn.execute("SELECT COALESCE(MAX(sort_order), 0) FROM task_templates").fetchone()[0]
        for item in RECURRING_DEFAULTS:
            mark = f"routine_seeded:{item['seed_key']}"
            done = conn.execute("SELECT 1 FROM app_settings WHERE setting_key=?", (mark,)).fetchone()
            if done or item["seed_key"] in keys:
                conn.execute(
                    "INSERT OR IGNORE INTO app_settings(setting_key, setting_value, updated_at) VALUES (?, '1', ?)",
                    (mark, now),
                )
                continue
            if item["task_name"] in names:
                conn.execute(
                    "INSERT OR IGNORE INTO app_settings(setting_key, setting_value, updated_at) VALUES (?, '1', ?)",
                    (mark, now),
                )
                continue
            order += 1
            conn.execute(
                """INSERT INTO task_templates(task_name, description, duration_minutes, relative_start_offset,
                       priority, category, start_mode, recurrence, weekday, month_day, memo, seed_key,
                       enabled, sort_order, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,1,?,?,?)""",
                (item["task_name"], item["description"], item["duration_minutes"], item["relative_start_offset"],
                 item["priority"], item["category"], item["start_mode"], item["recurrence"], item["weekday"],
                 item["month_day"], None, item["seed_key"], order, now, now),
            )
            names.add(item["task_name"])
            keys.add(item["seed_key"])
            conn.execute(
                "INSERT OR IGNORE INTO app_settings(setting_key, setting_value, updated_at) VALUES (?, '1', ?)",
                (mark, now),
            )

    # ------------------------------------------------------------------ 설정
    def get_setting(self, key: str, default: str | None = None) -> str | None:
        row = self.query_one("SELECT setting_value FROM app_settings WHERE setting_key=?", (key,))
        if row is None or row[0] is None:
            return default if default is not None else DEFAULT_SETTINGS.get(key)
        return row[0]

    def get_bool(self, key: str) -> bool:
        return (self.get_setting(key) or "0") in ("1", "true", "True")

    def get_int(self, key: str, default: int = 0) -> int:
        try:
            return int(self.get_setting(key) or default)
        except ValueError:
            return default

    def project_names(self) -> list[str]:
        rows = self.query("SELECT name FROM projects ORDER BY sort_order, id")
        return [str(row["name"]) for row in rows]

    def save_projects(self, names: list[str]) -> None:
        cleaned: list[str] = []
        seen: set[str] = set()
        for raw in names:
            name = " ".join(str(raw).split())
            key = name.casefold()
            if not name or key in seen:
                continue
            seen.add(key)
            cleaned.append(name)
        now = to_iso(now_kst())
        with self.transaction() as conn:
            conn.execute("DELETE FROM projects")
            for order, name in enumerate(cleaned, start=1):
                conn.execute(
                    "INSERT INTO projects(name, sort_order, created_at) VALUES (?, ?, ?)",
                    (name, order, now),
                )

    def memo_slots(self) -> list[tuple[int, str]]:
        rows = self.query("SELECT slot, body FROM edge_memos ORDER BY slot")
        return [(int(row["slot"]), "" if row["body"] is None else str(row["body"])) for row in rows]

    def memo_text(self, slot: int) -> str:
        row = self.query_one("SELECT body FROM edge_memos WHERE slot=?", (int(slot),))
        return "" if row is None or row[0] is None else str(row[0])

    def save_memo(self, slot: int, body: str) -> None:
        with self.transaction() as conn:
            conn.execute(
                """INSERT INTO edge_memos(slot, body, updated_at) VALUES (?, ?, ?)
                   ON CONFLICT(slot) DO UPDATE SET body=excluded.body, updated_at=excluded.updated_at""",
                (int(slot), body, to_iso(now_kst())),
            )

    def add_memo_slot(self) -> int:
        row = self.query_one("SELECT COALESCE(MAX(slot), 0) FROM edge_memos")
        slot = int(row[0]) + 1
        self.save_memo(slot, "")
        return slot

    def delete_memo(self, slot: int) -> None:
        with self.transaction() as conn:
            conn.execute("DELETE FROM edge_memos WHERE slot=?", (int(slot),))

    def set_setting(self, key: str, value: Any) -> None:
        if isinstance(value, bool):
            value = "1" if value else "0"
        with self.transaction() as conn:
            conn.execute(
                """INSERT INTO app_settings(setting_key, setting_value, updated_at) VALUES (?, ?, ?)
                   ON CONFLICT(setting_key) DO UPDATE SET setting_value=excluded.setting_value,
                   updated_at=excluded.updated_at""",
                (key, None if value is None else str(value), to_iso(now_kst())),
            )
