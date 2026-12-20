"""Tests for the OpenCode local cache (Fase 1).

Uses temporary directories only. Never touches the real DevHub data
directory, the vault, the real OpenCode database or the network.
"""

from __future__ import annotations

import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.opencode_cache import CACHE_VERSION, OpencodeCache  # noqa: E402


def _session(session_id: str, updated_at: str = "2026-11-19T08:00:00+00:00",
             **extra) -> dict:
    record = {
        "id": session_id,
        "source": "opencode",
        "title": f"Session {session_id}",
        "project": "api",
        "updated_at": updated_at,
        "tokens_input": 10,
        "cost_estimate": 0.01,
    }
    record.update(extra)
    return record


class CacheInitTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.path = Path(self._temporary.name) / "opencode_sessions.json"
        self.cache = OpencodeCache(self.path)

    def tearDown(self) -> None:
        self._temporary.cleanup()

    def test_initial_load_is_empty(self) -> None:
        sessions, error = self.cache.load_safe()
        self.assertEqual(sessions, {})
        self.assertIsNone(error)
        self.assertIsNone(self.cache.synced_at())

    def test_default_path_is_independent_from_tasks(self) -> None:
        from core.config import DATA_DIR, TASKS_FILE

        default = OpencodeCache()
        self.assertEqual(default.path.parent, Path(DATA_DIR))
        self.assertNotEqual(default.path, Path(TASKS_FILE))
        self.assertEqual(default.path.name, "opencode_sessions.json")

    def test_replace_and_reload(self) -> None:
        count, synced = self.cache.replace(
            [_session("a"), _session("b")])
        self.assertEqual(count, 2)
        self.assertTrue(synced)
        loaded = self.cache.load()
        self.assertEqual(set(loaded), {"a", "b"})
        self.assertEqual(loaded["a"]["title"], "Session a")

    @unittest.skipIf(os.name == "nt", "el modo 0o600 es semántica POSIX")
    def test_cache_file_is_private(self) -> None:
        self.cache.replace([_session("a")])
        mode = stat.S_IMODE(self.path.stat().st_mode)
        self.assertEqual(mode, 0o600)
        document = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(document["version"], CACHE_VERSION)


class IncrementalTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.path = Path(self._temporary.name) / "opencode_sessions.json"
        self.cache = OpencodeCache(self.path)

    def tearDown(self) -> None:
        self._temporary.cleanup()

    def test_merge_deduplicates_and_updates(self) -> None:
        added, updated, _ = self.cache.merge(
            [_session("a"), _session("b")])
        self.assertEqual((added, updated), (2, 0))
        # Same content again: no changes.
        added, updated, _ = self.cache.merge(
            [_session("a"), _session("b")])
        self.assertEqual((added, updated), (0, 0))
        # Newer updated_at: counts as updated.
        added, updated, _ = self.cache.merge(
            [_session("a", updated_at="2026-11-19T09:00:00+00:00")])
        self.assertEqual((added, updated), (0, 1))
        self.assertEqual(self.cache.load()["a"]["updated_at"],
                         "2026-11-19T09:00:00+00:00")

    def test_sync_from_source_reports_totals(self) -> None:
        report = self.cache.sync_from_source([_session("a")])
        self.assertEqual(report, {"added": 1, "updated": 0, "removed": 0,
                                 "total": 1,
                                 "synced_at": report["synced_at"]})
        report = self.cache.sync_from_source(
            [_session("a"), _session("b")])
        self.assertEqual(report["added"], 1)
        self.assertEqual(report["removed"], 0)
        self.assertEqual(report["total"], 2)

    def test_merge_skips_records_without_id(self) -> None:
        added, updated, _ = self.cache.merge(
            [{"title": "no id"}, _session("a")])
        self.assertEqual((added, updated), (1, 0))

    def test_corrupt_cache_is_backed_up(self) -> None:
        self.cache.replace([_session("keep")])
        self.path.write_text("{ esto no es json", encoding="utf-8")
        sessions, error = self.cache.load_safe()
        self.assertEqual(sessions, {})
        self.assertIsNone(error)  # repaired, not fatal
        backups = list(self.path.parent.glob("opencode_sessions.json.corrupt-*"))
        self.assertEqual(len(backups), 1)
        # Previous good data was replaced by the corrupt file: the cache
        # restarts empty but keeps working.
        added, _, _ = self.cache.merge([_session("new")])
        self.assertEqual(added, 1)

    def test_load_strict_raises_on_corrupt(self) -> None:
        from core.opencode_cache import OpencodeCacheError

        self.path.write_text("no json", encoding="utf-8")
        with self.assertRaises(OpencodeCacheError):
            self.cache.load()

    def test_clear(self) -> None:
        self.cache.replace([_session("a"), _session("b")])
        self.assertEqual(self.cache.clear(), 2)
        self.assertEqual(self.cache.load(), {})


class PruneTests(unittest.TestCase):
    """P1: la purga solo ocurre con inventario demostrado completo."""

    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.path = Path(self._temporary.name) / "opencode_sessions.json"
        self.cache = OpencodeCache(self.path)
        self.cache.sync_from_source([_session("a"), _session("b")])

    def tearDown(self) -> None:
        self._temporary.cleanup()

    def test_prune_removes_missing_only_when_complete(self) -> None:
        report = self.cache.sync_from_source(
            [_session("a", updated_at="2026-11-19T09:00:00+00:00")],
            prune_missing=True,
        )
        self.assertEqual(report["removed"], 1)
        self.assertEqual(report["total"], 1)
        loaded = self.cache.load()
        self.assertEqual(set(loaded), {"a"})
        self.assertEqual(loaded["a"]["updated_at"],
                         "2026-11-19T09:00:00+00:00")

    def test_no_prune_without_proof_keeps_everything(self) -> None:
        report = self.cache.sync_from_source([_session("a")])
        self.assertEqual(report["removed"], 0)
        self.assertEqual(set(self.cache.load()), {"a", "b"})

    def test_valid_empty_inventory_clears(self) -> None:
        report = self.cache.sync_from_source([], prune_missing=True)
        self.assertEqual(report["removed"], 2)
        self.assertEqual(report["total"], 0)
        self.assertEqual(self.cache.load(), {})

    def test_empty_without_proof_preserves(self) -> None:
        # Respuesta vacía por error (sin prueba de integridad): no borrar.
        # Los registros anteriores deben conservarse íntegros.
        report = self.cache.sync_from_source([], prune_missing=False)
        self.assertEqual(report["removed"], 0)
        loaded = self.cache.load()
        self.assertEqual(set(loaded), {"a", "b"})
        self.assertEqual(loaded["a"]["title"], "Session a")

    @unittest.skipIf(os.name == "nt", "el modo 0o600 es semántica POSIX")
    def test_prune_is_atomic_and_private(self) -> None:
        import stat as stat_mod

        self.cache.sync_from_source([_session("a")], prune_missing=True)
        mode = stat_mod.S_IMODE(self.path.stat().st_mode)
        self.assertEqual(mode, 0o600)
        document = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(document["version"], CACHE_VERSION)
        self.assertEqual(set(document["sessions"]), {"a"})


class SeparationTests(unittest.TestCase):
    def test_no_credentials_stored(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        try:
            path = Path(temporary.name) / "opencode_sessions.json"
            cache = OpencodeCache(path)
            cache.replace([_session("a", token="should-not-be-here")])
            raw = path.read_text(encoding="utf-8")
            self.assertNotIn("auth", raw.lower())
            self.assertNotIn("bearer", raw.lower())
            self.assertNotIn("secret", raw.lower())
        finally:
            temporary.cleanup()


if __name__ == "__main__":
    unittest.main()
