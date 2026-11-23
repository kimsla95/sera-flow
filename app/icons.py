"""앱 아이콘. resources/app.ico 가 있으면 사용하고, 없으면 코드로 그린다."""
from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap

from app import paths
from app.styles import ACCENT


def draw_icon_pixmap(size: int = 256) -> QPixmap:
    pix = QPixmap(size, size)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setBrush(QColor(ACCENT))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawRoundedRect(QRectF(size * 0.04, size * 0.04, size * 0.92, size * 0.92), size * 0.2, size * 0.2)
    p.setPen(QColor("#ffffff"))
    font = QFont("Segoe UI", int(size * 0.5))
    font.setBold(True)
    p.setFont(font)
    p.drawText(QRectF(0, 0, size, size), Qt.AlignmentFlag.AlignCenter, "8")
    p.end()
    return pix


def app_icon() -> QIcon:
    ico = paths.resource_path("resources", "app.ico")
    if ico.exists():
        return QIcon(str(ico))
    return QIcon(draw_icon_pixmap())
