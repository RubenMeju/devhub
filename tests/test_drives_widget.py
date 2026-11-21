"""Tests del widget de unidades, caché asíncrona y temas.

Qt offscreen, opener mockeado, colector mockeado: sin discos
reales ni explorador real.
"""

from __future__ import annotations

import os
import sys
import time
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


def _drive(mount="/", device="/dev/sda2", **over):
    data = {
        "device": device,
        "mount": mount,
        "fstype": "ext4",
        "label": None,
        "total": 100 * 1024**3,
        "used": 45 * 1024**3,
        "free": 55 * 1024**3,
        "percent": 45.0,
        "available": True,
        "removable": False,
        "error": None,
    }
    data.update(over)
    return data


class DrivesWidgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        _app()

    def _widget(self):
        from ui.drives_widget import DrivesWidget

        widget = DrivesWidget()
        widget.show()
        _app().processEvents()
        self.addCleanup(widget.deleteLater)
        return widget

    def test_renders_rows_and_bar_values(self) -> None:
        from PySide6.QtWidgets import QLabel, QProgressBar

        widget = self._widget()
        widget.set_drives([
            _drive(),
            _drive(mount="/home", device="/dev/sda3", label="Datos",
                   percent=80.0, used=80 * 1024**3, free=20 * 1024**3),
        ])
        _app().processEvents()
        self.assertEqual(widget.table.columnCount(), 5)
        self.assertEqual(widget.table.rowCount(), 2)
        cell = widget.table.cellWidget(0, 2)
        bar = cell.findChild(QProgressBar)
        self.assertIsNotNone(bar)
        self.assertEqual(bar.value(), 45)
        texts = [c.text() for c in cell.findChildren(QLabel)]
        self.assertTrue(any("45%" in t for t in texts))
        self.assertIn("Datos", widget.table.item(1, 0).text())
        # Libre y Total con el formato acordado (enteros si >= 10).
        self.assertEqual(widget.table.item(0, 3).text(), "55 GB")
        self.assertEqual(widget.table.item(0, 4).text(), "100 GB")
        self.assertEqual(widget.table.item(1, 3).text(), "20 GB")
        self.assertEqual(widget.table.item(1, 4).text(), "100 GB")
        # El tooltip distingue usado, libre y total.
        tooltip = widget.table.item(0, 0).toolTip()
        self.assertIn("45 GB", tooltip)
        self.assertIn("55 GB", tooltip)
        self.assertIn("100 GB", tooltip)

    def test_unknown_capacity_shows_dash(self) -> None:
        widget = self._widget()
        widget.set_drives([_drive(total=None, used=None, free=None,
                                  percent=None)])
        _app().processEvents()
        cell = widget.table.cellWidget(0, 2)
        from PySide6.QtWidgets import QLabel

        texts = [c.text() for c in cell.findChildren(QLabel)]
        self.assertTrue(any("—" in t for t in texts))
        self.assertEqual(widget.table.item(0, 3).text(), "—")
        self.assertEqual(widget.table.item(0, 4).text(), "—")

    def test_click_any_column_opens_mount(self) -> None:
        widget = self._widget()
        widget.set_drives([_drive(mount="/tmp")])
        _app().processEvents()
        with mock.patch(
            "core.platform_utils.open_path_in_explorer", return_value=True
        ) as opener:
            for column in range(5):
                widget._on_cell_clicked(0, column)
                _app().processEvents()
            self.assertEqual(opener.call_count, 5)
            opener.assert_called_with("/tmp")

    def test_unavailable_not_opened_and_attenuated(self) -> None:
        widget = self._widget()
        widget.set_drives([_drive(available=False, total=None, used=None,
                                  free=None, percent=None,
                                  error="denegado")])
        _app().processEvents()
        with mock.patch(
            "core.platform_utils.open_path_in_explorer", return_value=True
        ) as opener:
            self.assertFalse(widget.open_drive(0))
            opener.assert_not_called()
        self.assertTrue(widget.status_label.isVisible())
        cell = widget.table.cellWidget(0, 2)
        from PySide6.QtWidgets import QLabel

        texts = [c.text() for c in cell.findChildren(QLabel)]
        self.assertTrue(any("No disponible" in t for t in texts))
        self.assertEqual(widget.table.item(0, 3).text(), "—")
        self.assertEqual(widget.table.item(0, 4).text(), "—")

    def test_format_drive_size(self) -> None:
        from ui.drives_widget import _format_drive_size as fmt

        self.assertEqual(fmt(755 * 1024**3), "755 GB")
        self.assertEqual(fmt(2 * 1024**4), "2 TB")
        self.assertEqual(fmt(int(2.7 * 1024**4)), "2,7 TB")
        self.assertEqual(fmt(int(6.1 * 1024**2)), "6,1 MB")
        self.assertEqual(fmt(0), "0 MB")
        self.assertEqual(fmt(None), "—")
        self.assertEqual(fmt(-5), "—")
        self.assertEqual(fmt("no-numérico"), "—")

    def test_values_update_on_refresh(self) -> None:
        widget = self._widget()
        widget.set_drives([_drive(total=100 * 1024**3,
                                  free=55 * 1024**3)])
        _app().processEvents()
        self.assertEqual(widget.table.item(0, 3).text(), "55 GB")
        self.assertEqual(widget.table.item(0, 4).text(), "100 GB")
        widget.set_drives([_drive(total=int(2.7 * 1024**4),
                                  free=int(0.2 * 1024**4),
                                  percent=93.0)])
        _app().processEvents()
        # 0,2 TiB se expresa en su unidad natural: 205 GB.
        self.assertEqual(widget.table.item(0, 3).text(), "205 GB")
        self.assertEqual(widget.table.item(0, 4).text(), "2,7 TB")
        from PySide6.QtWidgets import QProgressBar

        bar = widget.table.cellWidget(0, 2).findChild(QProgressBar)
        self.assertEqual(bar.value(), 93)

    def test_open_failure_shows_feedback(self) -> None:
        widget = self._widget()
        widget.set_drives([_drive(mount="/tmp")])
        _app().processEvents()
        with mock.patch(
            "core.platform_utils.open_path_in_explorer", return_value=False
        ):
            self.assertFalse(widget.open_drive(0))
        self.assertTrue(widget.status_label.isVisible())
        self.assertIn("/tmp", widget.status_label.text())

    def test_disappearing_drive_between_detect_and_click(self) -> None:
        widget = self._widget()
        widget.set_drives([_drive(mount="/media/usb")])
        _app().processEvents()
        with mock.patch(
            "core.platform_utils.open_path_in_explorer", return_value=False
        ):
            # Simula desmontaje: el helper devuelve False al no existir.
            self.assertFalse(widget.open_drive(0))
        self.assertTrue(widget.status_label.isVisible())

    def test_removed_drive_updates_rows(self) -> None:
        widget = self._widget()
        widget.set_drives([_drive(mount="/"), _drive(mount="/media/usb")])
        _app().processEvents()
        self.assertEqual(widget.table.rowCount(), 2)
        widget.set_drives([_drive(mount="/")])
        _app().processEvents()
        self.assertEqual(widget.table.rowCount(), 1)

    def test_empty_state_message(self) -> None:
        widget = self._widget()
        widget.set_drives([])
        _app().processEvents()
        self.assertTrue(widget.empty_label.isVisible())
        self.assertFalse(widget.table.isVisible())

    def test_error_keeps_rows(self) -> None:
        widget = self._widget()
        widget.set_drives([_drive()])
        _app().processEvents()
        widget.set_error("Fallo global simulado")
        _app().processEvents()
        self.assertEqual(widget.table.rowCount(), 1)
        self.assertIn("Fallo", widget.status_label.text())

    def test_themes_do_not_break_widget(self) -> None:
        from ui.theme import apply_theme

        app = _app()
        for theme, density in (
            ("dark", "comfortable"),
            ("dark-high-contrast", "compact"),
        ):
            apply_theme(app, theme, density)
            widget = self._widget()
            widget.set_drives([_drive(), _drive(mount="/x", available=False,
                                                total=None, used=None,
                                                free=None, percent=None)])
            _app().processEvents()
            self.assertEqual(widget.table.rowCount(), 2)


class DrivesWorkerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        _app()

    def test_cache_serves_without_refetch(self) -> None:
        from core.drives_worker import DrivesCache

        cache = DrivesCache(ttl_s=60.0)
        self.addCleanup(cache.deleteLater)
        received: list = []
        cache.drives_ready.connect(lambda payload: received.append(payload))
        cache._on_ok([{"mount": "/"}])
        cache.request(force=False)
        _app().processEvents()
        self.assertEqual(len(received), 2)
        self.assertFalse(cache.is_fetching)

    def test_cache_expiry_triggers_fetch(self) -> None:
        from core.drives_worker import DrivesCache

        cache = DrivesCache(ttl_s=0.05)
        self.addCleanup(cache.shutdown)
        self.addCleanup(cache.deleteLater)
        cache._on_ok([{"mount": "/"}])
        cache._cached_at = time.monotonic() - 10.0
        with mock.patch.object(cache, "_start_fetch") as starter:
            cache.request(force=False)
            starter.assert_called_once()

    def test_no_duplicate_fetch_while_running(self) -> None:
        from core.drives_worker import DrivesCache

        cache = DrivesCache(ttl_s=60.0)
        self.addCleanup(cache.shutdown)
        self.addCleanup(cache.deleteLater)
        cache._fetching = True
        with mock.patch.object(cache, "_start_fetch") as starter:
            cache.request(force=True)
            starter.assert_not_called()
        cache._fetching = False

    def test_failed_fetch_emits_message(self) -> None:
        from core.drives_worker import DrivesCache

        cache = DrivesCache(ttl_s=60.0)
        self.addCleanup(cache.deleteLater)
        errors: list = []
        cache.drives_failed.connect(errors.append)
        cache._on_failed("boom")
        self.assertEqual(errors, ["boom"])

    def test_shutdown_clean_without_thread(self) -> None:
        from core.drives_worker import DrivesCache

        cache = DrivesCache(ttl_s=60.0)
        self.addCleanup(cache.deleteLater)
        cache.shutdown()  # no debe lanzar
        self.assertFalse(cache.is_fetching)


class DashboardIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        _app()

    def test_dashboard_has_drives_after_gauges(self) -> None:
        from ui.dashboard_tab import DashboardTab

        tab = DashboardTab()
        tab.show()
        _app().processEvents()
        self.addCleanup(tab.deleteLater)
        self.assertIsNotNone(tab.drives_widget)
        tab.refresh_drives([_drive()])
        _app().processEvents()
        self.assertEqual(tab.drives_widget.table.rowCount(), 1)

    def test_main_window_wires_cache_without_monitor_cycle(self) -> None:
        import tempfile

        from core.vault_manager import VaultManager
        from ui.main_window import MainWindow

        patches = [
            mock.patch("ui.main_window.MonitorThread.start",
                       lambda self: None),
            mock.patch("ui.tasks_tab.TasksTab.start", lambda self: None),
        ]
        for p in patches:
            p.start()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                vault = VaultManager(str(Path(tmp) / "vault.enc"))
                vault.create("drives-ficticia-xyz")
                # La inicialización solicita la primera carga una sola vez.
                from core.drives_worker import DrivesCache

                with mock.patch.object(DrivesCache, "request") as first:
                    window = MainWindow(
                        config={"close_to_tray": False, "window": {}},
                        vault=vault)
                    first.assert_called_once_with(force=True)
                try:
                    self.assertIsNotNone(getattr(window, "drives_cache", None))
                    with mock.patch.object(
                        window.drives_cache, "request"
                    ) as request:
                        window.request_drives_refresh(force=True)
                        request.assert_called_once_with(force=True)
                    # El ciclo del monitor no toca las unidades.
                    monitor_collect = getattr(
                        window.monitor_thread.collector, "collect", None)
                    import inspect

                    if callable(monitor_collect):
                        try:
                            source = inspect.getsource(monitor_collect)
                            self.assertNotIn("disk_usage", source)
                            self.assertNotIn("collect_drives", source)
                        except (OSError, TypeError):
                            pass
                    with mock.patch.object(
                        window.drives_cache, "shutdown"
                    ) as shutdown:
                        window.shutdown()
                        shutdown.assert_called_once()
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


if __name__ == "__main__":
    unittest.main()
