"""Tests de MyListStore (Fase 2A). Sin datos reales, todo en /tmp."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.mylist_store import MyListStore, entry_to_item


class StoreCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="devhub-mylist-")
        self.path = os.path.join(self._tmp.name, "media_mylist.json")
        self.store = MyListStore(self.path)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _touch(self, name: str) -> str:
        path = os.path.join(self._tmp.name, name)
        Path(path).write_bytes(b"\x00")
        return path


class AddTests(StoreCase):
    def test_add_movie(self) -> None:
        p = self._touch("a.mkv")
        entry = self.store.add("movie", title="A", year=2001, poster=None,
                               paths=[p], tmdb_id=1)
        self.assertEqual(entry["kind"], "movie")
        self.assertEqual(entry["tmdb"], {"tmdb_id": 1, "kind": "movie"})
        self.assertEqual(entry["paths"], [os.path.abspath(p)])
        self.assertTrue(entry["entry_id"])
        self.assertEqual(len(self.store.list_entries()), 1)

    def test_add_series(self) -> None:
        p1, p2 = self._touch("s1e1.mkv"), self._touch("s1e2.mkv")
        entry = self.store.add("series", title="S", year=None, paths=[p1, p2],
                               tmdb_id=100, tmdb_kind="tv", series_key="s")
        self.assertEqual(entry["kind"], "series")
        self.assertEqual(entry["tmdb"], {"tmdb_id": 100, "kind": "tv"})
        self.assertEqual(len(entry["paths"]), 2)

    def test_idempotent_add_same_tmdb(self) -> None:
        p = self._touch("b.mkv")
        e1 = self.store.add("movie", title="B", paths=[p], tmdb_id=2)
        e2 = self.store.add("movie", title="B", paths=[p], tmdb_id=2)
        self.assertEqual(e1["entry_id"], e2["entry_id"])
        self.assertEqual(len(self.store.list_entries()), 1)

    def test_no_duplicates_by_tmdb(self) -> None:
        p1, p2 = self._touch("c1.mkv"), self._touch("c2.mkv")
        self.store.add("movie", title="C", paths=[p1], tmdb_id=3)
        e2 = self.store.add("movie", title="C", paths=[p2], tmdb_id=3)
        entries = self.store.list_entries()
        self.assertEqual(len(entries), 1)
        self.assertEqual(
            sorted(entries[0]["paths"]),
            sorted([os.path.abspath(p1), os.path.abspath(p2)]),
        )
        self.assertEqual(e2["entry_id"], entries[0]["entry_id"])

    def test_path_change_no_duplicate(self) -> None:
        p1, p2 = self._touch("d1.mkv"), self._touch("d2.mkv")
        e1 = self.store.add("movie", title="D", paths=[p1], tmdb_id=4)
        e2 = self.store.add("movie", title="D", paths=[p2], tmdb_id=4)
        self.assertEqual(e1["entry_id"], e2["entry_id"])
        self.assertEqual(len(self.store.list_entries()), 1)

    def test_entry_without_tmdb_uses_uuid(self) -> None:
        p = self._touch("e.mkv")
        e1 = self.store.add("movie", title="E", paths=[p])
        e2 = self.store.add("movie", title="E", paths=[p])
        self.assertIsNone(e1["tmdb"])
        self.assertEqual(e1["entry_id"], e2["entry_id"])
        self.assertEqual(len(self.store.list_entries()), 1)

    def test_show_key_collision_not_merged(self) -> None:
        p1, p2 = self._touch("f1.mkv"), self._touch("f2.mkv")
        e1 = self.store.add("series", title="Show", paths=[p1], series_key="show")
        e2 = self.store.add("series", title="Show", paths=[p2], series_key="show")
        self.assertNotEqual(e1["entry_id"], e2["entry_id"])
        self.assertEqual(len(self.store.list_entries()), 2)
        self.assertEqual(e2["flags"].get("possible_duplicate_of"), [e1["entry_id"]])
        # Nunca fusión automática: ambas se conservan.
        self.assertIsNotNone(self.store.get(e1["entry_id"]))
        self.assertIsNotNone(self.store.get(e2["entry_id"]))

    def test_link_tmdb_conflict_not_destructive(self) -> None:
        p1, p2 = self._touch("g1.mkv"), self._touch("g2.mkv")
        e1 = self.store.add("movie", title="G1", paths=[p1])
        e2 = self.store.add("movie", title="G2", paths=[p2])
        res = self.store.link_tmdb(e1["entry_id"], "movie", 70)
        self.assertTrue(res["ok"])
        res2 = self.store.link_tmdb(e2["entry_id"], "movie", 70)
        self.assertFalse(res2["ok"])
        self.assertEqual(res2["conflict_with"], e1["entry_id"])
        # Ambas conservadas, marcadas.
        self.assertIsNotNone(self.store.get(e1["entry_id"]))
        kept = self.store.get(e2["entry_id"])
        self.assertIsNotNone(kept)
        self.assertIsNone(kept["tmdb"])
        self.assertEqual(kept["flags"].get("tmdb_anchor_conflict"), e1["entry_id"])
        self.assertEqual(len(self.store.list_entries()), 2)

    def test_link_tmdb_then_add_merges(self) -> None:
        p = self._touch("h.mkv")
        e1 = self.store.add("movie", title="H", paths=[p])
        res = self.store.link_tmdb(e1["entry_id"], "movie", 71)
        self.assertTrue(res["ok"])
        e2 = self.store.add("movie", title="H", paths=[p], tmdb_id=71)
        self.assertEqual(e2["entry_id"], e1["entry_id"])

    def test_remove_and_readd(self) -> None:
        p = self._touch("i.mkv")
        e1 = self.store.add("movie", title="I", paths=[p], tmdb_id=8)
        self.assertTrue(self.store.remove(e1["entry_id"]))
        self.assertFalse(self.store.remove(e1["entry_id"]))
        self.assertEqual(self.store.list_entries(), [])
        e2 = self.store.add("movie", title="I", paths=[p], tmdb_id=8)
        self.assertNotEqual(e2["entry_id"], e1["entry_id"])

    def test_add_path(self) -> None:
        p1, p2 = self._touch("j1.mkv"), self._touch("j2.mkv")
        e1 = self.store.add("movie", title="J", paths=[p1], tmdb_id=9)
        updated = self.store.add_path(e1["entry_id"], p2)
        self.assertIn(os.path.abspath(p2), updated["paths"])


class AvailabilityTests(StoreCase):
    def test_missing_and_reappear(self) -> None:
        p = self._touch("k.mkv")
        entry = self.store.add("movie", title="K", paths=[p], tmdb_id=10)
        self.assertTrue(self.store.get(entry["entry_id"])["status"]["available"])
        os.unlink(p)
        changed = self.store.refresh_availability()
        status = self.store.get(entry["entry_id"])["status"]
        self.assertFalse(status["available"])
        # Se conserva last_seen_path aunque falte el archivo.
        self.assertEqual(status["last_seen_path"], os.path.abspath(p))
        self.assertEqual(len(self.store.list_entries()), 1)
        Path(p).write_bytes(b"\x00")
        self.store.refresh_availability()
        self.assertTrue(self.store.get(entry["entry_id"])["status"]["available"])

    def test_entry_to_item(self) -> None:
        p = self._touch("l.mkv")
        entry = self.store.add("movie", title="L", year=2020, paths=[p], tmdb_id=11)
        item = entry_to_item(entry)
        self.assertEqual(item["mylist_entry_id"], entry["entry_id"])
        self.assertTrue(item["id"].startswith("mylist:"))
        self.assertEqual(item["title"], "L")
        self.assertEqual(item["path"], os.path.abspath(p))


class PersistenceTests(StoreCase):
    def test_persists_across_rebuild(self) -> None:
        p = self._touch("m.mkv")
        e1 = self.store.add("movie", title="M", paths=[p], tmdb_id=12)
        rebuilt = MyListStore(self.path)
        entries = rebuilt.list_entries()
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["entry_id"], e1["entry_id"])

    def test_corrupt_json_backed_up_and_safe(self) -> None:
        p = self._touch("n.mkv")
        self.store.add("movie", title="N", paths=[p], tmdb_id=13)
        with open(self.path, "w", encoding="utf-8") as fh:
            fh.write("{no json válido")
        rebuilt = MyListStore(self.path)
        self.assertEqual(rebuilt.list_entries(), [])
        backups = [f for f in os.listdir(self._tmp.name) if ".corrupt." in f]
        self.assertEqual(len(backups), 1)
        # Lo recuperable no se borra silenciosamente: el respaldo existe.
        self.assertIn("no json", Path(self._tmp.name, backups[0]).read_text(encoding="utf-8"))

    def test_concurrent_writes(self) -> None:
        paths = [self._touch(f"w{i}.mkv") for i in range(20)]
        errors: list = []

        def _add(i: int) -> None:
            try:
                self.store.add("movie", title=f"W{i}", paths=[paths[i]], tmdb_id=1000 + i)
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=_add, args=(i,)) for i in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        entries = MyListStore(self.path).list_entries()
        self.assertEqual(len(entries), 20)
        # El fichero es JSON válido con versión y metadatos.
        with open(self.path, encoding="utf-8") as fh:
            document = json.load(fh)
        self.assertEqual(document["version"], 1)
        self.assertIn("updated_at", document)


if __name__ == "__main__":
    unittest.main()
