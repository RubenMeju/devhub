"""Regresión: carga inicial y «Actualizar ahora» de unidades.

Sin discos reales: DrivesCache.request espiado/mockeado y colector
aislado. Qt offscreen.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from PySide6.QtWidgets import QApplication  # noqa: E402


def _app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _make_window():
    """MainWindow real con bóveda temporal ficticia (patrón del proyecto)."""
    from core.vault_manager import VaultManager
    from ui.main_window import MainWindow

    tmp = tempfile.mkdtemp()
    vault = VaultManager(str(Path(tmp) / "vault.enc"))
    vault.create("refresh-ficticia-xyz")
    window = MainWindow(config={"close_to_tray": False, "window": {}},
                        vault=vault)
    return window


class FirstLoadTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        _app()

    def test_startup_requests_first_load_once(self) -> None:
        from core.drives_worker import DrivesCache

        patches = [
            mock.patch("ui.main_window.MonitorThread.start",
                       lambda self: None),
            mock.patch("ui.tasks_tab.TasksTab.start", lambda self: None),
        ]
        for p in patches:
            p.start()
        try:
            with mock.patch.object(DrivesCache, "request") as request:
                window = _make_window()
                try:
                    request.assert_called_once_with(force=True)
                finally:
                    try:
                        window.shutdown()
                    except Exception:
                        pass
                    window.deleteLater()
                    _app().processEvents()
        finally:
            for p in patches:
                try:
                    p.stop()
                except Exception:
                    pass
            _app().processEvents()

    def test_button_refreshes_monitor_and_drives(self) -> None:
        from ui.dashboard_tab import DashboardTab

        tab = DashboardTab()
        self.addCleanup(tab.deleteLater)
        thread = mock.MagicMock()
        tab._thread = thread
        seen: list = []
        tab.refresh_requested.connect(lambda: seen.append(True))
        tab._request_update()
        _app().processEvents()
        thread.request_update.assert_called_once_with()
        self.assertEqual(seen, [True])

    def test_shell_wires_button_to_drives_refresh(self) -> None:
        patches = [
            mock.patch("ui.main_window.MonitorThread.start",
                       lambda self: None),
            mock.patch("ui.tasks_tab.TasksTab.start", lambda self: None),
        ]
        for p in patches:
            p.start()
        try:
            from core.drives_worker import DrivesCache

            with mock.patch.object(DrivesCache, "request"):
                window = _make_window()
                try:
                    with mock.patch.object(
                        window.drives_cache, "request"
                    ) as request:
                        window.dashboard_tab.refresh_requested.emit()
                        _app().processEvents()
                        request.assert_called_once_with(force=True)
                finally:
                    try:
                        window.shutdown()
                    except Exception:
                        pass
                    window.deleteLater()
                    _app().processEvents()
        finally:
            for p in patches:
                try:
                    p.stop()
                except Exception:
                    pass
            _app().processEvents()


class InitialStateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        _app()

    def test_widget_shows_loading_until_first_response(self) -> None:
        from ui.drives_widget import DrivesWidget

        widget = DrivesWidget()
        widget.show()
        _app().processEvents()
        self.addCleanup(widget.deleteLater)
        self.assertTrue(widget.status_label.isVisible())
        self.assertIn("Cargando", widget.status_label.text())
        # Al llegar datos, el aviso desaparece y aparecen las filas.
        widget.set_drives([{
            "device": "/dev/sda2", "mount": "/", "fstype": "ext4",
            "label": None, "total": 100, "used": 40, "free": 60,
            "percent": 40.0, "available": True, "removable": False,
            "error": None,
        }])
        _app().processEvents()
        self.assertFalse(widget.status_label.isVisible())
        self.assertEqual(widget.table.rowCount(), 1)

    def test_error_replaces_loading_state(self) -> None:
        from ui.drives_widget import DrivesWidget

        widget = DrivesWidget()
        widget.show()
        _app().processEvents()
        self.addCleanup(widget.deleteLater)
        widget.set_error("Fallo global simulado")
        _app().processEvents()
        self.assertTrue(widget.status_label.isVisible())
        self.assertIn("Fallo", widget.status_label.text())


if __name__ == "__main__":
    unittest.main()
