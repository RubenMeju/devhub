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
        self._payload = payload
        self.status = status

    def read(self) -> bytes:
        return self._payload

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
        with mock.patch("urllib.request.urlopen",
                        side_effect=side_effect) as opener:
            snapshot = usage.fetch_usage_snapshot(FAKE_TOKEN, timeout=5)
        return snapshot, opener

    def test_success_sends_bearer_to_exact_url(self) -> None:
        payload = json.dumps(FULL_PAYLOAD).encode()
        requests = []

        def fake_opener(request, timeout=None):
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
            with mock.patch("urllib.request.urlopen",
                            side_effect=_http_error(code)):
                with self.assertRaises(error_type) as ctx:
                    usage.fetch_usage_snapshot(FAKE_TOKEN)
            self.assertEqual(ctx.exception.kind, kind)
            self.assertNotIn(FAKE_TOKEN, str(ctx.exception))

    def test_network_errors(self) -> None:
        for failure in (urllib.error.URLError("dns fail"),
                        TimeoutError("timed out"),
                        OSError("down")):
            with mock.patch("urllib.request.urlopen",
                            side_effect=failure):
                with self.assertRaises(usage.UsageNetworkError) as ctx:
                    usage.fetch_usage_snapshot(FAKE_TOKEN)
            self.assertEqual(ctx.exception.kind, "network")
            self.assertNotIn(FAKE_TOKEN, str(ctx.exception))

    def test_invalid_json_body(self) -> None:
        with mock.patch("urllib.request.urlopen",
                        return_value=FakeResponse(b"not json")):
            with self.assertRaises(usage.UsageFormatError):
                usage.fetch_usage_snapshot(FAKE_TOKEN)
        with mock.patch("urllib.request.urlopen",
                        return_value=FakeResponse(b"[1,2]")):
            with self.assertRaises(usage.UsageFormatError):
                usage.fetch_usage_snapshot(FAKE_TOKEN)

    def test_empty_key_rejected(self) -> None:
        with mock.patch("urllib.request.urlopen") as opener:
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
            with mock.patch("urllib.request.urlopen") as opener:
                with self.assertRaises(usage.UsageNoCredential) as ctx:
                    usage.fetch_usage()
            opener.assert_not_called()
        self.assertEqual(ctx.exception.kind, "no_credential")
        self.assertNotIn(FAKE_TOKEN, str(ctx.exception))

    def test_fetch_drops_key_reference(self) -> None:
        payload = json.dumps(FULL_PAYLOAD).encode()
        with mock.patch.object(usage, "load_go_key",
                               return_value=FAKE_TOKEN):
            with mock.patch("urllib.request.urlopen",
                            return_value=FakeResponse(payload)):
                snapshot = usage.fetch_usage()
        self.assertEqual(snapshot["windows"]["rolling"]["used"], 12)


class UsagePanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.directory = Path(self._temporary.name)
        from core.opencode_cache import OpencodeCache
        from core.task_manager import TaskManager

        self._cache_patch = mock.patch(
            "ui.tasks_tab.OpencodeCache",
            lambda *args, **kwargs: OpencodeCache(
                self.directory / "opencode_sessions.json"),
        )
        self._cache_patch.start()
        from ui.tasks_tab import TasksTab

        self.tab = TasksTab(
            config={"task_history_limit": 50,
                    "task_poll_interval_ms": 60000,
                    "notifications": {"enabled": False}},
            manager=TaskManager(self.directory / "tasks.json"),
        )
        import time

        self.tab._opencode_last_sync_attempt = time.monotonic()
        self.tab._usage_last_attempt = time.monotonic()

    def tearDown(self) -> None:
        try:
            self.tab.cleanup()
        except Exception:
            pass
        self._cache_patch.stop()
        self._temporary.cleanup()

    def _snapshot(self, **overrides):
        snapshot = {
            "plan": "OpenCode Go",
            "windows": {
                "monthly": {"used": 62, "remaining": 38,
                            "resets_at": "2026-12-19T08:00:00+00:00",
                            "status": "ok"},
                "weekly": {"used": 41, "remaining": 59,
                           "resets_at": "2026-11-24T00:00:00+00:00",
                           "status": "ok"},
                "rolling": {"used": 12, "remaining": 88,
                            "resets_at": "2026-11-19T10:00:00+00:00",
                            "status": "ok"},
            },
            "fetched_at": "2026-11-19T09:00:00+00:00",
        }
        snapshot.update(overrides)
        return snapshot

    def test_panel_exists_with_three_bars(self) -> None:
        self.assertTrue(hasattr(self.tab, "usage_group"))
        self.assertEqual(len(self.tab._usage_bars), 3)
        self.assertTrue(hasattr(self.tab, "usage_refresh_button"))

    def test_success_renders_bars_and_dates(self) -> None:
        self.tab._on_usage_succeeded(self._snapshot())
        self.assertEqual(self.tab._usage_bars["monthly"].value(), 62)
        self.assertEqual(self.tab._usage_bars["rolling"].value(), 12)
        text = self.tab._usage_use_labels["monthly"].text()
        self.assertIn("62% usado", text)
        self.assertIn("38% restante", text)
        reset = self.tab._usage_reset_labels["monthly"].text()
        self.assertIn("19/12/2026", reset)
        self.assertIn("OpenCode Go", self.tab.usage_plan_label.text())
        self.assertIn("19/11/2026",
                      self.tab.usage_updated_label.text())

    def test_missing_window_shows_unavailable(self) -> None:
        snapshot = self._snapshot()
        snapshot["windows"]["weekly"] = None
        self.tab._on_usage_succeeded(snapshot)
        self.assertIn("No disponible",
                      self.tab._usage_use_labels["weekly"].text())
        self.assertEqual(self.tab._usage_bars["weekly"].value(), 0)
        # Las demás siguen visibles.
        self.assertEqual(self.tab._usage_bars["monthly"].value(), 62)

    def test_failure_keeps_last_good_as_stale(self) -> None:
        self.tab._on_usage_succeeded(self._snapshot())
        self.tab._on_usage_failed("network", "sin conexión")
        # Ultimo válido conservado + aviso de antigüedad.
        self.assertEqual(self.tab._usage_bars["monthly"].value(), 62)
        updated = self.tab.usage_updated_label.text().lower()
        self.assertIn("antigu", updated)
        self.assertNotIn(FAKE_TOKEN, updated)

    def test_failure_states_without_data(self) -> None:
        from ui.tasks_tab import TasksTab as TT

        cases = {
            "no_credential": "Sin credencial",
            "forbidden": "no compatible",
            "auth": "autenticación",
            "network": "conexión",
            "server": "servicio",
            "format": "incompleta",
        }
        for kind, fragment in cases.items():
            self.tab._usage_snapshot = None
            self.tab._on_usage_failed(
                kind, TT._usage_error_text((kind, "detalle 500")))
            text = self.tab.usage_updated_label.text().lower()
            self.assertIn(fragment.lower(), text, msg=kind)
            self.assertNotIn(FAKE_TOKEN, text)

    def test_throttle_avoids_repeated_requests(self) -> None:
        import time

        self.tab._opencode_seen = True
        self.tab._usage_last_attempt = time.monotonic()
        with mock.patch.object(
                self.tab, "_fetch_usage") as fetch_mock:
            self.tab._maybe_fetch_usage()
            fetch_mock.assert_not_called()
        self.tab._usage_last_attempt = 0.0
        with mock.patch.object(
                self.tab, "_fetch_usage") as fetch_mock:
            self.tab._maybe_fetch_usage()
            fetch_mock.assert_called_once()

    def test_worker_completes_and_keeps_ui_alive(self) -> None:
        import time as time_mod

        from ui.tasks_tab import UsageWorker

        self.tab._opencode_seen = True
        self.tab._usage_last_attempt = 0.0
        with mock.patch("core.opencode_usage.load_go_key",
                        return_value=FAKE_TOKEN):
            with mock.patch("core.opencode_usage.fetch_usage",
                            return_value=self._snapshot()):
                self.tab._fetch_usage()
                # Estado de carga aplicado de forma síncrona.
                self.assertFalse(
                    self.tab.usage_refresh_button.isEnabled())
                deadline = time_mod.monotonic() + 10
                while self.tab._usage_worker is not None \
                        and time_mod.monotonic() < deadline:
                    self._app.processEvents()
                    time_mod.sleep(0.02)
        self.assertIsNone(self.tab._usage_worker)
        self.assertTrue(self.tab.usage_refresh_button.isEnabled())
        self.assertIsNotNone(self.tab._usage_snapshot)
        self.assertEqual(self.tab._usage_bars["weekly"].value(), 41)

    def test_no_credential_makes_no_request(self) -> None:
        with mock.patch("core.opencode_usage.load_go_key",
                        return_value=None):
            with mock.patch(
                    "ui.tasks_tab.UsageWorker") as worker_cls:
                self.tab._fetch_usage()
                worker_cls.assert_not_called()
        text = self.tab.usage_updated_label.text()
        self.assertIn("Sin credencial", text)


if __name__ == "__main__":
    unittest.main()
