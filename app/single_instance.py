"""중복 실행 방지. 이미 실행 중이면 기존 인스턴스에 '창 표시'를 요청하고 종료한다."""
from __future__ import annotations

import getpass
import logging

from PySide6.QtCore import QLockFile, QObject, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

from app import APP_ID, LEGACY_APP_ID, paths

log = logging.getLogger(__name__)


class SingleInstance(QObject):
    activated = Signal()

    def __init__(self, name: str | None = None) -> None:
        super().__init__()
        self.name = name or f"{APP_ID}-{getpass.getuser()}"
        lock_path = paths.data_dir() / f"{APP_ID}.lock"
        legacy_lock = paths.data_dir() / f"{LEGACY_APP_ID}.lock"
        if not lock_path.exists() and legacy_lock.exists():
            lock_path = legacy_lock
        self._lock = QLockFile(str(lock_path))
        # 죽은 프로세스의 잠금은 오래되면 걷어낸다. 0이면 응답 없는 잠금이 영구히 남는다.
        self._lock.setStaleLockTime(30_000)
        self._server: QLocalServer | None = None

    def try_acquire(self) -> bool:
        if self._take_lock():
            return True
        if self._notify_running():
            return False
        log.warning("실행 중 잠금이 있지만 응답이 없습니다. 잠금을 제거하고 다시 시작합니다.")
        self._lock.setStaleLockTime(1)
        self._lock.removeStaleLockFile()
        return self._take_lock()

    def _take_lock(self) -> bool:
        if not self._lock.tryLock(100):
            return False
        QLocalServer.removeServer(self.name)
        self._server = QLocalServer(self)
        self._server.newConnection.connect(self._on_connection)
        if not self._server.listen(self.name):
            log.warning("단일 실행 서버 시작 실패: %s", self._server.errorString())
        return True

    def _notify_running(self) -> bool:
        sock = QLocalSocket()
        sock.connectToServer(self.name)
        if not sock.waitForConnected(1000):
            return False
        sock.write(b"show")
        sock.flush()
        sock.waitForBytesWritten(1000)
        sock.disconnectFromServer()
        return True

    def _on_connection(self) -> None:
        assert self._server is not None
        conn = self._server.nextPendingConnection()
        if conn:
            conn.readyRead.connect(conn.readAll)
            conn.disconnected.connect(conn.deleteLater)
        self.activated.emit()

    def release(self) -> None:
        if self._server:
            self._server.close()
        self._lock.unlock()
