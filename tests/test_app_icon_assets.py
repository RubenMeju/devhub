"""Tests de los assets del icono de la app (maestro SVG + derivados).

El maestro es vectorial puro (sin <text>): los PNG 16-256 y el .ico de
Windows se regeneran desde él, así que ninguna plataforma puede
mostrar un dibujo distinto por culpa de la fuente disponible.
"""

from __future__ import annotations

import os
import struct
import sys
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from PySide6.QtGui import QPixmap  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

ASSETS = PROJECT_ROOT / "assets"


def _app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


class AppIconAssetTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()

    def test_svg_master_has_no_text(self) -> None:
        svg = (ASSETS / "devhub.svg").read_text(encoding="utf-8")
        self.assertNotIn("<text", svg)
        self.assertIn('viewBox="0 0 256 256"', svg)

    def test_png_sizes_exist_and_match(self) -> None:
        for size in (16, 32, 48, 64, 128, 256):
            with self.subTest(size=size):
                path = ASSETS / f"devhub-{size}.png"
                self.assertTrue(path.is_file(), path)
                pix = QPixmap(str(path))
                self.assertFalse(pix.isNull())
                self.assertEqual((pix.width(), pix.height()), (size, size))

    def test_ico_contains_all_sizes(self) -> None:
        data = (ASSETS / "devhub.ico").read_bytes()
        self.assertEqual(data[:4], b"\x00\x00\x01\x00")
        count = struct.unpack("<H", data[4:6])[0]
        sizes = set()
        for i in range(count):
            entry = struct.unpack("<BBBBHHII", data[6 + i * 16 : 22 + i * 16])
            width = entry[0] or 256
            height = entry[1] or 256
            sizes.add((width, height))
        self.assertEqual(sizes, {(16, 16), (32, 32), (48, 48), (256, 256)})

    def test_find_app_icon_multisize(self) -> None:
        from ui.tray import find_app_icon

        icon = find_app_icon()
        self.assertFalse(icon.isNull())
        for size in (16, 32, 256):
            self.assertFalse(icon.pixmap(size, size).isNull(), size)


if __name__ == "__main__":
    unittest.main()
