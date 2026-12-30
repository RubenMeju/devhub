"""Tests de ui/update_worker.py (sin red real, sin disco real)."""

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
from ui.update_worker import UpdateController, UpdateWorker  # noqa: E402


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
        self.assertFalse(ctrl._cache_expired({"last_check_iso": now, "check_interval_hours": 24}))

    def test_old_check_expires(self) -> None:
        ctrl = self._controller()
        old = (datetime.now(timezone.utc) - timedelta(hours=25)).isoformat(timespec="seconds")
        self.assertTrue(ctrl._cache_expired({"last_check_iso": old, "check_interval_hours": 24}))

    def test_zero_interval_always_checks(self) -> None:
        ctrl = self._controller()
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        self.assertTrue(ctrl._cache_expired({"last_check_iso": now, "check_interval_hours": 0}))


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
            mock.patch("ui.update_worker.check_for_updates", return_value=_info()),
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
                "ui.update_worker.check_for_updates",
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
            mock.patch("ui.update_worker.check_for_updates", return_value=_info()),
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
            mock.patch("ui.update_worker.check_for_updates", return_value=payload),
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
        with mock.patch("ui.update_worker.check_for_updates", side_effect=ValueError("x")):
            worker.check()
        self.assertEqual(len(seen), 1)
        self.assertFalse(seen[0].available)


class ControllerBranchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def test_maybe_auto_check_respects_flags(self) -> None:
        ctrl = UpdateController()
        with mock.patch.object(ctrl, "_launch") as launch:
            ctrl._active = False
            ctrl.maybe_auto_check()
            launch.assert_not_called()
            ctrl._active = True
            ctrl._checking = True
            ctrl.maybe_auto_check()
            launch.assert_not_called()
            ctrl._checking = False
            with mock.patch("core.config.load_config", side_effect=RuntimeError("x")):
                ctrl.maybe_auto_check()
            launch.assert_not_called()
            with mock.patch(
                "core.config.load_config",
                return_value={"update_check": {"auto_check_enabled": False}},
            ):
                ctrl.maybe_auto_check()
            launch.assert_not_called()
            with mock.patch(
                "core.config.load_config",
                return_value={
                    "update_check": {
                        "auto_check_enabled": True,
                        "last_check_iso": datetime.now(timezone.utc).isoformat(),
                        "check_interval_hours": 24,
                    }
                },
            ):
                ctrl.maybe_auto_check()
            launch.assert_not_called()
            with mock.patch("core.config.load_config", return_value={}):
                ctrl.maybe_auto_check()
            launch.assert_called_once_with(manual=False)

    def test_check_manual_guards(self) -> None:
        ctrl = UpdateController()
        with mock.patch.object(ctrl, "_launch") as launch:
            ctrl._active = False
            ctrl.check_manual()
            launch.assert_not_called()
            ctrl._active = True
            ctrl._checking = True
            ctrl.check_manual()
            launch.assert_not_called()
            ctrl._checking = False
            ctrl.check_manual()
            launch.assert_called_once_with(manual=True)

    def test_stamp_mark_skipped_and_was_skipped(self) -> None:
        ctrl = UpdateController()
        cfg: dict = {}
        ctrl._stamp(cfg)
        self.assertIn("last_check_iso", cfg["update_check"])
        with mock.patch("core.config.update_config") as update:
            self.assertTrue(UpdateController.mark_skipped("v0.3.0"))
            update.assert_called_once()
        with mock.patch(
            "core.config.load_config",
            return_value={"update_check": {"skipped_version": "v0.3.0"}},
        ):
            self.assertTrue(UpdateController._was_skipped("v0.3.0"))
            self.assertFalse(UpdateController._was_skipped("v0.4.0"))
        with mock.patch("core.config.load_config", side_effect=RuntimeError("x")):
            self.assertFalse(UpdateController._was_skipped("v0.3.0"))
        with mock.patch("core.config.update_config", side_effect=RuntimeError("x")):
            self.assertFalse(UpdateController.mark_skipped("v0.3.0"))

    def test_on_finished_paths(self) -> None:
        ctrl = UpdateController()
        seen: list = []
        manual: list = []
        ctrl.update_available.connect(seen.append)
        ctrl.manual_result.connect(manual.append)
        info = _info()
        with mock.patch.object(ctrl, "_persist_last_check") as persist:
            ctrl._on_finished(info, manual=True)
            persist.assert_called_once()
        self.assertEqual(len(manual), 1)
        self.assertEqual(seen, [])
        ctrl._active = False
        with mock.patch.object(ctrl, "_persist_last_check"):
            ctrl._on_finished(info, manual=True)
        self.assertEqual(len(manual), 1)
        ctrl._active = True
        with (
            mock.patch.object(ctrl, "_persist_last_check"),
            mock.patch.object(ctrl, "_was_skipped", return_value=False),
        ):
            ctrl._on_finished(_info(error="boom"), manual=False)
            ctrl._on_finished(_info(available=False), manual=False)
            ctrl._on_finished(_info(latest=None), manual=False)
            ctrl._on_finished(info, manual=False)
            ctrl._on_finished(info, manual=False)  # duplicado en sesión
        self.assertEqual(len(seen), 1)

    def test_start_delayed_and_persist_error(self) -> None:
        ctrl = UpdateController(auto_delay_ms=0)
        with mock.patch("ui.update_worker.QTimer.singleShot") as shot:
            ctrl.start_delayed()
            shot.assert_called_once()
        with mock.patch("core.config.update_config", side_effect=RuntimeError("x")):
            ctrl._persist_last_check()


if __name__ == "__main__":
    unittest.main()
