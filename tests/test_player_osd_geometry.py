"""Tests de la Fase 2: geometría pura de OSD, flags por plataforma y clamp PiP.

Las funciones puras de ``ui/player_osd_geometry`` se ejercitan sin
ventanas; la integración ``place_*`` se prueba offscreen con una
``FullscreenWindow`` a geometría conocida.
"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
_TESTS_DIR = Path(__file__).resolve().parent
if str(_TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(_TESTS_DIR))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from ui.player_osd_geometry import (  # noqa: E402
    bottom_bar_rect,
    card_rect,
    centered_rect,
    clamp_rect_to_screens,
    rect_visible_on_screen,
    top_bar_rect,
)


class PureGeometryTests(unittest.TestCase):
    def test_bottom_bar(self) -> None:
        self.assertEqual(
            bottom_bar_rect((100, 50, 1920, 1080), 96), (100, 50 + 1080 - 96, 1920, 96)
        )
        # Ventana más pequeña que el mínimo: ancho mínimo respetado.
        self.assertEqual(bottom_bar_rect((0, 0, 200, 100), 96), (0, 4, 320, 96))

    def test_top_bar(self) -> None:
        self.assertEqual(top_bar_rect((100, 50, 1920, 1080), 44, 16), (100, 66, 1920, 44))

    def test_centered(self) -> None:
        self.assertEqual(centered_rect((0, 0, 1000, 600), 100), (450, 250, 100, 100))

    def test_card_bottom_right(self) -> None:
        rect = card_rect((0, 0, 1920, 1080), 400, 120, overlay_height=96, margin=16)
        self.assertEqual(rect, (1920 - 400 - 16, 1080 - 96 - 120 - 16, 400, 120))

    def test_visibility_and_clamp(self) -> None:
        screen = (0, 0, 1920, 1080)
        self.assertTrue(rect_visible_on_screen((100, 100, 300, 200), screen))
        self.assertFalse(rect_visible_on_screen((5000, 100, 300, 200), screen))
        # Apenas asoma (<50px): no cuenta como visible.
        self.assertFalse(rect_visible_on_screen((1900, 100, 300, 200), screen))
        # Fuera de todas: se mete en la primera pantalla.
        self.assertEqual(
            clamp_rect_to_screens((5000, 100, 300, 200), [screen]), (1920 - 300, 100, 300, 200)
        )
        # Visible en la segunda pantalla: intacto.
        screens = [screen, (1920, 0, 1280, 1024)]
        self.assertEqual(
            clamp_rect_to_screens((2000, 100, 300, 200), screens), (2000, 100, 300, 200)
        )
        # Sin pantallas: intacto. Más grande que la pantalla: anclado.
        self.assertEqual(clamp_rect_to_screens((9, 9, 10, 10), []), (9, 9, 10, 10))
        self.assertEqual(
            clamp_rect_to_screens((5000, 5000, 4000, 3000), [screen]), (0, 0, 4000, 3000)
        )

    def test_osd_flags_by_platform(self) -> None:
        from PySide6.QtCore import Qt

        from ui.player_overlay import OSD_WINDOW_FLAGS, osd_window_flags

        wayland = osd_window_flags("wayland")
        self.assertFalse(wayland & Qt.WindowType.X11BypassWindowManagerHint)
        self.assertTrue(wayland & Qt.WindowType.Tool)
        self.assertTrue(wayland & Qt.WindowType.WindowStaysOnTopHint)
        xcb = osd_window_flags("xcb")
        self.assertEqual(xcb, OSD_WINDOW_FLAGS)
        self.assertEqual(osd_window_flags(""), OSD_WINDOW_FLAGS)
        self.assertEqual(osd_window_flags("WAYLAND"), wayland)


class PlaceIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        from ui.player_overlay import FullscreenWindow

        self.win = FullscreenWindow()
        self.addCleanup(self.win.deleteLater)
        self.win.setGeometry(100, 50, 1920, 1080)
        self.win.show()
        self._app.processEvents()

    def test_place_overlay_title_flash(self) -> None:
        from ui.player_overlay import (
            CenterFlashOverlay,
            ControlOverlay,
            TitleOverlay,
        )

        overlay = ControlOverlay(top_level=True)
        self.addCleanup(overlay.deleteLater)
        title = TitleOverlay(top_level=True)
        self.addCleanup(title.deleteLater)
        flash = CenterFlashOverlay()
        self.addCleanup(flash.deleteLater)
        self.win.place_overlay(overlay)
        self.win.place_title(title)
        self.win.place_flash(flash)
        self._app.processEvents()
        self.assertEqual(
            (overlay.x(), overlay.y(), overlay.width(), overlay.height()),
            (100, 50 + 1080 - self.win.OVERLAY_HEIGHT, 1920, self.win.OVERLAY_HEIGHT),
        )
        self.assertEqual(
            (title.x(), title.y(), title.width(), title.height()),
            (100, 50 + self.win.TITLE_MARGIN_TOP, 1920, self.win.TITLE_HEIGHT),
        )
        size = int(CenterFlashOverlay.FLASH_SIZE)
        self.assertEqual(
            (flash.x(), flash.y(), flash.width(), flash.height()),
            (100 + (1920 - size) // 2, 50 + (1080 - size) // 2, size, size),
        )




class TitleAndFlashOverlayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def test_title_set_elide_and_fade(self) -> None:
        from ui.player_overlay import TitleOverlay

        title = TitleOverlay(top_level=False)
        self.addCleanup(title.deleteLater)
        title.resize(900, 60)
        title.show()
        self._app.processEvents()
        long_name = "Una película con un título extraordinariamente largo " * 3
        title.set_title(long_name)
        self.assertEqual(title.title_text(), long_name.strip())
        # Estrechar dispara la elipsis en resizeEvent sin perder el tooltip.
        title.resize(160, 60)
        self._app.processEvents()
        self.assertEqual(title.title_text(), long_name.strip())
        self.assertTrue(title.title_label.text())
        title.set_title("")
        self.assertEqual(title.title_text(), "Sin título")
        title.fade_in()
        self._app.processEvents()
        self.assertTrue(title.isVisible())
        title.fade_out()
        self._app.processEvents()
        self.assertFalse(title.isVisible())

    def test_center_flash_offscreen_cycle(self) -> None:
        from ui.player_overlay import CenterFlashOverlay

        flash = CenterFlashOverlay()
        self.addCleanup(flash.deleteLater)
        flash.flash(True)
        # Offscreen: visible breve y síncrono (acaba oculto).
        self.assertFalse(flash.isVisible())
        flash.flash(False)
        self.assertFalse(flash.isVisible())
        flash._on_hold_tick()
        self.assertFalse(flash.isVisible())




class AnimationPathTests(unittest.TestCase):
    """Ramas de animación (no offscreen) forzadas con monkeypatch."""

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def test_fade_and_flash_create_animations(self) -> None:
        from unittest import mock

        import ui.player_overlay as overlay_mod
        from ui.player_overlay import CenterFlashOverlay, ControlOverlay

        overlay = ControlOverlay(embedded=True)
        self.addCleanup(overlay.deleteLater)
        overlay.resize(900, 160)
        with mock.patch.object(overlay_mod, "_is_offscreen", return_value=False):
            overlay.fade_in()
            self._app.processEvents()
            self.assertTrue(overlay.isVisible())
            overlay.fade_out()
            self._app.processEvents()
        flash = CenterFlashOverlay()
        self.addCleanup(flash.deleteLater)
        flash.setGeometry(100, 100, 104, 104)
        with mock.patch.object(overlay_mod, "_is_offscreen", return_value=False):
            flash.flash(True)
            self._app.processEvents()
            self.assertTrue(flash.isVisible())
            self.assertIsNotNone(getattr(flash, "_pop_anim", None))
            flash._on_hold_tick()
            self._app.processEvents()


if __name__ == "__main__":
    unittest.main()
