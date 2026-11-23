"""사용자 데이터/리소스 경로 관리.

사용자 데이터(DB, 토큰, 로그, 백업)는 항상 사용자별 로컬 데이터 폴더
(%LOCALAPPDATA%\\SERA Flow)에 저장한다. EXE 실행 폴더나 PyInstaller 임시
폴더에는 저장하지 않는다. 테스트 등에서는 WORKFLOW8_DATA_DIR 환경변수로
위치를 바꿀 수 있다.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from app import APP_ID

DATA_DIR_ENV = "WORKFLOW8_DATA_DIR"


def project_root() -> Path:
    """소스 실행 시 프로젝트 루트, PyInstaller 실행 시 번들 리소스 루트."""
    bundle = getattr(sys, "_MEIPASS", None)
    if bundle:
        return Path(bundle)
    return Path(__file__).resolve().parent.parent


def resource_path(*parts: str) -> Path:
    return project_root().joinpath(*parts)


def data_dir() -> Path:
    override = os.environ.get(DATA_DIR_ENV)
    if override:
        base = Path(override)
    else:
        local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        base = Path(local) / APP_ID
    base.mkdir(parents=True, exist_ok=True)
    return base


def _sub(name: str) -> Path:
    path = data_dir() / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def db_path() -> Path:
    return data_dir() / f"{APP_ID}.db"


def logs_dir() -> Path:
    return _sub("logs")


def backups_dir() -> Path:
    return _sub("backups")


def auth_dir() -> Path:
    """Google OAuth 클라이언트 파일과 토큰 저장 위치."""
    return _sub("auth")
