"""Windows 로그인 시 자동 실행 (HKCU Run 키).

윈도우 업데이트가 밤사이 PC를 재시작해도 다시 켜지도록 처음 실행 때 한 번 켜 둔다.
사용자가 설정에서 끄면 그 뒤로는 다시 켜지 않는다.
"""
from __future__ import annotations

import logging
import sys
from pathlib import Path

log = logging.getLogger(__name__)

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "SERA Flow"


def launch_command() -> str:
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    exe = Path(sys.executable)
    pythonw = exe.with_name("pythonw.exe")
    main = Path(__file__).resolve().parent.parent / "main.py"
    return f'"{pythonw if pythonw.exists() else exe}" "{main}"'


def registered_command() -> str | None:
    if sys.platform != "win32":
        return None
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            value, _ = winreg.QueryValueEx(key, VALUE_NAME)
            return str(value)
    except FileNotFoundError:
        return None
    except OSError:
        log.exception("자동 실행 상태 확인 실패")
        return None


def is_enabled() -> bool:
    return registered_command() is not None


def apply_default(db) -> None:
    """처음 한 번은 자동 실행을 켜고, 켜 둔 상태면 바뀐 실행 경로로 다시 등록한다."""
    if sys.platform != "win32":
        return
    try:
        if not db.get_bool("autostart_default_applied"):
            set_enabled(True)
            db.set_setting("autostart_enabled", True)
            db.set_setting("autostart_default_applied", True)
        elif db.get_bool("autostart_enabled") and registered_command() != launch_command():
            set_enabled(True)
    except Exception:
        log.exception("자동 실행 기본값 적용 실패")


def set_enabled(enabled: bool) -> None:
    if sys.platform != "win32":
        raise OSError("Windows에서만 지원됩니다.")
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            winreg.SetValueEx(key, VALUE_NAME, 0, winreg.REG_SZ, launch_command())
        else:
            try:
                winreg.DeleteValue(key, VALUE_NAME)
            except FileNotFoundError:
                pass
    log.info("자동 실행 %s", "등록" if enabled else "해제")
