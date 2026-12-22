"""Tests de core/mouse_led_hid.py (HID directo, stdlib).

Sin hardware real: sysfs falso en tmp_path, ioctl simulado y nodos
fichero. Nunca toca /dev ni /etc.
"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
_TESTS_DIR = Path(__file__).resolve().parent
if str(_TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(_TESTS_DIR))

from core.mouse_led_hid import (  # noqa: E402
    REPORT_ID,
    REPORT_LEN,
    build_cycle_packet,
    build_off_packet,
    build_prologue_packet,
    bundled_rules_path,
    find_g203_hidraw,
    hid_iocg_feature,
    hid_iocs_feature,
    hidraw_writable,
    install_udev_rules,
    linux_get_report,
    linux_write_report,
    rules_body,
    udev_rules_ok,
    valid_saved_packet,
    windows_find_g203,
    windows_write_report,
)


class DlogSymlinkTests(unittest.TestCase):
    def test_dlog_refuses_symlink_at_debug_path(self) -> None:
        if not getattr(os, "O_NOFOLLOW", 0):
            self.skipTest("O_NOFOLLOW no disponible en esta plataforma")
        import tempfile

        from core import mouse_led

        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "victim.log"
            target.write_text("contenido previo\n", encoding="utf-8")
            link = Path(tmp) / "devhub-mouse-led.log"
            link.symlink_to(target)
            with mock.patch.object(mouse_led, "DEBUG_LOG", str(link)), \
                mock.patch.dict(os.environ, {"DEVHUB_MOUSE_LED_DEBUG": "1"}):
                mouse_led.dlog("traza que no debe seguir el enlace")
            self.assertEqual(
                target.read_text(encoding="utf-8"), "contenido previo\n"
            )


class PacketTests(unittest.TestCase):
    def test_prologue_packet_matches_upstream(self) -> None:
        # Prólogo «desactivar memoria onboard» de g203-led/gdevd
        # (10ff0e5b010305), acolchado a 20 bytes para hidraw.
        # Verificado en hardware (c092): sin prólogo el firmware
        # ignora el cambio de modo y el LED nunca se apagaba.
        self.assertEqual(
            build_prologue_packet().hex(), "10ff0e5b010305" + "00" * 13
        )

    def test_off_lightsync_is_solid_black(self) -> None:
        # Lightsync no tiene modo «off» (0x00 lo ignora el firmware):
        # apagar = sólido negro (modo 01, color 000000, byte16=01),
        # cabecera 0x1b de g203-led. Verificado en un c092 real.
        self.assertEqual(
            build_off_packet(0xC092).hex(),
            "11ff0e1b0001" + "00" * 10 + "01" + "00" * 3,
        )
        # Segunda revisión del Lightsync: mismo formato.
        self.assertEqual(build_off_packet(0xC09D), build_off_packet(0xC092))

    def test_off_prodigy_matches_wiki(self) -> None:
        self.assertEqual(
            build_off_packet(0xC084).hex(),
            "11ff0e3c00000000000000000000000000000000",
        )

    def test_off_unknown_pid_defaults_to_lightsync(self) -> None:
        self.assertEqual(build_off_packet(0xFFFF), build_off_packet(0xC092))

    def test_cycle_defaults(self) -> None:
        pkt = build_cycle_packet(0xC092)
        self.assertEqual(len(pkt), REPORT_LEN)
        self.assertEqual(pkt[0], REPORT_ID)
        # Cabecera Lightsync 0x1B (antes 0x10: el firmware la ignora
        # y el LED no volvía al salir de pantalla completa).
        self.assertEqual(pkt[3], 0x1B)
        self.assertEqual((pkt[5], pkt[11], pkt[12], pkt[13]), (0x02, 0x13, 0x88, 0x64))
        self.assertEqual(pkt[16], 0x01)

    def test_cycle_custom_and_clamped(self) -> None:
        pkt = build_cycle_packet(0xC092, speed_ms=1000, brightness_pct=1)
        self.assertEqual((pkt[11], pkt[12], pkt[13]), (0x03, 0xE8, 0x01))
        pkt = build_cycle_packet(0xC092, speed_ms=999999, brightness_pct=999)
        self.assertEqual((pkt[11], pkt[12], pkt[13]), (0xFF, 0xFF, 0x64))
        pkt = build_cycle_packet(0xC092, speed_ms="x", brightness_pct=None)
        self.assertEqual((pkt[11], pkt[12], pkt[13]), (0x13, 0x88, 0x64))

    def test_valid_saved_packet(self) -> None:
        self.assertTrue(valid_saved_packet(build_off_packet(0xC092)))
        self.assertTrue(valid_saved_packet(build_cycle_packet(0xC084)))
        self.assertFalse(valid_saved_packet(None))
        self.assertFalse(valid_saved_packet(b"short"))
        self.assertFalse(valid_saved_packet(bytes(REPORT_LEN)))
        garbage = bytearray(REPORT_LEN)
        garbage[0] = REPORT_ID
        self.assertFalse(valid_saved_packet(garbage))


class IoctlNumberTests(unittest.TestCase):
    def test_matches_kernel_constants(self) -> None:
        # _IOC(dir,size,'H',nr): valores comprobables contra hidraw.h.
        self.assertEqual(hid_iocs_feature(20), 0xC0144806)
        self.assertEqual(hid_iocg_feature(20), 0x80144807)


def _make_hidraw(
    base: Path,
    name: str,
    hid_id: str,
    ifnum: int | None,
    sub: int | None = None,
    proto: int | None = None,
) -> None:
    # Estructura real: <base>/<n>/device -> <hid>/ ; <hid>/.. = <iface>/.
    real_iface = base / f"iface-{name}"
    real_hid = real_iface / "hiddev"
    real_hid.mkdir(parents=True, exist_ok=True)
    (real_hid / "uevent").write_text(
        f"HID_ID={hid_id}\nHID_NAME=Fake\n", encoding="utf-8"
    )
    if ifnum is not None:
        (real_iface / "bInterfaceNumber").write_text(f"{ifnum:02d}\n", encoding="utf-8")
    if sub is not None:
        (real_iface / "bInterfaceSubClass").write_text(f"{sub:02d}\n", encoding="utf-8")
    if proto is not None:
        (real_iface / "bInterfaceProtocol").write_text(f"{proto:02d}\n", encoding="utf-8")
    (base / name).mkdir(exist_ok=True)
    os.symlink(str(real_hid), base / name / "device")


class DiscoveryTests(unittest.TestCase):
    def test_prefers_vendor_interface(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "hidraw"
            dev = Path(tmp) / "dev"
            base.mkdir()
            dev.mkdir()
            _make_hidraw(base, "hidraw0", "0003:0000046D:0000C092", 0, 1, 2)
            _make_hidraw(base, "hidraw1", "0003:0000046D:0000C092", 1, 0, 0)
            _make_hidraw(base, "hidraw2", "0003:00001337:0000BEEF", 1, 0, 0)
            found = find_g203_hidraw(sysfs_base=str(base), dev_base=str(dev))
            self.assertIsNotNone(found)
            assert found is not None
            node, pid = found
            self.assertEqual((node, pid), (str(dev / "hidraw1"), 0xC092))

    def test_falls_back_to_interface_one(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "hidraw"
            dev = Path(tmp) / "dev"
            base.mkdir()
            dev.mkdir()
            # Sin ficheros sub/proto: cae al interfaz 1.
            _make_hidraw(base, "hidraw0", "0003:0000046D:0000C084", 1)
            found = find_g203_hidraw(sysfs_base=str(base), dev_base=str(dev))
            self.assertIsNotNone(found)
            assert found is not None
            self.assertEqual(found[1], 0xC084)

    def test_no_match_is_none(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "hidraw"
            dev = Path(tmp) / "dev"
            base.mkdir()
            dev.mkdir()
            _make_hidraw(base, "hidraw0", "0003:00001337:0000BEEF", 1, 0, 0)
            self.assertIsNone(find_g203_hidraw(sysfs_base=str(base), dev_base=str(dev)))
            self.assertIsNone(
                find_g203_hidraw(sysfs_base=str(base / "missing"), dev_base=str(dev))
            )

    def test_hidraw_writable(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            node = Path(tmp) / "hidraw9"
            node.write_bytes(b"")
            self.assertTrue(hidraw_writable(str(node)))
            self.assertFalse(hidraw_writable(str(Path(tmp) / "nope")))
            self.assertFalse(hidraw_writable(""))


class LinuxModeTests(unittest.TestCase):
    def test_mode_sends_prologue_first_on_lightsync(self) -> None:
        from core.mouse_led_hid import build_prologue_packet, linux_write_mode

        seen: list[bytes] = []
        with mock.patch(
            "core.mouse_led_hid.linux_write_report",
            side_effect=lambda node, pkt: bool(seen.append(bytes(pkt))) or True,
        ):
            self.assertTrue(linux_write_mode("/dev/hidraw8", 0xC092, bytes(20)))
            self.assertEqual(seen[0], build_prologue_packet())
            self.assertEqual(len(seen), 2)

    def test_mode_skips_prologue_on_prodigy(self) -> None:
        from core.mouse_led_hid import linux_write_mode

        seen: list[bytes] = []
        with mock.patch(
            "core.mouse_led_hid.linux_write_report",
            side_effect=lambda node, pkt: bool(seen.append(bytes(pkt))) or True,
        ):
            self.assertTrue(linux_write_mode("/dev/hidraw8", 0xC084, bytes(20)))
            self.assertEqual(len(seen), 1)

    def test_windows_mode_sends_prologue_first(self) -> None:
        from core.mouse_led_hid import build_prologue_packet, windows_write_mode

        seen: list[bytes] = []
        with mock.patch(
            "core.mouse_led_hid.windows_write_report",
            side_effect=lambda pkt: bool(seen.append(bytes(pkt))) or True,
        ):
            self.assertTrue(windows_write_mode(0xC092, bytes(20)))
            self.assertEqual(seen[0], build_prologue_packet())


@unittest.skipIf(os.name == "nt", "ioctl de /dev/hidraw solo existe en Linux")
class LinuxIoTests(unittest.TestCase):
    def test_write_roundtrip_to_file(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            node = str(Path(tmp) / "hidraw9")
            Path(node).write_bytes(b"")
            pkt = build_off_packet(0xC092)
            self.assertTrue(linux_write_report(node, pkt))
            self.assertEqual(Path(node).read_bytes(), pkt)

    def test_write_rejects_bad_packets(self) -> None:
        self.assertFalse(linux_write_report("/tmp/nope", b"short"))
        self.assertFalse(linux_write_report("/tmp/nope", build_off_packet(0xC092)))

    def test_get_report_uses_ioctl(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            node = str(Path(tmp) / "hidraw9")
            Path(node).write_bytes(b"")
            pkt = build_cycle_packet(0xC092)
            with mock.patch("fcntl.ioctl", return_value=pkt) as ioctl:
                self.assertEqual(linux_get_report(node), pkt)
                ioctl.assert_called_once()
            with mock.patch("fcntl.ioctl", side_effect=OSError("deny")):
                self.assertIsNone(linux_get_report(node))
            self.assertIsNone(linux_get_report(str(Path(tmp) / "nope")))


class UdevTests(unittest.TestCase):
    def test_bundled_rules_match_body(self) -> None:
        src = bundled_rules_path()
        self.assertIsNotNone(src)
        assert src is not None
        self.assertEqual(
            src.read_text(encoding="utf-8", errors="replace"), rules_body()
        )

    def test_rules_body_covers_all_pids(self) -> None:
        body = rules_body()
        for pid in ("c084", "c092", "c09d"):
            self.assertIn(pid, body)
        self.assertIn('TAG+="uaccess"', body)

    def test_ok_when_installed(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "60-devhub-g203.rules"
            target.write_text(rules_body(), encoding="utf-8")
            with mock.patch(
                "core.mouse_led_hid.system_rules_path", return_value=target
            ):
                self.assertTrue(udev_rules_ok())
            target.write_text("otra cosa\n", encoding="utf-8")
            with mock.patch(
                "core.mouse_led_hid.system_rules_path", return_value=target
            ):
                self.assertFalse(udev_rules_ok())

    def test_install_noop_when_ok(self) -> None:
        with mock.patch(
            "core.mouse_led_hid.udev_rules_ok", return_value=True
        ), mock.patch("subprocess.Popen") as popen:
            self.assertTrue(install_udev_rules())
            popen.assert_not_called()

    def test_install_spawns_pkexec_detached(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "60-devhub-g203.rules"
            # Bytes exactos, no write_text: en Windows este traduce
            # "\n" a CRLF y la verificacion byte a byte de
            # install_udev_rules rechazaria el propio fixture valido
            # (fallo visto solo en test-fast-windows de CI).
            src.write_bytes(rules_body().encode("utf-8"))
            target = Path(tmp) / "system.rules"
            seen: list = []

            def _fake_popen(argv, **kwargs):
                seen.append((argv, kwargs))
                return mock.Mock()

            def _which(cmd=None, *_a, **_k):
                return {
                    "pkexec": "/usr/bin/pkexec",
                    "udevadm": "/usr/sbin/udevadm",
                }.get(cmd)

            with mock.patch(
                "core.mouse_led_hid.udev_rules_ok", return_value=False
            ), mock.patch(
                "core.mouse_led_hid.bundled_rules_path", return_value=src
            ), mock.patch(
                "core.mouse_led_hid.system_rules_path", return_value=target
            ), mock.patch(
                "shutil.which", side_effect=_which
            ):
                self.assertTrue(install_udev_rules(run_fn=_fake_popen))
            # Tres argv fijos vía pkexec (install + reload + trigger),
            # sin shell (`sh -c`) en ninguno.
            self.assertEqual(len(seen), 3)
            for argv, kwargs in seen:
                self.assertEqual(argv[0], "pkexec")
                self.assertNotIn("sh", argv)
                self.assertNotIn("-c", argv)
                self.assertTrue(kwargs.get("start_new_session"))
            first = seen[0][0]
            self.assertEqual(first[1:4], ["install", "-m", "0644"])
            # Anti-TOCTOU: pkexec copia un temporal privado con los
            # bytes verificados, nunca la ruta del bundle.
            install_src = Path(first[4])
            self.assertNotEqual(install_src, src)
            self.assertTrue(install_src.name.startswith("devhub-udev-"))
            self.assertEqual(
                install_src.read_bytes(), rules_body().encode("utf-8")
            )
            install_src.unlink(missing_ok=True)
            self.assertIn(str(target), first)
            self.assertIn("udevadm", seen[1][0][1])
            self.assertEqual(seen[1][0][2:], ["control", "--reload-rules"])
            self.assertEqual(
                seen[2][0][2:],
                ["trigger", "--subsystem-match=hidraw", "--action=change"],
            )

    def test_install_rejects_mismatched_bundle(self) -> None:
        # Un bundle sustituido (contenido distinto de rules_body())
        # no debe copiarse como root vía pkexec.
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "60-devhub-g203.rules"
            src.write_text('RUN+="evil"\n', encoding="utf-8")
            target = Path(tmp) / "system.rules"
            seen: list = []

            def _fake_popen(argv, **kwargs):
                seen.append(argv)
                return mock.Mock()

            with mock.patch(
                "core.mouse_led_hid.udev_rules_ok", return_value=False
            ), mock.patch(
                "core.mouse_led_hid.bundled_rules_path", return_value=src
            ), mock.patch(
                "core.mouse_led_hid.system_rules_path", return_value=target
            ), mock.patch(
                "shutil.which", return_value="/usr/bin/pkexec"
            ):
                self.assertFalse(install_udev_rules(run_fn=_fake_popen))
            self.assertEqual(seen, [])

    def test_install_without_pkexec_is_false(self) -> None:
        with mock.patch(
            "core.mouse_led_hid.udev_rules_ok", return_value=False
        ), mock.patch("shutil.which", return_value=None):
            self.assertFalse(install_udev_rules())


class GovernorHidTests(unittest.TestCase):
    """El governor prefiere HID directo; el rescate es silencioso."""

    def setUp(self) -> None:
        os.environ.pop("DEVHUB_NO_MOUSE_LED", None)

    def tearDown(self) -> None:
        os.environ.pop("DEVHUB_NO_MOUSE_LED", None)

    def test_linux_hid_first_with_saved_restore(self) -> None:
        from core.mouse_led import MouseLedGovernor
        from core.mouse_led_hid import (
            build_cycle_packet,
            build_off_packet,
            build_prologue_packet,
        )

        gov = MouseLedGovernor()
        saved = build_cycle_packet(0xC092)
        written: list[bytes] = []
        with mock.patch(
            "core.platform_utils.is_windows", return_value=False
        ), mock.patch(
            "core.mouse_led_hid.find_g203_hidraw",
            return_value=("/dev/hidraw8", 0xC092),
        ), mock.patch(
            "core.mouse_led_hid.hidraw_writable", return_value=True
        ), mock.patch(
            "core.mouse_led_hid.linux_get_report", return_value=saved
        ), mock.patch(
            "core.mouse_led_hid.linux_write_report",
            side_effect=lambda node, pkt: bool(written.append(bytes(pkt))) or True,
        ):
            self.assertTrue(gov.acquire())
            self.assertTrue(gov.is_active)
            self.assertEqual(gov._backend, "hid")
            # Prólogo + apagado.
            self.assertEqual(written[0], build_prologue_packet())
            self.assertEqual(written[1], build_off_packet(0xC092))
            n_calls = len(written)
            self.assertTrue(gov.acquire())
            self.assertEqual(len(written), n_calls)
            gov.release()
            self.assertFalse(gov.is_active)
            # Restaura el estado exacto capturado.
            self.assertEqual(written[-1], saved)

    def test_linux_hid_without_saved_restores_cycle(self) -> None:
        from core.mouse_led import MouseLedGovernor
        from core.mouse_led_hid import build_cycle_packet, build_off_packet

        gov = MouseLedGovernor()
        written: list[bytes] = []
        with mock.patch(
            "core.platform_utils.is_windows", return_value=False
        ), mock.patch(
            "core.mouse_led_hid.find_g203_hidraw",
            return_value=("/dev/hidraw8", 0xC084),
        ), mock.patch(
            "core.mouse_led_hid.hidraw_writable", return_value=True
        ), mock.patch(
            "core.mouse_led_hid.linux_get_report", return_value=None
        ), mock.patch(
            "core.mouse_led_hid.linux_write_mode",
            side_effect=lambda node, pid, pkt: bool(
                written.append(bytes(pkt))
            ) or True,
        ):
            self.assertTrue(gov.acquire())
            gov.release()
            self.assertEqual(written[0], build_off_packet(0xC084))
            self.assertEqual(written[-1], build_cycle_packet(0xC084))

    def test_linux_denied_triggers_udev_once(self) -> None:
        from core.mouse_led import MouseLedGovernor

        gov = MouseLedGovernor()
        with mock.patch(
            "core.platform_utils.is_windows", return_value=False
        ), mock.patch(
            "core.mouse_led_hid.find_g203_hidraw",
            return_value=("/dev/hidraw8", 0xC092),
        ), mock.patch(
            "core.mouse_led_hid.hidraw_writable", return_value=False
        ), mock.patch(
            "core.mouse_led_hid.install_udev_rules"
        ) as install, mock.patch(
            "shutil.which", return_value=None
        ):
            # Sin ratbag tampoco: no hay nada más que intentar.
            self.assertFalse(gov.acquire())
            install.assert_called_once_with()
            self.assertFalse(gov.acquire())
            install.assert_called_once_with()
            gov.release()

    def test_hid_unavailable_cache_expires_within_session(self) -> None:
        """La caché negativa HID expira a los HID_UNAVAILABLE_TTL_S:
        tras instalarse la regla udev, el reintento adquiere en la
        misma sesión de FS sin pasar por release()."""
        from core.mouse_led import MouseLedGovernor

        gov = MouseLedGovernor()
        writable = {"ok": False}
        with mock.patch(
            "core.platform_utils.is_windows", return_value=False
        ), mock.patch(
            "core.mouse_led_hid.find_g203_hidraw",
            return_value=("/dev/hidraw8", 0xC092),
        ) as find, mock.patch(
            "core.mouse_led_hid.hidraw_writable",
            side_effect=lambda node: writable["ok"],
        ), mock.patch(
            "core.mouse_led_hid.install_udev_rules"
        ) as install, mock.patch(
            "core.mouse_led_hid.linux_get_report", return_value=None
        ), mock.patch(
            "core.mouse_led_hid.linux_write_mode", return_value=True
        ), mock.patch(
            "shutil.which", return_value=None
        ):
            # Sin permiso: instala la regla y cachea el fallo.
            self.assertFalse(gov.acquire())
            install.assert_called_once_with()
            self.assertEqual(find.call_count, 1)
            # El trigger de udev ya dio permiso, pero el TTL sigue
            # activo: no reescanea todavía.
            writable["ok"] = True
            self.assertFalse(gov.acquire())
            self.assertEqual(find.call_count, 1)
            # TTL expirado: reescanea y adquiere sin release().
            gov._hid_unavailable_until = 0.0
            self.assertTrue(gov.acquire())
            self.assertTrue(gov.is_active)
            self.assertEqual(find.call_count, 2)

    def test_udev_attempt_reset_by_release(self) -> None:
        """release() rearme el intento de regla udev: si el usuario
        canceló el pkexec, el próximo FS vuelve a preguntar en vez
        de no intentarlo nunca más en la vida de la app."""
        from core.mouse_led import MouseLedGovernor

        gov = MouseLedGovernor()
        with mock.patch(
            "core.platform_utils.is_windows", return_value=False
        ), mock.patch(
            "core.mouse_led_hid.find_g203_hidraw",
            return_value=("/dev/hidraw8", 0xC092),
        ), mock.patch(
            "core.mouse_led_hid.hidraw_writable", return_value=False
        ), mock.patch(
            "core.mouse_led_hid.install_udev_rules"
        ) as install, mock.patch(
            "shutil.which", return_value=None
        ):
            self.assertFalse(gov.acquire())
            install.assert_called_once_with()
            gov.release()
            self.assertFalse(gov.acquire())
            self.assertEqual(install.call_count, 2)

    def test_windows_hid_first(self) -> None:
        from core.mouse_led import MouseLedGovernor
        from core.mouse_led_hid import (
            build_cycle_packet,
            build_off_packet,
            build_prologue_packet,
        )
        gov = MouseLedGovernor()
        written: list[bytes] = []
        with mock.patch(
            "core.platform_utils.is_windows", return_value=True
        ), mock.patch(
            "core.mouse_led_hid.windows_find_g203", return_value=0xC092
        ), mock.patch(
            "core.mouse_led_hid.windows_write_report",
            side_effect=lambda pkt: bool(written.append(bytes(pkt))) or True,
        ), mock.patch(
            "core.mouse_led_hid._windows_g203_paths", return_value=[]
        ):
            self.assertTrue(gov.acquire())
            self.assertEqual(gov._backend, "hid")
            self.assertEqual(written[0], build_prologue_packet())
            self.assertEqual(written[1], build_off_packet(0xC092))
            gov.release()
            self.assertEqual(written[-1], build_cycle_packet(0xC092))


class WindowsStubTests(unittest.TestCase):
    def test_noop_off_windows(self) -> None:
        # En Linux (CI y Mint) las vías Windows devuelven False/None.
        if os.name == "nt":
            self.skipTest("Solo comprobación stub fuera de Windows")
        self.assertIsNone(windows_find_g203())
        self.assertFalse(windows_write_report(build_off_packet(0xC092)))
        self.assertFalse(windows_write_report(b"bad"))


if __name__ == "__main__":
    unittest.main()
