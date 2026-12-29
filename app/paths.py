"""사용자 데이터/리소스 경로 관리.

사용자 데이터(DB, 토큰, 로그, 백업)는 항상 사용자별 로컬 데이터 폴더
(%LOCALAPPDATA%\\Workflow by sera)에 저장한다. 이전 이름 SERA Flow 폴더가 있으면 처음 실행 때 옮긴다. EXE 실행 폴더나 PyInstaller 임시
폴더에는 저장하지 않는다. 테스트 등에서는 WORKFLOW8_DATA_DIR 환경변수로
위치를 바꿀 수 있다.
"""
from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

from app import APP_ID, LEGACY_APP_ID

DATA_DIR_ENV = "WORKFLOW8_DATA_DIR"
log = logging.getLogger(__name__)
_resolved_data_dir: Path | None = None


def project_root() -> Path:
    """소스 실행 시 프로젝트 루트, PyInstaller 실행 시 번들 리소스 루트."""
    bundle = getattr(sys, "_MEIPASS", None)
    if bundle:
        return Path(bundle)
    return Path(__file__).resolve().parent.parent


def resource_path(*parts: str) -> Path:
    return project_root().joinpath(*parts)


def _local_root() -> Path:
    local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(local)


def _rename_legacy_files(folder: Path) -> None:
    for old, new in (
        (f"{LEGACY_APP_ID}.db", f"{APP_ID}.db"),
        (f"{LEGACY_APP_ID}.db-wal", f"{APP_ID}.db-wal"),
        (f"{LEGACY_APP_ID}.db-shm", f"{APP_ID}.db-shm"),
        (f"{LEGACY_APP_ID}.lock", f"{APP_ID}.lock"),
    ):
        src, dest = folder / old, folder / new
        if src.exists() and not dest.exists():
            src.rename(dest)
    logs = folder / "logs"
    if logs.is_dir():
        for src in logs.glob(f"{LEGACY_APP_ID}.log*"):
            dest = logs / src.name.replace(LEGACY_APP_ID, APP_ID, 1)
            if not dest.exists():
                src.rename(dest)
    backups = folder / "backups"
    if backups.is_dir():
        prefix = f"{LEGACY_APP_ID}_"
        for src in backups.glob(f"{LEGACY_APP_ID}_*.db"):
            dest = backups / f"{APP_ID}_{src.name[len(prefix):]}"
            if not dest.exists():
                src.rename(dest)


def _folder_has_entries(folder: Path) -> bool:
    try:
        next(folder.iterdir())
        return True
    except (FileNotFoundError, StopIteration):
        return False


def _migrate_legacy_data(base: Path) -> Path:
    """이전 폴더가 있으면 새 이름으로 옮긴다. 옮기지 못하면 이전 폴더를 그대로 쓴다."""
    legacy = _local_root() / LEGACY_APP_ID
    if (base / f"{APP_ID}.db").exists() or (base / f"{LEGACY_APP_ID}.db").exists():
        _rename_legacy_files(base)
        return base
    if not legacy.exists():
        return base
    if base.exists() and _folder_has_entries(base):
        return base
    try:
        if base.exists():
            base.rmdir()
        legacy.rename(base)
        _rename_legacy_files(base)
        return base
    except OSError:
        log.exception("이전 데이터 폴더를 옮기지 못해 기존 위치를 사용합니다")
        return legacy if legacy.exists() else base


def data_dir() -> Path:
    global _resolved_data_dir
    override = os.environ.get(DATA_DIR_ENV)
    if override:
        base = Path(override)
        base.mkdir(parents=True, exist_ok=True)
        return base
    if _resolved_data_dir is not None:
        return _resolved_data_dir
    base = _migrate_legacy_data(_local_root() / APP_ID)
    base.mkdir(parents=True, exist_ok=True)
    _resolved_data_dir = base
    return base


def _sub(name: str) -> Path:
    path = data_dir() / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def db_path() -> Path:
    folder = data_dir()
    current = folder / f"{APP_ID}.db"
    legacy = folder / f"{LEGACY_APP_ID}.db"
    if not current.exists() and legacy.exists():
        return legacy
    return current


def logs_dir() -> Path:
    return _sub("logs")


def backups_dir() -> Path:
    return _sub("backups")


def auth_dir() -> Path:
    """Google OAuth 클라이언트 파일과 토큰 저장 위치."""
    return _sub("auth")
