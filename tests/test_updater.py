"""Tests de core/updater.py (sin red real salvo file://)."""

from __future__ import annotations

import hashlib
import os
import sys
import unittest
import urllib.error
import urllib.request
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
                src.as_uri(),
                dest,
                lambda d, t: seen.append((d, t)),
                allow_file_url=True,
            )
            self.assertEqual(dest.read_bytes(), b"A" * 100)
            self.assertTrue(seen)

    def test_file_url_rejected_by_default(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src.bin"
            src.write_bytes(b"A" * 10)
            dest = Path(tmp) / "dest.bin"
            with self.assertRaises(OSError):
                up.download_asset(src.as_uri(), dest)
            self.assertFalse(dest.exists())

    def test_oversize_download_aborts_and_cleans_part(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src.bin"
            src.write_bytes(b"A" * 1000)
            dest = Path(tmp) / "dest.bin"
            with self.assertRaises(OSError):
                up.download_asset(
                    src.as_uri(),
                    dest,
                    max_bytes=100,
                    allow_file_url=True,
                )
            self.assertFalse(dest.exists())
            self.assertFalse(Path(str(dest) + ".part").exists())

    def test_expired_deadline_aborts_and_cleans_part(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src.bin"
            src.write_bytes(b"A" * 10)
            dest = Path(tmp) / "dest.bin"
            with self.assertRaises(OSError):
                up.download_asset(
                    src.as_uri(),
                    dest,
                    max_seconds=0.0,
                    allow_file_url=True,
                )
            self.assertFalse(dest.exists())
            self.assertFalse(Path(str(dest) + ".part").exists())


class UrlValidationTests(unittest.TestCase):
    def test_allowed_github_hosts(self) -> None:
        self.assertTrue(
            up.is_allowed_download_url(
                "https://github.com/RubenMeju/devhub/releases/download/v1/x"
            )
        )
        self.assertTrue(
            up.is_allowed_download_url(
                "https://objects.githubusercontent.com/ghfw/abc"
            )
        )
        self.assertTrue(
            up.is_allowed_download_url(
                "https://release-assets.githubusercontent.com/x"
            )
        )

    def test_rejected_urls(self) -> None:
        for url in (
            "http://github.com/x",
            "https://evil.example.com/x",
            "https://github.com.evil.example.com/x",
            "https://notgithub.com/x",
            "file:///etc/passwd",
            "",
        ):
            self.assertFalse(up.is_allowed_download_url(url), url)
            with self.assertRaises(OSError, msg=url):
                up.validate_download_url(url)

    def test_safe_release_basename(self) -> None:
        self.assertEqual(
            up.safe_release_basename("DevHub-0.4.0-x86_64.AppImage"),
            "DevHub-0.4.0-x86_64.AppImage",
        )
        for bad in ("../evil", "a/b", "a\\b", "..", "", "x\x00y"):
            self.assertIsNone(up.safe_release_basename(bad), bad)


class RedirectHandlerTests(unittest.TestCase):
    """Cada salto de redirect se revalida contra la allowlist."""

    def _req(self):
        return urllib.request.Request(
            "https://github.com/RubenMeju/devhub/releases/download/v1/x"
        )

    def test_redirect_to_disallowed_host_raises(self) -> None:
        handler = up._AllowlistRedirectHandler()
        with self.assertRaises(urllib.error.URLError):
            handler.redirect_request(
                self._req(), None, 302, "Found", {},
                "https://evil.example.com/x",
            )

    def test_redirect_downgrade_http_raises(self) -> None:
        handler = up._AllowlistRedirectHandler()
        with self.assertRaises(urllib.error.URLError):
            handler.redirect_request(
                self._req(), None, 302, "Found", {},
                "http://github.com/x",
            )

    def test_redirect_to_allowed_cdn_returns_request(self) -> None:
        handler = up._AllowlistRedirectHandler()
        nueva = handler.redirect_request(
            self._req(), None, 302, "Found", {},
            "https://objects.githubusercontent.com/ghfw/abc",
        )
        self.assertIsNotNone(nueva)
        self.assertEqual(
            nueva.full_url,
            "https://objects.githubusercontent.com/ghfw/abc",
        )

    def test_redirect_file_url_rejected_by_default(self) -> None:
        handler = up._AllowlistRedirectHandler()
        with self.assertRaises(urllib.error.URLError):
            handler.redirect_request(
                self._req(), None, 302, "Found", {}, "file:///etc/passwd"
            )
        permisivo = up._AllowlistRedirectHandler(allow_file_url=True)
        nueva = permisivo.redirect_request(
            self._req(), None, 302, "Found", {}, "file:///etc/passwd"
        )
        self.assertIsNotNone(nueva)


class SignatureTests(unittest.TestCase):
    def test_pinned_public_key_is_valid_ed25519(self) -> None:
        """La pubkey fijada decodifica a 32 bytes y construye una clave.

        Guarda contra un typo silencioso que dejaría el updater en
        fail-closed permanente (ninguna release verificaría jamás).
        """
        import base64

        from cryptography.hazmat.primitives.asymmetric.ed25519 import (
            Ed25519PublicKey,
        )

        raw = base64.b64decode(
            up.UPDATE_SIGNING_PUBLIC_KEY_B64, validate=True
        )
        self.assertEqual(len(raw), 32)
        Ed25519PublicKey.from_public_bytes(raw)  # no lanza

    def _keypair(self):
        import base64

        from cryptography.hazmat.primitives.asymmetric.ed25519 import (
            Ed25519PrivateKey,
        )

        priv = Ed25519PrivateKey.generate()
        pub_b64 = base64.b64encode(
            priv.public_key().public_bytes_raw()
        ).decode("ascii")
        return priv, pub_b64

    def test_valid_signature_verifies(self) -> None:
        import tempfile

        priv, pub_b64 = self._keypair()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "DevHub.AppImage"
            path.write_bytes(b"contenido")
            digest = hashlib.sha256(path.read_bytes()).digest()
            signature = priv.sign(digest)
            self.assertTrue(up.verify_signature(path, signature, pub_b64))
            # parse_signature acepta el formato base64 del .sig
            import base64

            text = base64.b64encode(signature).decode("ascii") + "\n"
            self.assertEqual(up.parse_signature(text), signature)
            self.assertTrue(
                up.verify_signature(path, up.parse_signature(text), pub_b64)
            )

    def test_tampered_file_fails(self) -> None:
        import tempfile

        priv, pub_b64 = self._keypair()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "DevHub.AppImage"
            path.write_bytes(b"original")
            signature = priv.sign(hashlib.sha256(path.read_bytes()).digest())
            path.write_bytes(b"manipulado")
            self.assertFalse(up.verify_signature(path, signature, pub_b64))

    def test_wrong_key_missing_sig_and_bad_inputs_fail_closed(self) -> None:
        import tempfile

        priv, pub_b64 = self._keypair()
        _other_priv, other_pub = self._keypair()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "DevHub.AppImage"
            path.write_bytes(b"contenido")
            signature = priv.sign(hashlib.sha256(path.read_bytes()).digest())
            self.assertFalse(up.verify_signature(path, signature, other_pub))
            self.assertFalse(up.verify_signature(path, None, pub_b64))
            self.assertFalse(up.verify_signature(path, signature, ""))
            self.assertFalse(up.verify_signature(path, signature, "¡basura!"))
            self.assertFalse(
                up.verify_signature(path, b"\x00" * 64, pub_b64)
            )
        self.assertIsNone(up.parse_signature("no-base64!!"))
        self.assertIsNone(up.parse_signature(""))


class InstallBackupFailureTests(unittest.TestCase):
    def test_backup_failure_aborts_install(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "DevHub.AppImage"
            target.write_bytes(b"viejo")
            new = Path(tmp) / "nuevo.AppImage"
            new.write_bytes(b"nuevo")
            with mock.patch(
                "shutil.copy2", side_effect=OSError("disco lleno")
            ):
                with self.assertRaises(OSError):
                    up.install_appimage(new, target)
            # No se sustituyó nada y el descargado sigue intacto.
            self.assertEqual(target.read_bytes(), b"viejo")
            self.assertTrue(new.exists())


class VerifyInstallWorkerTests(unittest.TestCase):
    """El worker verifica en segundo plano y descarta lo inválido."""

    def _run_worker(self, dest: Path):
        worker = up.VerifyInstallWorker(
            dest, dest.name, "https://github.com/x/SHA256.txt",
            "https://github.com/x/app.sig",
        )
        ok: list = []
        bad: list = []
        worker.verified.connect(ok.append)
        worker.failed.connect(bad.append)
        return worker, ok, bad

    def test_success_installs_and_emits_verified(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "nuevo.AppImage"
            dest.write_bytes(b"nuevo")
            target = Path(tmp) / "DevHub.AppImage"
            target.write_bytes(b"viejo")
            digest = hashlib.sha256(b"nuevo").hexdigest()
            worker, ok, bad = self._run_worker(dest)
            with (
                mock.patch.object(
                    up, "fetch_text",
                    side_effect=[f"{digest}  nuevo.AppImage", "AAAA"],
                ),
                mock.patch.object(up, "parse_signature", return_value=b"s" * 64),
                mock.patch.object(up, "verify_signature", return_value=True),
                mock.patch.object(up, "get_appimage_path", return_value=target),
            ):
                worker.run()
            self.assertEqual(bad, [])
            self.assertEqual(ok, [str(dest)])
            self.assertEqual(target.read_bytes(), b"nuevo")

    def test_bad_signature_discards_download(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "nuevo.AppImage"
            dest.write_bytes(b"nuevo")
            digest = hashlib.sha256(b"nuevo").hexdigest()
            worker, ok, bad = self._run_worker(dest)
            with (
                mock.patch.object(
                    up, "fetch_text",
                    side_effect=[f"{digest}  nuevo.AppImage", "AAAA"],
                ),
                mock.patch.object(up, "parse_signature", return_value=b"s" * 64),
                mock.patch.object(up, "verify_signature", return_value=False),
            ):
                worker.run()
            self.assertEqual(ok, [])
            self.assertEqual(len(bad), 1)
            self.assertIn("firma", bad[0])
            self.assertFalse(dest.exists())

    def test_missing_hash_aborts(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "nuevo.AppImage"
            dest.write_bytes(b"nuevo")
            worker, ok, bad = self._run_worker(dest)
            with mock.patch.object(up, "fetch_text", return_value="sin hashes"):
                worker.run()
            self.assertEqual(ok, [])
            self.assertEqual(len(bad), 1)
            self.assertIn("hash", bad[0])


if __name__ == "__main__":
    unittest.main()
