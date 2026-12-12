"""UI integration tests for the Go subscription usage panel (R0).

Adapted from the Fase 2.1 ``UsagePanelTests`` (removed in d402e38) to
the current ``OpencodeTab`` architecture (``UsageMeter`` + shared
``_LIVE_WORKERS`` registry + usage-generation counter).

Qt offscreen with temporary directories. All network access is
simulated; credentials are synthetic sentinels. These tests never query
the real endpoint, read the real auth.json, touch the vault or use the
network.
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from core import opencode_usage as usage  # noqa: E402
from ui import opencode_tab  # noqa: E402

FAKE_TOKEN = "SENTINEL-TOKEN-9f8a7b6c"


def _snapshot(**overrides):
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
            "ui.opencode_tab.OpencodeCache",
            lambda *args, **kwargs: OpencodeCache(
                self.directory / "opencode_sessions.json"),
        )
        self._cache_patch.start()
        from ui.tasks_tab import TasksTab

        self.tab = TasksTab(
            config={"task_history_limit": 50,
                    "notifications": {"enabled": False}},
            manager=TaskManager(self.directory / "tasks.json"),
        )
        # Tests never query the real OpenCode or the real usage
        # endpoint unless the test asks for it explicitly.
        self.tab._opencode_last_sync_attempt = time.monotonic()
        self.tab._usage_last_attempt = time.monotonic()

    def tearDown(self) -> None:
        tab = getattr(self, "tab", None)
        try:
            if tab is not None:
                tab.cleanup()
        except Exception:
            pass
        try:
            from PySide6.QtCore import QCoreApplication, QEvent
            from PySide6.QtWidgets import QApplication

            _app = QApplication.instance()
            _deadline = time.monotonic() + 10.0
            while opencode_tab._LIVE_WORKERS \
                    and time.monotonic() < _deadline:
                if _app is not None:
                    _app.processEvents()
                time.sleep(0.01)
            if tab is not None:
                try:
                    tab.deleteLater()
                except Exception:
                    pass
                try:
                    QCoreApplication.sendPostedEvents(
                        tab, QEvent.Type.DeferredDelete
                    )
                except Exception:
                    pass
            if _app is not None:
                _app.processEvents()
        except Exception:
            pass
        try:
            self._cache_patch.stop()
        except Exception:
            pass
        self._temporary.cleanup()

    # ------------------------------------------------------------------
    # Rendering
    # ------------------------------------------------------------------
    def test_panel_exists_with_three_meters(self) -> None:
        self.assertTrue(hasattr(self.tab, "usage_group"))
        self.assertEqual(len(self.tab._usage_meters), 3)
        self.assertSetEqual(set(self.tab._usage_meters),
                            {"monthly", "weekly", "rolling"})
        self.assertTrue(hasattr(self.tab, "usage_refresh_button"))
        self.assertIn("Consumo", self.tab.usage_group.title())

    def _succeed_via_signal(self, snapshot) -> None:
        """Deliver succeeded() through a real UsageWorker signal."""
        worker = opencode_tab.UsageWorker()
        worker._gen = self.tab._usage_gen
        self.tab._usage_worker = worker
        opencode_tab._LIVE_WORKERS.add(worker)
        worker.succeeded.connect(self.tab._on_usage_succeeded)
        worker.succeeded.emit(snapshot)
        worker.succeeded.disconnect(self.tab._on_usage_succeeded)
        opencode_tab._LIVE_WORKERS.discard(worker)

    def _fail_via_signal(self, kind, message) -> None:
        worker = opencode_tab.UsageWorker()
        worker._gen = self.tab._usage_gen
        self.tab._usage_worker = worker
        opencode_tab._LIVE_WORKERS.add(worker)
        worker.failed.connect(self.tab._on_usage_failed)
        worker.failed.emit(kind, message)
        worker.failed.disconnect(self.tab._on_usage_failed)
        opencode_tab._LIVE_WORKERS.discard(worker)

    def test_success_renders_bars_and_dates(self) -> None:
        self._succeed_via_signal(_snapshot())
        self.assertEqual(self.tab._usage_meters["monthly"].bar.value(), 62)
        self.assertEqual(self.tab._usage_meters["rolling"].bar.value(), 12)
        text = self.tab._usage_meters["monthly"].value_label.text()
        self.assertIn("62% consumido", text)
        self.assertIn("38% disponible", text)
        reset = self.tab._usage_meters["monthly"].reset_label.text()
        self.assertIn("19/12/2026", reset)
        self.assertIn("OpenCode Go", self.tab.usage_plan_label.text())
        self.assertIn("19/11/2026", self.tab.usage_updated_label.text())
        self.assertTrue(self.tab.usage_refresh_button.isEnabled())

    def test_missing_window_shows_unavailable(self) -> None:
        snapshot = _snapshot()
        snapshot["windows"]["weekly"] = None
        self._succeed_via_signal(snapshot)
        weekly = self.tab._usage_meters["weekly"]
        self.assertIn("No disponible", weekly.value_label.text())
        self.assertEqual(weekly.bar.value(), 0)
        # The rest stay visible.
        self.assertEqual(self.tab._usage_meters["monthly"].bar.value(), 62)

    def test_unknown_values_never_become_zero(self) -> None:
        snapshot = _snapshot()
        snapshot["windows"]["rolling"] = {"status": "ok"}  # no percent
        self._succeed_via_signal(snapshot)
        rolling = self.tab._usage_meters["rolling"]
        self.assertIn("No disponible", rolling.value_label.text())
        self.assertNotIn("0% consumido", rolling.value_label.text())

    def test_rate_limited_status_is_shown(self) -> None:
        snapshot = _snapshot()
        snapshot["windows"]["monthly"]["status"] = "rate-limited"
        snapshot["windows"]["monthly"]["used"] = 100
        self._succeed_via_signal(snapshot)
        reset = self.tab._usage_meters["monthly"].reset_label.text()
        self.assertIn("rate-limited", reset)

    # ------------------------------------------------------------------
    # Errors
    # ------------------------------------------------------------------
    def test_failure_keeps_last_good_as_stale(self) -> None:
        self._succeed_via_signal(_snapshot())
        self._fail_via_signal("network", "sin conexión")
        # Last good indicators are kept + staleness warning.
        self.assertEqual(self.tab._usage_meters["monthly"].bar.value(), 62)
        updated = self.tab.usage_updated_label.text().lower()
        self.assertIn("antigu", updated)
        self.assertNotIn(FAKE_TOKEN.lower(), updated)

    def test_failure_states_without_data(self) -> None:
        from ui.opencode_tab import OpencodeTab

        cases = {
            "no_credential": "Sin credencial",
            "forbidden": "no compatible",
            "auth": "autenticación",
            "network": "conexión",
            "server": "servicio",
            "format": "incompleta",
        }
        for kind, fragment in cases.items():
            # Static mapping check: set the state and render (direct
            # slot calls carry no sender and are ignored by the
            # generation guard, by design).
            self.tab._usage_snapshot = None
            self.tab._usage_error = (
                kind, OpencodeTab._usage_error_text((kind, "detalle 500")))
            self.tab._usage_loading = False
            self.tab._render_usage()
            text = self.tab.usage_updated_label.text().lower()
            self.assertIn(fragment.lower(), text, msg=kind)
            self.assertNotIn(FAKE_TOKEN, text)

    def test_no_credential_makes_no_request(self) -> None:
        with mock.patch.object(usage, "load_go_key", return_value=None):
            with mock.patch("urllib.request.urlopen") as opener:
                with mock.patch(
                        "ui.opencode_tab.UsageWorker") as worker_cls:
                    self.tab._fetch_usage()
                    worker_cls.assert_not_called()
            opener.assert_not_called()
        text = self.tab.usage_updated_label.text()
        self.assertIn("Sin credencial", text)
        self.assertIsNone(self.tab._usage_worker)

    def test_failed_slots_ignore_stale_workers(self) -> None:
        self.tab._usage_snapshot = None
        worker = opencode_tab.UsageWorker()
        worker._gen = self.tab._usage_gen + 999  # stale generation
        self.tab._usage_worker = None
        worker.succeeded.connect(self.tab._on_usage_succeeded)
        worker.succeeded.emit(_snapshot())
        worker.succeeded.disconnect(self.tab._on_usage_succeeded)
        self.assertIsNone(self.tab._usage_snapshot)

    # ------------------------------------------------------------------
    # Throttle / manual refresh / duplicates
    # ------------------------------------------------------------------
    def test_throttle_avoids_repeated_requests(self) -> None:
        self.tab._opencode_seen = True
        self.tab._usage_last_attempt = time.monotonic()
        with mock.patch.object(
                self.tab, "_fetch_usage") as fetch_mock:
            self.tab._maybe_fetch_usage()
            fetch_mock.assert_not_called()
        self.tab._usage_last_attempt = time.monotonic() - (
            opencode_tab.USAGE_AUTO_SYNC_SECONDS + 1.0)
        with mock.patch.object(
                self.tab, "_fetch_usage") as fetch_mock:
            self.tab._maybe_fetch_usage()
            fetch_mock.assert_called_once()

    def test_manual_refresh_bypasses_throttle(self) -> None:
        self.tab._usage_last_attempt = time.monotonic()
        with mock.patch.object(usage, "load_go_key",
                               return_value=FAKE_TOKEN):
            with mock.patch.object(
                    usage, "fetch_usage",
                    return_value=_snapshot()) as fetch_mock:
                self.tab._fetch_usage()
                deadline = time.monotonic() + 10
                while self.tab._usage_worker is not None \
                        and time.monotonic() < deadline:
                    self._app.processEvents()
                    time.sleep(0.02)
                fetch_mock.assert_called_once()

    def test_no_duplicate_workers_on_double_trigger(self) -> None:
        import threading

        release = threading.Event()

        def slow_fetch(**kwargs):
            release.wait(10)
            return _snapshot()

        with mock.patch.object(usage, "load_go_key",
                               return_value=FAKE_TOKEN):
            with mock.patch.object(usage, "fetch_usage",
                                   side_effect=slow_fetch):
                self.tab._fetch_usage()
                first = self.tab._usage_worker
                self.assertIsNotNone(first)
                self.tab._fetch_usage()  # loading -> no-op
                self.assertIs(first, self.tab._usage_worker)
                self.assertFalse(self.tab.usage_refresh_button.isEnabled())
        release.set()
        deadline = time.monotonic() + 10
        while self.tab._usage_worker is not None \
                and time.monotonic() < deadline:
            self._app.processEvents()
            time.sleep(0.02)
        self.assertTrue(self.tab.usage_refresh_button.isEnabled())

    # ------------------------------------------------------------------
    # Worker lifecycle
    # ------------------------------------------------------------------
    def test_worker_completes_and_keeps_ui_alive(self) -> None:
        self.tab._opencode_seen = True
        self.tab._usage_last_attempt = time.monotonic() - (
            opencode_tab.USAGE_AUTO_SYNC_SECONDS + 1.0)
        with mock.patch.object(usage, "load_go_key",
                               return_value=FAKE_TOKEN):
            with mock.patch.object(usage, "fetch_usage",
                                   return_value=_snapshot()):
                self.tab._fetch_usage()
                # Loading state applied synchronously.
                self.assertFalse(
                    self.tab.usage_refresh_button.isEnabled())
                self.assertIn("Cargando",
                              self.tab.usage_updated_label.text())
                deadline = time.monotonic() + 10
                while self.tab._usage_worker is not None \
                        and time.monotonic() < deadline:
                    self._app.processEvents()
                    time.sleep(0.02)
        self.assertIsNone(self.tab._usage_worker)
        self.assertTrue(self.tab.usage_refresh_button.isEnabled())
        self.assertIsNotNone(self.tab._usage_snapshot)
        self.assertEqual(
            self.tab._usage_meters["weekly"].bar.value(), 41)
        self.assertNotIn(FAKE_TOKEN,
                         self.tab.usage_updated_label.text())

    def test_close_during_query_does_not_crash(self) -> None:
        import threading

        release = threading.Event()

        def slow_fetch(**kwargs):
            release.wait(10)
            return _snapshot()

        with mock.patch.object(usage, "load_go_key",
                               return_value=FAKE_TOKEN):
            with mock.patch.object(usage, "fetch_usage",
                                   side_effect=slow_fetch):
                self.tab._fetch_usage()
                self.assertIsNotNone(self.tab._usage_worker)
                # Close while the query is in flight: retired, never
                # destroyed mid-run; the late result stays ignored.
                self.tab.cleanup()
                self.assertIsNone(self.tab._usage_worker)
        release.set()
        deadline = time.monotonic() + 10
        while opencode_tab._LIVE_WORKERS and time.monotonic() < deadline:
            self._app.processEvents()
            time.sleep(0.01)
        self.assertEqual(opencode_tab._LIVE_WORKERS, set())

    def test_auto_fetch_on_first_show(self) -> None:
        from PySide6.QtGui import QShowEvent

        self.tab._opencode_seen = False
        self.tab._usage_last_attempt = time.monotonic() - (
            opencode_tab.USAGE_AUTO_SYNC_SECONDS + 1.0)
        with mock.patch.object(usage, "load_go_key",
                               return_value=FAKE_TOKEN):
            with mock.patch.object(usage, "fetch_usage",
                                   return_value=_snapshot()):
                with mock.patch(
                        "core.opencode_cache.OpencodeCache.load_safe",
                        return_value=({}, None)):
                    with mock.patch(
                            "core.opencode_source.collect",
                            return_value=([], {"available": False,
                                               "reason": "not_installed",
                                               "complete_inventory": False})):
                        self.tab.showEvent(QShowEvent())
                        deadline = time.monotonic() + 10
                        while self.tab._usage_worker is not None \
                                and time.monotonic() < deadline:
                            self._app.processEvents()
                            time.sleep(0.02)
        self.assertTrue(self.tab._opencode_seen)
        self.assertIsNotNone(self.tab._usage_snapshot)


if __name__ == "__main__":
    unittest.main()
