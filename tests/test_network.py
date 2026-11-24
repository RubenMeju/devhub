"""Tests Fase C: red en Dashboard (puros + UI ligera, sin red real)."""

from __future__ import annotations

import os
import socket
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.config import sanitize_network_settings  # noqa: E402
from core.netstats import (  # noqa: E402
    NetRateTracker,
    collect_net_counters,
    format_rate,
    is_counted_interface,
    probe_tcp,
    validate_ping_target,
)


class InterfaceFilterTests(unittest.TestCase):
    def test_loopback_excluded(self) -> None:
        for nic in ("lo", "lo0", "Loopback Pseudo-Interface 1", "loopback0"):
            self.assertFalse(is_counted_interface(nic), nic)

    def test_container_bridges_excluded(self) -> None:
        for nic in ("docker0", "veth1a2b3c", "br-abc123", "virbr0",
                    "vmnet8", "vboxnet0", "isatap.lan", "teredo"):
            self.assertFalse(is_counted_interface(nic), nic)

    def test_real_interfaces_counted(self) -> None:
        for nic in ("eth0", "wlan0", "enp3s0", "Ethernet", "Wi-Fi"):
            self.assertTrue(is_counted_interface(nic), nic)

    def test_empty_rejected(self) -> None:
        self.assertFalse(is_counted_interface(""))
        self.assertFalse(is_counted_interface(None))


class TrackerTests(unittest.TestCase):
    def test_first_sample_is_baseline(self) -> None:
        tr = NetRateTracker()
        self.assertEqual(tr.update({"eth0": (1000, 500)}, 10.0), (0.0, 0.0))

    def test_delta_computation(self) -> None:
        tr = NetRateTracker()
        tr.update({"eth0": (1000, 500)}, 10.0)
        down, up = tr.update({"eth0": (3000, 1500)}, 12.0)
        self.assertAlmostEqual(down, 1000.0)
        self.assertAlmostEqual(up, 500.0)

    def test_negative_delta_clamped(self) -> None:
        tr = NetRateTracker()
        tr.update({"eth0": (5000, 5000)}, 10.0)
        down, up = tr.update({"eth0": (100, 100)}, 11.0)  # reinicio
        self.assertEqual((down, up), (0.0, 0.0))

    def test_zero_dt_rebaselines(self) -> None:
        tr = NetRateTracker()
        tr.update({"eth0": (1000, 1000)}, 10.0)
        self.assertEqual(tr.update({"eth0": (2000, 2000)}, 10.0), (0.0, 0.0))

    def test_new_nic_ignored_until_baseline(self) -> None:
        tr = NetRateTracker()
        tr.update({"eth0": (1000, 1000)}, 10.0)
        down, up = tr.update({"eth0": (2000, 2000), "wlan0": (9000, 9000)}, 11.0)
        self.assertAlmostEqual(down, 1000.0)


class FormatTests(unittest.TestCase):
    def test_boundaries(self) -> None:
        self.assertEqual(format_rate(0), "0 B/s")
        self.assertEqual(format_rate(1023), "1023 B/s")
        self.assertEqual(format_rate(2048), "2.0 KB/s")
        self.assertEqual(format_rate(3 * 1024 * 1024), "3.0 MB/s")
        self.assertEqual(format_rate(-5), "0 B/s")
        self.assertEqual(format_rate(None), "-")


class ValidateTests(unittest.TestCase):
    def test_ok(self) -> None:
        host, err = validate_ping_target(" 192.168.1.1 ", 80)
        self.assertEqual((host, err), ("192.168.1.1", None))

    def test_rejects(self) -> None:
        self.assertEqual(validate_ping_target("", 443)[1], "Host no válido.")
        self.assertEqual(validate_ping_target("a b", 443)[1], "Host no válido.")
        self.assertEqual(validate_ping_target("h", 0)[1],
                         "Puerto no válido (1-65535).")
        self.assertEqual(validate_ping_target("h", 70000)[1],
                         "Puerto no válido (1-65535).")
        self.assertEqual(validate_ping_target("h", "x")[1],
                         "Puerto no válido (1-65535).")


class ProbeTests(unittest.TestCase):
    def test_ok_closes_socket(self) -> None:
        closed: list[bool] = []
        fake = mock.Mock()
        fake.close.side_effect = lambda: closed.append(True)
        with mock.patch("socket.create_connection", return_value=fake) as cc:
            ms, err = probe_tcp("example.com", 443, timeout_s=1.0)
        cc.assert_called_once_with(("example.com", 443), timeout=1.0)
        self.assertIsNone(err)
        self.assertIsNotNone(ms)
        self.assertTrue(closed)

    def test_timeout(self) -> None:
        with mock.patch("socket.create_connection",
                        side_effect=socket.timeout("timed out")):
            ms, err = probe_tcp("h", 443)
        self.assertIsNone(ms)
        self.assertIn("timeout", err or "")

    def test_dns_error(self) -> None:
        with mock.patch("socket.create_connection",
                        side_effect=socket.gaierror("nope")):
            ms, err = probe_tcp("h", 443)
        self.assertIsNone(ms)
        self.assertIsNotNone(err)

    def test_never_raises(self) -> None:
        with mock.patch("socket.create_connection",
                        side_effect=RuntimeError("boom")):
            ms, err = probe_tcp("h", 443)
        self.assertIsNone(ms)
        self.assertIsNotNone(err)


class CollectTests(unittest.TestCase):
    def test_filters_and_down(self) -> None:
        fake_counters = {
            "eth0": SimpleNamespace(bytes_recv=100, bytes_sent=200),
            "lo": SimpleNamespace(bytes_recv=10**9, bytes_sent=10**9),
            "docker0": SimpleNamespace(bytes_recv=10**9, bytes_sent=10**9),
            "wlan0": SimpleNamespace(bytes_recv=300, bytes_sent=400),
        }
        fake_stats = {
            "eth0": SimpleNamespace(isup=True),
            "wlan0": SimpleNamespace(isup=False),
        }
        with mock.patch("psutil.net_io_counters", return_value=fake_counters), \
             mock.patch("psutil.net_if_stats", return_value=fake_stats):
            out = collect_net_counters()
        self.assertEqual(out, {"eth0": (100, 200)})

    def test_psutil_failure_empty(self) -> None:
        with mock.patch("psutil.net_io_counters",
                        side_effect=OSError("nope")):
            self.assertEqual(collect_net_counters(), {})


class SanitizeTests(unittest.TestCase):
    def test_missing_disables(self) -> None:
        self.assertEqual(sanitize_network_settings(None), (False, "", 443))
        self.assertEqual(sanitize_network_settings({}), (False, "", 443))

    def test_enabled_without_host_stays_disabled(self) -> None:
        self.assertEqual(sanitize_network_settings({"ping_enabled": True}),
                         (False, "", 443))

    def test_ok(self) -> None:
        self.assertEqual(
            sanitize_network_settings(
                {"ping_enabled": True, "ping_host": " 10.0.0.1 ", "ping_port": 53}
            ),
            (True, "10.0.0.1", 53),
        )

    def test_invalid_host_port_fallback(self) -> None:
        self.assertEqual(
            sanitize_network_settings(
                {"ping_enabled": True, "ping_host": "a b", "ping_port": 99999}
            ),
            (False, "", 443),
        )


class DashboardNetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def test_apply_metrics_without_net_never_crashes(self) -> None:
        from ui.dashboard_tab import DashboardTab

        tab = DashboardTab()
        tab.apply_metrics({})
        self.assertEqual(tab.net_down.text(), "↓ —")
        self.assertEqual(tab.net_up.text(), "↑ —")

    def test_apply_metrics_with_net(self) -> None:
        from ui.dashboard_tab import DashboardTab

        tab = DashboardTab()
        tab.apply_metrics({"net": {"down_bps": 2048.0, "up_bps": 512.0}})
        self.assertEqual(tab.net_down.text(), "↓ 2.0 KB/s")
        self.assertEqual(tab.net_up.text(), "↑ 512 B/s")

    def test_latency_states(self) -> None:
        from ui.dashboard_tab import DashboardTab

        tab = DashboardTab()
        tab.set_latency(None, False)
        self.assertIn("desactivada", tab.net_latency.text())
        tab.set_latency(None, True)
        self.assertIn("sin respuesta", tab.net_latency.text())
        tab.set_latency(12.6, True)
        self.assertEqual(tab.net_latency.text(), "Latencia: 13 ms")


class CollectorNetTests(unittest.TestCase):
    def test_collect_includes_net(self) -> None:
        from core.monitor import MetricsCollector

        collector = MetricsCollector()
        snapshot = collector.collect()
        self.assertIn("net", snapshot)
        self.assertIn("down_bps", snapshot["net"])
        self.assertIn("up_bps", snapshot["net"])


if __name__ == "__main__":
    unittest.main()
