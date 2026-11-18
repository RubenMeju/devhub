"""Tests for core/filelock.py (multiplataforma, sin dependencias)."""

from __future__ import annotations

import sys
import tempfile
import threading
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import core.filelock as fl  # noqa: E402
from core.filelock import file_lock  # noqa: E402


class FileLockTests(unittest.TestCase):
    def test_lock_creates_file_and_serializes_threads(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            lock_path = Path(tmp) / "res.lock"
            counter_path = Path(tmp) / "counter.txt"
            counter_path.write_text("0", encoding="utf-8")

            def worker() -> None:
                for _ in range(25):
                    with file_lock(lock_path):
                        value = int(counter_path.read_text(encoding="utf-8"))
                        counter_path.write_text(str(value + 1), encoding="utf-8")

            threads = [threading.Thread(target=worker) for _ in range(4)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()

            self.assertTrue(lock_path.is_file())
            self.assertEqual(int(counter_path.read_text(encoding="utf-8")), 100)

    def test_lock_releases_on_exception(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            lock_path = Path(tmp) / "x.lock"
            with self.assertRaises(RuntimeError):
                with file_lock(lock_path):
                    raise RuntimeError("ficticio")
            # Debe poder bloquearse de nuevo (no queda colgado).
            with file_lock(lock_path):
                pass

    def test_no_backend_fallback_is_noop_without_crash(self) -> None:
        real_fcntl, real_msvcrt = fl.fcntl, fl.msvcrt
        fl.fcntl, fl.msvcrt = None, None
        try:
            with tempfile.TemporaryDirectory() as tmp:
                with file_lock(Path(tmp) / "w.lock"):
                    pass
        finally:
            fl.fcntl, fl.msvcrt = real_fcntl, real_msvcrt


if __name__ == "__main__":
    unittest.main()
