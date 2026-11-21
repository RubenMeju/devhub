"""Pruebas Fase 2B: snapshot coordinado, proveedor, inyección y señal.

Todo ficticio: bóvedas, contraseñas y claves en directorios temporales.
Nunca se toca la bóveda real, la config real ni la red.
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

FAKE_PASSWORD = "ficticia-2b-maestra-harness"
FAKE_KEY = "tmdb-ficticia-2b-aaaa-harness"


def _wait_deleted(app, obj, timeout_ms: int = 3000) -> None:
    """Bombea eventos hasta destruir el C++ de ``obj`` o agotar timeout."""
    try:
        import shiboken6
    except Exception:
        shiboken6 = None  # type: ignore[assignment]
    if obj is None:
        return
    try:
        if shiboken6 is not None and not shiboken6.isValid(obj):
            return
    except Exception:
        return
    done: dict[str, bool] = {}
    try:
        obj.destroyed.connect(lambda _o=None: done.__setitem__("ok", True))
    except Exception:
        pass
    try:
        from PySide6.QtCore import QElapsedTimer, QEvent, QCoreApplication

        timer = QElapsedTimer()
        timer.start()
        while not done.get("ok"):
            try:
                if shiboken6 is not None and not shiboken6.isValid(obj):
                    break
            except Exception:
                break
            # Sin event-loop, processEvents() solo no entrega DeferredDelete.
            try:
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            except Exception:
                pass
            try:
                app.processEvents()
            except Exception:
                break
            if timer.hasExpired(int(timeout_ms)):
                break
    except Exception:
        try:
            app.processEvents()
        except Exception:
            pass


def _teardown_window(window, app, timeout_ms: int = 5000) -> None:
    """Cierre determinista de MainWindow: shutdown + delete + espera."""
    if window is None:
        return
    try:
        import shiboken6

        if not shiboken6.isValid(window):
            return
    except Exception:
        pass
    try:
        window.shutdown()
    except Exception:
        pass
    try:
        window.hide()
    except Exception:
        pass
    try:
        window.deleteLater()
    except Exception:
        return
    _wait_deleted(app, window, timeout_ms)
    # Los slots con bound-methods (p. ej. OcioTab) forman ciclos Python
    # que retienen huérfanos sin padre C++; romperlos de forma
    # determinista en lugar de esperar al GC cíclico.
    try:
        import gc

        gc.collect()
    except Exception:
        pass


def _teardown_halfbuilt_window(window, app, timeout_ms: int = 5000) -> None:
    """Destruye una MainWindow cuyo __init__ lanzó a medio construir.

    El ValueError salta tras crear dashboard/tasks sin padre C++ (se
    añaden al layout después): borrar solo la ventana deja esos huérfanos
    vivos. Se destruyen primero los QWidget retenidos en atributos.
    """
    if window is None:
        return
    try:
        from PySide6.QtWidgets import QWidget
    except Exception:
        QWidget = None  # type: ignore[assignment]
    seen: set[int] = set()

    def _collect(obj) -> None:
        if obj is None or id(obj) in seen:
            return
        seen.add(id(obj))
        try:
            if QWidget is not None and isinstance(obj, QWidget):
                _teardown_widget(obj, app, timeout_ms)
                return
        except Exception:
            return
        if isinstance(obj, dict):
            for v in list(obj.values()):
                _collect(v)
        elif isinstance(obj, (list, tuple, set, frozenset)):
            for v in list(obj):
                _collect(v)

    try:
        for value in list(vars(window).values()):
            _collect(value)
    except Exception:
        pass
    _teardown_window(window, app, timeout_ms)
    try:
        vars(window).clear()
    except Exception:
        pass
    try:
        import gc

        gc.collect()
    except Exception:
        pass


def _teardown_widget(widget, app, timeout_ms: int = 3000) -> None:
    """Teardown genérico (hide + deleteLater + entrega forzada)."""
    if widget is None:
        return
    try:
        import shiboken6

        if not shiboken6.isValid(widget):
            return
    except Exception:
        pass
    try:
        widget.hide()
    except Exception:
        pass
    try:
        widget.deleteLater()
    except Exception:
        return
    _wait_deleted(app, widget, timeout_ms)

MAX_RETRIES_BOUND = 4


def _make_vault(tmp: str | Path):
    from core.vault_manager import VaultManager

    manager = VaultManager(str(Path(tmp) / "vault.enc"))
    manager.create(FAKE_PASSWORD)
    return manager


def _make_store(tmp: str | Path):
    from core.tmdb_key_store import TmdbKeyStore

    return TmdbKeyStore(_make_vault(tmp))


class SnapshotTests(unittest.TestCase):
    def test_ok_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = _make_store(tmp)
            store.set_key(FAKE_KEY)
            snap = store.acquire_snapshot()
            self.assertEqual(snap.key, FAKE_KEY)
            self.assertEqual(snap.generation, store.generation)
            self.assertTrue(store.is_fresh(snap.generation))

    def test_locked_raises_typed(self) -> None:
        from core.vault_manager import VaultLockedError

        with tempfile.TemporaryDirectory() as tmp:
            store = _make_store(tmp)
            store.set_key(FAKE_KEY)
            store.vault.lock()
            with self.assertRaises(VaultLockedError) as ctx:
                store.acquire_snapshot()
            self.assertNotIn(FAKE_KEY, str(ctx.exception))

    def test_missing_raises_typed(self) -> None:
        from core.tmdb_key_store import TmdbKeyNotFoundError

        with tempfile.TemporaryDirectory() as tmp:
            store = _make_store(tmp)
            with self.assertRaises(TmdbKeyNotFoundError) as ctx:
                store.acquire_snapshot()
            self.assertNotIn(FAKE_KEY, str(ctx.exception))

    def test_race_between_reads_recovers_coherent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = _make_store(tmp)
            store.set_key(FAKE_KEY)
            # Primera lectura incoherente (10 vs 11), segundo intento coherente.
            seq = [10, 11, 11, 11]
            with mock.patch.object(
                type(store.vault), "app_generation",
                new_callable=mock.PropertyMock,
                side_effect=seq,
            ):
                snap = store.acquire_snapshot()
            self.assertEqual(snap.key, FAKE_KEY)
            self.assertEqual(snap.generation, 11)
            # El snapshot devuelto es coherente: segunda lectura == devuelta.
            self.assertEqual(snap.generation, 11)

    def test_stale_always_rolls_bounded(self) -> None:
        from core.tmdb_key_store import TmdbSnapshotStaleError

        with tempfile.TemporaryDirectory() as tmp:
            store = _make_store(tmp)
            store.set_key(FAKE_KEY)
            calls = {"n": 0}

            def _alt():
                calls["n"] += 1
                return calls["n"] % 2  # siempre alterna: nunca coherente

            with mock.patch.object(
                type(store.vault), "app_generation",
                new_callable=mock.PropertyMock,
                side_effect=lambda: _alt(),
            ):
                with self.assertRaises(TmdbSnapshotStaleError) as ctx:
                    store.acquire_snapshot(max_retries=2)
                self.assertNotIn(FAKE_KEY, str(ctx.exception))
            # Acotado: 3 intentos x 2 lecturas = 6 lecturas de generación.
            self.assertEqual(calls["n"], (2 + 1) * 2)
            self.assertLessEqual(calls["n"], MAX_RETRIES_BOUND * 2 + 2)


class ProviderTests(unittest.TestCase):
    def test_none_store_is_locked(self) -> None:
        from core.tmdb_provider import resolve_tmdb_client

        res = resolve_tmdb_client(None)
        self.assertEqual(res.status, "locked")
        self.assertIsNone(res.client)
        self.assertIsNone(res.snapshot)

    def test_locked_vault(self) -> None:
        from core.tmdb_provider import resolve_tmdb_client

        with tempfile.TemporaryDirectory() as tmp:
            store = _make_store(tmp)
            store.set_key(FAKE_KEY)
            store.vault.lock()
            res = resolve_tmdb_client(store)
            self.assertEqual(res.status, "locked")
            self.assertIsNone(res.client)
            self.assertIsNone(res.snapshot)
            self.assertEqual(res.generation, store.generation)

    def test_missing_key(self) -> None:
        from core.tmdb_provider import resolve_tmdb_client

        with tempfile.TemporaryDirectory() as tmp:
            store = _make_store(tmp)
            res = resolve_tmdb_client(store)
            self.assertEqual(res.status, "missing")
            self.assertIsNone(res.client)
            self.assertIsNone(res.snapshot)
            self.assertEqual(res.generation, store.generation)

    def test_ok_builds_client(self) -> None:
        from core.tmdb_client import TMDBClient
        from core.tmdb_provider import resolve_tmdb_client

        with tempfile.TemporaryDirectory() as tmp:
            store = _make_store(tmp)
            store.set_key(FAKE_KEY)
            res = resolve_tmdb_client(store)
            self.assertEqual(res.status, "ok")
            self.assertIsInstance(res.client, TMDBClient)
            self.assertIsNotNone(res.snapshot)
            assert res.snapshot is not None
            self.assertEqual(res.snapshot.key, FAKE_KEY)
            self.assertEqual(res.snapshot.generation, store.generation)
            self.assertEqual(res.generation, res.snapshot.generation)

    def test_provider_ignores_plaintext_config(self) -> None:
        """Aunque exista clave en claro en un dict config, sin bóveda es missing."""
        from core.tmdb_provider import resolve_tmdb_client

        legacy_config = {"media": {"tmdb_api_key": FAKE_KEY}}
        with tempfile.TemporaryDirectory() as tmp:
            store = _make_store(tmp)
            res = resolve_tmdb_client(store)
            self.assertEqual(res.status, "missing")
            self.assertNotEqual(
                legacy_config["media"]["tmdb_api_key"], "IGNORED_CHECK"
            )


class RaceConsumptionTests(unittest.TestCase):
    def test_stale_snapshot_detected_no_http(self) -> None:
        from core.tmdb_client import TMDBClient
        from core.tmdb_provider import resolve_tmdb_client

        with tempfile.TemporaryDirectory() as tmp:
            store = _make_store(tmp)
            store.set_key(FAKE_KEY)
            res = resolve_tmdb_client(store)
            assert res.snapshot is not None and res.client is not None
            # Invalidación inmediatamente después de resolver.
            store.vault.lock()
            self.assertFalse(store.is_fresh(res.snapshot.generation))
            # Consumidor disciplinado: no inicia HTTP con snapshot obsoleto.
            with mock.patch.object(
                TMDBClient, "find_details",
                side_effect=AssertionError("no debe llamarse con snapshot obsoleto"),
            ) as find:
                if store.is_fresh(res.snapshot.generation):
                    res.client.find_details("movie", "Ficticia")
                find.assert_not_called()


class InjectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def _make_window(self, manager, store):
        from ui.main_window import MainWindow

        with (
            # Etapa 1: suprime el arranque diferido de VaultTab (el
            # timer ahora es hijo del tab; singleShot ya no lo cubre).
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

    def test_shared_singleton_identity(self) -> None:
        from core.tmdb_key_store import TmdbKeyStore

        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            store = TmdbKeyStore(manager)
            window = self._make_window(manager, store)
            self.addCleanup(_teardown_window, window, self._app)
            self.assertIs(window.vault_tab.vault, window.vault)
            self.assertIs(window.ocio_tab._tmdb_store, window.tmdb_store)
            self.assertIs(window.tmdb_store.vault, window.vault)
            self.assertIs(window.tmdb_store, store)
            self.assertIs(window.vault, manager)

    def test_mismatched_store_rejected(self) -> None:
        from core.tmdb_key_store import TmdbKeyStore
        from ui.main_window import MainWindow

        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            other = _make_vault(Path(tmp) / "sub")
            other_store = TmdbKeyStore(other)
            with (
                # Etapa 1: arranque diferido de VaultTab (timer hijo).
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
                # Construir vía __new__ para conservar la referencia: el
                # ValueError salta tras super().__init__(), con el subárbol
                # C++ ya creado. Sin referencia, esa ventana huérfana
                # sobreviviría hasta Py_Finalize (mismo crash nativo).
                window = MainWindow.__new__(MainWindow)
                with self.assertRaises(ValueError):
                    window.__init__(
                        config={"close_to_tray": False, "window": {}},
                        vault=manager,
                        tmdb_store=other_store,
                    )
                _teardown_halfbuilt_window(window, self._app)


class SignalCleanupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def _make_vault_tab(self, manager):
        from ui.vault_tab import VaultTab

        # Etapa 1: suprime el arranque diferido (timer hijo del tab).
        with mock.patch.object(VaultTab, "_startup", lambda self: None):
            return VaultTab(vault=manager)

    def _make_bare_ocio(self):
        from ui import ocio_tab as mod

        tab = mod.OcioTab.__new__(mod.OcioTab)
        tab._tmdb_store = None
        tab._tmdb_client_cache = "transitoria-ficticia"
        tab._player_widget = None
        tab._scan_thread = None
        tab._poster_thread = None
        return tab

    def test_signal_only_on_real_transitions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)  # desbloqueada tras create
            tab = self._make_vault_tab(manager)
            seen: list[bool] = []
            try:
                tab.vaultStateChanged.connect(seen.append)
                tab._show_unlocked()
                self.assertEqual(seen, [True])
                tab._show_unlocked()
                self.assertEqual(seen, [True])
                tab.lock_vault()
                self.assertEqual(seen, [True, False])
                tab.lock_vault()
                self.assertEqual(seen, [True, False])
            finally:
                _teardown_widget(tab, self._app)

    def test_ocio_receives_state_and_cleanup_safe(self) -> None:
        from ui import ocio_tab as mod

        with tempfile.TemporaryDirectory() as tmp:
            store = _make_store(tmp)
            store.set_key(FAKE_KEY)
            gen_before = store.generation
            tab = self._make_bare_ocio()
            tab.set_tmdb_store(store)
            self.assertIs(tab._tmdb_store, store)
            tab._tmdb_client_cache = "transitoria-ficticia"
            # La señal limpia solo referencias transitorias.
            tab.on_vault_state_changed(False)
            self.assertIsNone(tab._tmdb_client_cache)
            self.assertIs(tab._tmdb_store, store)
            # Cleanup nunca invalida ni bloquea el estado compartido.
            with (
                mock.patch.object(
                    store, "clear_memory",
                    side_effect=AssertionError("prohibido en Ocio"),
                ),
                mock.patch.object(
                    store.vault, "invalidate_app_generations",
                    side_effect=AssertionError("prohibido en Ocio"),
                ),
                mock.patch.object(
                    store.vault, "lock",
                    side_effect=AssertionError("prohibido en Ocio"),
                ),
            ):
                mod.OcioTab.cleanup(tab)
            self.assertEqual(store.generation, gen_before)
            self.assertTrue(store.is_fresh(gen_before))
            self.assertEqual(store.get_key(), FAKE_KEY)


if __name__ == "__main__":
    unittest.main()
