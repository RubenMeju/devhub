"""Tests del backend dual de core/notifications.py."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core import notifications as nt  # noqa: E402
from core import platform_utils as pu  # noqa: E402


class NotificationsLinuxTests(unittest.TestCase):
    def setUp(self) -> None:
        # send() lee la config REAL (notifications.enabled): sin este
        # parche el resultado depende del host (un usuario con las
        # notificaciones desactivadas haría fallar estos tests).
        patcher = mock.patch(
            "core.config.load_config",
            return_value={"notifications": {"enabled": True, "expire_ms": 8000}},
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self) -> None:
        nt.set_tray_notifier(None)

    def test_linux_uses_notify_send_when_available(self) -> None:
        if pu.is_windows():
            self.skipTest("Solo Linux")
        with mock.patch.object(nt.shutil, "which", return_value="/usr/bin/notify-send"):
            with mock.patch.object(nt.subprocess, "Popen") as popen:
                self.assertTrue(nt.send("Hola", "mundo"))
                popen.assert_called_once()

    def test_linux_returns_false_without_notify_send(self) -> None:
        if pu.is_windows():
            self.skipTest("Solo Linux")
        with mock.patch.object(nt.shutil, "which", return_value=None):
            self.assertFalse(nt.send("Hola", "mundo"))


class NotificationsWindowsTests(unittest.TestCase):
    def setUp(self) -> None:
        patcher = mock.patch(
            "core.config.load_config",
            return_value={"notifications": {"enabled": True, "expire_ms": 8000}},
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self) -> None:
        nt.set_tray_notifier(None)

    def test_windows_delegates_to_tray_notifier(self) -> None:
        received: list[tuple[str, str, str]] = []

        def fake_notifier(title: str, body: str, urgency: str) -> bool:
            received.append((title, body, urgency))
            return True

        with mock.patch.object(pu, "_os_name", return_value="nt"):
            with mock.patch.object(nt, "_os_name", return_value="nt"):
                nt.set_tray_notifier(fake_notifier)
                self.assertTrue(nt.send("Título", "cuerpo", urgency="critical"))
        self.assertEqual(len(received), 1)
        self.assertEqual(received[0][2], "critical")

    def test_windows_without_tray_returns_false(self) -> None:
        with mock.patch.object(nt, "_os_name", return_value="nt"):
            nt.set_tray_notifier(None)
            self.assertFalse(nt.send("Título", "cuerpo"))

    def test_windows_tray_exception_returns_false(self) -> None:
        def boom(_t: str, _b: str, _u: str) -> bool:
            raise RuntimeError("ficticio")

        with mock.patch.object(nt, "_os_name", return_value="nt"):
            nt.set_tray_notifier(boom)
            self.assertFalse(nt.send("Título", "cuerpo"))

    def test_task_finished_uses_backend(self) -> None:
        with mock.patch.object(nt, "_os_name", return_value="nt"):
            nt.set_tray_notifier(lambda t, b, u: True)
            task = {
                "project": "api",
                "command": "pytest -q",
                "status": "success",
                "message": "",
                "started_at": "2026-01-01T00:00:00+00:00",
                "finished_at": "2026-01-01T00:00:10+00:00",
            }
            self.assertTrue(nt.notify_task_finished(task))


class HeadsetLowToggleTests(unittest.TestCase):
    def test_default_enabled_and_config_respected(self) -> None:
        from core import config as cfg

        with mock.patch.object(cfg, "load_config", return_value={}):
            self.assertTrue(nt.headset_low_notifications_enabled())
        with mock.patch.object(
            cfg, "load_config",
            return_value={"notifications": {"headset_low_enabled": False}},
        ):
            self.assertFalse(nt.headset_low_notifications_enabled())
        with mock.patch.object(
            cfg, "load_config", side_effect=RuntimeError("boom")
        ):
            self.assertTrue(nt.headset_low_notifications_enabled())


if __name__ == "__main__":
    unittest.main()
