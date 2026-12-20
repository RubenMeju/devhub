"""Tests for the shared task registry."""

from __future__ import annotations

import json
import os
import stat
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.task_manager import (  # noqa: E402
    STATUS_ERROR,
    STATUS_RUNNING,
    STATUS_SUCCESS,
    TaskManager,
)


class TaskManagerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.directory = Path(self._temporary.name)
        self.path = self.directory / "tasks.json"
        self.manager = TaskManager(self.path)

    def tearDown(self) -> None:
        self._temporary.cleanup()

    def test_add_and_finish_task(self) -> None:
        task = self.manager.add_task(
            "api", "pytest -q", cwd="/tmp/api", source="cli"
        )
        self.assertEqual(task["status"], STATUS_RUNNING)
        self.assertIsNone(task["finished_at"])
        self.assertTrue(task["seen"])

        updated = self.manager.finish_task(
            task["id"], STATUS_ERROR, exit_code=1, message="2 tests failed"
        )
        self.assertIsNotNone(updated)
        self.assertEqual(updated["status"], STATUS_ERROR)
        self.assertEqual(updated["exit_code"], 1)
        self.assertEqual(updated["message"], "2 tests failed")
        self.assertIsNotNone(updated["finished_at"])

        loaded = self.manager.load()
        self.assertEqual(len(loaded), 1)
        self.assertEqual(loaded[0]["id"], task["id"])

    def test_file_is_private_and_valid_json(self) -> None:
        self.manager.add_task("web", status=STATUS_SUCCESS)
        if os.name != "nt":  # el modo 0o600 es semántica POSIX
            mode = stat.S_IMODE(self.path.stat().st_mode)
            self.assertEqual(mode, 0o600)

        document = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(document["version"], 1)
        self.assertEqual(len(document["tasks"]), 1)

    def test_clear_keeps_running_tasks(self) -> None:
        running = self.manager.add_task("running")
        self.manager.add_task("finished", status=STATUS_SUCCESS)

        removed = self.manager.clear()
        self.assertEqual(removed, 1)
        loaded = self.manager.load()
        self.assertEqual([task["id"] for task in loaded], [running["id"]])

        removed = self.manager.clear(include_running=True)
        self.assertEqual(removed, 1)
        self.assertEqual(self.manager.load(), [])

    def test_mark_seen_and_notified(self) -> None:
        task = self.manager.add_task("api", status=STATUS_SUCCESS)
        self.assertFalse(task["seen"])
        self.assertFalse(task["notified"])

        self.assertEqual(self.manager.mark_seen([task["id"]]), 1)
        self.assertEqual(self.manager.mark_notified([task["id"]]), 1)

        loaded = self.manager.load()[0]
        self.assertTrue(loaded["seen"])
        self.assertTrue(loaded["notified"])

    def test_corrupt_file_is_backed_up_and_repaired(self) -> None:
        self.path.write_text("{ esto no es json", encoding="utf-8")
        tasks, error = self.manager.load_safe()
        self.assertEqual(tasks, [])
        self.assertIsNotNone(error)

        task = self.manager.add_task("api", status=STATUS_SUCCESS)
        backups = list(self.directory.glob("tasks.json.corrupt-*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(len(self.manager.load()), 1)
        self.assertEqual(self.manager.load()[0]["id"], task["id"])

    def test_history_limit_keeps_newest_completed_and_running(self) -> None:
        manager = TaskManager(self.path, history_limit=2)
        for index in range(4):
            manager.add_task(
                f"project-{index}",
                status=STATUS_SUCCESS,
                started_at=f"2026-01-01T00:00:0{index}+00:00",
                finished_at=f"2026-01-01T00:01:0{index}+00:00",
            )
        running = manager.add_task("still-running")

        loaded = manager.load()
        self.assertEqual(len(loaded), 3)
        self.assertEqual(loaded[0]["id"], running["id"])
        completed = [
            task["project"]
            for task in loaded
            if task["status"] != STATUS_RUNNING
        ]
        self.assertEqual(completed, ["project-3", "project-2"])

    def test_replace_with_retry_tolerates_transient_permission_error(self) -> None:
        # En Windows un replace puede denegarse si otro handle tiene el
        # destino abierto en ese instante (lectores/AV): se reintenta.
        from core.task_manager import _replace_with_retry

        real_replace = os.replace
        calls = {"n": 0}

        def _flaky_replace(source, destination):
            calls["n"] += 1
            if calls["n"] < 3:
                raise PermissionError(13, "denied transient")
            return real_replace(source, destination)

        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src.tmp"
            dst = Path(tmp) / "dst.json"
            src.write_text("contenido", encoding="utf-8")
            with mock.patch("core.task_manager.os.replace",
                            side_effect=_flaky_replace):
                _replace_with_retry(src, dst)
            self.assertEqual(dst.read_text(encoding="utf-8"), "contenido")
            self.assertEqual(calls["n"], 3)

    def test_concurrent_writers_do_not_lose_tasks(self) -> None:
        def add(index: int) -> str:
            manager = TaskManager(self.path)
            return manager.add_task(
                f"worker-{index}", status=STATUS_SUCCESS
            )["id"]

        with ThreadPoolExecutor(max_workers=10) as executor:
            task_ids = list(executor.map(add, range(20)))

        loaded = self.manager.load()
        self.assertEqual(len(loaded), 20)
        self.assertEqual(len(set(task_ids)), 20)
        self.assertEqual({task["id"] for task in loaded}, set(task_ids))


if __name__ == "__main__":
    unittest.main()
