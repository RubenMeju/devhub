"""Tests de core/update_worker.py (sin red real, sin disco real)."""

from __future__ import annotations

import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from core.update_check import UpdateInfo  # noqa: E402
from core.update_worker import UpdateController, UpdateWorker  # noqa: E402


def _info(**overrides):  # type: ignore[no-untyped-def]
    base = {
        "current": "0.1.0",
        "latest": "v0.2.0",
        "available": True,
        "url": "https://example.invalid/r",
    }
    base.update(overrides)
    return UpdateInfo(**base)  # type: ignore[arg-type]


class CacheTests(unittest.TestCase):
    def _controller(self) -> UpdateController:
        from PySide6.QtWidgets import QApplication

        QApplication.instance() or QApplication([])
        return UpdateController()

    def test_fresh_profile_checks(self) -> None:
        ctrl = self._controller()
        self.assertTrue(ctrl._cache_expired({}))
        self.assertTrue(ctrl._cache_expired({"last_check_iso": ""}))

    def test_recent_check_skipped(self) -> None:
        ctrl = self._controller()
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        self.assertFalse(
            ctrl._cache_expired(
                {"last_check_iso": now, "check_interval_hours": 24}
            )
        )

    def test_old_check_expires(self) -> None:
        ctrl = self._controller()
        old = (datetime.now(timezone.utc) - timedelta(hours=25)).isoformat(
            timespec="seconds"
        )
        self.assertTrue(
            ctrl._cache_expired({"last_check_iso": old, "check_interval_hours": 24})
        )

    def test_zero_interval_always_checks(self) -> None:
        ctrl = self._controller()
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        self.assertTrue(
            ctrl._cache_expired({"last_check_iso": now, "check_interval_hours": 0})
        )


class ControllerFlowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def _wait_for(self, seen: list, timeout_ms: int = 10000) -> None:
        from PySide6.QtCore import QEventLoop, QTimer

        loop = QEventLoop()

        def _poll() -> None:
            if seen:
                loop.quit()
            else:
                QTimer.singleShot(50, _poll)

        QTimer.singleShot(timeout_ms, loop.quit)
        QTimer.singleShot(50, _poll)
        loop.exec()

    def test_auto_update_emits_when_available(self) -> None:
        ctrl = UpdateController()
        seen = []
        ctrl.update_available.connect(seen.append)
        with (
            mock.patch("core.update_worker.check_for_updates", return_value=_info()),
            mock.patch("core.config.update_config"),
            mock.patch(
                "core.config.load_config",
                return_value={"update_check": {"skipped_version": ""}},
            ),
        ):
            ctrl._launch(manual=False)
            self._wait_for(seen)
            ctrl.stop()
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0].latest, "v0.2.0")

    def test_auto_silent_on_error(self) -> None:
        ctrl = UpdateController()
        seen = []
        ctrl.update_available.connect(seen.append)
        with (
            mock.patch(
                "core.update_worker.check_for_updates",
                return_value=_info(available=False, latest=None, error="boom"),
            ),
            mock.patch("core.config.update_config"),
        ):
            ctrl._launch(manual=False)
            self._wait_for(seen, timeout_ms=2000)
            ctrl.stop()
        self.assertEqual(seen, [])

    def test_skipped_version_stays_silent(self) -> None:
        ctrl = UpdateController()
        seen = []
        ctrl.update_available.connect(seen.append)
        with (
            mock.patch("core.update_worker.check_for_updates", return_value=_info()),
            mock.patch("core.config.update_config"),
            mock.patch(
                "core.config.load_config",
                return_value={"update_check": {"skipped_version": "v0.2.0"}},
            ),
        ):
            ctrl._launch(manual=False)
            self._wait_for(seen, timeout_ms=2000)
            ctrl.stop()
        self.assertEqual(seen, [])

    def test_manual_always_reports(self) -> None:
        ctrl = UpdateController()
        seen = []
        ctrl.manual_result.connect(seen.append)
        payload = _info(available=False, latest="v0.1.0")
        with (
            mock.patch("core.update_worker.check_for_updates", return_value=payload),
            mock.patch("core.config.update_config"),
        ):
            ctrl.check_manual()
            self._wait_for(seen)
            ctrl.stop()
        self.assertEqual(len(seen), 1)

    def test_stop_is_idempotent(self) -> None:
        ctrl = UpdateController()
        ctrl.stop()
        ctrl.stop()

    def test_worker_never_raises(self) -> None:
        from PySide6.QtWidgets import QApplication

        QApplication.instance() or QApplication([])
        worker = UpdateWorker("0.1.0")
        seen = []
        worker.finished.connect(seen.append)
        with mock.patch(
            "core.update_worker.check_for_updates", side_effect=ValueError("x")
        ):
            worker.check()
        self.assertEqual(len(seen), 1)
        self.assertFalse(seen[0].available)


if __name__ == "__main__":
    unittest.main()
