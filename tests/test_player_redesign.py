"""Tests del rediseno visual del reproductor (Fase 1, sin backend real).

- Helper de iconos: QIcon no nulo y fallback a texto sin QtSvg.
- ClickSeekSlider: conserva Range/Single/Page y emite una sola vez.
- btn_next_inline visible solo para series con siguiente conocido.
- Tokens de theme.py: acento unico, sin colores de estado antiguos.

Todo con QT_QPA_PLATFORM=offscreen; sin clips ni multimedia real.
"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from PySide6.QtCore import QEvent, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QMouseEvent  # noqa: E402
from PySide6.QtWidgets import QApplication, QSlider  # noqa: E402

from ui import icons as icons_mod  # noqa: E402
from ui.player_overlay import ControlOverlay  # noqa: E402
from ui.player_widget import PlayerWidget  # noqa: E402
from ui.seek_slider import ClickSeekSlider  # noqa: E402
from ui import theme as theme_mod  # noqa: E402

ICON_NAMES = [
    "play", "pause", "skip_back_20", "skip_fwd_20", "next", "volume",
    "volume_muted", "subtitles", "fullscreen", "fullscreen_exit",
    "folder", "back",
]


def _app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _click(widget, x: float, y: float = 14.0):
    press = QMouseEvent(
        QEvent.Type.MouseButtonPress, QPointF(x, y),
        Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    widget.mousePressEvent(press)
    release = QMouseEvent(
        QEvent.Type.MouseButtonRelease, QPointF(x, y),
        Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
    )
    widget.mouseReleaseEvent(release)


class IconHelperTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()

    def test_all_player_icons_render(self) -> None:
        for name in ICON_NAMES:
            with self.subTest(icon=name):
                icon = icons_mod.player_icon(name)
                self.assertIsNotNone(icon, name)
                assert icon is not None
                self.assertFalse(icon.isNull(), name)

    def test_missing_icon_returns_none(self) -> None:
        self.assertIsNone(icons_mod.player_icon("no_existe_zzz"))

    def test_fallback_without_qtsvg(self) -> None:
        with mock.patch.object(icons_mod, "_HAS_QTSVG", False), mock.patch.object(
            icons_mod, "QSvgRenderer", None
        ):
            self.assertIsNone(icons_mod.player_icon("play"))
            from PySide6.QtWidgets import QPushButton

            btn = QPushButton()
            try:
                self.assertFalse(icons_mod.set_button_icon(btn, "play"))
            finally:
                btn.deleteLater()


class ClickSeekSliderTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()

    def test_preserves_range_steps_and_signals(self) -> None:
        slider = ClickSeekSlider()
        try:
            slider.setRange(0, 0)
            slider.setSingleStep(1000)
            slider.setPageStep(10000)
            self.assertEqual((slider.minimum(), slider.maximum()), (0, 0))
            self.assertEqual(slider.singleStep(), 1000)
            self.assertEqual(slider.pageStep(), 10000)
            self.assertTrue(hasattr(slider.sliderMoved, "emit"))
            self.assertTrue(hasattr(slider.valueChanged, "emit"))
        finally:
            slider.deleteLater()

    def test_click_emits_slider_moved_once(self) -> None:
        slider = ClickSeekSlider()
        try:
            slider.setRange(0, 120000)
            slider.setSingleStep(1000)
            slider.setPageStep(10000)
            slider.resize(400, 28)
            slider.show()
            _app().processEvents()
            moved: list[int] = []
            slider.sliderMoved.connect(moved.append)
            _click(slider, 200.0)
            self.assertEqual(len(moved), 1)
            self.assertEqual(moved[0], slider.value())
            self.assertGreaterEqual(moved[0], 0)
            self.assertLessEqual(moved[0], 120000)
        finally:
            slider.deleteLater()

    def test_click_respects_range_bounds(self) -> None:
        slider = ClickSeekSlider()
        try:
            slider.setRange(0, 10000)
            slider.resize(400, 28)
            slider.show()
            _app().processEvents()
            moved: list[int] = []
            slider.sliderMoved.connect(moved.append)
            _click(slider, 399.0)
            self.assertTrue(moved)
            # El estilo descuenta el ancho del tirador: extremo ≈ máximo.
            self.assertGreaterEqual(slider.value(), 9900)
            self.assertLessEqual(slider.value(), 10000)
            # Rango vacío: sin emisión ni cambio.
            slider.setRange(0, 0)
            moved.clear()
            _click(slider, 200.0)
            self.assertEqual(moved, [])
        finally:
            slider.deleteLater()

    def test_volume_stays_plain_qslider(self) -> None:
        widget = PlayerWidget()
        try:
            self.assertIsInstance(widget.seek_slider, ClickSeekSlider)
            self.assertIsInstance(widget.volume_slider, QSlider)
            self.assertNotIsInstance(widget.volume_slider, ClickSeekSlider)
            overlay = ControlOverlay()
            try:
                self.assertIsInstance(overlay.seek_slider, ClickSeekSlider)
                self.assertIsInstance(overlay.volume_slider, QSlider)
            finally:
                overlay.deleteLater()
        finally:
            widget.deleteLater()


class SeriesNextButtonTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()

    def test_next_visible_only_for_series_with_next(self) -> None:
        cases = [
            ({"kind": "series", "title": "S"}, {"path": "/tmp/e02.mp4"}, True),
            ({"kind": "movie", "title": "P"}, {"path": "/tmp/e02.mp4"}, False),
            ({"kind": "series", "title": "S"}, None, False),
        ]
        for item, nxt, expected in cases:
            with self.subTest(item=item, expected=expected):
                widget = PlayerWidget()
                try:
                    widget._item = dict(item)
                    widget._next_item = dict(nxt) if nxt else None
                    widget._refresh_series_buttons()
                    widget.show()
                    _app().processEvents()
                    self.assertEqual(widget.btn_next_inline.isVisible(), expected)
                finally:
                    widget.deleteLater()


class PlayerThemeTokenTests(unittest.TestCase):
    OLD_COLORS = [
        "#16a34a", "#22c55e",  # verde play
        "#d97706", "#f59e0b",  # ámbar pausa
        "#dc2626", "#ef4444",  # rojo stop
        "#7c3aed", "#8b5cf6",  # morado siguiente
        "#2563eb", "#3b82f6",  # azul fullscreen
        "#0e7490", "#0891b2",  # cian saltos
        "#e50914", "#f6121d",  # rojo Netflix seek
    ]

    def test_player_qss_uses_single_accent(self) -> None:
        qss = "\n".join(
            [
                theme_mod.player_icon_button_qss(),
                theme_mod.player_play_button_qss(),
                theme_mod.player_solid_button_qss(),
                theme_mod.player_slider_qss(),
                theme_mod.player_volume_slider_qss(),
            ]
        ).lower()
        self.assertIn(theme_mod.ACCENT.lower(), qss)
        for old in self.OLD_COLORS:
            self.assertNotIn(old, qss, f"color antiguo aún presente: {old}")


if __name__ == "__main__":
    unittest.main()
