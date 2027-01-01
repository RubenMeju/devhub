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
                self.assertEqual(pu.data_dir(), Path(r"C:\Users\T\AppData\Local") / "DevHub")
                self.assertEqual(pu.config_dir(), Path(r"C:\Users\T\AppData\Roaming") / "DevHub")

    def test_default_shell_linux_uses_bash(self) -> None:
        if pu.is_windows():
            self.skipTest("Solo Linux")
        self.assertEqual(pu.default_shell_command("echo hola"), ["bash", "-lc", "echo hola"])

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

    def test_find_terminal_and_build_commands(self) -> None:
        with mock.patch.object(pu, "_os_name", return_value="posix"):
            with mock.patch.object(
                pu.shutil,
                "which",
                side_effect=lambda n: f"/bin/{n}" if n == "gnome-terminal" else None,
            ):
                self.assertEqual(pu.find_terminal(), "/bin/gnome-terminal")
            with mock.patch.object(pu.shutil, "which", return_value=None):
                self.assertIsNone(pu.find_terminal())
            self.assertEqual(
                pu.build_terminal_command("/usr/bin/gnome-terminal", "bash", ["-lc", "ls"]),
                ["/usr/bin/gnome-terminal", "-e", "bash", "-lc", "ls"],
            )
        with mock.patch.object(pu, "_os_name", return_value="nt"):
            with mock.patch.object(
                pu.shutil,
                "which",
                side_effect=lambda n: r"C:\wt.exe" if n == "wt.exe" else None,
            ):
                self.assertEqual(pu.find_terminal(), r"C:\wt.exe")
            with mock.patch.object(pu.shutil, "which", return_value=None):
                self.assertIsNone(pu.find_terminal())
            self.assertEqual(
                pu.build_terminal_command("wt.exe", "cmd", ["/c", "dir"]),
                ["wt.exe", "-w", "0", "new-tab", "--", "cmd", "/c", "dir"],
            )
            ps = pu.build_terminal_command("powershell.exe", "mytool", ["a b"])
            self.assertIn('"a b"', ps[-1])
            cmd = pu.build_terminal_command("cmd.exe", "mytool", ["a b"])
            self.assertEqual(cmd[:4], ["cmd.exe", "/c", "start", '"devhub"'])

    def test_launch_detached_posix_and_windows(self) -> None:
        with mock.patch.object(pu, "_os_name", return_value="posix"):
            with mock.patch.object(pu.subprocess, "Popen") as popen:
                pu.launch_detached(["echo", "hola"], cwd="/tmp")
                kwargs = popen.call_args.kwargs
                self.assertTrue(kwargs["start_new_session"])
                self.assertEqual(kwargs["cwd"], "/tmp")
                self.assertTrue(kwargs["close_fds"])
        with mock.patch.object(pu, "_os_name", return_value="nt"):
            with mock.patch.object(pu.subprocess, "Popen") as popen:
                pu.launch_detached(["cmd", "/c", "echo"])
                kwargs = popen.call_args.kwargs
                self.assertFalse(kwargs["close_fds"])
                self.assertIn("creationflags", kwargs)

    def test_open_path_in_explorer(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertFalse(pu.open_path_in_explorer(""))
            self.assertFalse(pu.open_path_in_explorer(Path(tmp) / "noexiste"))
            with mock.patch(
                "PySide6.QtGui.QDesktopServices.openUrl", return_value=True
            ) as open_url:
                self.assertTrue(pu.open_path_in_explorer(tmp))
                open_url.assert_called_once()
            with mock.patch("PySide6.QtGui.QDesktopServices.openUrl", return_value=False):
                with mock.patch.object(pu, "is_windows", return_value=False):
                    with mock.patch.object(pu, "launch_detached") as launch:
                        self.assertTrue(pu.open_path_in_explorer(tmp))
                        launch.assert_called_once()
            with mock.patch(
                "PySide6.QtGui.QDesktopServices.openUrl", side_effect=RuntimeError("sin qt")
            ):
                with mock.patch.object(pu, "is_windows", return_value=False):
                    with mock.patch.object(pu, "launch_detached", side_effect=OSError("boom")):
                        self.assertFalse(pu.open_path_in_explorer(tmp))

    def test_set_windows_app_id_and_secure_windows_dispatch(self) -> None:
        pu.set_windows_app_id()  # no-op en Linux
        with mock.patch.object(pu, "_os_name", return_value="nt"):
            pu.set_windows_app_id("test.app")  # excepción interna capturada
            with mock.patch.object(
                pu, "_secure_file_windows_acl", return_value=(True, "acl")
            ) as acl:
                self.assertEqual(pu.secure_vault_file(Path("/tmp/x")), (True, "acl"))
                acl.assert_called_once()
        with mock.patch.object(Path, "chmod", side_effect=OSError("permiso")):
            with mock.patch.object(pu, "is_windows", return_value=False):
                protected, message = pu.secure_vault_file(Path("/tmp/x"))
        self.assertFalse(protected)
        self.assertIn("chmod", message)

    def test_private_dir_and_chmod_helpers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "priv"
            pu.ensure_private_dir(target)
            self.assertTrue(target.is_dir())
            pu.chmod_private(target)
            if not pu.is_windows():
                import stat

                self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)


if __name__ == "__main__":
    unittest.main()
