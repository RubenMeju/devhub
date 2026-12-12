"""Tests de core/updater.py (sin red real salvo file://)."""

from __future__ import annotations

import hashlib
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core import updater as up  # noqa: E402


class Sha256Tests(unittest.TestCase):
    DIGEST = hashlib.sha256(b"contenido-ficticio").hexdigest()

    def test_parse_coreutils_format(self) -> None:
        text = f"abc123\n{self.DIGEST}  DevHub-0.2.0-x86_64.AppImage\n"
        self.assertEqual(
            up.parse_sha256_file(text, "DevHub-0.2.0-x86_64.AppImage"),
            self.DIGEST,
        )

    def test_parse_binary_marker_and_missing(self) -> None:
        text = f"{self.DIGEST} *DevHub-0.2.0-x86_64.AppImage\n"
        self.assertEqual(
            up.parse_sha256_file(text, "DevHub-0.2.0-x86_64.AppImage"),
            self.DIGEST,
        )
        self.assertIsNone(up.parse_sha256_file(text, "otro.AppImage"))
        self.assertIsNone(up.parse_sha256_file("basura\n", "x.AppImage"))

    def test_verify_file(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "f.bin"
            path.write_bytes(b"hola")
            expected = hashlib.sha256(b"hola").hexdigest()
            self.assertTrue(up.verify_file(path, expected.upper()))
            self.assertFalse(up.verify_file(path, "0" * 64))
            self.assertFalse(up.verify_file(Path(tmp) / "nope", expected))


class InstallTests(unittest.TestCase):
    def test_install_replaces_and_keeps_backup(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "DevHub-0.1.0-x86_64.AppImage"
            target.write_bytes(b"viejo")
            new = Path(tmp) / "nuevo.AppImage"
            new.write_bytes(b"nuevo-contenido")
            up.install_appimage(new, target)
            self.assertEqual(target.read_bytes(), b"nuevo-contenido")
            self.assertTrue(os.access(str(target), os.X_OK))
            backup = Path(str(target) + ".bak")
            self.assertTrue(backup.exists())
            self.assertEqual(backup.read_bytes(), b"viejo")
            self.assertFalse(new.exists())

    def test_can_self_update_no_appimage(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("APPIMAGE", None)
            with mock.patch.object(up.sys, "argv", ["main.py"]):
                ok, reason = up.can_self_update()
        self.assertFalse(ok)
        self.assertEqual(reason, "no-appimage")

    def test_can_self_update_with_writable_dir(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            app = Path(tmp) / "DevHub.AppImage"
            app.write_bytes(b"x")
            with mock.patch.dict(os.environ, {"APPIMAGE": str(app)}):
                ok, _ = up.can_self_update()
        self.assertTrue(ok)


class DownloadTests(unittest.TestCase):
    def test_download_file_url_with_progress(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src.bin"
            src.write_bytes(b"A" * 100)
            dest = Path(tmp) / "dest.bin"
            seen: list = []
            up.download_asset(
                src.as_uri(), dest, lambda d, t: seen.append((d, t))
            )
            self.assertEqual(dest.read_bytes(), b"A" * 100)
            self.assertTrue(seen)


if __name__ == "__main__":
    unittest.main()
