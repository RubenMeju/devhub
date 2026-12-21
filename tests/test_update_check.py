"""Tests de core/update_check.py (informativo, sin red real)."""

from __future__ import annotations

import io
import json
import sys
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core import update_check as uc  # noqa: E402
from core.version import __version__  # noqa: E402


def _fake_opener(payload: dict, error: Exception | None = None):  # type: ignore[no-untyped-def]
    def opener(_request: object, timeout: object = None):
        if error is not None:
            raise error
        return io.BytesIO(json.dumps(payload).encode("utf-8"))

    return opener


class UpdateCheckTests(unittest.TestCase):
    def test_version_is_single_source(self) -> None:

        text = (PROJECT_ROOT / "core" / "version.py").read_text(encoding="utf-8")
        self.assertRegex(text, r'__version__\s*=\s*"[0-9]+\.[0-9]+\.[0-9]+"')
        self.assertRegex(__version__, r"^[0-9]+\.[0-9]+\.[0-9]+$")

    def test_is_newer_comparison(self) -> None:
        self.assertTrue(uc.is_newer("v0.2.0", "0.1.0"))
        self.assertTrue(uc.is_newer("0.1.1", "0.1.0"))
        self.assertFalse(uc.is_newer("0.1.0", "0.1.0"))
        self.assertFalse(uc.is_newer("v0.0.9", "0.1.0"))

    def test_new_release_detected(self) -> None:
        opener = _fake_opener({
            "tag_name": "v9.9.9",
            "html_url": "https://github.com/r",
        })
        info = uc.check_for_updates(current="0.1.0", opener=opener)
        self.assertTrue(info.available)
        self.assertEqual(info.latest, "v9.9.9")
        self.assertEqual(info.url, "https://github.com/r")
        self.assertIsNone(info.error)

    def test_same_version_no_update(self) -> None:
        opener = _fake_opener({"tag_name": "v0.1.0", "html_url": "x"})
        info = uc.check_for_updates(current="0.1.0", opener=opener)
        self.assertFalse(info.available)
        self.assertIsNone(info.error)

    def test_network_error_never_raises(self) -> None:
        opener = _fake_opener({}, error=OSError("sin red ficticia"))
        info = uc.check_for_updates(current="0.1.0", opener=opener)
        self.assertFalse(info.available)
        self.assertIsNone(info.latest)
        self.assertIsNotNone(info.error)

    def test_missing_tag_reports_error(self) -> None:
        opener = _fake_opener({"html_url": "x"})
        info = uc.check_for_updates(current="0.1.0", opener=opener)
        self.assertFalse(info.available)
        self.assertIsNotNone(info.error)


def _fake_dispatch(routes):  # type: ignore[no-untyped-def]
    """Opener que responde según URL o lanza el error indicado."""

    def opener(request: object, timeout: object = None):
        url = request.full_url if hasattr(request, "full_url") else str(request)  # type: ignore[union-attr]
        for prefix, action in routes:
            if url.startswith(prefix):
                if isinstance(action, Exception):
                    raise action
                return io.BytesIO(json.dumps(action).encode("utf-8"))
        raise AssertionError(f"URL inesperada: {url}")

    return opener


def _not_found(url: str) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(url, 404, "Not Found", {}, None)


class SemVerTests(unittest.TestCase):
    def test_numeric_not_lexicographic(self) -> None:
        self.assertTrue(uc.is_newer("1.10.0", "1.9.0"))
        self.assertFalse(uc.is_newer("1.9.0", "1.10.0"))

    def test_prefix_v_and_short_forms(self) -> None:
        self.assertTrue(uc.is_newer("v0.2", "0.1.0"))
        self.assertFalse(uc.is_newer("0.1", "0.1.0"))

    def test_prerelease_rules(self) -> None:
        self.assertTrue(uc.is_newer("1.2.0-rc.1", "1.1.0"))
        self.assertFalse(uc.is_newer("1.2.0-rc.1", "1.2.0"))
        self.assertTrue(uc.is_newer("1.2.0", "1.2.0-rc.1"))
        self.assertTrue(uc.is_newer("1.2.0-rc.2", "1.2.0-rc.1"))
        self.assertFalse(uc.is_newer("1.2.0-rc.1", "1.2.0-rc.2"))

    def test_invalid_never_newer(self) -> None:
        for bad in ("", "abc", "v", "1.2.3.4.5", "1.0-", "DevHub-xyz"):
            self.assertFalse(uc.is_newer(bad, "0.1.0"), bad)
            self.assertFalse(uc.is_newer("9.9.9", bad), bad)


class ReleasePayloadTests(unittest.TestCase):
    def _release(self, **overrides):  # type: ignore[no-untyped-def]
        payload = {
            "tag_name": "v0.2.0",
            "html_url": "https://github.com/r",
            "published_at": "2026-11-01T10:00:00Z",
            "body": "Novedades",
            "assets": [
                {
                    "name": "DevHub-0.2.0-x86_64.AppImage",
                    "browser_download_url": "https://github.com/dl/AppImage",
                    "size": 123456789,
                },
                {
                    "name": "DevHub-Setup-0.2.0.exe",
                    "browser_download_url": "https://github.com/dl/Setup",
                    "size": 456789,
                },
                {
                    "name": "SHA256.txt",
                    "browser_download_url": "https://github.com/dl/SHA256.txt",
                    "size": 300,
                },
            ],
        }
        payload.update(overrides)
        return payload

    def test_assets_and_metadata_extracted(self) -> None:
        opener = _fake_opener(self._release())
        info = uc.check_for_updates(
            current="0.1.0", opener=opener, platform="linux")
        self.assertTrue(info.available)
        self.assertEqual(info.latest, "v0.2.0")
        self.assertEqual(info.asset_name, "DevHub-0.2.0-x86_64.AppImage")
        self.assertEqual(info.asset_url, "https://github.com/dl/AppImage")
        self.assertEqual(info.asset_size, 123456789)
        self.assertEqual(info.published_at, "2026-11-01T10:00:00Z")
        self.assertEqual(info.notes, "Novedades")
        self.assertEqual(info.hash_asset_url, "https://github.com/dl/SHA256.txt")
        # Sin asset .sig en esta release: firma ausente (el updater
        # exigirá firma y caerá al flujo manual, fail-closed).
        self.assertIsNone(info.signature_asset_url)

    def test_signature_asset_extracted(self) -> None:
        payload = self._release()
        payload["assets"] = list(payload["assets"]) + [
            {
                "name": "DevHub-0.2.0-x86_64.AppImage.sig",
                "browser_download_url": "https://github.com/dl/AppImage.sig",
                "size": 90,
            },
        ]
        opener = _fake_opener(payload)
        info = uc.check_for_updates(
            current="0.1.0", opener=opener, platform="linux")
        self.assertEqual(
            info.signature_asset_name, "DevHub-0.2.0-x86_64.AppImage.sig"
        )
        self.assertEqual(
            info.signature_asset_url, "https://github.com/dl/AppImage.sig"
        )

    def test_windows_asset_selected(self) -> None:
        opener = _fake_opener(self._release())
        info = uc.check_for_updates(
            current="0.1.0", opener=opener, platform="win32")
        self.assertTrue(info.available)
        self.assertEqual(info.asset_name, "DevHub-Setup-0.2.0.exe")
        self.assertEqual(info.asset_url, "https://github.com/dl/Setup")
        self.assertEqual(info.asset_size, 456789)

    def test_linux_asset_selected_explicitly(self) -> None:
        opener = _fake_opener(self._release())
        info = uc.check_for_updates(
            current="0.1.0", opener=opener, platform="linux")
        self.assertEqual(info.asset_name, "DevHub-0.2.0-x86_64.AppImage")

    def test_windows_without_installer_falls_back_to_release_page(self) -> None:
        assets = [
            {
                "name": "DevHub-0.2.0-x86_64.AppImage",
                "browser_download_url": "https://github.com/dl/AppImage",
                "size": 123456789,
            },
        ]
        opener = _fake_opener(self._release(assets=assets))
        info = uc.check_for_updates(
            current="0.1.0", opener=opener, platform="win32")
        self.assertTrue(info.available)
        self.assertIsNone(info.asset_url)
        self.assertEqual(info.url, "https://github.com/r")

    def test_windows_ignores_plain_devhub_exe(self) -> None:
        assets = [
            {
                "name": "devhub.exe",
                "browser_download_url": "https://github.com/dl/devhub.exe",
                "size": 1,
            },
        ]
        opener = _fake_opener(self._release(assets=assets))
        info = uc.check_for_updates(
            current="0.1.0", opener=opener, platform="windows")
        self.assertIsNone(info.asset_url)

    def test_default_platform_uses_runtime_os(self) -> None:
        opener = _fake_opener(self._release())
        with mock.patch.object(uc, "is_windows", return_value=True):
            info = uc.check_for_updates(current="0.1.0", opener=opener)
        self.assertEqual(info.asset_name, "DevHub-Setup-0.2.0.exe")

    def test_no_asset_still_available(self) -> None:
        opener = _fake_opener(self._release(assets=[]))
        info = uc.check_for_updates(current="0.1.0", opener=opener)
        self.assertTrue(info.available)
        self.assertIsNone(info.asset_url)
        self.assertEqual(info.url, "https://github.com/r")

    def test_prerelease_payload_ignored(self) -> None:
        opener = _fake_opener(self._release(prerelease=True))
        info = uc.check_for_updates(current="0.1.0", opener=opener)
        self.assertFalse(info.available)
        self.assertTrue(info.prerelease_only)

    def test_prerelease_evil_html_url_dropped(self) -> None:
        # Fase 0 (M1): la rama prerelease copiaba html_url sin validar;
        # un payload comprometido podía abrir cualquier host/esquema.
        for evil in (
            "https://evil.example.com/phish",
            "file:///etc/passwd",
            "http://github.com.evil.example/r",
            "https://github.com@evil.example.com/r",
        ):
            opener = _fake_opener(
                self._release(prerelease=True, html_url=evil))
            info = uc.check_for_updates(current="0.1.0", opener=opener)
            self.assertTrue(info.prerelease_only, evil)
            self.assertIsNone(info.url, evil)

    def test_draft_payload_reports_error(self) -> None:
        opener = _fake_opener(self._release(draft=True))
        info = uc.check_for_updates(current="0.1.0", opener=opener)
        self.assertFalse(info.available)
        self.assertIsNotNone(info.error)

    def test_no_releases_yet_is_silent(self) -> None:
        opener = _fake_dispatch([
            ("https://api.github.com/repos/", _not_found("https://x")),
        ])
        info = uc.check_for_updates(current="0.1.0", opener=opener)
        self.assertFalse(info.available)
        self.assertIsNone(info.latest)
        self.assertIsNone(info.error)
        self.assertFalse(info.prerelease_only)

    def test_only_prereleases_flagged(self) -> None:
        opener = _fake_dispatch([
            (uc.RELEASES_LIST_API, [{"tag_name": "v9.9.9-rc.1", "draft": False, "prerelease": True}]),
            (uc.RELEASES_API, _not_found(uc.RELEASES_API)),
        ])
        info = uc.check_for_updates(current="0.1.0", opener=opener)
        self.assertFalse(info.available)
        self.assertTrue(info.prerelease_only)
        self.assertIsNone(info.error)

    def test_network_error_never_raises(self) -> None:
        opener = _fake_dispatch([
            (uc.RELEASES_API, OSError("caída ficticia")),
        ])
        info = uc.check_for_updates(current="0.1.0", opener=opener)
        self.assertFalse(info.available)
        self.assertIsNotNone(info.error)

    def test_invalid_tag_reports_error(self) -> None:
        opener = _fake_opener(self._release(tag_name="no-es-version"))
        info = uc.check_for_updates(current="0.1.0", opener=opener)
        self.assertFalse(info.available)
        self.assertIsNotNone(info.error)

    def test_long_notes_truncated(self) -> None:
        opener = _fake_opener(self._release(body="x" * 9000))
        info = uc.check_for_updates(current="0.1.0", opener=opener)
        assert info.notes is not None
        self.assertLessEqual(len(info.notes), uc.NOTES_MAX_CHARS + 1)


class BoundedReadTests(unittest.TestCase):
    """La respuesta se acota (tamaño + Content-Type) sin red real."""

    def test_huge_response_discarded(self) -> None:
        big = b'{"tag_name": "v9.9.9", "x": "' + b"y" * (uc.MAX_BODY_BYTES + 10) + b'"}'

        def opener(_request: object, timeout: object = None):
            return io.BytesIO(big)

        info = uc.check_for_updates(current="0.1.0", opener=opener)
        self.assertFalse(info.available)
        self.assertEqual(info.error, "Respuesta demasiado grande")

    def test_non_json_content_type_rejected(self) -> None:
        import email.message

        payload = json.dumps({"tag_name": "v9.9.9"}).encode("utf-8")

        class _Resp(io.BytesIO):
            def info(self):  # noqa: N802 - API urllib
                msg = email.message.Message()
                msg["Content-Type"] = "text/html"
                return msg

        def opener(_request: object, timeout: object = None):
            return _Resp(payload)

        info = uc.check_for_updates(current="0.1.0", opener=opener)
        self.assertFalse(info.available)
        self.assertEqual(info.error, "Respuesta no es JSON")


if __name__ == "__main__":
    unittest.main()
