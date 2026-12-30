"""Tests de las métricas nuevas del Dashboard y de la pausa por visibilidad."""

from __future__ import annotations

import os
import socket
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

GIB = 1024**3


def _iface_entry(address: str, family: int = socket.AF_INET):
    return SimpleNamespace(
        family=family, address=address, netmask="255.255.255.0", broadcast="192.168.1.255", ptp=None
    )


class NetInfoTests(unittest.TestCase):
    def test_picks_active_real_interface_ipv4(self) -> None:
        from core.netstats import collect_net_info

        addrs = {
            "lo": [_iface_entry("127.0.0.1")],
            "docker0": [_iface_entry("172.17.0.1")],
            "eth0": [
                _iface_entry("fe80::1", socket.AF_INET6),
                _iface_entry("192.168.1.42"),
            ],
            "wlan0": [_iface_entry("192.168.1.99")],
        }
        stats = {
            "eth0": SimpleNamespace(isup=True),
            "wlan0": SimpleNamespace(isup=False),
        }
        with (
            mock.patch("psutil.net_if_addrs", return_value=addrs),
            mock.patch("psutil.net_if_stats", return_value=stats),
        ):
            info = collect_net_info()
        self.assertEqual(info, {"interface": "eth0", "ipv4": "192.168.1.42"})

    def test_no_candidates_returns_empty(self) -> None:
        from core.netstats import collect_net_info

        addrs = {"lo": [_iface_entry("127.0.0.1")]}
        with (
            mock.patch("psutil.net_if_addrs", return_value=addrs),
            mock.patch("psutil.net_if_stats", return_value={}),
        ):
            info = collect_net_info()
        self.assertEqual(info, {"interface": "", "ipv4": ""})

    def test_psutil_failure_never_raises(self) -> None:
        from core.netstats import collect_net_info

        with mock.patch("psutil.net_if_addrs", side_effect=OSError("boom")):
            info = collect_net_info()
        self.assertEqual(info, {"interface": "", "ipv4": ""})


class MonitorMetricsTests(unittest.TestCase):
    def test_swap_metrics(self) -> None:
        from core.monitor import MetricsCollector

        collector = MetricsCollector()
        sm = SimpleNamespace(percent=25.0, used=2 * GIB, total=8 * GIB)
        with mock.patch("core.monitor.psutil.swap_memory", return_value=sm):
            swap = collector._get_swap_metrics()
        self.assertEqual(swap["swap_percent"], 25.0)
        self.assertEqual(swap["swap_used_gb"], 2.0)
        self.assertEqual(swap["swap_total_gb"], 8.0)
        with mock.patch("core.monitor.psutil.swap_memory", side_effect=OSError("x")):
            failed = collector._get_swap_metrics()
        self.assertIsNone(failed["swap_percent"])
        self.assertIsNone(failed["swap_total_gb"])

    def test_cpu_per_core_clamped_and_safe(self) -> None:
        from core.monitor import MetricsCollector

        collector = MetricsCollector()
        with mock.patch(
            "core.monitor.psutil.cpu_percent",
            return_value=[10.0, 250.0, -5.0, "x"],
        ):
            values = collector._get_cpu_per_core()
        self.assertEqual(values, [10.0, 100.0, 0.0, 0.0])
        with mock.patch("core.monitor.psutil.cpu_percent", side_effect=OSError("x")):
            self.assertEqual(collector._get_cpu_per_core(), [])

    def test_disk_io_rate_baseline_and_delta(self) -> None:
        from core.monitor import MetricsCollector

        collector = MetricsCollector()
        read_closed = SimpleNamespace(read_bytes=1000, write_bytes=2000)
        read_first = SimpleNamespace(read_bytes=1000, write_bytes=2000)
        read_second = SimpleNamespace(
            read_bytes=1000 + 2 * 1024 * 1024, write_bytes=2000 + 1024 * 1024
        )
        with (
            mock.patch(
                "core.monitor.psutil.disk_io_counters",
                side_effect=[read_closed, read_first, read_second],
            ),
            mock.patch(
                "core.monitor.time.monotonic",
                side_effect=[100.0, 101.0, 103.0],
            ),
        ):
            self.assertEqual(collector._get_disk_io_rates(), (0.0, 0.0))
            first = collector._get_disk_io_rates()
            second = collector._get_disk_io_rates()
        self.assertEqual(first, (0.0, 0.0))
        self.assertAlmostEqual(second[0], 1024 * 1024.0, places=1)
        self.assertAlmostEqual(second[1], 512 * 1024.0, places=1)

    def test_disk_io_negative_delta_and_error(self) -> None:
        from core.monitor import MetricsCollector

        collector = MetricsCollector()
        with (
            mock.patch(
                "core.monitor.psutil.disk_io_counters",
                side_effect=[
                    SimpleNamespace(read_bytes=5000, write_bytes=5000),
                    SimpleNamespace(read_bytes=1000, write_bytes=2000),
                ],
            ),
            mock.patch("core.monitor.time.monotonic", side_effect=[10.0, 12.0]),
        ):
            collector._get_disk_io_rates()
            rates = collector._get_disk_io_rates()
        self.assertEqual(rates, (0.0, 0.0))
        with mock.patch("core.monitor.psutil.disk_io_counters", side_effect=OSError("x")):
            self.assertEqual(collector._get_disk_io_rates(), (0.0, 0.0))

    def test_net_info_cached(self) -> None:
        from core.monitor import MetricsCollector

        collector = MetricsCollector()
        with mock.patch(
            "core.netstats.collect_net_info",
            return_value={"interface": "eth0", "ipv4": "10.0.0.5"},
        ) as fake:
            first = collector._get_net_info()
            first["ipv4"] = "mutado"
            second = collector._get_net_info()
        self.assertEqual(fake.call_count, 1)
        self.assertEqual(second, {"interface": "eth0", "ipv4": "10.0.0.5"})

    def test_collect_includes_new_keys(self) -> None:
        from core.monitor import MetricsCollector

        snapshot = MetricsCollector().collect()
        self.assertIsInstance(snapshot.get("cpu_per_core"), list)
        self.assertIn("swap_total_gb", snapshot)
        self.assertIn("swap_used_gb", snapshot)
        self.assertIn("read_bps", snapshot["disk"])
        self.assertIn("write_bps", snapshot["disk"])
        self.assertIn("interface", snapshot["net"])
        self.assertIn("ipv4", snapshot["net"])


class CoreBarsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def test_set_values_and_paint(self) -> None:
        from ui.widgets import CoreBars

        bars = CoreBars()
        bars.resize(240, 12)
        bars.set_values([10, 50, 90, "bad", 150])
        self.assertEqual(bars.values(), [10.0, 50.0, 90.0, 0.0, 100.0])
        self.assertIn("Uso por núcleo", bars.toolTip())
        self.assertIn("90%", bars.accessibleDescription())
        pixmap = bars.grab()
        self.assertFalse(pixmap.isNull())
        bars.set_values(None)
        self.assertEqual(bars.values(), [])
        self.assertIn("sin datos", bars.accessibleDescription())
        # Muchos núcleos (más de 32) no deben romper el pintado.
        bars.set_values([50.0] * 64)
        self.assertFalse(bars.grab().isNull())
        self.assertIn("+", bars.toolTip())


class DashboardMetricsUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def test_dashboard_shows_swap_disk_io_cores_and_net_info(self) -> None:
        from ui.dashboard_tab import DashboardTab

        tab = DashboardTab()
        self.addCleanup(tab.deleteLater)
        tab.apply_metrics(
            {
                "cpu_percent": 30.0,
                "cpu_temp": 55.0,
                "cpu_cores": 2,
                "cpu_per_core": [10.0, 20.0],
                "ram_percent": 50.0,
                "ram_used_gb": 8.0,
                "ram_total_gb": 16.0,
                "ram_available_gb": 8.0,
                "swap_percent": 15.0,
                "swap_used_gb": 1.2,
                "swap_total_gb": 8.0,
                "disk": {
                    "percent": 57.0,
                    "used_gb": 262.0,
                    "total_gb": 460.0,
                    "free_gb": 198.0,
                    "path": "/",
                    "read_bps": 2 * 1024 * 1024,
                    "write_bps": 1024 * 1024,
                },
                "net": {
                    "down_bps": 1024.0,
                    "up_bps": 2048.0,
                    "interface": "eth0",
                    "ipv4": "192.168.1.42",
                },
                "gpu": {},
                "headset": {},
            }
        )
        self.assertEqual(tab.cpu_cores_bars.values(), [10.0, 20.0])
        ram_text = tab.ram_gauge.detail_label.text()
        self.assertIn("Disponible: 8.0 GB", ram_text)
        self.assertIn("Swap: 1.2/8.0 GB", ram_text)
        disk_text = tab.disk_gauge.detail_label.text()
        self.assertIn("L 2.0 MB/s", disk_text)
        self.assertIn("E 1.0 MB/s", disk_text)
        self.assertEqual(tab.net_local.text(), "eth0 · 192.168.1.42")
        # Sin datos de red se limpia la etiqueta.
        tab.apply_metrics({"net": None})
        self.assertEqual(tab.net_local.text(), "IP: —")

    def test_dashboard_without_swap_keeps_single_detail(self) -> None:
        from ui.dashboard_tab import DashboardTab

        tab = DashboardTab()
        self.addCleanup(tab.deleteLater)
        tab.apply_metrics(
            {
                "ram_percent": 50.0,
                "ram_used_gb": 8.0,
                "ram_total_gb": 16.0,
                "ram_available_gb": 8.0,
            }
        )
        self.assertEqual(tab.ram_gauge.detail_label.text(), "8.0 / 16.0 GB · Disponible: 8.0 GB")
        tab.apply_metrics({"swap_total_gb": 0.0})
        self.assertIn("Sin swap", tab.ram_gauge.detail_label.text())


class VisibilityPauseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def _pump(self) -> None:
        self._app.processEvents()
        self._app.processEvents()

    def test_monitor_thread_inactive_flag_and_wake(self) -> None:
        from core.monitor import MonitorThread

        thread = MonitorThread(interval_ms=1000)
        self.assertFalse(thread.is_inactive)
        thread.set_inactive(True)
        self.assertTrue(thread.is_inactive)
        self.assertFalse(thread._wake.is_set())
        thread.set_inactive(False)
        self.assertFalse(thread.is_inactive)
        self.assertTrue(thread._wake.is_set())

    def test_monitor_thread_skips_collect_while_inactive(self) -> None:
        from core.monitor import MonitorThread

        class FakeCollector:
            def __init__(self) -> None:
                self.calls = 0

            def warmup(self) -> None:
                pass

            def collect(self) -> dict:
                self.calls += 1
                return {"ok": True}

        collector = FakeCollector()
        thread = MonitorThread(interval_ms=250, collector=collector)
        thread.set_inactive(True)
        thread.start()
        try:
            time.sleep(0.35)
            self.assertEqual(collector.calls, 0)
            thread.set_inactive(False)
            deadline = time.monotonic() + 2.0
            while collector.calls == 0 and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertGreaterEqual(collector.calls, 1)
        finally:
            thread.stop()

    def test_dialog_visibility_signal(self) -> None:
        from ui.dashboard_tab import DashboardTab

        tab = DashboardTab()
        self.addCleanup(tab.deleteLater)
        changes: list[bool] = []
        tab.process_manager_changed.connect(changes.append)
        self.assertFalse(tab.is_process_manager_open())
        tab._open_process_manager()
        self._pump()
        self.assertTrue(tab.is_process_manager_open())
        self.assertEqual(changes[-1], True)
        dialog = tab._process_dialog
        assert dialog is not None
        dialog.close()
        self._pump()
        self.assertFalse(tab.is_process_manager_open())
        self.assertEqual(changes[-1], False)

    def test_helper_activity_logic(self) -> None:
        from ui.main_window import MainWindow

        class FakeThread:
            def __init__(self) -> None:
                self.values: list[bool] = []

            def set_inactive(self, value: bool) -> None:
                self.values.append(bool(value))

        def run(on_dash, visible=True, minimized=False, dialog_open=False):
            other = object()
            dashboard = SimpleNamespace(is_process_manager_open=lambda: dialog_open)
            win = SimpleNamespace(
                dashboard_tab=dashboard,
                tabs=SimpleNamespace(currentWidget=lambda: dashboard if on_dash else other),
                monitor_thread=FakeThread(),
                isVisible=lambda: visible,
                isMinimized=lambda: minimized,
            )
            MainWindow._update_monitor_activity(win)
            return win.monitor_thread.values[-1]

        self.assertFalse(run(True))
        self.assertTrue(run(False))
        self.assertFalse(run(False, dialog_open=True))
        self.assertTrue(run(True, minimized=True))
        self.assertTrue(run(True, visible=False))
        self.assertTrue(run(False, dialog_open=False))

    def test_main_window_pauses_monitor_when_not_visible(self) -> None:
        from core.vault_manager import VaultManager
        from ui import vault_tab as vault_mod
        from ui.main_window import MainWindow

        with tempfile.TemporaryDirectory() as tmp:
            vault = VaultManager(str(Path(tmp) / "vault.enc"))
            vault.create("pausa-monitor-test")
            config = {
                "close_to_tray": False,
                "window": {},
                "media": {
                    "movies_folder": str(Path(tmp) / "pelis"),
                    "series_folder": "",
                    "scan_on_startup": False,
                },
            }
            with (
                mock.patch.object(vault_mod.VaultTab, "_startup", lambda self: None),
                mock.patch("ui.main_window.MonitorThread.start", lambda self: None),
                mock.patch("ui.tasks_tab.TasksTab.start", lambda self: None),
            ):
                window = MainWindow(config=config, vault=vault)
                try:
                    self.assertTrue(window.monitor_thread.is_inactive)
                    window.show()
                    self._pump()
                    self.assertFalse(window.monitor_thread.is_inactive)
                    window.tabs.setCurrentIndex(1)
                    self._pump()
                    self.assertTrue(window.monitor_thread.is_inactive)
                    window.dashboard_tab._open_process_manager()
                    self._pump()
                    self.assertFalse(window.monitor_thread.is_inactive)
                    dialog = window.dashboard_tab._process_dialog
                    self.assertIsNotNone(dialog)
                    dialog.close()
                    self._pump()
                    self.assertTrue(window.monitor_thread.is_inactive)
                    window.tabs.setCurrentIndex(0)
                    self._pump()
                    self.assertFalse(window.monitor_thread.is_inactive)
                    window.hide()
                    self._pump()
                    self.assertTrue(window.monitor_thread.is_inactive)
                finally:
                    try:
                        dialog = window.dashboard_tab._process_dialog
                        if dialog is not None:
                            dialog.close()
                    except Exception:
                        pass
                    window.shutdown()
                    window.deleteLater()
                    self._pump()


if __name__ == "__main__":
    unittest.main()
