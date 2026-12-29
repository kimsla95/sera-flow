"""Google OAuth 로그인과 Calendar API 조회 (Qt/DB 비의존, 백그라운드 스레드에서 실행).

- 읽기 전용 범위만 요청하고 API는 GET 으로만 호출한다.
- 로그인은 127.0.0.1 루프백 + PKCE 방식의 데스크톱 앱 흐름이다.
- 토큰은 Windows DPAPI 로 암호화해 데이터 폴더의 auth 에 저장한다.
"""
from __future__ import annotations

import ctypes
import json
import logging
import os
import secrets
import sys
import threading
import time
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, urlsplit

from app import paths

log = logging.getLogger(__name__)

SCOPES = ["https://www.googleapis.com/auth/calendar.readonly"]
AUTH_URI = "https://accounts.google.com/o/oauth2/auth"
TOKEN_URI = "https://oauth2.googleapis.com/token"
API_BASE = "https://www.googleapis.com/calendar/v3"
LOGIN_TIMEOUT = 180
HTTP_TIMEOUT = 20
MAX_PAGES = 20


class GoogleCalendarError(Exception):
    """사용자에게 그대로 보여줄 수 있는 연동 오류."""


class ReauthRequired(GoogleCalendarError):
    def __init__(self, message: str = "Google 로그인이 만료되었거나 권한이 해제되었습니다. 다시 연동하세요.") -> None:
        super().__init__(message)


class LoginCancelled(GoogleCalendarError):
    def __init__(self) -> None:
        super().__init__("Google 로그인을 취소했습니다.")


# ------------------------------------------------------------ 저장
class _Blob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _dpapi(data: bytes, protect: bool) -> bytes:
    if sys.platform != "win32":
        return data
    buf = ctypes.create_string_buffer(data, len(data))
    src = _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    out = _Blob()
    crypt32 = ctypes.windll.crypt32
    fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    if not fn(ctypes.byref(src), None, None, None, None, 0x1, ctypes.byref(out)):  # UI_FORBIDDEN
        raise OSError("DPAPI failed")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.cast(out.pbData, ctypes.c_void_p))


def _write_atomic(path: Path, data: bytes) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def parse_client_config(raw: bytes | str) -> dict:
    """Google Cloud 에서 받은 데스크톱 앱 OAuth 클라이언트 JSON 을 검증한다."""
    try:
        data = json.loads(raw.decode("utf-8-sig") if isinstance(raw, bytes) else raw)
    except (ValueError, UnicodeDecodeError):
        raise GoogleCalendarError("OAuth 클라이언트 파일이 올바른 JSON 형식이 아닙니다.") from None
    if not isinstance(data, dict):
        raise GoogleCalendarError("OAuth 클라이언트 파일이 아닙니다.")
    if "web" in data and "installed" not in data:
        raise GoogleCalendarError("웹 애플리케이션용 클라이언트입니다. '데스크톱 앱' 유형으로 만든 JSON을 선택하세요.")
    if data.get("type") == "service_account":
        raise GoogleCalendarError("서비스 계정 키는 사용할 수 없습니다. '데스크톱 앱' 유형의 OAuth 클라이언트 JSON을 선택하세요.")
    conf = data.get("installed")
    if not isinstance(conf, dict) or not conf.get("client_id") or not conf.get("client_secret"):
        raise GoogleCalendarError("'데스크톱 앱' 유형의 OAuth 클라이언트 JSON 파일이 아닙니다.")
    # 인증 주소는 파일 내용과 관계없이 Google 공식 주소만 쓴다.
    return {"installed": {
        "client_id": str(conf["client_id"]),
        "client_secret": str(conf["client_secret"]),
        "auth_uri": AUTH_URI,
        "token_uri": TOKEN_URI,
        "redirect_uris": ["http://localhost"],
    }}


class AuthStore:
    def __init__(self, folder: Path | None = None) -> None:
        self._folder = folder

    @property
    def folder(self) -> Path:
        if self._folder is None:
            return paths.auth_dir()
        self._folder.mkdir(parents=True, exist_ok=True)
        return self._folder

    @property
    def client_path(self) -> Path:
        return self.folder / "credentials.json"

    @property
    def token_path(self) -> Path:
        return self.folder / "google.token"

    def import_client(self, source: str | Path) -> None:
        try:
            raw = Path(source).read_bytes()
        except OSError:
            raise GoogleCalendarError("OAuth 클라이언트 파일을 읽을 수 없습니다.") from None
        config = parse_client_config(raw)
        _write_atomic(self.client_path, json.dumps(config).encode())

    def client_config(self) -> dict | None:
        try:
            return parse_client_config(self.client_path.read_bytes())
        except (OSError, GoogleCalendarError):
            return None

    def has_token(self) -> bool:
        return self.token_path.exists()

    def save_token(self, token: dict) -> None:
        _write_atomic(self.token_path, _dpapi(json.dumps(token).encode(), True))

    def load_token(self) -> dict | None:
        try:
            return json.loads(_dpapi(self.token_path.read_bytes(), False).decode())
        except FileNotFoundError:
            return None
        except (OSError, ValueError):
            log.warning("저장된 Google 토큰을 읽지 못함")
            return None

    def clear_token(self) -> None:
        self.token_path.unlink(missing_ok=True)


# ------------------------------------------------------------ 로그인
_PAGE = (
    "<!doctype html><html lang='ko'><meta charset='utf-8'><title>Workflow by sera</title>"
    "<body style='font-family:sans-serif;text-align:center;margin-top:20vh'>"
    "<h2>{0}</h2><p>이 창을 닫고 Workflow by sera로 돌아가세요.</p></body></html>"
)


class _CallbackServer(HTTPServer):
    allow_reuse_address = False

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _CallbackHandler)
        self.timeout = 0.3
        self.state = ""
        self.result: dict[str, str] | None = None

    def handle_error(self, request, client_address) -> None:
        pass  # 요청 주소(인증 코드)를 출력하지 않는다


class _CallbackHandler(BaseHTTPRequestHandler):
    timeout = 3

    def log_message(self, format, *args) -> None:  # noqa: A002
        pass

    def do_GET(self) -> None:  # noqa: N802
        query = {k: v[0] for k, v in parse_qs(urlsplit(self.path).query).items()}
        server: Any = self.server
        expected = server.state.encode()
        given = query.get("state", "").encode()
        if not (expected and secrets.compare_digest(expected, given) and ("code" in query or "error" in query)):
            self.send_error(404)
            return
        server.result = query
        title = "Google 로그인 응답을 받았습니다." if "code" in query else "Google 로그인이 완료되지 않았습니다."
        body = _PAGE.format(title).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)


def _libs():
    try:
        import requests
        from google.auth import exceptions
        from google.auth.transport.requests import AuthorizedSession, Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import Flow
    except ImportError:
        raise GoogleCalendarError("Google 연동 라이브러리가 설치되어 있지 않습니다. requirements.txt를 설치하세요.") from None
    return requests, exceptions, AuthorizedSession, Request, Credentials, Flow


def login(config: dict, cancel: threading.Event, open_browser=webbrowser.open, timeout: float = LOGIN_TIMEOUT) -> dict:
    requests, _, _, _, _, Flow = _libs()
    with _CallbackServer() as server:
        flow = Flow.from_client_config(config, scopes=SCOPES, redirect_uri=f"http://127.0.0.1:{server.server_port}/")
        url, server.state = flow.authorization_url(prompt="consent select_account")
        if not open_browser(url):
            raise GoogleCalendarError("브라우저를 열지 못했습니다. 기본 브라우저 설정을 확인하세요.")
        deadline = time.monotonic() + timeout
        while server.result is None:
            if cancel.is_set():
                raise LoginCancelled()
            if time.monotonic() > deadline:
                raise GoogleCalendarError("로그인 대기 시간이 지났습니다. 다시 시도하세요.")
            server.handle_request()
        result = server.result
    if "code" not in result:
        if result.get("error") == "access_denied":
            raise GoogleCalendarError("Google 캘린더 접근이 허용되지 않았습니다.")
        raise GoogleCalendarError("Google 로그인에 실패했습니다.")
    try:
        flow.fetch_token(code=result["code"], timeout=HTTP_TIMEOUT)
    except requests.RequestException:
        raise GoogleCalendarError("Google 서버에 연결하지 못했습니다. 네트워크를 확인하세요.") from None
    except Warning:
        raise GoogleCalendarError("요청한 캘린더 읽기 권한이 허용되지 않았습니다.") from None
    except Exception as exc:
        log.warning("OAuth 토큰 교환 실패: %s", type(exc).__name__)
        raise GoogleCalendarError("Google 인증 토큰을 받지 못했습니다. OAuth 클라이언트 파일을 확인하세요.") from None
    creds = flow.credentials
    if not creds.refresh_token:
        raise GoogleCalendarError("장기 인증 정보를 받지 못했습니다. 다시 연동하세요.")
    return json.loads(creds.to_json())


# ------------------------------------------------------------ API
class CalendarClient:
    """읽기 전용 Google Calendar API 클라이언트."""

    def __init__(self, token: dict) -> None:
        requests, exceptions, AuthorizedSession, _, Credentials, _ = _libs()
        self._requests, self._exc = requests, exceptions
        try:
            self._creds = Credentials.from_authorized_user_info({**token, "token_uri": TOKEN_URI}, SCOPES)
        except (ValueError, TypeError):
            raise ReauthRequired() from None
        self._session = AuthorizedSession(self._creds, refresh_timeout=HTTP_TIMEOUT)

    def token(self) -> dict:
        return json.loads(self._creds.to_json())

    def close(self) -> None:
        self._session.close()

    def _get(self, path: str, params: dict) -> dict:
        try:
            resp = self._session.get(API_BASE + path, params=params, timeout=HTTP_TIMEOUT)
        except self._exc.RefreshError as exc:
            if getattr(exc, "retryable", False):
                raise GoogleCalendarError("Google 인증 서버가 일시적으로 응답하지 않습니다.") from None
            raise ReauthRequired() from None
        except (self._requests.RequestException, self._exc.TransportError):
            raise GoogleCalendarError("Google 서버에 연결하지 못했습니다. 네트워크를 확인하세요.") from None
        except self._exc.GoogleAuthError:
            raise ReauthRequired() from None
        try:
            body = resp.json()
        except ValueError:
            body = {}
        if resp.status_code == 200 and isinstance(body, dict):
            return body
        raise _api_error(resp.status_code, body)

    def _items(self, path: str, params: dict) -> list[dict]:
        items: list[dict] = []
        params = dict(params, maxResults=250)
        for _ in range(MAX_PAGES):
            body = self._get(path, params)
            items.extend(body.get("items", []))
            nxt = body.get("nextPageToken")
            if not nxt:
                return items
            params["pageToken"] = nxt
        raise GoogleCalendarError("가져올 일정이 너무 많습니다.")

    def calendars(self) -> list[dict]:
        found = []
        for c in self._items("/users/me/calendarList", {"minAccessRole": "reader"}):
            if not c.get("id") or c.get("deleted"):
                continue
            found.append({
                "id": c["id"],
                "name": c.get("summaryOverride") or c.get("summary") or c["id"],
                "primary": bool(c.get("primary")),
            })
        found.sort(key=lambda c: (not c["primary"], c["name"].casefold()))
        return found

    def events(self, calendar_id: str, start: datetime, end: datetime) -> list[dict]:
        return self._items(f"/calendars/{quote(calendar_id, safe='')}/events", {
            "timeMin": start.isoformat(),
            "timeMax": end.isoformat(),
            "singleEvents": "true",
            "orderBy": "startTime",
        })


def _api_error(status: int, body: Any) -> GoogleCalendarError:
    err = body.get("error", {}) if isinstance(body, dict) else {}
    text = json.dumps(err)
    log.warning("Google Calendar API 오류: HTTP %s", status)
    if status == 401:
        return ReauthRequired()
    if status == 403:
        if "accessNotConfigured" in text or "SERVICE_DISABLED" in text:
            return GoogleCalendarError("Google Cloud 프로젝트에서 Google Calendar API를 사용 설정하세요.")
        if "insufficientPermissions" in text or "ACCESS_TOKEN_SCOPE_INSUFFICIENT" in text:
            return ReauthRequired("캘린더 읽기 권한이 없습니다. 다시 연동하면서 권한을 허용하세요.")
        if "ateLimit" in text or "quotaExceeded" in text:
            return GoogleCalendarError("Google API 호출 한도를 넘었습니다. 잠시 후 다시 시도하세요.")
        return GoogleCalendarError("캘린더에 접근할 권한이 없습니다. 선택한 캘린더를 확인하세요.")
    if status == 429:
        return GoogleCalendarError("Google API 호출 한도를 넘었습니다. 잠시 후 다시 시도하세요.")
    if status >= 500:
        return GoogleCalendarError("Google Calendar 서버가 일시적으로 응답하지 않습니다.")
    return GoogleCalendarError(f"Google Calendar 조회에 실패했습니다. (HTTP {status})")
