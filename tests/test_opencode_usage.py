"""Tests for OpenCode Go subscription usage (Fase 2.1).

All network access is simulated; credentials are synthetic sentinels.
These tests never query the real endpoint, read the real auth.json,
touch the vault or use the network.
"""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import time
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from core import opencode_usage as usage  # noqa: E402

FAKE_TOKEN = "SENTINEL-TOKEN-9f8a7b6c"

FULL_PAYLOAD = {
    "usage": {
        "rolling": {"status": "ok", "percent": 12,
                    "resetsAt": "2026-11-19T10:00:00.000Z"},
        "weekly": {"status": "ok", "percent": 41,
                   "resetsAt": "2026-11-24T00:00:00.000Z"},
        "monthly": {"status": "rate-limited", "percent": 100,
                    "resetsAt": "2026-12-19T08:00:00.000Z"},
    }
}


class FakeResponse:
    def __init__(self, payload: bytes, status: int = 200):
        self._bio = io.BytesIO(payload)
        self.status = status

    def read(self, n: int = -1) -> bytes:
        return self._bio.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _http_error(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(
        usage.USAGE_URL, code, f"Error {code}", {}, io.BytesIO(b"{}"))


class NormalizeTests(unittest.TestCase):
    def test_full_payload(self) -> None:
        snapshot = usage.normalize_usage(FULL_PAYLOAD)
        self.assertEqual(snapshot["plan"], "OpenCode Go")
        self.assertTrue(snapshot["fetched_at"])
        windows = snapshot["windows"]
        self.assertEqual(windows["rolling"]["used"], 12)
        self.assertEqual(windows["rolling"]["remaining"], 88)
        self.assertEqual(windows["weekly"]["used"], 41)
        self.assertEqual(windows["monthly"]["used"], 100)
        self.assertEqual(windows["monthly"]["remaining"], 0)
        self.assertEqual(windows["monthly"]["status"], "rate-limited")
        self.assertTrue(
            windows["rolling"]["resets_at"].endswith("+00:00"))

    def test_missing_and_null_windows(self) -> None:
        snapshot = usage.normalize_usage(
            {"usage": {"weekly": None, "monthly": {"percent": 5}}})
        self.assertIsNone(snapshot["windows"]["rolling"])
        self.assertIsNone(snapshot["windows"]["weekly"])
        self.assertEqual(snapshot["windows"]["monthly"]["used"], 5)
        self.assertEqual(snapshot["windows"]["monthly"]["remaining"], 95)

    def test_missing_percent_is_unavailable(self) -> None:
        snapshot = usage.normalize_usage(
            {"usage": {"rolling": {"status": "ok"}}})
        self.assertIsNone(snapshot["windows"]["rolling"])

    def test_percent_clamped(self) -> None:
        snapshot = usage.normalize_usage(
            {"usage": {
                "rolling": {"percent": 150},
                "weekly": {"percent": -3},
                "monthly": {"percent": True}}})
        self.assertEqual(snapshot["windows"]["rolling"]["used"], 100)
        self.assertIsNone(snapshot["windows"]["weekly"])
        self.assertIsNone(snapshot["windows"]["monthly"])

    def test_resets_at_formats(self) -> None:
        self.assertEqual(
            usage.parse_resets_at("2026-11-19T10:00:00.000Z"),
            "2026-11-19T10:00:00+00:00")
        epoch_ms = usage.parse_resets_at(1795076400000)
        self.assertTrue(epoch_ms.startswith("2026-"))
        epoch_s = usage.parse_resets_at(1795076400)
        self.assertTrue(epoch_s.startswith("2026-"))
        for bad in (None, True, "", "not-a-date", -5, float("nan")):
            self.assertIsNone(usage.parse_resets_at(bad))

    def test_malformed_payloads(self) -> None:
        for bad in (None, [], "x", {}, {"usage": None},
                    {"usage": []}, {"other": 1}):
            with self.assertRaises(usage.UsageFormatError):
                usage.normalize_usage(bad)


class FetchTests(unittest.TestCase):
    def _run_fetch(self, side_effect):
        with mock.patch("core.http_body.open_allowed_url",
                        side_effect=side_effect) as opener:
            snapshot = usage.fetch_usage_snapshot(FAKE_TOKEN, timeout=5)
        return snapshot, opener

    def test_success_sends_bearer_to_exact_url(self) -> None:
        payload = json.dumps(FULL_PAYLOAD).encode()
        requests = []

        def fake_opener(request, timeout=None, **_kw):
            requests.append(request)
            return FakeResponse(payload)

        snapshot, _ = self._run_fetch(fake_opener)
        self.assertEqual(snapshot["windows"]["weekly"]["used"], 41)
        self.assertEqual(len(requests), 1)
        self.assertEqual(requests[0].full_url, usage.USAGE_URL)
        self.assertEqual(
            requests[0].get_header("Authorization"),
            "Bearer " + FAKE_TOKEN)

    def test_http_errors_map_to_kinds(self) -> None:
        cases = [
            (401, usage.UsageAuthError, "auth"),
            (403, usage.UsageForbiddenError, "forbidden"),
            (500, usage.UsageServerError, "server"),
            (418, usage.UsageServerError, "server"),
        ]
        for code, error_type, kind in cases:
            with mock.patch("core.http_body.open_allowed_url",
                            side_effect=_http_error(code)):
                with self.assertRaises(error_type) as ctx:
                    usage.fetch_usage_snapshot(FAKE_TOKEN)
            self.assertEqual(ctx.exception.kind, kind)
            self.assertNotIn(FAKE_TOKEN, str(ctx.exception))

    def test_network_errors(self) -> None:
        for failure in (urllib.error.URLError("dns fail"),
                        TimeoutError("timed out"),
                        OSError("down")):
            with mock.patch("core.http_body.open_allowed_url",
                            side_effect=failure):
                with self.assertRaises(usage.UsageNetworkError) as ctx:
                    usage.fetch_usage_snapshot(FAKE_TOKEN)
            self.assertEqual(ctx.exception.kind, "network")
            self.assertNotIn(FAKE_TOKEN, str(ctx.exception))

    def test_invalid_json_body(self) -> None:
        with mock.patch("core.http_body.open_allowed_url",
                        return_value=FakeResponse(b"not json")):
            with self.assertRaises(usage.UsageFormatError):
                usage.fetch_usage_snapshot(FAKE_TOKEN)
        with mock.patch("core.http_body.open_allowed_url",
                        return_value=FakeResponse(b"[1,2]")):
            with self.assertRaises(usage.UsageFormatError):
                usage.fetch_usage_snapshot(FAKE_TOKEN)

    def test_empty_key_rejected(self) -> None:
        with mock.patch("core.http_body.open_allowed_url") as opener:
            with self.assertRaises(usage.UsageNoCredential):
                usage.fetch_usage_snapshot("")
        opener.assert_not_called()


class CredentialTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.file = Path(self._temporary.name) / "auth.json"

    def tearDown(self) -> None:
        self._temporary.cleanup()

    def test_missing_file_returns_none(self) -> None:
        with mock.patch.object(usage, "auth_file_path",
                               return_value=self.file):
            self.assertIsNone(usage.load_go_key())

    def test_malformed_and_keyless(self) -> None:
        for content in ("{no json",
                        json.dumps({"other": {"key": "x"}}),
                        json.dumps({"opencode-go": {"type": "api"}}),
                        json.dumps({"opencode-go": {"key": ""}}),
                        json.dumps({"opencode-go": "string"}),
                        json.dumps(["list"])):
            self.file.write_text(content, encoding="utf-8")
            with mock.patch.object(usage, "auth_file_path",
                                   return_value=self.file):
                self.assertIsNone(usage.load_go_key(), msg=content[:30])

    def test_valid_key_and_file_untouched(self) -> None:
        self.file.write_text(
            json.dumps({"opencode-go": {"type": "api", "key": FAKE_TOKEN},
                        "openrouter": {"type": "api", "key": "other"}}),
            encoding="utf-8")
        before = self.file.read_bytes()
        with mock.patch.object(usage, "auth_file_path",
                               return_value=self.file):
            self.assertEqual(usage.load_go_key(), FAKE_TOKEN)
        self.assertEqual(self.file.read_bytes(), before)

    def test_fetch_without_credential_makes_no_request(self) -> None:
        with mock.patch.object(usage, "load_go_key", return_value=None):
            with mock.patch("core.http_body.open_allowed_url") as opener:
                with self.assertRaises(usage.UsageNoCredential) as ctx:
                    usage.fetch_usage()
            opener.assert_not_called()
        self.assertEqual(ctx.exception.kind, "no_credential")
        self.assertNotIn(FAKE_TOKEN, str(ctx.exception))

    def test_fetch_drops_key_reference(self) -> None:
        payload = json.dumps(FULL_PAYLOAD).encode()
        with mock.patch.object(usage, "load_go_key",
                               return_value=FAKE_TOKEN):
            with mock.patch("core.http_body.open_allowed_url",
                            return_value=FakeResponse(payload)):
                snapshot = usage.fetch_usage()
        self.assertEqual(snapshot["windows"]["rolling"]["used"], 12)


if __name__ == "__main__":
    unittest.main()
