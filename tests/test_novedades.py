"""Tests de Novedades (estrenos TMDB) sin red real."""

from __future__ import annotations

import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.tmdb_client import TMDBClient
from core.tmdb_novedades import (
    is_cache_fresh,
    load_cached_novedades,
    refresh_novedades,
)


def _entry(tmdb_id: int, title: str, release: str, rating: float = 7.0):
    return {
        "id": tmdb_id,
        "title": title,
        "release_date": release,
        "vote_average": rating,
        "overview": f"Sinopsis de {title}",
        "poster_path": "/poster.jpg",
        "backdrop_path": None,
        "genre_ids": [28],
    }


class FakeClient:
    """Doble de TMDBClient sin red (páginas fijas de cartelera)."""

    def __init__(self, now_pages=None, upcoming_pages=None):
        self._now = now_pages or []
        self._up = upcoming_pages or []
        self.video_calls: list[int] = []

    def get_now_playing(self, page: int = 1, region: str = "ES"):
        return list(self._now[page - 1]) if 0 < page <= len(self._now) else []

    def get_upcoming(self, page: int = 1, region: str = "ES"):
        return list(self._up[page - 1]) if 0 < page <= len(self._up) else []

    def get_movie_videos(self, tmdb_id: int):
        self.video_calls.append(tmdb_id)
        return [{"site": "YouTube", "type": "Trailer", "key": "abc123"}]

    # Igual que TMDBClient.get_now_playing_details pero sobre el doble.
    def get_now_playing_details(self, limit: int = 15, region: str = "ES"):
        real = TMDBClient("x" * 32)
        real.get_now_playing = self.get_now_playing  # type: ignore[method-assign]
        real.get_upcoming = self.get_upcoming  # type: ignore[method-assign]
        items = TMDBClient.get_now_playing_details(real, limit=limit, region=region)
        from core.tmdb_novedades import _resolve_trailers

        return _resolve_trailers(self, items)


class NovedadesClientTests(unittest.TestCase):
    def test_normalizes_dedupes_and_orders(self) -> None:
        dup = _entry(10, "Peli X", "2026-11-20")
        client = FakeClient(
            now_pages=[[dup, _entry(11, "Peli Y", "2026-11-27")]],
            upcoming_pages=[[dict(dup), _entry(12, "Peli Z", "2026-12-05")]],
        )
        items = client.get_now_playing_details(limit=15)
        ids = [it["id"] for it in items]
        # Sin duplicados y ordenados por estreno descendente.
        self.assertEqual(ids, ["tmdb-12", "tmdb-11", "tmdb-10"])
        first = items[0]
        self.assertTrue(first["external"])
        self.assertEqual(first["kind"], "movie")
        self.assertEqual(first["title"], "Peli Z")
        self.assertEqual(first["trailer_url"], "https://www.youtube.com/watch?v=abc123")

    def test_limit_is_honored(self) -> None:
        entries = [_entry(i, f"P {i}", f"2026-11-{i:02d}") for i in range(1, 8)]
        client = FakeClient(now_pages=[entries], upcoming_pages=[[]])
        items = client.get_now_playing_details(limit=3)
        self.assertEqual(len(items), 3)


class NovedadesCacheTests(unittest.TestCase):
    def test_fresh_and_stale(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertFalse(is_cache_fresh(tmp))
            cache = Path(tmp) / "tmdb_novedades.json"
            cache.write_text(json.dumps({"fetched_at": time.time(), "items": []}),
                             encoding="utf-8")
            self.assertTrue(is_cache_fresh(tmp))
            cache.write_text(json.dumps({"fetched_at": time.time() - 13 * 3600,
                                         "items": []}), encoding="utf-8")
            self.assertFalse(is_cache_fresh(tmp))

    def test_refresh_writes_cache_and_serves_offline(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            # Sin poster_path: no hay descarga de red en el test.
            entries = [_entry(1, "P 1", "2026-11-20"),
                       _entry(2, "P 2", "2026-11-21")]
            for e in entries:
                e["poster_path"] = None
            client = FakeClient(now_pages=[entries], upcoming_pages=[[]])
            items, state = refresh_novedades(client, base_dir=tmp)
            self.assertEqual(state, "fresh")
            self.assertEqual(len(items), 2)
            # Sin cliente (bóveda bloqueada) sirve la caché previa.
            cached_items, cached_state = refresh_novedades(None, base_dir=tmp)
            self.assertEqual(cached_state, "cache")
            self.assertEqual(len(cached_items), len(items))

    def test_refresh_failure_without_cache_is_empty(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:

            class Broken:
                def get_now_playing_details(self, limit=15, region="ES"):
                    raise RuntimeError("sin red")

            items, state = refresh_novedades(Broken(), base_dir=tmp)
            self.assertEqual(items, [])
            self.assertEqual(state, "empty")

    def test_load_cached_skips_missing_posters(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            good = Path(tmp) / "keep.jpg"
            good.write_bytes(b"\x00")
            payload = {"fetched_at": time.time(), "items": [
                {"id": "tmdb-1", "title": "A", "poster": str(good)},
                {"id": "tmdb-2", "title": "B", "poster": str(Path(tmp) / "gone.jpg")},
                {"id": "tmdb-3", "title": "C", "poster": None},
            ]}
            (Path(tmp) / "tmdb_novedades.json").write_text(
                json.dumps(payload), encoding="utf-8")
            items = load_cached_novedades(tmp)
            self.assertEqual([i["id"] for i in items], ["tmdb-1", "tmdb-3"])


if __name__ == "__main__":
    unittest.main()
