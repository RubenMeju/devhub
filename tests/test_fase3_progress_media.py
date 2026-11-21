"""Tests Fase 3: persistencia pasiva, gestión del progreso, pistas y consumo.

- Cambiar de pestaña / minimizar guarda sin detener ni destruir.
- Detener conserva el registro; solo acciones explícitas reinician.
- ``mark_watched(0, None)`` nunca destruye el progreso (R2 ampliado).
- Tarjetas: «Reiniciar» (con confirmación) y «Visto» (solo con duración).
- Pistas audio/subs: «No disponible» sin backend ni pistas; sin inventos.
- Consumo: estados claros por kind, ventanas ausentes como No disponible.

Datos sintéticos, bóvedas/historiales temporales, Qt offscreen. Sin red,
sin datos reales.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from PySide6.QtWidgets import QApplication  # noqa: E402

from core.media_manager import MediaManager  # noqa: E402
from ui import ocio_tab as ocio_mod  # noqa: E402


def _app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _make_manager(tmp: str) -> MediaManager:
    return MediaManager(history_path=str(Path(tmp) / "media_history.json"))


def _make_ocio_light(manager: MediaManager):
    """OcioTab sin construir widgets (patrón de test_continue_watching)."""
    tab = ocio_mod.OcioTab.__new__(ocio_mod.OcioTab)
    tab._media_manager = manager
    tab._restart_paths = set()
    tab._load_history = mock.Mock()
    tab._refresh_home = mock.Mock()
    tab._active_series_dialog = None
    tab._watched_paths = mock.Mock(return_value=set())
    tab._player_item = None
    return tab


class ZeroSaveRegressionTests(unittest.TestCase):
    def test_mark_watched_zero_none_preserves_progress(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_manager(tmp)
            manager.mark_watched(
                path="/ficticia/peli.mkv", title="Peli", kind="movie",
                progress_ms=5000, duration_ms=10000,
            )
            manager.mark_watched(
                path="/ficticia/peli.mkv", title="Peli", kind="movie",
                progress_ms=0, duration_ms=None,
            )
            records = manager.get_history(limit=10)
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0]["progress_ms"], 5000)
            self.assertEqual(records[0]["duration_ms"], 10000)

    def test_stop_signal_does_not_delete_record(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_manager(tmp)
            manager.mark_watched(
                path="/ficticia/serie.mkv", title="Serie", kind="series",
                progress_ms=3000, duration_ms=20000,
                subtitle="S01E02 · Ep",
            )
            tab = _make_ocio_light(manager)
            tab._on_player_stopped({"path": "/ficticia/serie.mkv"})
            records = manager.get_history(limit=10)
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0]["progress_ms"], 3000)
            # El reinicio queda pendiente solo como flag de reanudación.
            self.assertIn("/ficticia/serie.mkv", tab._restart_paths)


class HistoryActionTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()

    def _seed(self, manager: MediaManager) -> None:
        manager.mark_watched(
            path="/ficticia/peli.mkv", title="Peli", kind="movie",
            progress_ms=4000, duration_ms=10000, year=2024,
        )

    def test_restart_yes_deletes_entry(self) -> None:
        from PySide6.QtWidgets import QMessageBox

        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_manager(tmp)
            self._seed(manager)
            tab = _make_ocio_light(manager)
            tab._restart_paths.add("/ficticia/peli.mkv")
            with mock.patch.object(
                ocio_mod.QMessageBox, "question",
                return_value=QMessageBox.StandardButton.Yes,
            ):
                tab._on_history_restart({"path": "/ficticia/peli.mkv"})
            self.assertEqual(manager.get_history(limit=10), [])
            self.assertNotIn("/ficticia/peli.mkv", tab._restart_paths)

    def test_restart_no_keeps_entry(self) -> None:
        from PySide6.QtWidgets import QMessageBox

        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_manager(tmp)
            self._seed(manager)
            tab = _make_ocio_light(manager)
            with mock.patch.object(
                ocio_mod.QMessageBox, "question",
                return_value=QMessageBox.StandardButton.No,
            ):
                tab._on_history_restart({"path": "/ficticia/peli.mkv"})
            self.assertEqual(len(manager.get_history(limit=10)), 1)

    def test_mark_seen_sets_full_duration(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_manager(tmp)
            self._seed(manager)
            tab = _make_ocio_light(manager)
            tab._on_history_mark_seen(
                {"path": "/ficticia/peli.mkv", "title": "Peli",
                 "kind": "movie", "year": 2024}
            )
            records = manager.get_history(limit=10)
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0]["progress_ms"], 10000)
            self.assertEqual(records[0]["duration_ms"], 10000)

    def test_mark_seen_without_duration_changes_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_manager(tmp)
            manager.mark_watched(
                path="/ficticia/sin-dur.mkv", title="Nodur", kind="movie",
                progress_ms=100, duration_ms=None,
            )
            tab = _make_ocio_light(manager)
            with mock.patch.object(
                ocio_mod.QMessageBox, "information"
            ) as info:
                tab._on_history_mark_seen({"path": "/ficticia/sin-dur.mkv"})
            info.assert_called_once()
            records = manager.get_history(limit=10)
            self.assertEqual(records[0]["progress_ms"], 100)


class HistoryCardActionTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()

    def tearDown(self) -> None:
        from ui import history_card as hc

        hc._PIXMAP_CACHE.clear()

    def _card(self, state: str):
        from ui.history_card import HistoryCard

        display = {
            "item": {"path": f"/{state}.mkv", "kind": "movie",
                     "title": "T", "progress_ms": 10,
                     "duration_ms": 100, "watched_at": "2026-01-01T00:00:00"},
            "title": "T",
            "kind": "movie",
            "progress": {"state": state, "label": state, "percent": 10},
        }
        card = HistoryCard(display)
        self.addCleanup(card.deleteLater)
        return card

    def _buttons(self, card) -> dict[str, object]:
        from PySide6.QtWidgets import QPushButton

        return {b.text(): b for b in card.findChildren(QPushButton)}

    def test_in_progress_card_offers_restart_and_seen(self) -> None:
        card = self._card("en_progreso")
        buttons = self._buttons(card)
        self.assertIn("▶ Continuar viendo", buttons)
        self.assertIn("↺ Reiniciar", buttons)
        self.assertIn("✓ Visto", buttons)
        seen, restarted = [], []
        card.mark_seen_requested.connect(lambda d: seen.append(d))
        card.restart_requested.connect(lambda d: restarted.append(d))
        buttons["✓ Visto"].click()
        buttons["↺ Reiniciar"].click()
        self.assertEqual(len(seen), 1)
        self.assertEqual(len(restarted), 1)
        self.assertEqual(seen[0]["path"], "/en_progreso.mkv")

    def test_seen_card_hides_mark_seen(self) -> None:
        card = self._card("vista")
        buttons = self._buttons(card)
        self.assertIn("↺ Reiniciar", buttons)
        self.assertNotIn("✓ Visto", buttons)

    def test_list_widget_reemits(self) -> None:
        from ui.history_card import HistoryListWidget

        view = HistoryListWidget()
        self.addCleanup(view.deleteLater)
        restarted, seen = [], []
        view.restart_requested.connect(lambda d: restarted.append(d))
        view.mark_seen_requested.connect(lambda d: seen.append(d))
        view.set_items([{
            "item": {"path": "/x.mkv", "kind": "movie", "title": "T",
                     "progress_ms": 5, "duration_ms": 100,
                     "watched_at": "2026-01-01T00:00:00"},
            "title": "T", "kind": "movie",
            "progress": {"state": "en_progreso", "label": "x", "percent": 5},
        }])
        _app().processEvents()
        card = view._cards[0]
        buttons = {b.text(): b for b in card.findChildren(
            __import__("PySide6.QtWidgets", fromlist=["QPushButton"]).QPushButton)}
        buttons["↺ Reiniciar"].click()
        buttons["✓ Visto"].click()
        self.assertEqual(len(restarted), 1)
        self.assertEqual(len(seen), 1)


class PlayerPassiveSaveTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()

    def tearDown(self) -> None:
        _app().processEvents()

    def test_save_without_item_is_silent_noop(self) -> None:
        from ui.player_widget import PlayerWidget

        player = PlayerWidget()
        self.addCleanup(player.deleteLater)
        player.save_progress_now()  # no item: no-op, no raise
        self.assertIsNone(player._item)

    def test_save_keeps_session_and_does_not_stop(self) -> None:
        from ui.player_widget import PlayerWidget

        player = PlayerWidget()
        self.addCleanup(player.deleteLater)
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "clip.mkv"
            target.write_bytes(b"\x00" * 64)
            player._item = {"path": str(target), "title": "Clip",
                            "kind": "movie"}
            player._position_ms = 1234
            saved = []
            player.save_progress.connect(lambda payload: saved.append(payload))
            was_stopping = bool(player._stopping)
            player.save_progress_now()
            self.assertTrue(saved)
            self.assertEqual(saved[0]["progress_ms"], 1234)
            # Sesión intacta y sin detener.
            self.assertIsNotNone(player._item)
            self.assertEqual(player._stopping, was_stopping)

    def test_track_combos_unavailable_without_backend_data(self) -> None:
        from PySide6.QtCore import Qt

        from ui.player_widget import PlayerWidget

        player = PlayerWidget()
        self.addCleanup(player.deleteLater)
        # Sin selectores visibles: el menú contextual es la única vía.
        self.assertFalse(hasattr(player, "audio_combo"))
        self.assertFalse(hasattr(player, "subs_combo"))
        self.assertEqual(
            player.video_container.contextMenuPolicy(),
            Qt.ContextMenuPolicy.CustomContextMenu,
        )
        audio, subs, active_audio, active_subs = player._current_track_data()
        self.assertEqual((audio, subs, active_audio, active_subs), ([], [], None, None))
        player._refresh_track_combos()  # sin medio: caché vacía, no rompe
        _app().processEvents()
        menu = player._build_track_menu()
        try:
            audios = subs_menu = None
            for action in menu.actions():
                sub = action.menu()
                if action.text() == "Audio":
                    audios = action
                elif action.text() == "Subtítulos":
                    subs_menu = sub
            self.assertIsNotNone(audios)
            assert audios is not None
            self.assertFalse(audios.isEnabled())
            self.assertIsNotNone(subs_menu)
            assert subs_menu is not None
            texts = [
                a.text() for a in subs_menu.actions() if not a.isSeparator()
            ]
            self.assertEqual(texts, ["Desactivados"])
        finally:
            menu.deleteLater()

    def test_track_label_never_invents(self) -> None:
        from ui.player_widget import PlayerWidget

        self.assertEqual(
            PlayerWidget._track_label(object(), 0, "audio"), "Audio 1")
        self.assertEqual(
            PlayerWidget._track_label(object(), 2, "subs"), "Subtítulo 3")
        labelled = SimpleNamespace(label="Español (AC3)")
        self.assertEqual(
            PlayerWidget._track_label(labelled, 0, "audio"),
            "Español (AC3)")

    def test_ocio_passive_save_delegates_without_stopping(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_manager(tmp)
            tab = _make_ocio_light(manager)
            player = mock.Mock()
            player._item = {"path": "/ficticia/a.mkv"}
            tab._player_widget = player
            tab.save_player_progress()
            player.save_progress_now.assert_called_once_with()
            # Nunca detiene ni destruye.
            self.assertFalse(
                getattr(player.stop_and_save, "called", False))
            player.stop_and_save.assert_not_called()

    def test_ocio_passive_save_without_player_is_noop(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_manager(tmp)
            tab = _make_ocio_light(manager)
            tab._player_widget = None
            tab.save_player_progress()  # no raise


class UsageClarityTests(unittest.TestCase):
    def test_error_texts_cover_every_kind(self) -> None:
        from ui.opencode_tab import OpencodeTab

        for kind in ("no_credential", "auth", "forbidden", "network",
                     "server", "format", "mystery"):
            text = OpencodeTab._usage_error_text((kind, "detalle"))
            self.assertTrue(isinstance(text, str) and text.strip(), kind)

    def test_no_credential_mentions_no_query(self) -> None:
        from ui.opencode_tab import OpencodeTab

        text = OpencodeTab._usage_error_text(("no_credential", "x"))
        self.assertIn("no se realizó ninguna consulta", text)

    def test_meter_none_means_unavailable(self) -> None:
        _app()
        from ui.tasks_components import UsageMeter

        meter = UsageMeter("Mensual", hero=True)
        self.addCleanup(meter.deleteLater)
        meter.set_values(None)
        combined = (meter.value_label.text()
                    + meter.reset_label.text()
                    + meter.name_label.text())
        self.assertNotIn("None", combined)
        self.assertIn("No disponible", combined)


class MainWindowPassiveSaveTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()

    def _make_window(self):
        from core.vault_manager import VaultManager
        from ui.main_window import MainWindow

        patches = [
            mock.patch("ui.main_window.MonitorThread.start",
                       lambda self: None),
            mock.patch("ui.tasks_tab.TasksTab.start", lambda self: None),
        ]
        for p in patches:
            p.start()
        tmp = tempfile.mkdtemp(prefix="devhub-fase3-")
        vault = VaultManager(str(Path(tmp) / "vault.enc"))
        vault.create("fase3-ficticia-xyz")
        window = MainWindow(config={"close_to_tray": False, "window": {}},
                            vault=vault)
        return window, patches

    def _teardown(self, window, patches) -> None:
        try:
            window.shutdown()
        except Exception:
            pass
        try:
            window.deleteLater()
        except Exception:
            pass
        _app().processEvents()
        for p in patches:
            try:
                p.stop()
            except Exception:
                pass
        _app().processEvents()

    def test_leaving_ocio_saves_passively(self) -> None:
        window, patches = self._make_window()
        try:
            with mock.patch.object(
                window.ocio_tab, "save_player_progress"
            ) as save:
                window.tabs.setCurrentWidget(window.ocio_tab)
                _app().processEvents()
                window.tabs.setCurrentWidget(window.dashboard_tab)
                _app().processEvents()
            save.assert_called()
        finally:
            self._teardown(window, patches)


if __name__ == "__main__":
    unittest.main()
