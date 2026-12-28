"""Tests del PlayerWidget perezoso: no se construye al arrancar Ocio.

Motivo (medido): construir PlayerWidget costaba ~230 ms de cada
arranque aunque no se reprodujera nada. Ahora se crea en el primer
play vía `_ensure_player_widget()`; hasta entonces es `None` y todos
los usos (guardar progreso, ocultar, limpiar al cerrar) lo toleran.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class LazyPlayerWidgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def _make_tab(self, tmp: str):
        from ui.ocio_tab import OcioTab

        config = {
            "media": {
                "movies_folder": "",
                "series_folder": "",
                "scan_on_startup": False,
            }
        }
        tab = OcioTab(config=config)
        from core.media_manager import MediaManager

        # Aislar el historial: el manager por defecto apunta al real.
        tab._media_manager = MediaManager(str(Path(tmp) / "history.json"))
        return tab

    def _teardown(self, tab) -> None:
        from helpers import teardown_player_widget

        try:
            tab.cleanup()
        except Exception:
            pass
        player = getattr(tab, "_player_widget", None)
        if player is not None:
            teardown_player_widget(player)
        try:
            tab.deleteLater()
        except Exception:
            pass
        self._app.processEvents()

    def test_player_not_constructed_at_startup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            try:
                self.assertIsNone(tab._player_widget)
            finally:
                self._teardown(tab)

    def test_save_progress_without_player_is_noop(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            try:
                tab.save_player_progress()  # sin player: no lanza ni construye
                self.assertIsNone(tab._player_widget)
            finally:
                self._teardown(tab)

    def test_ensure_builds_once_and_installs_in_page(self) -> None:
        from ui.player_helpers import has_multimedia
        from ui.player_widget import PlayerWidget

        if not has_multimedia():
            self.skipTest("Qt Multimedia unavailable")
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            try:
                first = tab._ensure_player_widget()
                self.assertIsInstance(first, PlayerWidget)
                self.assertIs(first.parent(), tab.player_page)
                layout = tab.player_page.layout()
                self.assertIsNotNone(layout)
                # Layout: reproductor (0) + barra de transporte musical
                # Now Playing (1, siempre construida, oculta sin música).
                self.assertIs(layout.itemAt(0).widget(), first)
                transport = getattr(tab, "_music_transport", None)
                expected = 2 if transport is not None else 1
                self.assertEqual(layout.count(), expected)
                if transport is not None:
                    self.assertIs(layout.itemAt(1).widget(), transport)
                # Segunda llamada: misma instancia, sin duplicar en layout.
                second = tab._ensure_player_widget()
                self.assertIs(second, first)
                self.assertEqual(layout.count(), expected)
            finally:
                self._teardown(tab)

    def test_ensure_respects_injected_widget(self) -> None:
        from ui.player_helpers import has_multimedia
        from ui.player_widget import PlayerWidget

        if not has_multimedia():
            self.skipTest("Qt Multimedia unavailable")
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            injected = PlayerWidget()
            try:
                tab._player_widget = injected
                self.assertIs(tab._ensure_player_widget(), injected)
            finally:
                from helpers import teardown_player_widget

                teardown_player_widget(injected)
                tab._player_widget = None
                self._teardown(tab)

    def test_open_in_player_builds_signals_and_switches_page(self) -> None:
        from ui.player_helpers import has_multimedia

        if not has_multimedia():
            self.skipTest("Qt Multimedia unavailable")
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            try:
                clip = Path(tmp) / "clip.mp4"
                clip.write_bytes(b"fake-video")
                item = {"path": str(clip), "title": "Clip", "kind": "movie"}
                # Backend simulado: no se decodifica nada, solo se prueba
                # el flujo de apertura/construcción de OcioTab.
                with mock.patch(
                    "ui.player_widget.PlayerWidget.open_item",
                    return_value=True,
                ) as mock_open:
                    handled = tab._open_in_player(dict(item))
                self.assertTrue(handled)
                mock_open.assert_called_once()
                self.assertIsNotNone(tab._player_widget)
                self.assertEqual(tab._player_item["title"], "Clip")
                self.assertIs(
                    tab.view_stack.currentWidget(), tab.player_page
                )
                # Señales cableadas: `back_requested` vuelve a la biblioteca.
                tab._player_widget.back_requested.emit()
                self._app.processEvents()
                self.assertIs(
                    tab.view_stack.currentWidget(), tab.library_page
                )
            finally:
                self._teardown(tab)

    def test_cleanup_without_player_never_constructs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            tab.cleanup()  # no debe lanzar ni construir el player
            self.assertIsNone(tab._player_widget)
            self._teardown(tab)


if __name__ == "__main__":
    unittest.main()
