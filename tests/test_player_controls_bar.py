"""Tests de la barra de controles unificada (embebida = fullscreen).

Cubre lo cambiado al reutilizar ``ControlOverlay`` en ventana normal:
- La barra embebida ES un ``ControlOverlay`` (misma construcción).
- El slider de volumen nunca baja del mínimo en ningún modo.
- El botón «siguiente episodio» va teñido esmeralda (PLAYER_NEXT).
- El icono de salida de audio son auriculares, sin la flecha antigua.
- Volumen embebido → FS se sincroniza (y viceversa, vía suite FS).

Todo offscreen; sin clips ni backend multimedia real.
"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from PySide6.QtWidgets import QApplication  # noqa: E402

from ui import icons as icons_mod  # noqa: E402
from ui import player_widget as pw  # noqa: E402
from ui import theme as theme_mod  # noqa: E402
from ui.player_overlay import ControlOverlay  # noqa: E402
from ui.player_widget import PlayerWidget  # noqa: E402


def _app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


class SharedBarTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()

    def test_embedded_bar_is_control_overlay(self) -> None:
        widget = PlayerWidget()
        try:
            self.assertIsInstance(widget._emb_bar, ControlOverlay)
            self.assertTrue(widget._emb_bar.is_embedded)
            # Alias históricos apuntan a la barra compartida.
            self.assertIs(widget.btn_play, widget._emb_bar.btn_play)
            self.assertIs(widget.volume_slider, widget._emb_bar.volume_slider)
            self.assertIs(widget.seek_slider, widget._emb_bar.seek_slider)
            self.assertIs(widget.btn_next_inline, widget._emb_bar.btn_next)
            self.assertIs(widget.btn_tracks, widget._emb_bar.btn_tracks)
            self.assertIs(widget.btn_output, widget._emb_bar.btn_output)
            self.assertIs(widget.status_label, widget._emb_bar.status_label)
        finally:
            widget.deleteLater()

    def test_fullscreen_bar_is_not_embedded(self) -> None:
        overlay = ControlOverlay(None, top_level=True)
        try:
            self.assertFalse(overlay.is_embedded)
            self.assertTrue(hasattr(overlay, "btn_exit"))
            self.assertIs(overlay.btn_fullscreen, overlay.btn_exit)
        finally:
            overlay.deleteLater()

    def test_default_overlay_keeps_fs_shape(self) -> None:
        # ControlOverlay() sin argumentos: semántica FS (btn_exit).
        overlay = ControlOverlay()
        try:
            self.assertFalse(overlay.is_embedded)
            self.assertTrue(hasattr(overlay, "btn_tracks"))
            self.assertTrue(hasattr(overlay, "btn_output"))
        finally:
            overlay.deleteLater()

    def test_volume_slider_min_width_both_modes(self) -> None:
        for embedded in (False, True):
            with self.subTest(embedded=embedded):
                overlay = ControlOverlay(embedded=embedded)
                try:
                    self.assertEqual(
                        overlay.volume_slider.minimumWidth(),
                        theme_mod.PLAYER_VOL_MIN_W,
                    )
                    self.assertGreaterEqual(
                        overlay.volume_slider.minimumWidth(), 90
                    )
                    self.assertEqual(
                        overlay.volume_slider.maximumWidth(),
                        theme_mod.PLAYER_VOL_MAX_W,
                    )
                finally:
                    overlay.deleteLater()
        widget = PlayerWidget()
        try:
            self.assertGreaterEqual(widget.volume_slider.minimumWidth(), 90)
        finally:
            widget.deleteLater()

    def test_volume_sync_embedded_to_fs(self) -> None:
        if not pw.has_multimedia():
            self.skipTest("Qt Multimedia unavailable")
        widget = PlayerWidget()
        try:
            widget.toggle_fullscreen()
            _app().processEvents()
            self.assertIsNotNone(widget._fs_overlay)
            widget.volume_slider.setValue(42)
            _app().processEvents()
            self.assertEqual(widget._fs_overlay.volume_slider.value(), 42)
        finally:
            try:
                if widget._is_fullscreen:
                    widget.exit_fullscreen()
            except Exception:
                pass
            widget.deleteLater()


class NextButtonColorTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()

    def test_next_token_is_emerald(self) -> None:
        self.assertEqual(theme_mod.PLAYER_NEXT, "#34d399")
        qss = theme_mod.player_next_button_qss().lower()
        self.assertIn(theme_mod.PLAYER_NEXT.lower(), qss)

    def test_next_icon_pixmap_is_tinted_emerald(self) -> None:
        overlay = ControlOverlay()
        try:
            pix = overlay.btn_next.icon().pixmap(26, 26)
            self.assertFalse(pix.isNull())
            image = pix.toImage()
            found = False
            for y in range(image.height()):
                for x in range(image.width()):
                    color = image.pixelColor(x, y)
                    if (
                        color.alpha() > 0
                        and (color.red(), color.green(), color.blue())
                        == (0x34, 0xD3, 0x99)
                    ):
                        found = True
                        break
                if found:
                    break
            self.assertTrue(found, "el glifo de siguiente no está en esmeralda")
        finally:
            overlay.deleteLater()


class AudioOutputIconTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()

    def test_icon_is_headphones_without_arrow(self) -> None:
        svg = (
            PROJECT_ROOT / "assets" / "icons" / "player" / "audio_output.svg"
        ).read_text(encoding="utf-8")
        self.assertNotIn("M14 12h7", svg)
        self.assertIn("a8 8", svg)  # arco de auriculares
        icon = icons_mod.player_icon("audio_output")
        self.assertIsNotNone(icon)
        assert icon is not None
        self.assertFalse(icon.isNull())


if __name__ == "__main__":
    unittest.main()
