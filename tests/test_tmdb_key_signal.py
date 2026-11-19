"""Pruebas Fase 2D.2-c: señal tmdbKeyStateChanged y refresco inmediato de Ocio.

Todo ficticio: bóvedas, contraseñas y claves en directorios temporales,
Qt offscreen. Nunca se toca la bóveda real, la config real ni la red.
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

FAKE_PASSWORD = "ficticia-2d2c-maestra-harness"
FAKE_KEY = "tmdb-ficticia-2d2c-aaaa-harness"
FAKE_KEY_B = "tmdb-ficticia-2d2c-bbbb-harness"


def _sync_delete_window(window) -> None:
    """deleteLater + entrega determinista del DeferredDelete (Etapa 1)."""
    try:
        window.deleteLater()
    except RuntimeError:
        return
    try:
        from PySide6.QtCore import QCoreApplication, QEvent

        QCoreApplication.sendPostedEvents(
            window, QEvent.Type.DeferredDelete
        )
    except RuntimeError:
        pass

TEXT_ONLINE = "● TMDB online"
TEXT_LOCAL_LOCKED = "○ TMDB local · bóveda bloqueada"
TEXT_LOCAL_MISSING = "○ TMDB local · sin clave"


def _make_vault(tmp: str | Path):
    from core.vault_manager import VaultManager

    manager = VaultManager(str(Path(tmp) / "vault.enc"))
    manager.create(FAKE_PASSWORD)
    return manager


def _make_window(manager, store):
    from ui.main_window import MainWindow

    with (
        # Etapa 1: suprime el arranque diferido de VaultTab (el timer
        # ahora es hijo del tab; parchear singleShot ya no lo cubre).
        mock.patch(
            "ui.vault_tab.VaultTab._startup", lambda self: None
        ),
        mock.patch(
            "ui.main_window.MonitorThread.start", lambda self: None
        ),
        mock.patch(
            "ui.tasks_tab.TasksTab.start", lambda self: None
        ),
    ):
        return MainWindow(
            config={"close_to_tray": False, "window": {}},
            vault=manager,
            tmdb_store=store,
        )


class _ConfirmBox:
    """Mock de QMessageBox que acepta o cancela, conservando atributos."""

    def __init__(self, accept: bool):
        from PySide6.QtWidgets import QMessageBox as _RealBox

        self.accept = accept
        self._buttons: list[object] = []
        self.Icon = _RealBox.Icon
        self.ButtonRole = _RealBox.ButtonRole
        self.StandardButton = _RealBox.StandardButton
        self.critical = mock.MagicMock(return_value=None)
        self.warning = mock.MagicMock(return_value=None)
        self.information = mock.MagicMock(return_value=None)

    def __call__(self, *args, **kwargs):
        box = mock.MagicMock()
        box.addButton.side_effect = lambda *a, **k: self._new_button()
        box.clickedButton.side_effect = lambda: (
            self._buttons[0] if self.accept and self._buttons else object()
        )
        box.exec.return_value = 0
        return box

    def _new_button(self):
        sentinel = object()
        self._buttons.append(sentinel)
        return sentinel


class KeySignalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def tearDown(self) -> None:
        self._app.processEvents()

    def _window(self, tmp):
        from core.tmdb_key_store import TmdbKeyStore

        manager = _make_vault(tmp)
        store = TmdbKeyStore(manager)
        window = _make_window(manager, store)
        # Orden LIFO: shutdown -> borrado síncrono. shutdown primero
        # con el C++ vivo para detener hilos/reproductor (Etapa 1);
        # el borrado dirigido no deja widgets pendientes al salir.
        self.addCleanup(_sync_delete_window, window)
        self.addCleanup(window.shutdown)
        return window, manager, store

    def test_01_save_updates_ocio_immediately(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            window, _manager, _store = self._window(tmp)
            vault_tab, ocio = window.vault_tab, window.ocio_tab
            seen: list[bool] = []
            vault_tab.tmdbKeyStateChanged.connect(seen.append)
            self.assertEqual(ocio.tmdb_status_label.text(), TEXT_LOCAL_MISSING)
            with mock.patch.object(
                vault_tab, "_prompt_tmdb_key", return_value=FAKE_KEY
            ):
                vault_tab._on_tmdb_save()
            self.assertEqual(seen, [True])
            self.assertTrue(ocio._tmdb_online_available)
            self.assertEqual(ocio.tmdb_status_label.text(), TEXT_ONLINE)
            self.assertIn("disponibles", ocio.btn_posters.toolTip())

    def test_02_replace_updates_without_leak(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            window, _manager, store = self._window(tmp)
            store.set_key(FAKE_KEY)
            window.vault_tab.refresh_tmdb_status()
            window.ocio_tab.refresh_tmdb_state()
            seen: list[bool] = []
            window.vault_tab.tmdbKeyStateChanged.connect(seen.append)
            with (
                mock.patch(
                    "ui.vault_tab.QMessageBox", _ConfirmBox(accept=True)
                ),
                mock.patch.object(
                    window.vault_tab, "_prompt_tmdb_key", return_value=FAKE_KEY_B
                ),
            ):
                window.vault_tab._on_tmdb_save()
            self.assertEqual(seen, [True])
            self.assertEqual(store.get_key(), FAKE_KEY_B)
            self.assertTrue(window.ocio_tab._tmdb_online_available)
            for text in (
                window.ocio_tab.tmdb_status_label.text(),
                window.ocio_tab.tmdb_status_label.toolTip(),
                window.ocio_tab.btn_posters.toolTip(),
            ):
                self.assertNotIn(FAKE_KEY, text)
                self.assertNotIn(FAKE_KEY_B, text)

    def test_03_delete_returns_to_local(self) -> None:
        import urllib.request

        with tempfile.TemporaryDirectory() as tmp:
            window, _manager, store = self._window(tmp)
            store.set_key(FAKE_KEY)
            window.vault_tab.refresh_tmdb_status()
            window.ocio_tab.refresh_tmdb_state()
            self.assertTrue(window.ocio_tab._tmdb_online_available)
            seen: list[bool] = []
            window.vault_tab.tmdbKeyStateChanged.connect(seen.append)
            with mock.patch(
                "ui.vault_tab.QMessageBox", _ConfirmBox(accept=True)
            ):
                window.vault_tab._on_tmdb_delete()
            self.assertEqual(seen, [False])
            self.assertFalse(window.ocio_tab._tmdb_online_available)
            self.assertEqual(
                window.ocio_tab.tmdb_status_label.text(), TEXT_LOCAL_MISSING
            )
            self.assertFalse(store.has_key())
            with mock.patch.object(
                urllib.request, "urlopen",
                side_effect=AssertionError("no debe haber red"),
            ):
                ctx, status = window.ocio_tab._tmdb_context_or_none()
            self.assertIsNone(ctx)
            self.assertEqual(status, "missing")

    def test_04_cancel_never_emits(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            window, _manager, store = self._window(tmp)
            vault_tab, ocio = window.vault_tab, window.ocio_tab
            seen: list[bool] = []
            vault_tab.tmdbKeyStateChanged.connect(seen.append)
            before = ocio._tmdb_online_available
            with mock.patch.object(
                vault_tab, "_prompt_tmdb_key", return_value=None
            ):
                vault_tab._on_tmdb_save()
            vault_tab.btn_tmdb_retry.click()
            vault_tab.refresh_tmdb_status()
            store.set_key(FAKE_KEY)
            vault_tab.refresh_tmdb_status()
            ocio.refresh_tmdb_state()
            with (
                mock.patch(
                    "ui.vault_tab.QMessageBox", _ConfirmBox(accept=False)
                ),
                mock.patch.object(
                    vault_tab, "_prompt_tmdb_key",
                    side_effect=AssertionError("no debe pedirse clave"),
                ),
            ):
                vault_tab._on_tmdb_save()
            with mock.patch(
                "ui.vault_tab.QMessageBox", _ConfirmBox(accept=False)
            ):
                with mock.patch.object(
                    store, "delete_key",
                    side_effect=AssertionError("no debe eliminarse"),
                ):
                    vault_tab._on_tmdb_delete()
            self.assertEqual(seen, [])
            self.assertEqual(store.get_key(), FAKE_KEY)

    def test_05_fail_never_emits(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            window, _manager, store = self._window(tmp)
            vault_tab, ocio = window.vault_tab, window.ocio_tab
            seen: list[bool] = []
            vault_tab.tmdbKeyStateChanged.connect(seen.append)
            with (
                mock.patch(
                    "ui.vault_tab.QMessageBox", _ConfirmBox(accept=True)
                ),
                mock.patch.object(
                    vault_tab, "_prompt_tmdb_key", return_value=FAKE_KEY
                ),
                mock.patch.object(
                    store, "set_key", side_effect=OSError("disco ficticio")
                ),
            ):
                vault_tab._on_tmdb_save()
            self.assertEqual(seen, [])
            self.assertFalse(ocio._tmdb_online_available)
            store.set_key(FAKE_KEY)
            vault_tab.refresh_tmdb_status()
            ocio.refresh_tmdb_state()
            self.assertTrue(ocio._tmdb_online_available)
            with (
                mock.patch(
                    "ui.vault_tab.QMessageBox", _ConfirmBox(accept=True)
                ),
                mock.patch.object(
                    store, "delete_key", side_effect=OSError("permiso ficticio")
                ),
            ):
                vault_tab._on_tmdb_delete()
            self.assertEqual(seen, [])
            self.assertEqual(store.get_key(), FAKE_KEY)
            self.assertTrue(ocio._tmdb_online_available)

    def test_06_lock_keeps_local(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            window, _manager, _store = self._window(tmp)
            vault_tab, ocio = window.vault_tab, window.ocio_tab
            vault_seen: list[bool] = []
            vault_tab.vaultStateChanged.connect(vault_seen.append)
            with mock.patch.object(
                vault_tab, "_prompt_tmdb_key", return_value=FAKE_KEY
            ):
                vault_tab._on_tmdb_save()
            self.assertTrue(ocio._tmdb_online_available)
            vault_tab.lock_vault()
            self.assertIn(False, vault_seen)
            self.assertFalse(ocio._tmdb_online_available)
            self.assertEqual(ocio.tmdb_status_label.text(), TEXT_LOCAL_LOCKED)

    def test_07_unlock_updates_correctly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            window, manager, store = self._window(tmp)
            vault_tab, ocio = window.vault_tab, window.ocio_tab
            vault_tab.lock_vault()
            self.assertEqual(ocio.tmdb_status_label.text(), TEXT_LOCAL_LOCKED)
            manager.unlock(FAKE_PASSWORD)
            vault_tab._show_unlocked()
            self.assertEqual(ocio.tmdb_status_label.text(), TEXT_LOCAL_MISSING)
            self.assertFalse(ocio._tmdb_online_available)
            with mock.patch.object(
                vault_tab, "_prompt_tmdb_key", return_value=FAKE_KEY
            ):
                vault_tab._on_tmdb_save()
            vault_tab.lock_vault()
            manager.unlock(FAKE_PASSWORD)
            vault_tab._show_unlocked()
            self.assertEqual(ocio.tmdb_status_label.text(), TEXT_ONLINE)
            self.assertTrue(ocio._tmdb_online_available)
            self.assertTrue(store.has_key())

    def test_08_repeat_signal_is_idempotent(self) -> None:
        import urllib.request

        with tempfile.TemporaryDirectory() as tmp:
            window, _manager, store = self._window(tmp)
            vault_tab, ocio = window.vault_tab, window.ocio_tab
            store.set_key(FAKE_KEY)
            vault_tab.refresh_tmdb_status()
            ocio.refresh_tmdb_state()
            from PySide6.QtCore import Qt as _Qt

            calls: list[bool] = []
            vault_tab.tmdbKeyStateChanged.connect(calls.append)
            with (
                mock.patch(
                    "ui.vault_tab.QMessageBox",
                    side_effect=AssertionError("sin diálogos"),
                ),
                mock.patch.object(
                    urllib.request, "urlopen",
                    side_effect=AssertionError("no debe haber red"),
                ),
            ):
                ocio.on_tmdb_key_state_changed(True)
                ocio.on_tmdb_key_state_changed(True)
                ocio.on_tmdb_key_state_changed(True)
            self.assertEqual(ocio.tmdb_status_label.text(), TEXT_ONLINE)
            self.assertTrue(ocio._tmdb_online_available)
            self.assertIsNone(ocio._poster_thread)
            self.assertTrue(window.tmdb_workers.is_empty)
            vault_tab.tmdbKeyStateChanged.emit(True)
            self._app.processEvents()
            self.assertEqual(calls, [True])
            # Re-conexión del slot real con UniqueConnection: se descarta
            # por duplicada; un guardado dispara un solo refresco en Ocio.
            vault_tab.tmdbKeyStateChanged.connect(
                ocio.on_tmdb_key_state_changed,
                _Qt.ConnectionType.UniqueConnection,
            )
            refresh_calls: list[int] = []
            orig_refresh = ocio.refresh_tmdb_state

            def _counting() -> None:
                refresh_calls.append(1)
                orig_refresh()

            store.delete_key()
            vault_tab.refresh_tmdb_status()
            ocio.refresh_tmdb_state()
            with (
                mock.patch.object(
                    ocio, "refresh_tmdb_state", side_effect=_counting
                ),
                mock.patch.object(
                    vault_tab, "_prompt_tmdb_key", return_value=FAKE_KEY
                ),
            ):
                vault_tab._on_tmdb_save()
            self.assertEqual(refresh_calls, [1])
            self.assertEqual(ocio.tmdb_status_label.text(), TEXT_ONLINE)

    def test_09_ocio_never_calls_get_key(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            window, manager, store = self._window(tmp)
            store.set_key(FAKE_KEY)
            with (
                mock.patch.object(
                    store, "get_key",
                    side_effect=AssertionError("prohibido get_key"),
                ),
                mock.patch.object(
                    manager, "get_tmdb_api_key",
                    side_effect=AssertionError("prohibido get_tmdb_api_key"),
                ),
            ):
                window.ocio_tab.on_tmdb_key_state_changed(True)
                window.ocio_tab.refresh_tmdb_state()
                window.ocio_tab.on_vault_state_changed(True)
            self.assertTrue(window.ocio_tab._tmdb_online_available)

    def test_10_ocio_never_invalidates_store(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            window, manager, store = self._window(tmp)
            store.set_key(FAKE_KEY)
            gen_before = store.generation
            with (
                mock.patch.object(
                    store, "clear_memory",
                    side_effect=AssertionError("prohibido en Ocio"),
                ),
                mock.patch.object(
                    manager, "invalidate_app_generations",
                    side_effect=AssertionError("prohibido en Ocio"),
                ),
                mock.patch.object(
                    manager, "lock",
                    side_effect=AssertionError("prohibido en Ocio"),
                ),
            ):
                window.ocio_tab.on_tmdb_key_state_changed(True)
                window.ocio_tab.on_tmdb_key_state_changed(False)
                window.ocio_tab.refresh_tmdb_state()
            self.assertEqual(store.generation, gen_before)
            self.assertTrue(store.is_fresh(gen_before))
            self.assertEqual(store.get_key(), FAKE_KEY)

    def test_11_no_network_on_signal(self) -> None:
        import urllib.request

        with tempfile.TemporaryDirectory() as tmp:
            window, _manager, _store = self._window(tmp)
            vault_tab = window.vault_tab
            with mock.patch.object(
                urllib.request, "urlopen",
                side_effect=AssertionError("no debe haber red"),
            ):
                with mock.patch.object(
                    vault_tab, "_prompt_tmdb_key", return_value=FAKE_KEY
                ):
                    vault_tab._on_tmdb_save()
                vault_tab.tmdbKeyStateChanged.emit(True)
                self._app.processEvents()
                window.ocio_tab.on_tmdb_key_state_changed(True)
                window.ocio_tab.refresh_tmdb_state()
                with mock.patch(
                    "ui.vault_tab.QMessageBox", _ConfirmBox(accept=True)
                ):
                    vault_tab._on_tmdb_delete()

    def test_12_stale_operations_stay_protected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            window, _manager, store = self._window(tmp)
            vault_tab = window.vault_tab
            with mock.patch.object(
                vault_tab, "_prompt_tmdb_key", return_value=FAKE_KEY
            ):
                vault_tab._on_tmdb_save()
            snap = store.acquire_snapshot()
            gen = snap.generation
            self.assertTrue(store.is_fresh(gen))
            with mock.patch(
                "ui.vault_tab.QMessageBox", _ConfirmBox(accept=True)
            ):
                vault_tab._on_tmdb_delete()
            self.assertFalse(store.is_fresh(gen))
            self.assertFalse(window.ocio_tab._tmdb_online_available)

    def test_13_shared_identity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            window, manager, store = self._window(tmp)
            self.assertIs(window.vault_tab.vault, window.vault)
            self.assertIs(window.vault_tab._tmdb_store, window.tmdb_store)
            self.assertIs(window.ocio_tab._tmdb_store, window.tmdb_store)
            self.assertIs(window.tmdb_store.vault, window.vault)
            self.assertIs(window.tmdb_store, store)
            self.assertIs(window.vault, manager)

    def test_14_orderly_shutdown_still_works(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            window, _manager, store = self._window(tmp)
            store.set_key(FAKE_KEY)
            window.vault_tab.refresh_tmdb_status()
            window.ocio_tab.refresh_tmdb_state()
            with mock.patch.object(type(self._app), "quit") as quit_spy:
                window.request_quit()
                self._app.processEvents()
                quit_spy.assert_called()
            self.assertTrue(window.tmdb_workers.is_empty)


if __name__ == "__main__":
    unittest.main()
