"""Título del contenido en pantalla completa (OSD superior).

Cubre, sin datos reales ni medios personales:
- Formato puro ``format_fs_title``: película, serie, datos ausentes.
- Creación de ``TitleOverlay`` (top-level, misma familia de flags).
- Geometría superior centrada (``place_title``).
- Sincronización con el item y actualización al cambiar de contenido.
- Visibilidad acoplada a los controles (mismo temporizador, sin nuevos).
- Seguimiento de actividad sobre la OSD de título.
- Limpieza al salir de pantalla completa.
- Controles existentes intactos (delegan a los mismos slots).

Todo offscreen; sin red ni GUI real.
"""

from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import sys
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from ui import player_widget as pw  # noqa: E402
from ui.player_overlay import (  # noqa: E402
    HIDE_DELAY_MS,
    OSD_WINDOW_FLAGS,
    ControlOverlay,
    TitleOverlay,
)
from ui.player_widget import PlayerWidget, format_fs_title  # noqa: E402


def _app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _make_widget() -> PlayerWidget:
    _app()
    return PlayerWidget()


class FormatFsTitleTests(unittest.TestCase):
    def test_movie_shows_only_title(self) -> None:
        self.assertEqual(format_fs_title({"title": "Dune", "kind": "movie"}), "Dune")

    def test_series_shows_title_and_episode_label(self) -> None:
        item = {
            "title": "Show",
            "kind": "series",
            "episode_label": "S02E04 · El reencuentro",
        }
        self.assertEqual(format_fs_title(item), "Show · S02E04 · El reencuentro")

    def test_series_falls_back_to_subtitle(self) -> None:
        item = {"title": "Show", "kind": "series", "subtitle": "S01E02 · Piloto"}
        self.assertEqual(format_fs_title(item), "Show · S01E02 · Piloto")

    def test_missing_data_never_invents(self) -> None:
        self.assertEqual(format_fs_title({}), "Sin título")
        self.assertEqual(format_fs_title(None), "Sin título")
        self.assertEqual(format_fs_title({"title": "", "kind": "movie"}), "Sin título")
        self.assertEqual(
            format_fs_title({"title": "Show", "kind": "series"}), "Show"
        )
        self.assertEqual(
            format_fs_title(
                {"title": "Show", "kind": "series", "episode_label": ""}
            ),
            "Show",
        )

    def test_matches_embedded_view_format(self) -> None:
        # La vista embebida usa ``f"{title} · {subtitle}"`` (open_item).
        cases = [
            {"title": "Dune", "kind": "movie"},
            {"title": "Show", "kind": "series", "episode_label": "S01E01"},
            {
                "title": "Show",
                "kind": "series",
                "episode_label": "S02E04 · El reencuentro",
            },
        ]
        for item in cases:
            title = str(item.get("title") or "Sin título")
            subtitle = str(
                item.get("episode_label") or item.get("subtitle") or ""
            ).strip()
            embedded = f"{title} · {subtitle}" if subtitle else title
            self.assertEqual(format_fs_title(item), embedded)


class TitleOverlayCreationTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()

    def test_top_level_flags_match_control_overlay(self) -> None:
        title = TitleOverlay(None, top_level=True)
        osd = ControlOverlay(None, top_level=True)
        try:
            self.assertTrue(bool(title.windowFlags() & Qt.WindowType.Tool))
            self.assertTrue(
                bool(title.windowFlags() & Qt.WindowType.FramelessWindowHint)
            )
            self.assertTrue(
                bool(title.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
            )
            self.assertTrue(
                bool(
                    title.windowFlags()
                    & Qt.WindowType.WindowDoesNotAcceptFocus
                )
            )
            self.assertTrue(
                bool(title.windowFlags() & Qt.WindowType.X11BypassWindowManagerHint)
            )
            self.assertEqual(title.windowFlags(), osd.windowFlags())
            # Misma familia de flags aprobada para X11.
            self.assertEqual(title.windowFlags(), OSD_WINDOW_FLAGS)
        finally:
            title.deleteLater()
            osd.deleteLater()

    def test_set_title_single_line_with_full_text_available(self) -> None:
        title = TitleOverlay()
        try:
            title.set_title("Show · S02E04 · El reencuentro")
            self.assertEqual(
                title.title_text(), "Show · S02E04 · El reencuentro"
            )
            self.assertFalse(title.title_label.wordWrap())
            title.set_title("")
            self.assertEqual(title.title_text(), "Sin título")
        finally:
            title.deleteLater()

    def test_style_is_dark_readable(self) -> None:
        title = TitleOverlay()
        try:
            style = title.styleSheet()
            self.assertIn("rgba(8, 17, 28", style)
            self.assertIn("#f3f6fb", style)
            self.assertIn("16px", style)
            self.assertIn("700", style)
        finally:
            title.deleteLater()


class TitleGeometryTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()

    def test_place_title_top_centered(self) -> None:
        from ui.player_overlay import FullscreenWindow

        win = FullscreenWindow()
        title = TitleOverlay(None, top_level=True)
        try:
            win.title_overlay = title
            win.resize(1280, 720)
            win.show()
            _app().processEvents()
            win.place_title(title)
            title.setVisible(True)
            _app().processEvents()
            g = title.geometry()
            fg = win.geometry()
            # Arriba con el margen aprobado y centrada horizontalmente.
            self.assertEqual(g.y(), fg.y() + win.TITLE_MARGIN_TOP)
            self.assertEqual(g.height(), win.TITLE_HEIGHT)
            self.assertGreater(g.width(), 200)
            center_title = g.x() + g.width() / 2
            center_win = fg.x() + fg.width() / 2
            self.assertLess(abs(center_title - center_win), 5)
            # No invade la zona inferior de los controles.
            self.assertLess(
                g.y() + g.height(), fg.y() + fg.height() - 64 - 16
            )
        finally:
            title.deleteLater()
            win.deleteLater()


class TitleSyncTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()
        if not pw.has_multimedia():
            self.skipTest("Qt Multimedia unavailable")

    def test_enter_fullscreen_syncs_movie_title(self) -> None:
        widget = _make_widget()
        try:
            widget._item = {"title": "Dune", "kind": "movie", "path": "/x.mp4"}
            widget.toggle_fullscreen()
            self.assertEqual(widget._fs_title.title_text(), "Dune")
        finally:
            widget.shutdown()
            widget.deleteLater()

    def test_enter_fullscreen_syncs_series_title(self) -> None:
        widget = _make_widget()
        try:
            widget._item = {
                "title": "Show",
                "kind": "series",
                "path": "/s.mkv",
                "episode_label": "S02E04 · El reencuentro",
            }
            widget.toggle_fullscreen()
            self.assertEqual(
                widget._fs_title.title_text(), "Show · S02E04 · El reencuentro"
            )
        finally:
            widget.shutdown()
            widget.deleteLater()

    def test_title_updates_when_content_changes(self) -> None:
        widget = _make_widget()
        try:
            widget._item = {"title": "Dune", "kind": "movie", "path": "/a.mp4"}
            widget.toggle_fullscreen()
            self.assertEqual(widget._fs_title.title_text(), "Dune")
            # Cambio de contenido: la OSD refleja el nuevo elemento.
            widget._item = {
                "title": "Show",
                "kind": "series",
                "path": "/b.mkv",
                "episode_label": "S01E01",
            }
            widget._sync_fs_title()
            self.assertEqual(widget._fs_title.title_text(), "Show · S01E01")
        finally:
            widget.shutdown()
            widget.deleteLater()


class TitleVisibilityTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()
        if not pw.has_multimedia():
            self.skipTest("Qt Multimedia unavailable")

    def _enter(self) -> PlayerWidget:
        widget = _make_widget()
        widget.toggle_fullscreen()
        return widget

    def test_title_shows_and_hides_with_controls(self) -> None:
        widget = self._enter()
        try:
            self.assertTrue(widget._fs_overlay.isVisible())
            self.assertTrue(widget._fs_title.isVisible())
            widget._hide_fs_controls()
            self.assertFalse(widget._fs_overlay.isVisible())
            self.assertFalse(widget._fs_title.isVisible())
            widget._on_fs_activity()
            self.assertTrue(widget._fs_overlay.isVisible())
            self.assertTrue(widget._fs_title.isVisible())
        finally:
            widget.shutdown()
            widget.deleteLater()

    def test_existing_timer_unchanged_3s(self) -> None:
        widget = self._enter()
        try:
            self.assertTrue(widget._hide_timer.isSingleShot())
            self.assertEqual(widget._hide_timer.interval(), 3000)
            self.assertEqual(HIDE_DELAY_MS, 3000)
            widget._on_hide_timeout()
            self.assertFalse(widget._fs_overlay.isVisible())
            self.assertFalse(widget._fs_title.isVisible())
        finally:
            widget.shutdown()
            widget.deleteLater()

    def test_tracking_installed_on_title_osd(self) -> None:
        widget = self._enter()
        try:
            title = widget._fs_title
            self.assertTrue(bool(title.property("devhubFsTracked")))
            self.assertTrue(title.hasMouseTracking())
            for child in title.findChildren(QWidget):
                self.assertTrue(bool(child.property("devhubFsTracked")))
        finally:
            widget.shutdown()
            widget.deleteLater()

    def test_activity_over_title_shows_both(self) -> None:
        from PySide6.QtCore import QEvent, QPointF
        from PySide6.QtGui import QMouseEvent

        widget = self._enter()
        try:
            widget._hide_fs_controls()
            self.assertFalse(widget._fs_title.isVisible())
            ev = QMouseEvent(
                QEvent.Type.MouseMove,
                QPointF(640, 20),
                Qt.MouseButton.NoButton,
                Qt.MouseButton.NoButton,
                Qt.KeyboardModifier.NoModifier,
            )
            widget.eventFilter(widget._fs_title, ev)
            self.assertTrue(widget._fs_overlay.isVisible())
            self.assertTrue(widget._fs_title.isVisible())
        finally:
            widget.shutdown()
            widget.deleteLater()

    def test_exit_fullscreen_hides_title(self) -> None:
        widget = self._enter()
        try:
            title = widget._fs_title
            self.assertTrue(title.isVisible())
            widget.exit_fullscreen()
            self.assertFalse(title.isVisible())
            self.assertFalse(widget._is_fullscreen)
        finally:
            widget.shutdown()
            widget.deleteLater()

    def test_shutdown_destroys_title_no_orphan(self) -> None:
        widget = self._enter()
        try:
            title = widget._fs_title
            widget.shutdown()
            _app().processEvents()
            self.assertIsNone(widget._fs_title)
            self.assertFalse(title.isVisible())
        finally:
            widget.deleteLater()


class ExistingControlsIntactTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()
        if not pw.has_multimedia():
            self.skipTest("Qt Multimedia unavailable")

    def test_overlay_signals_still_wired(self) -> None:
        widget = _make_widget()
        try:
            widget.toggle_fullscreen()
            with mock.patch.object(widget, "toggle_play") as toggle:
                widget._fs_overlay.btn_play.click()
                self.assertTrue(toggle.called)
            with mock.patch.object(widget._player, "setPosition") as set_pos:
                widget._duration_ms = 120000
                widget._fs_overlay.seek_requested.emit(45000)
                self.assertTrue(set_pos.called)
        finally:
            widget.shutdown()
            widget.deleteLater()


if __name__ == "__main__":
    unittest.main()
