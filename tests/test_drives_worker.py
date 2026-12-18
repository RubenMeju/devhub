"""Tests de core/drives_worker.DrivesCache.shutdown (hilos vivos)."""

from __future__ import annotations

import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


class DrivesShutdownTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def _pump_until(self, predicate, timeout_s: float = 5.0) -> bool:
        import time

        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            self._app.processEvents()
            if predicate():
                return True
            time.sleep(0.01)
        return predicate()

    def test_shutdown_keeps_reference_when_thread_outlives_wait(self) -> None:
        from core.drives_worker import DrivesCache

        gate = threading.Event()

        class _Drive:
            def to_dict(self):
                return {"name": "sda"}

        def _slow_collect():
            gate.wait(10)
            return [_Drive()]

        cache = DrivesCache()
        ready: list = []
        cache.drives_ready.connect(ready.append)
        with mock.patch("core.drives_info.collect_drives", _slow_collect):
            cache.request(force=True)
            thread = cache._thread
            self.assertIsNotNone(thread)
            self.assertTrue(self._pump_until(lambda: thread.isRunning()))
            # wait() expira: NO debe soltar la referencia ni emitir.
            cache.shutdown(timeout_ms=100)
            self.assertIs(cache._thread, thread)
            gate.set()
            # Al terminar de verdad, finished libera vía _on_finished
            # y el resultado desconectado no llega a drives_ready.
            self.assertTrue(self._pump_until(lambda: cache._thread is None))
            self.assertFalse(cache.is_fetching)
            self.assertEqual(ready, [])

    def test_shutdown_without_thread_is_quiet(self) -> None:
        from core.drives_worker import DrivesCache

        cache = DrivesCache()
        cache.shutdown(timeout_ms=50)
        self.assertFalse(cache.is_fetching)
        self.assertIsNone(cache._thread)


if __name__ == "__main__":
    unittest.main()
