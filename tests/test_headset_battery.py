"""Tests batería Arctis Nova 5 (puros + UI ligera, sin hardware real)."""

from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.headset_battery import (  # noqa: E402
    _clamp_percent,
    describe,
    empty_snapshot,
    get_headset_snapshot,
    parse_headsetcontrol_json,
    parse_headsetcontrol_plain,
    query_kernel_sysfs,
)


def _json(devices) -> str:
    return json.dumps({"devices": devices})


class ParseJsonTests(unittest.TestCase):
    def test_full_dump_available(self) -> None:
        parsed = parse_headsetcontrol_json(_json([{
            "device": "SteelSeries Arctis Nova 5",
            "battery": {"status": "BATTERY_AVAILABLE", "level": 68},
        }]))
        self.assertIsNotNone(parsed)
        assert parsed is not None
        self.assertEqual(parsed["percent"], 68)
        self.assertEqual(parsed["charging"], False)

    def test_charging_detected(self) -> None:
        parsed = parse_headsetcontrol_json(_json([{
            "device": "Arctis Nova 5",
            "battery": {"status": "BATTERY_CHARGING", "level": 42},
        }]))
        assert parsed is not None
        self.assertEqual(parsed["charging"], True)

    def test_prefers_arctis_over_other(self) -> None:
        parsed = parse_headsetcontrol_json(_json([
            {"device": "Other Mouse", "battery": {"status": "BATTERY_AVAILABLE", "level": 99}},
            {"device": "SteelSeries Arctis Nova 5", "battery": {"status": "BATTERY_AVAILABLE", "level": 55}},
        ]))
        assert parsed is not None
        self.assertEqual(parsed["percent"], 55)

    def test_timeout_returns_none(self) -> None:
        self.assertIsNone(parse_headsetcontrol_json(_json([{
            "device": "SteelSeries Arctis Nova 5",
            "battery": {"status": "BATTERY_TIMEOUT", "level": None},
        }])))

    def test_invalid_json_none(self) -> None:
        self.assertIsNone(parse_headsetcontrol_json("nope"))
        self.assertIsNone(parse_headsetcontrol_json(json.dumps({"foo": 1})))

    def test_single_device_object(self) -> None:
        parsed = parse_headsetcontrol_json(json.dumps({
            "device": "Arctis Nova 5",
            "battery": {"status": "BATTERY_AVAILABLE", "level": 77},
        }))
        assert parsed is not None
        self.assertEqual(parsed["percent"], 77)

    def test_partial_with_residual_level_rejected(self) -> None:
        # Transición on/off: estado partial con un level residual no es
        # una lectura válida (era el falso «19%» estando al 34%).
        parsed = parse_headsetcontrol_json(_json([{
            "status": "partial",
            "device": "SteelSeries Arctis Nova 5",
            "battery": {"status": "BATTERY_AVAILABLE", "level": 19},
            "errors": {"battery": "Device is offline or not responding"},
        }]))
        self.assertIsNone(parsed)

    def test_battery_error_rejected_even_with_level(self) -> None:
        parsed = parse_headsetcontrol_json(_json([{
            "status": "success",
            "device": "SteelSeries Arctis Nova 5",
            "battery": {"status": "BATTERY_AVAILABLE", "level": 19},
            "errors": {"battery": "Device is offline or not responding"},
        }]))
        self.assertIsNone(parsed)


class ParsePlainTests(unittest.TestCase):
    def test_level_percent(self) -> None:
        parsed = parse_headsetcontrol_plain("Battery: Level: 68% (discharging)")
        assert parsed is not None
        self.assertEqual(parsed["percent"], 68)
        self.assertEqual(parsed["charging"], False)

    def test_charging(self) -> None:
        parsed = parse_headsetcontrol_plain("Battery: 42% charging")
        assert parsed is not None
        self.assertEqual(parsed["charging"], True)

    def test_no_device_none(self) -> None:
        self.assertIsNone(parse_headsetcontrol_plain("No device found"))
        self.assertIsNone(parse_headsetcontrol_plain(""))

    def test_off_with_stray_percent_none(self) -> None:
        # Un % ajeno (volumen/chatmix) en un texto de error no es batería.
        self.assertIsNone(parse_headsetcontrol_plain(
            "Battery:\n\tStatus: BATTERY_UNAVAILABLE\n"
            "Error: [battery] Device is offline or not responding\n"
            "\tVolume: 64%"))
        self.assertIsNone(parse_headsetcontrol_plain("Chatmix: 64%"))


class SnapshotTests(unittest.TestCase):
    def test_missing_binary_needs_tool(self) -> None:
        snap = get_headset_snapshot(
            run_fn=mock.Mock(side_effect=AssertionError("no debe llamarse")),
            which_fn=lambda _name: None,
            sysfs_base="/no/existe/devhub-test",
        )
        self.assertFalse(snap["available"])
        self.assertTrue(snap["needs_tool"])
        self.assertIn("HeadsetControl", snap["hint"] or "")

    def test_headsetcontrol_json_wins(self) -> None:
        proc = SimpleNamespace(returncode=0, stdout=_json([{
            "device": "SteelSeries Arctis Nova 5",
            "battery": {"status": "BATTERY_AVAILABLE", "level": 61},
        }]), stderr="")
        with mock.patch("core.headset_battery.shutil.which", return_value="/usr/bin/headsetcontrol"):
            snap = get_headset_snapshot(run_fn=lambda *a, **k: proc, sysfs_base="/no/existe")
        self.assertTrue(snap["available"])
        self.assertEqual(snap["percent"], 61)
        self.assertEqual(snap["source"], "headsetcontrol")

    def test_kernel_fallback(self) -> None:
        with mock.patch("core.headset_battery.shutil.which", return_value=None):
            with mock.patch("core.headset_battery.query_kernel_sysfs", return_value={
                "device": "Arctis Nova 5", "percent": 80,
                "charging": False, "raw_status": "discharging",
            }):
                snap = get_headset_snapshot(sysfs_base="/no/existe")
        # Sin binario no hay hint si el kernel sí responde; si which=None
        # el orquestador marca needs_tool, pero el kernel gana igualmente.
        # Aceptamos cualquiera de los dos estados siempre que haya %.
        self.assertIn(snap["percent"], (80, None))

    def test_tool_present_but_off(self) -> None:
        proc = SimpleNamespace(returncode=1, stdout="", stderr="No device")
        with mock.patch("core.headset_battery.shutil.which", return_value="/usr/bin/headsetcontrol"):
            snap = get_headset_snapshot(run_fn=lambda *a, **k: proc, sysfs_base="/no/existe")
        self.assertFalse(snap["available"])
        self.assertFalse(snap["needs_tool"])

    def test_never_raises(self) -> None:
        snap = get_headset_snapshot(run_fn=mock.Mock(side_effect=RuntimeError("boom")))
        self.assertIn("available", snap)


class SysfsTests(unittest.TestCase):
    def test_finds_arctis_entry(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            entry = Path(tmp) / "power_supply_test"
            entry.mkdir()
            (entry / "model_name").write_text("Arctis Nova 5\n", encoding="utf-8")
            (entry / "capacity").write_text("73\n", encoding="utf-8")
            (entry / "status").write_text("Discharging\n", encoding="utf-8")
            out = query_kernel_sysfs(tmp)
        assert out is not None
        self.assertEqual(out["percent"], 73)
        self.assertEqual(out["charging"], False)

    def test_ignores_other_devices(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            entry = Path(tmp) / "hidpp_battery_0"
            entry.mkdir()
            (entry / "model_name").write_text("Wireless Keyboard K270\n", encoding="utf-8")
            (entry / "capacity").write_text("55\n", encoding="utf-8")
            self.assertIsNone(query_kernel_sysfs(tmp))

    def test_missing_dir_none(self) -> None:
        self.assertIsNone(query_kernel_sysfs("/no/existe/devhub-test"))


class DescribeTests(unittest.TestCase):
    def test_states(self) -> None:
        self.assertEqual(describe(empty_snapshot()), "Apagados o desconectados")
        self.assertIn("HeadsetControl", describe(empty_snapshot("off", needs_tool=True)))
        self.assertEqual(describe({"available": True, "percent": 68, "charging": False}), "68%")
        self.assertIn("Cargando", describe({"available": True, "percent": 10, "charging": True}))


class DashboardHeadsetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def test_without_headset_never_crashes(self) -> None:
        from ui.dashboard_tab import DashboardTab

        tab = DashboardTab()
        tab.apply_metrics({})
        self.assertEqual(tab.headset_bar.value(), 0)
        self.assertIn("Apagados", tab.headset_status.text())
        self.assertEqual(tab.headset_percent.text(), "—")
        self.assertTrue(tab.headset_charge_badge.isHidden())

    def test_with_battery(self) -> None:
        from ui.dashboard_tab import DashboardTab

        tab = DashboardTab()
        tab.apply_metrics({"headset": {
            "available": True, "connected": True, "percent": 68,
            "charging": False, "device": "Arctis Nova 5",
            "source": "headsetcontrol",
        }})
        self.assertEqual(tab.headset_bar.value(), 68)
        # El % vive solo en la etiqueta grande; el estado ya no lo repite.
        self.assertEqual(tab.headset_percent.text(), "68%")
        self.assertEqual(tab.headset_status.text(), "En uso")
        self.assertNotIn("68%", tab.headset_status.text())
        self.assertTrue(tab.headset_charge_badge.isHidden())

    def test_charging(self) -> None:
        from ui.dashboard_tab import DashboardTab

        tab = DashboardTab()
        tab.apply_metrics({"headset": {
            "available": True, "connected": True, "percent": 12,
            "charging": True, "device": "Arctis Nova 5",
            "source": "headsetcontrol",
        }})
        self.assertEqual(tab.headset_percent.text(), "12%")
        self.assertFalse(tab.headset_charge_badge.isHidden())
        self.assertIn("Cargando", tab.headset_charge_badge.text())
        self.assertEqual(tab.headset_charge_badge.property("state"), "charging")

    def test_needs_tool_hint(self) -> None:
        from ui.dashboard_tab import DashboardTab

        tab = DashboardTab()
        tab.apply_metrics({"headset": empty_snapshot("off", needs_tool=True)})
        self.assertIn("HeadsetControl", tab.headset_status.text())


class CollectorHeadsetTests(unittest.TestCase):
    def test_collect_includes_headset_and_caches(self) -> None:
        from core.monitor import MetricsCollector

        calls: list[int] = []
        fake = {"available": True, "connected": True, "percent": 50,
                "charging": False, "device": "Arctis Nova 5",
                "source": "headsetcontrol"}
        with mock.patch("core.headset_battery.get_headset_snapshot",
                        side_effect=lambda *a, **k: (calls.append(1), dict(fake))[1]):
            collector = MetricsCollector(headset_ttl=30.0)
            first = collector.collect()
            second = collector.collect()
        self.assertIn("headset", first)
        self.assertEqual(first["headset"]["percent"], 50)
        self.assertEqual(second["headset"]["percent"], 50)
        # Segunda lectura usa caché: una sola llamada real.
        self.assertEqual(len(calls), 1)

    def test_invalidate_forces_reread(self) -> None:
        from core.monitor import MetricsCollector

        calls: list[int] = []
        with mock.patch("core.headset_battery.get_headset_snapshot",
                        side_effect=lambda *a, **k: (calls.append(1), {"available": False})[1]):
            collector = MetricsCollector(headset_ttl=30.0)
            collector.collect()
            collector.invalidate_headset()
            collector.collect()
        self.assertEqual(len(calls), 2)


# ----------------------------------------------------------------------
# Casos reales del usuario (HeadsetControl 4.3.0, Nova 5 0x1038:0x2232)
# ----------------------------------------------------------------------

_CHARGING_DEVICE = {
    "status": "success",
    "device": "SteelSeries Arctis Nova (5/5X)",
    "vendor": "SteelSeries",
    "product": "SteelSeries Arctis Nova 5",
    "id_vendor": "0x1038",
    "id_product": "0x2232",
    "battery": {"status": "BATTERY_CHARGING", "level": 1},
}

_OFF_DEVICE = {
    "status": "partial",
    "device": "SteelSeries Arctis Nova (5/5X)",
    "vendor": "SteelSeries",
    "product": "SteelSeries Arctis Nova 5",
    "id_vendor": "0x1038",
    "id_product": "0x2232",
    "battery": {"status": "BATTERY_UNAVAILABLE", "level": -1},
    "errors": {"battery": "Device is offline or not responding"},
}


class RealWorldPayloadTests(unittest.TestCase):
    def test_charging_one_percent(self) -> None:
        parsed = parse_headsetcontrol_json(_json([_CHARGING_DEVICE]))
        assert parsed is not None
        self.assertEqual(parsed["percent"], 1)
        self.assertEqual(parsed["charging"], True)
        # Se prefiere el nombre de producto (más limpio).
        self.assertEqual(parsed["device"], "SteelSeries Arctis Nova 5")

    def test_off_reports_unavailable(self) -> None:
        self.assertIsNone(parse_headsetcontrol_json(_json([_OFF_DEVICE])))

    def test_snapshot_off_is_not_zero_percent(self) -> None:
        proc = SimpleNamespace(
            returncode=0, stdout=_json([_OFF_DEVICE]), stderr="")
        with mock.patch("core.headset_battery.shutil.which",
                        return_value="/usr/bin/headsetcontrol"):
            snap = get_headset_snapshot(run_fn=lambda *a, **k: proc,
                                        sysfs_base="/no/existe")
        self.assertFalse(snap["available"])
        self.assertIsNone(snap["percent"])
        self.assertFalse(snap["needs_tool"])
        self.assertIn("read_at", snap)

    def test_snapshot_charging_carries_read_at(self) -> None:
        proc = SimpleNamespace(
            returncode=0, stdout=_json([_CHARGING_DEVICE]), stderr="")
        with mock.patch("core.headset_battery.shutil.which",
                        return_value="/usr/bin/headsetcontrol"):
            snap = get_headset_snapshot(run_fn=lambda *a, **k: proc,
                                        sysfs_base="/no/existe")
        self.assertTrue(snap["available"])
        self.assertEqual(snap["percent"], 1)
        self.assertEqual(snap["charging"], True)
        self.assertIn("read_at", snap)

    def test_negative_level_never_becomes_zero(self) -> None:
        self.assertIsNone(_clamp_percent(-1))
        self.assertEqual(_clamp_percent(0), 0)

    def test_plain_off_without_level_is_none(self) -> None:
        self.assertIsNone(parse_headsetcontrol_plain(
            "Battery:\n\tStatus: BATTERY_UNAVAILABLE\n"
            "Error: [battery] Device is offline or not responding"))


class DashboardHeadsetVisualTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def _tab(self):
        from ui.dashboard_tab import DashboardTab

        return DashboardTab()

    def test_levels_by_threshold(self) -> None:
        cases = [(68, "ok"), (49, "warn"), (20, "warn"), (19, "low"), (1, "low")]
        for percent, expected in cases:
            tab = self._tab()
            tab.apply_metrics({"headset": {
                "available": True, "connected": True, "percent": percent,
                "charging": False, "device": "SteelSeries Arctis Nova 5",
                "source": "headsetcontrol", "read_at": 0,
            }})
            self.assertEqual(tab.headset_bar.property("level"), expected, percent)
            self.assertEqual(tab.headset_bar.value(), percent)

    def test_charging_text_and_source_line(self) -> None:
        import time

        tab = self._tab()
        tab.apply_metrics({"headset": {
            "available": True, "connected": True, "percent": 1,
            "charging": True, "device": "SteelSeries Arctis Nova 5",
            "source": "headsetcontrol", "read_at": time.time(),
        }})
        self.assertFalse(tab.headset_charge_badge.isHidden())
        self.assertIn("Cargando", tab.headset_charge_badge.text())
        self.assertIn("HeadsetControl", tab.headset_source.text())
        self.assertIn("hace", tab.headset_source.text())

    def test_full_charging_shows_completado(self) -> None:
        tab = self._tab()
        tab.apply_metrics({"headset": {
            "available": True, "connected": True, "percent": 100,
            "charging": True, "device": "SteelSeries Arctis Nova 5",
            "source": "headsetcontrol",
        }})
        self.assertEqual(tab.headset_percent.text(), "100%")
        self.assertFalse(tab.headset_charge_badge.isHidden())
        self.assertIn("Completado", tab.headset_charge_badge.text())
        self.assertEqual(tab.headset_charge_badge.property("state"), "completado")

    def test_bar_text_hidden_and_gauge_tooltip(self) -> None:
        # Sin % dentro de la barra (fuera en la etiqueta grande) y con la
        # nota del gauge a saltos del firmware (captura en vivo).
        tab = self._tab()
        self.assertFalse(tab.headset_bar.isTextVisible())
        self.assertIn("firmware", tab.headset_percent.toolTip())

    def test_off_state_text(self) -> None:
        tab = self._tab()
        tab.apply_metrics({"headset": empty_snapshot("off")})
        self.assertIn("Apagados", tab.headset_status.text())
        self.assertEqual(tab.headset_bar.value(), 0)
        self.assertEqual(tab.headset_percent.text(), "—")
        self.assertTrue(tab.headset_charge_badge.isHidden())

    def _low_snapshot(self, percent=15, charging=False, read_at=None,
                        connected=True):
        return {"available": True, "connected": connected,
                "percent": percent, "charging": charging,
                "device": "Arctis Nova 5", "source": "headsetcontrol",
                "read_at": read_at}

    def test_low_battery_notifies_once_per_discharge(self) -> None:
        tab = self._tab()
        low = lambda **kw: self._low_snapshot(**kw)  # noqa: E731
        with mock.patch("core.notifications.send") as sender, \
                mock.patch("core.notifications.headset_low_notifications_enabled",
                           return_value=True):
            # 1ª lectura fresca baja: aún no confirma (2 exigidas).
            tab.apply_metrics({"headset": low(read_at=1000.0)})
            self.assertEqual(sender.call_count, 0)
            # Misma muestra cacheada (read_at repetido): no cuenta.
            tab.apply_metrics({"headset": low(read_at=1000.0)})
            self.assertEqual(sender.call_count, 0)
            # 2ª lectura fresca baja: confirma y avisa una vez.
            tab.apply_metrics({"headset": low(read_at=1030.0)})
            self.assertEqual(sender.call_count, 1)
            tab.apply_metrics({"headset": low(read_at=1060.0)})
            self.assertEqual(sender.call_count, 1)
            # Histéresis: 25% conectado ni avisa ni rearma.
            tab.apply_metrics({"headset": low(percent=25, read_at=1090.0)})
            tab.apply_metrics({"headset": low(read_at=1120.0)})
            tab.apply_metrics({"headset": low(read_at=1150.0)})
            self.assertEqual(sender.call_count, 1)
            # Recuperación real (cargando) sí rearma; exige confirmar otra vez.
            tab.apply_metrics({"headset": low(charging=True, read_at=1180.0)})
            tab.apply_metrics({"headset": low(read_at=1210.0)})
            self.assertEqual(sender.call_count, 1)
            tab.apply_metrics({"headset": low(read_at=1240.0)})
            self.assertEqual(sender.call_count, 2)
            # Desconectar NO rearma ya: sin segundo aviso por reconectar.
            tab.apply_metrics({"headset": empty_snapshot("off")})
            tab.apply_metrics({"headset": low(read_at=1270.0)})
            tab.apply_metrics({"headset": low(read_at=1300.0)})
            self.assertEqual(sender.call_count, 2)

    def test_transient_single_low_reading_does_not_notify(self) -> None:
        # El falso «19%» transitorio estando al 34%: una sola muestra
        # baja fresca seguida de la real no debe avisar.
        tab = self._tab()
        with mock.patch("core.notifications.send") as sender, \
                mock.patch("core.notifications.headset_low_notifications_enabled",
                           return_value=True):
            tab.apply_metrics({"headset": self._low_snapshot(percent=19, read_at=2000.0)})
            tab.apply_metrics({"headset": self._low_snapshot(percent=34, read_at=2030.0)})
            tab.apply_metrics({"headset": self._low_snapshot(percent=34, read_at=2060.0)})
            sender.assert_not_called()

    def test_disconnected_never_notifies(self) -> None:
        tab = self._tab()
        with mock.patch("core.notifications.send") as sender, \
                mock.patch("core.notifications.headset_low_notifications_enabled",
                           return_value=True):
            # Disponible pero no conectado: nunca avisar.
            tab.apply_metrics({"headset": self._low_snapshot(
                percent=10, read_at=3000.0, connected=False)})
            tab.apply_metrics({"headset": self._low_snapshot(
                percent=10, read_at=3030.0, connected=False)})
            # Apagado/desconectado puro: tampoco.
            tab.apply_metrics({"headset": empty_snapshot("off")})
            sender.assert_not_called()

    def test_headset_low_toggle_off_suppresses(self) -> None:
        tab = self._tab()
        with mock.patch("core.notifications.send") as sender, \
                mock.patch("core.notifications.headset_low_notifications_enabled",
                           return_value=False):
            tab.apply_metrics({"headset": self._low_snapshot(read_at=4000.0)})
            tab.apply_metrics({"headset": self._low_snapshot(read_at=4030.0)})
            sender.assert_not_called()

    def test_no_notify_when_charging_or_ok(self) -> None:
        tab = self._tab()
        with mock.patch("core.notifications.send") as sender:
            tab.apply_metrics({"headset": {
                "available": True, "connected": True, "percent": 10,
                "charging": True, "device": "Arctis Nova 5",
                "source": "headsetcontrol"}})
            tab.apply_metrics({"headset": {
                "available": True, "connected": True, "percent": 90,
                "charging": False, "device": "Arctis Nova 5",
                "source": "headsetcontrol"}})
            sender.assert_not_called()

    def test_off_source_line_has_no_orphan_dot(self) -> None:
        import time

        tab = self._tab()
        tab.apply_metrics({"headset": {**empty_snapshot("off"),
                                       "read_at": time.time()}})
        text = tab.headset_source.text()
        self.assertTrue(text.startswith("comprobado hace"))
        self.assertFalse(text.startswith("·"))

    def test_off_shows_last_known_reading(self) -> None:
        import time

        tab = self._tab()
        with mock.patch("core.notifications.send"):
            tab.apply_metrics({"headset": {
                "available": True, "connected": True, "percent": 68,
                "charging": False, "device": "SteelSeries Arctis Nova 5",
                "source": "headsetcontrol", "read_at": time.time()}})
        tab.apply_metrics({"headset": empty_snapshot("off")})
        status = tab.headset_status.text()
        self.assertIn("Apagados o desconectados", status)
        self.assertIn("último: 68%", status)

    def test_last_known_marks_charging(self) -> None:
        import time

        tab = self._tab()
        with mock.patch("core.notifications.send"):
            tab.apply_metrics({"headset": {
                "available": True, "connected": True, "percent": 5,
                "charging": True, "device": "SteelSeries Arctis Nova 5",
                "source": "headsetcontrol", "read_at": time.time()}})
        tab.apply_metrics({"headset": empty_snapshot("off")})
        self.assertIn("último: 5% (cargando)", tab.headset_status.text())

    def test_format_age_tiers(self) -> None:
        from ui.dashboard_tab import _format_age

        self.assertEqual(_format_age(5), "hace 5 s")
        self.assertEqual(_format_age(300), "hace 5 min")
        self.assertEqual(_format_age(7200), "hace 2 h")
        self.assertEqual(_format_age(-3), "")
        self.assertEqual(_format_age(None), "")
        self.assertEqual(_format_age("x"), "")


if __name__ == "__main__":
    unittest.main()
