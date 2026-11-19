"""Tests de core/autostart.py (Linux real + Windows simulado con mocks).

Nunca toca ~/.config/autostart ni HKCU reales: en Linux se usa
XDG_CONFIG_HOME temporal; en Windows se simula winreg.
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

from core import autostart  # noqa: E402
from core import platform_utils as pu  # noqa: E402


class AutostartLinuxTests(unittest.TestCase):
    def test_enable_disable_roundtrip_in_temp_xdg(self) -> None:
        if pu.is_windows():
            self.skipTest("Solo Linux")
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": tmp}):
                target = Path(tmp) / "autostart" / "devhub.desktop"
                self.assertFalse(autostart.is_enabled())
                self.assertTrue(
                    autostart.set_enabled(True, executable="/usr/bin/devhub")
                )
                self.assertTrue(target.is_file())
                self.assertTrue(autostart.is_enabled())
                content = target.read_text(encoding="utf-8")
                self.assertIn("--minimized", content)
                self.assertTrue(
                    autostart.set_enabled(False, executable="/usr/bin/devhub")
                )
                self.assertFalse(target.exists())
                self.assertFalse(autostart.is_enabled())

    def test_status_has_method_and_executable(self) -> None:
        status = autostart.get_status()
        self.assertIn("enabled", status)
        self.assertIn("method", status)
        self.assertIn("executable", status)

    def test_enable_quotes_paths_with_spaces(self) -> None:
        if pu.is_windows():
            self.skipTest("Solo Linux")
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": tmp}):
                target = Path(tmp) / "autostart" / "devhub.desktop"
                exe = str(Path(tmp) / "Mi App" / "DevHub.AppImage")
                self.assertTrue(autostart.set_enabled(True, executable=exe))
                content = target.read_text(encoding="utf-8")
                self.assertIn(f'Exec="{exe}" --minimized', content)
                self.assertTrue(autostart.set_enabled(False, executable=exe))
                self.assertFalse(target.exists())


class FakeWinreg:
    """Simulación mínima de winreg sobre un dict (sin tocar HKCU real)."""

    HKEY_CURRENT_USER = "HKCU"
    KEY_READ = 1
    KEY_SET_VALUE = 2
    REG_SZ = 1

    def __init__(self) -> None:
        self.store: dict[str, str] = {}
        self.fail = False

    def ConnectRegistry(self, *_args: object) -> "FakeWinreg":
        return self

    def __enter__(self) -> "FakeWinreg":
        return self

    def __exit__(self, *_args: object) -> bool:
        return False

    def OpenKey(self, _root: object, _subkey: str, _r: int, _access: int) -> "FakeWinreg":
        if self.fail:
            raise OSError("simulated")
        return self

    def QueryValueEx(self, _key: object, name: str) -> tuple[str, int]:
        if name not in self.store:
            raise FileNotFoundError(name)
        return self.store[name], self.REG_SZ

    def SetValueEx(self, _key: object, name: str, _r: int, _t: int, value: str) -> None:
        self.store[name] = value

    def DeleteValue(self, _key: object, name: str) -> None:
        if name not in self.store:
            raise FileNotFoundError(name)
        del self.store[name]


class AutostartWindowsTests(unittest.TestCase):
    def _patched(self, fake: FakeWinreg) -> mock._patch:
        return mock.patch.object(
            autostart, "_os_name", return_value="nt"
        ), mock.patch.dict(sys.modules, {"winreg": fake})

    def test_enable_quotes_paths_with_spaces(self) -> None:
        fake = FakeWinreg()
        patch_os, patch_wr = self._patched(fake)
        with patch_os, patch_wr:
            import winreg  # type: ignore[import-not-found]

            self.assertIs(winreg, fake)
            self.assertFalse(autostart.is_enabled())
            exe = r"C:\Program Files\DevHub\devhub.exe"
            self.assertTrue(autostart.set_enabled(True, executable=exe))
            self.assertTrue(autostart.is_enabled())
            stored = fake.store["DevHub"]
            self.assertTrue(stored.startswith('"C:\\Program Files\\DevHub\\devhub.exe"'))
            self.assertIn("--minimized", stored)
            self.assertTrue(autostart.set_enabled(False, executable=exe))
            self.assertFalse(autostart.is_enabled())

    def test_is_enabled_matches_executable(self) -> None:
        fake = FakeWinreg()
        patch_os, patch_wr = self._patched(fake)
        with patch_os, patch_wr:
            autostart.set_enabled(True, executable=r"C:\DevHub\devhub.exe")
            self.assertTrue(
                autostart.is_enabled(executable=r"C:\DevHub\devhub.exe")
            )
            self.assertFalse(
                autostart.is_enabled(executable=r"C:\Otro\devhub.exe")
            )

    def test_winreg_failure_returns_false(self) -> None:
        fake = FakeWinreg()
        fake.fail = True
        patch_os, patch_wr = self._patched(fake)
        with patch_os, patch_wr:
            self.assertFalse(autostart.is_enabled())
            self.assertFalse(autostart.set_enabled(True))


if __name__ == "__main__":
    unittest.main()
