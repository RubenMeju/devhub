"""Tests for the in-memory TMDB cache (Paso 1).

All fixtures are fictitious and live in temporary directories: the real
user cache file is never touched. ``core.media_manager.MEDIA_TMDB_CACHE_FILE``
is redirected per-test and the shared memory is cleared in setUp/tearDown
so tests are isolated from each other and from the rest of the suite.
"""

from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import core.media_manager as mm  # noqa: E402
from core.media_manager import MediaManager  # noqa: E402


def _record(title: str, year: int = 2020) -> dict:
    return {
        "tmdb_id": 1,
        "title": title,
        "year": year,
        "overview": "Sinopsis ficticia",
        "rating": 7.0,
        "genres": ["Drama"],
        "poster_url": "/p.jpg",
        "updated_at": "2026-01-01T00:00:00+00:00",
    }


class TmdbMemoryCacheTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cache_file = self.root / "media_tmdb_cache.json"
        self._patcher = mock.patch.object(mm, "MEDIA_TMDB_CACHE_FILE", self.cache_file)
        self._patcher.start()
        mm._clear_tmdb_memory_cache()
        self._read_count = 0
        self._orig_load = mm._load_tmdb_cache_unlocked

        def _counting():
            self._read_count += 1
            return self._orig_load()

        self._load_patcher = mock.patch.object(
            mm, "_load_tmdb_cache_unlocked", _counting
        )
        self._load_patcher.start()

    def tearDown(self) -> None:
        self._load_patcher.stop()
        self._patcher.stop()
        mm._clear_tmdb_memory_cache()
        self.tmp.cleanup()

    # -- helpers ------------------------------------------------------
    def _write_cache(self, data: dict) -> None:
        self.cache_file.write_text(json.dumps(data, ensure_ascii=False) + "\n", encoding="utf-8")

    # -- 1-3. load-once / reuse ---------------------------------------
    def test_first_query_loads_and_reuses(self) -> None:
        self._write_cache({"abc123": _record("Peli Uno")})
        first = mm.get_tmdb_record("abc123")
        self.assertEqual(first["title"], "Peli Uno")
        self.assertEqual(self._read_count, 1)
        for _ in range(20):
            got = mm.get_tmdb_record("abc123")
            self.assertEqual(got["title"], "Peli Uno")
            self.assertIsNone(mm.get_tmdb_record("missing-key"))
        self.assertEqual(self._read_count, 1)

    def test_get_returns_a_copy(self) -> None:
        self._write_cache({"abc123": _record("Peli Uno")})
        got = mm.get_tmdb_record("abc123")
        got["title"] = "MUTADO"
        self.assertEqual(mm.get_tmdb_record("abc123")["title"], "Peli Uno")
        self.assertEqual(self._read_count, 1)

    def test_snapshot_single_load_and_copies(self) -> None:
        """La foto para recorridos masivos carga una vez y devuelve
        copias: mutarla no afecta a la caché compartida."""
        self._write_cache({"abc123": _record("Peli Uno"), "def456": _record("Otra")})
        snap = mm._tmdb_cache_snapshot()
        self.assertEqual(snap["abc123"]["title"], "Peli Uno")
        self.assertEqual(snap["def456"]["title"], "Otra")
        self.assertIsNone(snap.get("missing-key"))
        snap["abc123"]["title"] = "MUTADO"
        snap["nuevo"] = _record("X")
        self.assertEqual(mm.get_tmdb_record("abc123")["title"], "Peli Uno")
        self.assertIsNone(mm.get_tmdb_record("nuevo"))
        # Una sola lectura de disco para foto + consultas posteriores.
        self.assertEqual(self._read_count, 1)
        snap2 = mm._tmdb_cache_snapshot()
        self.assertEqual(snap2["abc123"]["title"], "Peli Uno")
        self.assertEqual(self._read_count, 1)

    # -- 4. save visible immediately ----------------------------------
    def test_save_reflected_immediately(self) -> None:
        self._write_cache({"abc123": _record("Peli Uno")})
        self.assertIsNotNone(mm.get_tmdb_record("abc123"))
        mm.save_tmdb_record("nuevo99", _record("Peli Nueva", 2021))
        got = mm.get_tmdb_record("nuevo99")
        self.assertIsNotNone(got)
        self.assertEqual(got["title"], "Peli Nueva")
        self.assertIn("updated_at", got)
        # No restart needed and the file itself holds the new record.
        on_disk = json.loads(self.cache_file.read_text(encoding="utf-8"))
        self.assertEqual(on_disk["nuevo99"]["title"], "Peli Nueva")

    def test_save_overwrites_existing(self) -> None:
        self._write_cache({"abc123": _record("Viejo")})
        self.assertEqual(mm.get_tmdb_record("abc123")["title"], "Viejo")
        mm.save_tmdb_record("abc123", _record("Nuevo"))
        self.assertEqual(mm.get_tmdb_record("abc123")["title"], "Nuevo")

    def test_save_ignores_bad_input(self) -> None:
        self._write_cache({})
        mm.save_tmdb_record("", _record("X"))
        mm.save_tmdb_record("k", "no-un-dict")  # type: ignore[arg-type]
        self.assertIsNone(mm.get_tmdb_record("k"))
        self.assertEqual(self._read_count, 1)

    # -- 5. external invalidation -------------------------------------
    def test_external_change_triggers_reload(self) -> None:
        self._write_cache({"abc123": _record("Antes")})
        self.assertEqual(mm.get_tmdb_record("abc123")["title"], "Antes")
        before = self._read_count
        self._write_cache({"abc123": _record("Despues"), "otro1": _record("Otro")})
        self.assertEqual(mm.get_tmdb_record("abc123")["title"], "Despues")
        self.assertEqual(mm.get_tmdb_record("otro1")["title"], "Otro")
        self.assertGreater(self._read_count, before)

    def test_deleted_file_falls_back_to_empty(self) -> None:
        self._write_cache({"abc123": _record("Peli Uno")})
        self.assertIsNotNone(mm.get_tmdb_record("abc123"))
        self.cache_file.unlink()
        self.assertIsNone(mm.get_tmdb_record("abc123"))

    # -- 6-8. missing / empty / corrupt -------------------------------
    def test_missing_file(self) -> None:
        self.assertFalse(self.cache_file.exists())
        self.assertIsNone(mm.get_tmdb_record("cualquiera"))
        mm.save_tmdb_record("k1", _record("Creada"))
        self.assertEqual(mm.get_tmdb_record("k1")["title"], "Creada")

    def test_empty_file(self) -> None:
        self.cache_file.write_text("", encoding="utf-8")
        self.assertIsNone(mm.get_tmdb_record("cualquiera"))

    def test_corrupt_file(self) -> None:
        self.cache_file.write_text("{no es json...", encoding="utf-8")
        self.assertIsNone(mm.get_tmdb_record("cualquiera"))

    def test_non_dict_json(self) -> None:
        self.cache_file.write_text("[1, 2, 3]", encoding="utf-8")
        self.assertIsNone(mm.get_tmdb_record("cualquiera"))

    # -- 9. failed write ----------------------------------------------
    def test_failed_write_keeps_previous_data(self) -> None:
        self._write_cache({"abc123": _record("Peli Uno")})
        self.assertIsNotNone(mm.get_tmdb_record("abc123"))
        on_disk_before = self.cache_file.read_text(encoding="utf-8")
        with mock.patch("tempfile.mkstemp", side_effect=OSError("disco lleno")):
            mm.save_tmdb_record("nuevo99", _record("Peli Nueva"))
        # No exception, old data intact both in memory and on disk.
        self.assertEqual(mm.get_tmdb_record("abc123")["title"], "Peli Uno")
        self.assertIsNone(mm.get_tmdb_record("nuevo99"))
        self.assertEqual(self.cache_file.read_text(encoding="utf-8"), on_disk_before)

    def test_unserializable_record_keeps_previous_data(self) -> None:
        self._write_cache({"abc123": _record("Peli Uno")})
        mm.save_tmdb_record("k", {"bad": object()})
        self.assertIsNone(mm.get_tmdb_record("k"))
        self.assertEqual(mm.get_tmdb_record("abc123")["title"], "Peli Uno")

    # -- 10. concurrent access ----------------------------------------
    def test_concurrent_get_and_save(self) -> None:
        self._write_cache({f"key{i:03d}": _record(f"Peli {i}") for i in range(20)})
        errors: list = []

        def _reader() -> None:
            try:
                for _ in range(100):
                    mm.get_tmdb_record("key007")
            except Exception as exc:  # pragma: no cover
                errors.append(exc)

        def _writer(n: int) -> None:
            try:
                for i in range(25):
                    mm.save_tmdb_record(f"w{n}-{i}", _record(f"Escrita {n}-{i}"))
            except Exception as exc:  # pragma: no cover
                errors.append(exc)

        threads = [threading.Thread(target=_reader) for _ in range(4)]
        threads += [threading.Thread(target=_writer, args=(n,)) for n in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=120)
        self.assertEqual(errors, [])
        self.assertEqual(mm.get_tmdb_record("key007")["title"], "Peli 7")
        self.assertEqual(mm.get_tmdb_record("w2-10")["title"], "Escrita 2-10")

    # -- 11-12. scans -------------------------------------------------
    def _make_library(self, movies: int = 30, shows: int = 3, episodes: int = 20):
        lib = self.root / "lib"
        movies_dir = lib / "movies"
        series_dir = lib / "series"
        movies_dir.mkdir(parents=True)
        for i in range(movies):
            (movies_dir / f"Pelicula Ficticia {i:02d} (2020) [Bluray 1080p].mkv").touch()
        for s in range(1, shows + 1):
            season = series_dir / f"Serie Ficticia {s}" / f"temp{s}"
            season.mkdir(parents=True)
            for e in range(1, episodes + 1):
                (season / f"Serie.Ficticia.{s}x{e:02d}.Episodio.mkv").touch()
        return movies_dir, series_dir

    def test_movie_scan_reads_cache_once(self) -> None:
        movies_dir, _ = self._make_library()
        self._write_cache({"abc123": _record("Peli Uno")})
        mm._clear_tmdb_memory_cache()
        self._read_count = 0
        manager = MediaManager(history_path=self.root / "h.json")
        found, _ = manager.scan_folder(movies_dir, kind="movie")
        self.assertEqual(len(found), 30)
        self.assertEqual(self._read_count, 1)

    def test_series_scan_reads_cache_once(self) -> None:
        _, series_dir = self._make_library()
        self._write_cache({"abc123": _record("Peli Uno")})
        mm._clear_tmdb_memory_cache()
        self._read_count = 0
        manager = MediaManager(history_path=self.root / "h.json")
        _, series = manager.scan_folder(series_dir, kind="series")
        self.assertEqual(len(series), 3 * 20)
        self.assertEqual(self._read_count, 1)

    # -- 13. history ---------------------------------------------------
    def test_history_load_reads_cache_once(self) -> None:
        movies_dir, _ = self._make_library(movies=10, shows=0, episodes=0)
        videos = sorted(movies_dir.glob("*.mkv"))
        items = [
            {
                "path": str(videos[i]),
                "title": f"Peli {i}",
                "kind": "movie",
                "progress_ms": 1000,
                "duration_ms": 5000,
                "watched_at": "2026-01-01T00:00:00+00:00",
            }
            for i in range(10)
        ]
        (self.root / "h.json").write_text(
            json.dumps({"version": 1, "updated_at": "x", "items": items}) + "\n",
            encoding="utf-8",
        )
        self._write_cache({"abc123": _record("Peli Uno")})
        mm._clear_tmdb_memory_cache()
        self._read_count = 0
        manager = MediaManager(history_path=self.root / "h.json")
        history = manager.get_history(limit=200)
        self.assertEqual(len(history), 10)
        self.assertEqual(self._read_count, 1)


if __name__ == "__main__":
    unittest.main()
