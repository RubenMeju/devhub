"""Regresión del apagado: closeEvent no debe abortar un quit() en vuelo.

Contexto: QApplication.quit() viene acompañado por Qt de un Close en los
top-levels. MainWindow.closeEvent() ignoraba siempre el evento en la rama
de salida real y delegaba en request_quit(), que es no-op con
_shutting_down/deferred activos: el quit quedaba cancelado y la app colgada.

También cubre la cancelación cooperativa del escaneo multimedia.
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

FAKE_PASSWORD = "cerrado-ctest-f1-harness"


def _make_vault(tmp: str):
    from core.vault_manager import VaultManager

    manager = VaultManager(str(Path(tmp) / "vault.enc"))
    manager.create(FAKE_PASSWORD)
    return manager


def _make_window(mock_mod_vault=True):
    """MainWindow real con dependencias pesadas neutralizadas."""
    from ui.main_window import MainWindow

    patches = []
    if mock_mod_vault:
        from ui import vault_tab as vault_mod

        patches.append(
            mock.patch.object(vault_mod.VaultTab, "_startup", lambda self: None)
        )
    patches.append(mock.patch("ui.main_window.MonitorThread.start", lambda self: None))
    patches.append(mock.patch("ui.tasks_tab.TasksTab.start", lambda self: None))
    for p in patches:
        p.start()
    _patches = patches
    tmp = tempfile.mkdtemp(prefix="devhub-shutdown-")
    vault = _make_vault(tmp)
    window = MainWindow(config={"close_to_tray": False, "window": {}}, vault=vault)
    return window, _patches, tmp


class ShutdownQuitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def _teardown(self, window, patches, tmp) -> None:
        try:
            window.shutdown()
        except Exception:
            pass
        try:
            window.deleteLater()
        except Exception:
            pass
        self._app.processEvents()
        for p in patches:
            try:
                p.stop()
            except Exception:
                pass
        import shutil

        shutil.rmtree(tmp, ignore_errors=True)

    def test_close_event_accepts_when_shutting_down(self) -> None:
        """El Close que acompaña a un quit() en vuelo debe aceptarse."""
        from PySide6.QtGui import QCloseEvent

        window, patches, tmp = _make_window()
        try:
            window.show()
            window._shutting_down = True
            with mock.patch.object(window, "request_quit") as rq:
                event = QCloseEvent()
                window.closeEvent(event)
                rq.assert_not_called()
                self.assertTrue(event.isAccepted())
        finally:
            self._teardown(window, patches, tmp)

    def test_close_event_hides_to_tray_when_enabled(self) -> None:
        from PySide6.QtGui import QCloseEvent

        window, patches, tmp = _make_window()
        try:
            window.config["close_to_tray"] = True
            tray = mock.Mock()
            tray.is_visible.return_value = True
            window._tray = tray
            window._shutting_down = False
            # Evitar _maybe_tray_hint() (mostraría un QMessageBox modal y
            # tocaría la configuración real): ya mostrado.
            window._tray_hint_shown = True
            with mock.patch.object(window, "request_quit") as rq:
                event = QCloseEvent()
                window.closeEvent(event)
                rq.assert_not_called()
                self.assertFalse(event.isAccepted())
                tray._sync_toggle_label.assert_called()
        finally:
            self._teardown(window, patches, tmp)

    def test_close_event_requests_quit_without_tray(self) -> None:
        from PySide6.QtGui import QCloseEvent

        window, patches, tmp = _make_window()
        try:
            window._tray = None
            window._shutting_down = False
            window._deferred_quit = False
            with mock.patch.object(window, "request_quit") as rq:
                event = QCloseEvent()
                window.closeEvent(event)
                rq.assert_called_once()
                self.assertFalse(event.isAccepted())
        finally:
            self._teardown(window, patches, tmp)

    def test_request_quit_direct_path_calls_app_quit(self) -> None:
        window, patches, tmp = _make_window()
        try:
            self.assertTrue(window.tmdb_workers.is_empty)
            with mock.patch.object(type(self._app), "quit") as quit_spy:
                window.request_quit()
                self._app.processEvents()
                quit_spy.assert_called()
        finally:
            self._teardown(window, patches, tmp)


class ScanCancelTests(unittest.TestCase):
    def test_scan_folder_cancel_raises(self) -> None:
        from core.media_manager import MediaManager, _ScanCancelled

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for i in range(250):
                (root / f"clip{i:04d}.mp4").write_bytes(b"\x00")
            manager = MediaManager(str(root / "history.json"))
            with self.assertRaises(_ScanCancelled):
                manager.scan_folder(root, is_cancelled=lambda: True)

    def test_scan_folder_without_cancel_unchanged(self) -> None:
        from core.media_manager import MediaManager

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "peli.mp4").write_bytes(b"\x00")
            manager = MediaManager(str(root / "history.json"))
            movies, series = manager.scan_folder(root)
            self.assertEqual(len(movies), 1)
            self.assertEqual(series, [])

    def test_scan_thread_delivers_results_via_attribute(self) -> None:
        """El hilo expone (movies, series, error) en .results; la señal
        solo transporta el error (ligera para queued connections)."""
        from PySide6.QtWidgets import QApplication

        from core.media_manager import MediaManager, MediaScanThread

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for i in range(10):
                (root / f"clip{i:04d}.mp4").write_bytes(b"\x00")
            manager = MediaManager(str(root / "history.json"))
            thread = MediaScanThread(manager, root, kind="movie")
            errors = []
            thread.scan_completed.connect(errors.append)
            thread.start()
            self.assertTrue(thread.wait(10000))
            for _ in range(20):
                app.processEvents()
            self.assertEqual(errors, [None])
            assert thread.results is not None
            movies, series, error = thread.results
            self.assertIsNone(error)
            self.assertEqual(len(movies), 10)
            self.assertEqual(series, [])

    def test_scan_thread_no_emit_when_interrupted(self) -> None:
        from PySide6.QtWidgets import QApplication

        from core.media_manager import MediaManager, MediaScanThread

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # requestInterruption() solo surte efecto una vez arrancado el
            # hilo: volumen suficiente para que la interrupción (t≈0)
            # llegue a mitad del escaneo de forma determinista.
            for i in range(2000):
                (root / f"clip{i:04d}.mp4").write_bytes(b"\x00")
            manager = MediaManager(str(root / "history.json"))
            thread = MediaScanThread(manager, root, kind="movie")
            errors: list = []
            thread.scan_completed.connect(errors.append)
            thread.start()
            thread.requestInterruption()
            self.assertTrue(thread.wait(30000))
            for _ in range(20):
                app.processEvents()
            self.assertEqual(errors, [])
            self.assertIsNone(thread.results)


if __name__ == "__main__":
    unittest.main()
