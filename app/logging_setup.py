"""로그 설정. 토큰/비밀값/이메일이 로그 파일에 남지 않도록 마스킹한다."""
from __future__ import annotations

import logging
import re
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"ya29\.[0-9A-Za-z\-_\.]+"), "ya29.***"),
    (re.compile(r"1//[0-9A-Za-z\-_]{10,}"), "1//***"),
    (
        re.compile(
            r"(?i)(\"?(?:access_token|refresh_token|id_token|client_secret|token|password)\"?\s*[:=]\s*\"?)[^\s\",}]+"
        ),
        r"\1***",
    ),
    (re.compile(r"(?i)(bearer\s+)[0-9A-Za-z\-_\.]+"), r"\1***"),
    (re.compile(r"\b([A-Za-z0-9._+-])[A-Za-z0-9._+-]*%40([A-Za-z0-9.-]+\.[A-Za-z]{2,})\b", re.I), r"\1***%40\2"),
    (re.compile(r"\b([A-Za-z0-9._%+-])[A-Za-z0-9._%+-]*@([A-Za-z0-9.-]+\.[A-Za-z]{2,})\b"), r"\1***@\2"),
]


def mask_sensitive(text: str) -> str:
    for pattern, repl in _PATTERNS:
        text = pattern.sub(repl, text)
    return text


class SensitiveDataFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:
            return True
        record.msg = mask_sensitive(message)
        record.args = None
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = mask_sensitive(record.exc_text)
        return True


def _force_utf8_console() -> None:
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (ValueError, OSError):
                pass


def setup_logging(log_dir: Path, level: int = logging.INFO) -> Path:
    _force_utf8_console()
    log_dir.mkdir(parents=True, exist_ok=True)
    from app import APP_ID

    log_file = log_dir / f"{APP_ID}.log"
    root = logging.getLogger()
    root.setLevel(level)
    for noisy in ("google_auth_oauthlib", "requests_oauthlib", "oauthlib", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.CRITICAL)
    for handler in list(root.handlers):
        if getattr(handler, "_workflow8", False):
            root.removeHandler(handler)

    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    file_handler = RotatingFileHandler(log_file, maxBytes=2_000_000, backupCount=5, encoding="utf-8")
    file_handler.setFormatter(fmt)
    file_handler.addFilter(SensitiveDataFilter())
    file_handler._workflow8 = True  # type: ignore[attr-defined]
    root.addHandler(file_handler)

    if sys.stderr is not None:  # PyInstaller windowed EXE 에서는 stderr 가 없다
        stream = logging.StreamHandler()
        stream.setFormatter(fmt)
        stream.addFilter(SensitiveDataFilter())
        stream._workflow8 = True  # type: ignore[attr-defined]
        root.addHandler(stream)
    return log_file
