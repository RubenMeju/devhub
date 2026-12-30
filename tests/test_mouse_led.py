"""Tests de core.mouse_led (parsers, discovery y MouseLedGovernor)."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def _proc(returncode: int = 0, stdout: bytes = b"") -> SimpleNamespace:
    return SimpleNamespace(returncode=returncode, stdout=stdout)


class MouseLedParsersTests(unittest.TestCase):
    def test_parse_ratbag_list(self) -> None:
        from core.mouse_led import parse_ratbag_list

        text = "logitech-g203:  Logitech G203 Prodigy\n\nbasura\n: sin slug\n  otro:  Nombre\n"
        self.assertEqual(parse_ratbag_list(text), ["logitech-g203", "otro"])
        self.assertEqual(parse_ratbag_list(None), [])  # type: ignore[arg-type]
        self.assertEqual(parse_ratbag_list(""), [])

    def test_parse_led_get(self) -> None:
        from core.mouse_led import parse_led_get

        text = "LED: 0, depth: rgb, mode: cycle, duration: 6000, brightness: 127, color: AABBCC"
        parsed = parse_led_get(text)
        self.assertEqual(parsed["mode"], "cycle")
        self.assertEqual(parsed["color"], "aabbcc")
        self.assertEqual(parsed["brightness"], "127")
        self.assertEqual(parsed["duration"], "6000")
        self.assertEqual(parsed["rate"], "6000")
        parsed2 = parse_led_get("mode: on, rate: 1200")
        self.assertEqual(parsed2["rate"], "1200")
        self.assertNotIn("duration", parsed2)
        self.assertEqual(parse_led_get("nada"), {})
        self.assertEqual(parse_led_get(None), {})  # type: ignore[arg-type]

    def test_looks_like_g203(self) -> None:
        from core.mouse_led import _looks_like_g203

        self.assertTrue(_looks_like_g203("Bus 001 Device 002: 046d:c092"))
        self.assertTrue(_looks_like_g203("Model: Logitech G203 Prodigy"))
        self.assertTrue(_looks_like_g203("Logitech G102"))
        self.assertFalse(_looks_like_g203("Logitech MX Master"))
        self.assertFalse(_looks_like_g203(None))  # type: ignore[arg-type]

    def test_find_g203_device(self) -> None:
        from core import mouse_led

        def runner(argv, **_kw):  # type: ignore[no-untyped-def]
            if argv == ["ratbagctl", "list"]:
                return _proc(0, b"raton-raro: Mouse\nlogitech-g203: G203\n")
            if argv[-1] == "info":
                if argv[1] == "logitech-g203":
                    return _proc(0, b"Device: 046d:c092 Logitech G203")
                return _proc(0, b"Device: 1234:5678 Otro")
            return _proc(1)

        with mock.patch.object(mouse_led.shutil, "which", return_value="/usr/bin/ratbagctl"):
            self.assertEqual(mouse_led.find_g203_device(runner), "logitech-g203")
        with mock.patch.object(mouse_led.shutil, "which", return_value=None):
            self.assertIsNone(mouse_led.find_g203_device(runner))

        def raising_runner(argv, **_kw):  # type: ignore[no-untyped-def]
            raise OSError("boom")

        with mock.patch.object(mouse_led.shutil, "which", return_value="/bin/ratbagctl"):
            self.assertIsNone(mouse_led.find_g203_device(raising_runner))

    def test_resolve_openrgb_exe(self) -> None:
        from core import mouse_led

        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "OpenRGB.exe"
            exe.write_bytes(b"x")
            with mock.patch.dict(os.environ, {mouse_led.ENV_OPENRGB_EXE: str(exe)}, clear=False):
                self.assertEqual(mouse_led.resolve_openrgb_exe(), str(exe))
        with mock.patch.dict(os.environ, {mouse_led.ENV_OPENRGB_EXE: ""}, clear=False):
            with mock.patch.object(mouse_led.shutil, "which", return_value=None):
                with mock.patch.dict(
                    os.environ,
                    {"ProgramFiles": "/noexiste", "ProgramFiles(x86)": "/noexiste"},
                    clear=False,
                ):
                    self.assertIsNone(mouse_led.resolve_openrgb_exe())
            with mock.patch.object(
                mouse_led.shutil,
                "which",
                side_effect=lambda n: "/bin/openrgb" if n == "openrgb" else None,
            ):
                self.assertEqual(mouse_led.resolve_openrgb_exe(), "/bin/openrgb")

    def test_dlog_disabled_and_enabled(self) -> None:
        from core import mouse_led

        with mock.patch.dict(os.environ, {mouse_led.ENV_DEBUG: "0"}, clear=False):
            mouse_led.dlog("no escribe")
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "led.log"
            with (
                mock.patch.dict(os.environ, {mouse_led.ENV_DEBUG: "1"}, clear=False),
                mock.patch.object(mouse_led, "DEBUG_LOG", str(log_path)),
            ):
                mouse_led.dlog("hola")
            self.assertIn("hola", log_path.read_text(encoding="utf-8"))


class MouseLedGovernorTests(unittest.TestCase):
    def setUp(self) -> None:
        self._env = mock.patch.dict(os.environ, {}, clear=False)
        self._env.start()
        os.environ.pop("DEVHUB_NO_MOUSE_LED", None)
        os.environ.pop("DEVHUB_MOUSE_LED_DEBUG", None)

    def tearDown(self) -> None:
        self._env.stop()

    def test_acquire_disabled_by_env(self) -> None:
        from core.mouse_led import ENV_DISABLE, MouseLedGovernor

        os.environ[ENV_DISABLE] = "1"
        gov = MouseLedGovernor()
        self.assertFalse(gov.acquire())
        self.assertFalse(gov.is_active)

    def test_acquire_release_linux_success_idempotent(self) -> None:
        from core.mouse_led import MouseLedGovernor

        gov = MouseLedGovernor()
        with (
            mock.patch("core.platform_utils.is_windows", return_value=False),
            mock.patch.object(gov, "_acquire_linux", return_value=True),
            mock.patch.object(gov, "_release_linux") as rel,
        ):
            self.assertTrue(gov.acquire())
            self.assertTrue(gov.is_active)
            # Idempotente: ya apagado no vuelve a escribir.
            self.assertTrue(gov.acquire())
            gov.release()
            rel.assert_called_once()
            self.assertFalse(gov.is_active)
            self.assertIsNone(gov._backend)
            # Release sin estar activo no falla.
            gov.release()

    def test_acquire_linux_hid_preferred(self) -> None:
        from core.mouse_led import MouseLedGovernor

        gov = MouseLedGovernor()
        with mock.patch.object(gov, "_acquire_hid", return_value=True):
            self.assertTrue(gov._acquire_linux())

    def test_acquire_linux_ratbag_fallback_and_release(self) -> None:
        from core import mouse_led

        gov = mouse_led.MouseLedGovernor()
        with (
            mock.patch.object(gov, "_acquire_hid", return_value=False),
            mock.patch.object(mouse_led.shutil, "which", return_value="/usr/bin/ratbagctl"),
            mock.patch.object(gov, "_linux_device_get", return_value="dev0"),
            mock.patch.object(
                gov,
                "_linux_led_get",
                return_value={
                    "mode": "cycle",
                    "color": "aabbcc",
                    "brightness": "127",
                    "rate": "6000",
                },
            ),
            mock.patch.object(gov, "_linux_led_set", return_value=True) as setter,
        ):
            self.assertTrue(gov._acquire_linux())
            self.assertEqual(gov._backend, "ratbag")
            self.assertEqual(gov._linux_saved["mode"], "cycle")
            gov._linux_device = "dev0"
            setter.reset_mock()
            gov._release_linux()
            calls = [c.args[1] for c in setter.call_args_list]
            self.assertIn(["mode", "cycle"], calls)
            self.assertIn(["color", "aabbcc"], calls)
            self.assertIn(["brightness", "127"], calls)
            self.assertIn(["rate", "6000"], calls)

    def test_acquire_linux_ratbag_already_off_and_missing(self) -> None:
        from core import mouse_led

        gov = mouse_led.MouseLedGovernor()
        with (
            mock.patch.object(gov, "_acquire_hid", return_value=False),
            mock.patch.object(mouse_led.shutil, "which", return_value="/usr/bin/ratbagctl"),
            mock.patch.object(gov, "_linux_device_get", return_value="dev0"),
            mock.patch.object(gov, "_linux_led_get", return_value={"mode": "off"}),
        ):
            self.assertTrue(gov._acquire_linux())
            self.assertIsNone(gov._linux_saved)
            self.assertEqual(gov._backend, "ratbag")
        with (
            mock.patch.object(gov, "_acquire_hid", return_value=False),
            mock.patch.object(mouse_led.shutil, "which", return_value=None),
        ):
            self.assertFalse(gov._acquire_linux())
        with (
            mock.patch.object(gov, "_acquire_hid", return_value=False),
            mock.patch.object(mouse_led.shutil, "which", return_value="/usr/bin/ratbagctl"),
            mock.patch.object(gov, "_linux_device_get", return_value=None),
        ):
            self.assertFalse(gov._acquire_linux())

    def test_linux_led_get_and_set(self) -> None:
        from core.mouse_led import MouseLedGovernor

        gov = MouseLedGovernor()
        with mock.patch.object(
            gov,
            "_run",
            side_effect=[_proc(1), _proc(0, b"mode: breathing, color: 112233")],
        ):
            parsed = gov._linux_led_get("dev0")
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["mode"], "breathing")  # type: ignore[index]
        with mock.patch.object(gov, "_run", side_effect=[_proc(1), _proc(0)]):
            self.assertTrue(gov._linux_led_set("dev0", ["mode", "off"]))
        with mock.patch.object(gov, "_run", return_value=_proc(1)):
            self.assertFalse(gov._linux_led_set("dev0", ["mode", "off"]))
        with mock.patch.object(gov, "_run", return_value=None):
            self.assertIsNone(gov._linux_led_get("dev0"))

    def test_hid_linux_paths(self) -> None:
        from core import mouse_led, mouse_led_hid as hid

        gov = mouse_led.MouseLedGovernor()
        with (
            mock.patch("core.platform_utils.is_windows", return_value=False),
            mock.patch.object(hid, "find_g203_hidraw", return_value=None),
        ):
            self.assertFalse(gov._acquire_hid())
            self.assertGreater(gov._hid_unavailable_until, 0.0)
            # Caché negativa: no vuelve a escanear dentro del TTL.
            with mock.patch.object(hid, "find_g203_hidraw") as find:
                self.assertFalse(gov._acquire_hid())
                find.assert_not_called()

        gov2 = mouse_led.MouseLedGovernor()
        with (
            mock.patch("core.platform_utils.is_windows", return_value=False),
            mock.patch.object(hid, "find_g203_hidraw", return_value=("/dev/hidraw0", 0xC092)),
            mock.patch.object(hid, "hidraw_writable", return_value=False),
            mock.patch.object(hid, "install_udev_rules") as install,
        ):
            self.assertFalse(gov2._acquire_hid())
            install.assert_called_once()

        gov3 = mouse_led.MouseLedGovernor()
        saved = bytes([0x11, 0x02]) + bytes(62)
        with (
            mock.patch("core.platform_utils.is_windows", return_value=False),
            mock.patch.object(hid, "find_g203_hidraw", return_value=("/dev/hidraw0", 0xC092)),
            mock.patch.object(hid, "hidraw_writable", return_value=True),
            mock.patch.object(hid, "linux_get_report", return_value=saved),
            mock.patch.object(hid, "valid_saved_packet", return_value=True),
            mock.patch.object(hid, "build_off_packet", return_value=b"off"),
            mock.patch.object(hid, "build_cycle_packet", return_value=b"cycle"),
            mock.patch.object(hid, "linux_write_mode", return_value=True) as write,
        ):
            self.assertTrue(gov3._acquire_hid())
            self.assertEqual(gov3._backend, "hid")
            write.assert_called_once_with("/dev/hidraw0", 0xC092, b"off")
            write.reset_mock()
            gov3._release_hid()
            write.assert_called_once_with("/dev/hidraw0", 0xC092, saved)

        gov4 = mouse_led.MouseLedGovernor()
        gov4._hid_node = "/dev/hidraw0"
        gov4._hid_pid = 0xC092
        with (
            mock.patch("core.platform_utils.is_windows", return_value=False),
            mock.patch.object(hid, "build_cycle_packet", return_value=b"cycle"),
            mock.patch.object(hid, "linux_write_mode", return_value=True) as write,
        ):
            gov4._release_hid()
            write.assert_called_once_with("/dev/hidraw0", 0xC092, b"cycle")

    def test_windows_openrgb_paths(self) -> None:
        from core import mouse_led

        gov = mouse_led.MouseLedGovernor()
        with (
            mock.patch.object(gov, "_acquire_hid", return_value=False),
            mock.patch.object(gov, "_openrgb_apply", return_value=True) as apply,
        ):
            self.assertTrue(gov._acquire_windows())
            self.assertEqual(gov._backend, "openrgb")
            apply.reset_mock()
            gov._release_windows()
            apply.assert_called_once_with(mouse_led.ON_PROFILE)
        with (
            mock.patch.object(gov, "_acquire_hid", return_value=False),
            mock.patch.object(gov, "_openrgb_apply", return_value=False),
        ):
            self.assertFalse(gov._acquire_windows())
        with (
            mock.patch.object(gov, "_openrgb_exe_get", return_value="/bin/openrgb"),
            mock.patch.object(gov, "_run", return_value=_proc(0)),
        ):
            self.assertTrue(gov._openrgb_apply("devhub-off"))
        with mock.patch.object(gov, "_openrgb_exe_get", return_value=None):
            self.assertFalse(gov._openrgb_apply("devhub-off"))
        with (
            mock.patch("core.platform_utils.is_windows", return_value=True),
            mock.patch.object(gov, "_acquire_hid", return_value=True),
        ):
            self.assertTrue(gov._acquire_windows())
        gov2 = mouse_led.MouseLedGovernor()
        gov2._backend = "hid"
        with mock.patch.object(gov2, "_release_hid") as rel:
            gov2._release_windows()
            rel.assert_called_once()

    def test_windows_hid_paths(self) -> None:
        from core import mouse_led, mouse_led_hid as hid

        gov = mouse_led.MouseLedGovernor()
        with (
            mock.patch("core.platform_utils.is_windows", return_value=True),
            mock.patch.object(hid, "windows_find_g203", return_value=None),
        ):
            self.assertFalse(gov._acquire_hid())
        with (
            mock.patch("core.platform_utils.is_windows", return_value=True),
            mock.patch.object(hid, "windows_find_g203", return_value=0xC092),
            mock.patch.object(hid, "build_off_packet", return_value=b"off"),
            mock.patch.object(hid, "windows_write_mode", return_value=True) as write,
        ):
            self.assertTrue(gov._acquire_hid())
            self.assertEqual(gov._hid_pid, 0xC092)
            write.reset_mock()
            with (
                mock.patch.object(hid, "build_cycle_packet", return_value=b"cycle"),
            ):
                gov._release_hid()
                write.assert_called_once_with(0xC092, b"cycle")


if __name__ == "__main__":
    unittest.main()
