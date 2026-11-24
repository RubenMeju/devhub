"""Ancho y alineación de la tarjeta en embebido + play compacto (offscreen)."""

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

from ui.next_episode_card import CARD_MAX_W, NextEpisodeCard  # noqa: E402
from ui.player_widget import PlayerWidget  # noqa: E402


def _app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _series_widget(width: int) -> PlayerWidget:
    widget = PlayerWidget()
    widget.resize(width, 700)
    widget.set_autoplay_enabled(True)
    widget._item = {"path": "/tmp/a.mp4", "title": "Show", "kind": "series"}
    widget._next_item = {
        "path": "/tmp/b.mp4", "title": "Show", "kind": "series",
        "show": "Show", "season": 8, "episode": 4, "episode_title": "T",
        "poster": None,
    }
    widget._duration_ms = 100000
    widget._fill_next_cards()
    widget.show()
    widget._position_ms = 70000  # quedan 30 s: sugerencia
    widget._update_next_state()
    _app().processEvents()
    return widget


def _teardown(widget: PlayerWidget) -> None:
    try:
        widget.shutdown()
    except Exception:
        pass
    try:
        widget.deleteLater()
    except Exception:
        pass
    _app().processEvents()


class CardWidthTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()

    def tearDown(self) -> None:
        _app().processEvents()

    def test_wide_window_card_capped_and_right_aligned(self) -> None:
        widget = _series_widget(1200)
        try:
            card = widget._next_card
            self.assertEqual(card.state(), "suggestion")
            self.assertTrue(card.isVisible())
            self.assertEqual(card.maximumWidth(), CARD_MAX_W)
            self.assertLessEqual(card.width(), CARD_MAX_W)
            # Borde derecho pegado al borde de la fila (márgenes del layout = 0).
            self.assertLessEqual(widget.width() - (card.x() + card.width()), 4)
            # No ocupa todo el ancho: deja hueco libre a la izquierda.
            self.assertGreater(card.x(), 100)
        finally:
            _teardown(widget)

    def test_narrow_window_does_not_overflow(self) -> None:
        # El reproductor impone ~586 px de mínimo; la tarjeta sola en un
        # contenedor de 360 px (ventana estrecha) no debe desbordar.
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QVBoxLayout, QWidget

        from ui.next_episode_card import NextEpisodeCard

        host = QWidget()
        host.resize(360, 200)
        layout = QVBoxLayout(host)
        layout.setContentsMargins(0, 0, 0, 0)
        card = NextEpisodeCard(parent=host)
        card.set_next("Show", 8, 4, "Episodio", None)
        card.set_compact(True)
        layout.addWidget(card, 0, Qt.AlignmentFlag.AlignRight)
        host.show()
        card.show_suggestion()
        _app().processEvents()
        try:
            self.assertLessEqual(card.width(), 360)
            self.assertGreaterEqual(card.x(), 0)
            self.assertLessEqual(card.x() + card.width(), 360)
        finally:
            host.deleteLater()
            _app().processEvents()

    def test_countdown_keeps_width_budget(self) -> None:
        import ui.player_widget as pw

        if not pw.has_multimedia():
            self.skipTest("Qt Multimedia unavailable")
        widget = _series_widget(1200)
        try:
            from PySide6.QtMultimedia import QMediaPlayer as _P

            widget._on_media_status(_P.MediaStatus.EndOfMedia)
            _app().processEvents()
            card = widget._next_card
            self.assertEqual(card.state(), "countdown")
            self.assertLessEqual(card.width(), CARD_MAX_W)
        finally:
            _teardown(widget)


class CompactPlayTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()

    def tearDown(self) -> None:
        _app().processEvents()

    def test_compact_has_visible_play_control(self) -> None:
        card = NextEpisodeCard()
        try:
            fired: list = []
            card.play_requested.connect(lambda: fired.append(True))
            card.set_next("Show", 8, 4, "Episodio", None)
            card.set_compact(True)
            card.show_suggestion()
            _app().processEvents()
            self.assertFalse(card.thumb_frame.isVisibleTo(card))
            self.assertTrue(card.btn_play_compact.isVisibleTo(card))
            card.btn_play_compact.click()
            self.assertEqual(len(fired), 1)
        finally:
            card.deleteLater()

    def test_non_compact_hides_compact_play(self) -> None:
        card = NextEpisodeCard()
        try:
            card.set_next("Show", 8, 4, "Episodio", None)
            card.set_compact(False)
            card.show_suggestion()
            _app().processEvents()
            self.assertFalse(card.btn_play_compact.isVisibleTo(card))
            self.assertTrue(card.thumb_frame.isVisibleTo(card))
        finally:
            card.deleteLater()


if __name__ == "__main__":
    unittest.main()
