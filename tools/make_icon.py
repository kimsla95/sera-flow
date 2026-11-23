"""앱 아이콘(resources/app.ico)을 생성한다."""
from __future__ import annotations

import os
import struct
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtGui import QImage  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app.icons import draw_icon_pixmap  # noqa: E402


def _dib(image: QImage) -> bytes:
    image = image.convertToFormat(QImage.Format.Format_ARGB32)
    w, h = image.width(), image.height()
    header = struct.pack("<IIIHHIIIIII", 40, w, h * 2, 1, 32, 0, w * h * 4, 0, 0, 0, 0)
    pixels = bytearray()
    for y in range(h - 1, -1, -1):
        for x in range(w):
            c = image.pixelColor(x, y)
            pixels += bytes((c.blue(), c.green(), c.red(), c.alpha()))
    mask_row = ((w + 31) // 32) * 4
    return header + bytes(pixels) + bytes(mask_row * h)


def save_ico(path: Path, sizes: list[int]) -> None:
    blobs = []
    for size in sizes:
        pix = draw_icon_pixmap(size)
        blobs.append((size, size, _dib(pix.toImage())))
    data = struct.pack("<HHH", 0, 1, len(blobs))
    offset = 6 + 16 * len(blobs)
    entries = b""
    body = b""
    for w, h, blob in blobs:
        entries += struct.pack(
            "<BBBBHHII", 0 if w >= 256 else w, 0 if h >= 256 else h, 0, 0, 1, 32, len(blob), offset
        )
        offset += len(blob)
        body += blob
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data + entries + body)


if __name__ == "__main__":
    QApplication([])
    target = ROOT / "resources" / "app.ico"
    save_ico(target, [16, 32, 48, 256])
    print(target, target.stat().st_size)
