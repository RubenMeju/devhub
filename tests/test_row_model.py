"""Tests del modelo puro de filas y héroe (Fase 1 Ocio Home). Sin Qt ni E/S."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.row_model import (
    build_rows,
    has_image,
    norm_title,
    select_hero,
    valid_rating,
    watched_ts,
)


def _poster(tmp: str, name: str) -> str:
    path = os.path.join(tmp, name)
    Path(path).write_bytes(b"\x00")
    return path


def _movie(i: int, tmp: str = "", **kw) -> dict:
    item = {
        "id": f"m{i:03d}",
        "title": f"Title {i:03d}",
        "kind": "movie",
        "poster": _poster(tmp, f"m{i:03d}.jpg") if tmp else None,
        "year": 2000 + (i % 20),
        "genres": ["Acción"] if i % 2 == 0 else ["Drama"],
        "rating": 6.0 + (i % 30) / 10.0,
        "progress_ms": None,
        "duration_ms": 3600000,
        "watched_at": None,
    }
    item.update(kw)
    return item


def _show(i: int, tmp: str = "", **kw) -> dict:
    show = {
        "id": f"show:{i:03d}",
        "title": f"Show {i:03d}",
        "kind": "series",
        "poster": _poster(tmp, f"s{i:03d}.jpg") if tmp else None,
        "year": 2010 + (i % 10),
        "genres": ["Comedia"],
        "rating": 7.0,
        "seasons": {1: []},
    }
    show.update(kw)
    return show


def _ep(path: str, season: int, ep: int, **kw) -> dict:
    d = {
        "path": path,
        "season": season,
        "episode": ep,
        "progress_ms": None,
        "duration_ms": 1800000,
        "watched_at": None,
    }
    d.update(kw)
    return d


class WatchedTsTests(unittest.TestCase):
    def test_missing_is_minus_inf(self) -> None:
        self.assertEqual(watched_ts(None), float("-inf"))
        self.assertEqual(watched_ts(""), float("-inf"))
        self.assertEqual(watched_ts("no-fecha"), float("-inf"))

    def test_iso_and_epoch(self) -> None:
        self.assertGreater(watched_ts("2026-11-20T11:54:53+00:00"), 0)
        self.assertEqual(watched_ts(1700000000), 1700000000.0)

    def test_valid_rating(self) -> None:
        self.assertIsNone(valid_rating(None))
        self.assertIsNone(valid_rating(float("nan")))
        self.assertIsNone(valid_rating("alta"))
        self.assertIsNone(valid_rating(True))
        self.assertEqual(valid_rating(7.5), 7.5)

    def test_norm_title_never_fails(self) -> None:
        self.assertEqual(norm_title(None), "")
        self.assertEqual(norm_title("  Avatar "), "avatar")


class BuildRowsTests(unittest.TestCase):
    def test_no_empty_rows(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rows = build_rows([], [], [])
            self.assertEqual(rows, [])
            rows = build_rows([_movie(1)], [], [])
            ids = [r.row_id for r in rows]
            self.assertEqual(ids, ["movies"])
            for row in rows:
                self.assertGreater(len(row.items), 0)

    def test_no_genre_decade_or_recent_rows(self) -> None:
        # Inicio sencillo: ni géneros, ni décadas, ni vistos recientemente.
        with tempfile.TemporaryDirectory() as tmp:
            item = _movie(1, tmp)
            rows = build_rows([item], [_show(1, tmp)], [])
            ids = [r.row_id for r in rows]
            self.assertFalse(any(i.startswith("genre:") for i in ids))
            self.assertFalse(any(i.startswith("decade:") for i in ids))
            self.assertNotIn("recent", ids)
            self.assertEqual(ids, ["movies", "series"])

    def test_continue_first(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            prog = _movie(1, tmp, progress_ms=60000, duration_ms=3600000,
                           watched_at="2026-11-19T10:00:00+00:00")
            plain = _movie(2, tmp)
            rows = build_rows([prog, plain], [], [])
            by_id = {r.row_id: r for r in rows}
            self.assertEqual([r.row_id for r in rows][0], "continue")
            self.assertEqual([m["id"] for m in by_id["continue"].items], ["m001"])

    def test_history_third_arg_ignored(self) -> None:
        # Compatibilidad: un tercer argumento con registros de historial
        # antiguos no genera ninguna fila "recent".
        with tempfile.TemporaryDirectory() as tmp:
            plain = _movie(2, tmp)
            hist = [{"path": "/tmp/x.mkv", "title": "Visto", "kind": "movie",
                     "watched_at": "2026-11-20T10:00:00+00:00", "poster": None}]
            rows = build_rows([plain], [], hist)
            by_id = {r.row_id: r for r in rows}
            self.assertNotIn("recent", by_id)
            self.assertNotIn("continue", by_id)
            self.assertIn("movies", by_id)

    def test_novedades_row_and_order(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            nov1 = {"id": "tmdb-1", "title": "Estreno A", "kind": "movie",
                    "year": 2026, "rating": 7.5, "poster": None,
                    "release_date": "2026-11-20", "external": True}
            nov2 = {"id": "tmdb-2", "title": "Estreno B", "kind": "movie",
                    "year": 2026, "rating": 8.0, "poster": None,
                    "release_date": "2026-11-27", "external": True}
            prog = _movie(1, tmp, progress_ms=60000, duration_ms=3600000,
                           watched_at="2026-11-19T10:00:00+00:00")
            rows = build_rows([prog, _movie(2, tmp)], [_show(1, tmp)],
                              [nov1, nov2])
            ids = [r.row_id for r in rows]
            self.assertEqual(ids, ["continue", "novedades", "movies", "series"])
            by_id = {r.row_id: r for r in rows}
            # Ordenadas por fecha de estreno descendente.
            self.assertEqual([n["id"] for n in by_id["novedades"].items],
                             ["tmdb-2", "tmdb-1"])

    def test_continue_and_novedades_limits(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            movies = [_movie(i, tmp, progress_ms=60000, duration_ms=3600000,
                             watched_at="2026-11-19T10:00:00+00:00")
                      for i in range(1, 15)]
            novs = [{"id": f"tmdb-{i}", "title": f"E {i}", "kind": "movie",
                     "poster": None, "release_date": f"2026-11-{i:02d}",
                     "external": True} for i in range(1, 21)]
            rows = build_rows(movies, [], novs, max_continue=10,
                              max_novedades=15)
            by_id = {r.row_id: r for r in rows}
            self.assertEqual(len(by_id["continue"].items), 10)
            self.assertEqual(len(by_id["novedades"].items), 15)

    def test_series_show_in_continue(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            show = _show(1, tmp, seasons={1: [
                _ep("/tmp/s1e1.mkv", 1, 1, progress_ms=5000, duration_ms=1800000,
                    watched_at="2026-11-20T09:00:00+00:00")]})
            rows = build_rows([], [show], [])
            by_id = {r.row_id: r for r in rows}
            self.assertEqual(len(by_id["continue"].items), 1)


class SelectHeroTests(unittest.TestCase):
    def test_no_images_returns_none(self) -> None:
        rows_m = [_movie(1), _movie(2)]
        self.assertIsNone(select_hero(rows_m, []))

    def test_priority_in_progress_over_rating(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rated = _movie(1, tmp, rating=9.9,
                           watched_at="2026-11-20T10:00:00+00:00")
            prog = _movie(2, tmp, rating=5.0, progress_ms=60000,
                           duration_ms=3600000,
                           watched_at="2026-11-18T10:00:00+00:00")
            self.assertEqual(select_hero([rated, prog], [])["id"], "m002")

    def test_recent_over_rating(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rated = _movie(1, tmp, rating=9.9)
            seen = _movie(2, tmp, rating=5.0,
                          progress_ms=3600000, duration_ms=3600000,
                          watched_at="2026-11-20T10:00:00+00:00")
            self.assertEqual(select_hero([rated, seen], [])["id"], "m002")

    def test_rating_level(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            low = _movie(1, tmp, rating=6.0)
            high = _movie(2, tmp, rating=8.5)
            self.assertEqual(select_hero([low, high], [])["id"], "m002")

    def test_ties_by_item_id_and_order_stable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            a = _movie(1, tmp, rating=7.0, watched_at="2026-11-20T10:00:00+00:00")
            b = _movie(2, tmp, rating=7.0, watched_at="2026-11-20T10:00:00+00:00")
            a["id"], b["id"] = "zzz", "aaa"
            # Mismo conjunto en distinto orden → mismo héroe (item_id menor).
            self.assertEqual(select_hero([a, b], [])["id"], "aaa")
            self.assertEqual(select_hero([b, a], [])["id"], "aaa")

    def test_title_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            b = _movie(1, tmp, title="Zulu")
            a = _movie(2, tmp, title="Alfa")
            self.assertEqual(select_hero([b, a], [])["id"], "m002")

    def test_show_hero(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            movie = _movie(1, tmp, rating=9.0)
            show = _show(1, tmp, seasons={1: [
                _ep("/tmp/e.mkv", 1, 1, progress_ms=1000, duration_ms=1800000,
                    watched_at="2026-11-20T12:00:00+00:00")]})
            self.assertEqual(select_hero([movie], [show])["id"], "show:001")

    def test_history_record_without_poster_never_wins_over_imaged(self) -> None:
        # Sin imagen no es candidato aunque tenga mejor valoración.
        with tempfile.TemporaryDirectory() as tmp:
            ghost = _movie(1, rating=10.0)
            real = _movie(2, tmp, rating=5.0)
            self.assertFalse(has_image(ghost))
            self.assertEqual(select_hero([ghost, real], [])["id"], "m002")


if __name__ == "__main__":
    unittest.main()
