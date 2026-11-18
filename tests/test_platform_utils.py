"""Tests for core/platform_utils.py (Linux + simulated Windows)."""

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

from core import platform_utils as pu  # noqa: E402


class PlatformUtilsTests(unittest.TestCase):
    def test_is_windows_matches_os_name(self) -> None:
        self.assertEqual(pu.is_windows(), os.name == "nt")
        self.assertEqual(pu.is_linux(), os.name != "nt")

    def test_linux_default_dirs_follow_xdg(self) -> None:
        if pu.is_windows():
            self.skipTest("Solo Linux")
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("DEVHUB_DATA_DIR", None)
            os.environ.pop("DEVHUB_CONFIG_DIR", None)
            os.environ.pop("XDG_DATA_HOME", None)
            os.environ.pop("XDG_CONFIG_HOME", None)
            self.assertEqual(pu.data_dir(), Path.home() / ".local" / "share" / "devhub")
            self.assertEqual(pu.config_dir(), Path.home() / ".config" / "devhub")

    def test_env_overrides_for_tests(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "d"
            cfg = Path(tmp) / "c"
            with mock.patch.dict(
                os.environ,
                {"DEVHUB_DATA_DIR": str(data), "DEVHUB_CONFIG_DIR": str(cfg)},
            ):
                self.assertEqual(pu.data_dir(), data)
                self.assertEqual(pu.config_dir(), cfg)

    def test_windows_dirs_use_appdata(self) -> None:
        # Se parchea el helper, NUNCA os.name (rompería pathlib en Linux).
        with mock.patch.object(pu, "_os_name", return_value="nt"):
            self.assertTrue(pu.is_windows())
            with mock.patch.dict(
                os.environ,
                {
                    "APPDATA": r"C:\Users\T\AppData\Roaming",
                    "LOCALAPPDATA": r"C:\Users\T\AppData\Local",
                },
                clear=False,
            ):
                os.environ.pop("DEVHUB_DATA_DIR", None)
                os.environ.pop("DEVHUB_CONFIG_DIR", None)
                self.assertEqual(
                    pu.data_dir(), Path(r"C:\Users\T\AppData\Local") / "DevHub"
                )
                self.assertEqual(
                    pu.config_dir(), Path(r"C:\Users\T\AppData\Roaming") / "DevHub"
                )

    def test_default_shell_linux_uses_bash(self) -> None:
        if pu.is_windows():
            self.skipTest("Solo Linux")
        self.assertEqual(
            pu.default_shell_command("echo hola"), ["bash", "-lc", "echo hola"]
        )

    def test_default_shell_windows_uses_powershell_or_cmd(self) -> None:
        with mock.patch.object(pu, "_os_name", return_value="nt"):
            ps = pu.default_shell_command("dir", prefer="auto")
            self.assertIn("powershell", ps[0].lower())
            cmd = pu.default_shell_command("dir", prefer="cmd")
            self.assertEqual(cmd[:2], ["cmd", "/c"])

    def test_secure_vault_file_linux_applies_chmod(self) -> None:
        if pu.is_windows():
            self.skipTest("Solo Linux")
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "vault.enc"
            target.write_bytes(b"ficticio")
            protected, message = pu.secure_vault_file(target)
            self.assertTrue(protected, message)
            import stat

            self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)


if __name__ == "__main__":
    unittest.main()
