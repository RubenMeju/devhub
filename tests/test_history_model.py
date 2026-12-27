"""Tests del modelo puro del Historial (rediseño): agrupación, filtros,
orden, paginación, fechas relativas y lote de MediaManager.

Sin Qt salvo ``MediaManager`` (que ya lo usa el resto de la suite);
datos ficticios, sin E/S fuera de un temporal.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.history_progress import (  # noqa: E402
    build_history_entries,
    entry_percent,
    filter_history_entries,
    format_relative_date,
    format_duration_ms,
    movie_progress,
    paginate_history_entries,
    remaining_text,
    sort_history_entries,
)
from core.media_manager import MediaManager  # noqa: E402


def _display(
    path,
    title,
    kind="movie",
    progress=0,
    duration=None,
    when="2026-12-20T20:00:00+00:00",
    *,
    season=None,
    episode=None,
    ep_title=None,
    next_item=None,
    tracking_state=None,
    file_exists=True,
    year=2024,
):
    series = None
    if kind == "series":
        series = {
            "season": season,
            "episode": episode,
            "episode_title": ep_title,
            "line": f"Temporada {season} · Episodio {episode}" if season else "",
            "tracking": {"state": tracking_state or "desconocido", "label": ""},
            "next_text": "Siguiente: Temporada 1 · Episodio 2" if next_item else None,
        }
    return {
        "item": {
            "path": path,
            "title": title,
            "kind": kind,
            "progress_ms": progress,
            "duration_ms": duration,
            "watched_at": when,
            "year": year,
        },
        "title": title,
        "kind": kind,
        "year": year,
        "date_text": "",
        "poster": None,
        "file_exists": file_exists,
        "progress": movie_progress(progress, duration, when),
        "series": series,
        "next_item": next_item,
    }


def _series_eps():
    return [
        _display(
            "/s/a.mkv", "Aida", "series", 3600000, 3600000,
            "2026-12-19T20:00:00+00:00", season=1, episode=1, ep_title="Piloto",
            next_item={"path": "/s/b.mkv", "title": "Aida", "kind": "series"},
            tracking_state="en_curso",
        ),
        _display(
            "/s/b.mkv", "Aida", "series", 900000, 3600000,
            "2026-12-20T20:00:00+00:00", season=1, episode=2, ep_title="Algo",
            tracking_state="en_curso",
        ),
    ]


class GroupingTests(unittest.TestCase):
    def test_series_grouped_one_entry(self) -> None:
        entries = build_history_entries(_series_eps())
        self.assertEqual(len(entries), 1)
        entry = entries[0]
        self.assertEqual(entry["kind"], "series")
        self.assertEqual(entry["episode_count"], 2)
        self.assertEqual(entry["watched_episode_count"], 2)
        self.assertEqual(entry["state_key"], "en_progreso")
        self.assertEqual(entry["primary_text"], "▶ Continuar viendo")
        self.assertEqual(entry["primary_item"]["path"], "/s/b.mkv")
        self.assertEqual(entry_percent(entry), 25)

    def test_series_resume_beats_newer_seen_episode(self) -> None:
        eps = _series_eps()
        # ep3 visto más reciente, ep2 a medias: manda reanudar ep2.
        eps.append(
            _display(
                "/s/c.mkv", "Aida", "series", 3600000, 3600000,
                "2026-12-21T20:00:00+00:00", season=1, episode=3,
                tracking_state="al_dia",
            )
        )
        entry = build_history_entries(eps)[0]
        self.assertEqual(entry["primary_action"], "continue")
        self.assertEqual(entry["primary_item"]["path"], "/s/b.mkv")

    def test_series_next_when_last_seen(self) -> None:
        eps = [
            _display(
                "/s/a.mkv", "Aida", "series", 3600000, 3600000,
                "2026-12-19T20:00:00+00:00", season=1, episode=1,
                next_item={"path": "/s/b.mkv", "title": "Aida", "kind": "series"},
                tracking_state="en_curso",
            )
        ]
        entry = build_history_entries(eps)[0]
        self.assertEqual(entry["primary_action"], "next")
        self.assertTrue(entry["primary_text"].startswith("▶ Siguiente"))
        self.assertEqual(entry["state_key"], "en_curso")

    def test_series_alias_es_en_grouped(self) -> None:
        eps = [
            _display("/s/1.mkv", "Hijos de la anarquía", "series", 100, 1000,
                     "2026-12-19T20:00:00+00:00", season=1, episode=1),
            _display("/s/2.mkv", "Sons of Anarchy", "series", 200, 1000,
                     "2026-12-20T20:00:00+00:00", season=1, episode=2),
        ]
        entries = build_history_entries(eps)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["episode_count"], 2)

    def test_movies_not_grouped_same_title(self) -> None:
        eps = [
            _display("/m/1.mkv", "Avatar", when="2026-12-19T20:00:00+00:00"),
            _display("/m/2.mkv", "Avatar", when="2026-12-20T20:00:00+00:00"),
        ]
        self.assertEqual(len(build_history_entries(eps)), 2)

    def test_movie_seen_primary_is_rewatch(self) -> None:
        entry = build_history_entries(
            [_display("/m/x.mkv", "X", progress=100000, duration=100000)]
        )[0]
        self.assertEqual(entry["primary_text"], "▶ Ver de nuevo")
        self.assertEqual(entry["state_key"], "vista")

    def test_empty_and_garbage(self) -> None:
        self.assertEqual(build_history_entries(None), [])
        self.assertEqual(build_history_entries([]), [])
        self.assertEqual(build_history_entries([None, "x"]), [])


class FilterSortPageTests(unittest.TestCase):
    def setUp(self) -> None:
        self.entries = build_history_entries(
            _series_eps()
            + [
                _display("/m/x.mkv", "Película Éxodo", progress=50000,
                         duration=100000, when="2026-12-18T20:00:00+00:00"),
                _display("/m/y.mkv", "Ánima", progress=100000, duration=100000,
                         when="2026-12-17T20:00:00+00:00"),
            ]
        )

    def test_kind_filter(self) -> None:
        self.assertEqual(len(filter_history_entries(self.entries, kind="series")), 1)
        self.assertEqual(len(filter_history_entries(self.entries, kind="movie")), 2)
        self.assertEqual(len(filter_history_entries(self.entries, kind="music")), 0)

    def test_state_filter(self) -> None:
        # En curso: la serie y la película al 50 %; vista: solo Ánima.
        self.assertEqual(len(filter_history_entries(self.entries, state="continue")), 2)
        self.assertEqual(len(filter_history_entries(self.entries, state="seen")), 1)
        self.assertEqual(len(filter_history_entries(self.entries, state="unfinished")), 2)

    def test_text_accent_insensitive(self) -> None:
        self.assertEqual(len(filter_history_entries(self.entries, text="pelicula exodo")), 1)
        self.assertEqual(len(filter_history_entries(self.entries, text="ANIMA")), 1)
        self.assertEqual(len(filter_history_entries(self.entries, text="aida")), 1)
        self.assertEqual(len(filter_history_entries(self.entries, text="piloto")), 1)

    def test_sort_modes(self) -> None:
        by_title = sort_history_entries(self.entries, "title")
        self.assertEqual(by_title[0]["title"], "Aida")
        by_recent = sort_history_entries(self.entries, "recent")
        self.assertEqual(by_recent[0]["title"], "Aida")
        by_progress = sort_history_entries(self.entries, "progress")
        self.assertEqual(by_progress[0]["title"], "Ánima")

    def test_pagination_boundaries(self) -> None:
        self.assertEqual(paginate_history_entries([], 1, 50), ([], 1, 1))
        many = [{"title": f"T{i:03d}", "watched_at": "2026-01-01T00:00:00+00:00"} for i in range(120)]
        items, page, pages = paginate_history_entries(many, 2, 50)
        self.assertEqual((len(items), page, pages), (50, 2, 3))
        items, page, pages = paginate_history_entries(many, 99, 50)
        self.assertEqual((len(items), page, pages), (20, 3, 3))
        items, page, pages = paginate_history_entries(many, 0, 50)
        self.assertEqual(page, 1)


class DateAndRemainingTests(unittest.TestCase):
    def test_relative_dates(self) -> None:
        now = datetime(2026, 12, 20, 22, 0, tzinfo=timezone.utc).astimezone()
        # Construidos en hora local del proceso para no depender del TZ.
        from datetime import timedelta

        self.assertTrue(format_relative_date(now.isoformat(), now).startswith("Hoy"))
        self.assertTrue(
            format_relative_date((now - timedelta(days=1)).isoformat(), now).startswith("Ayer")
        )
        self.assertEqual(
            format_relative_date((now - timedelta(days=3)).isoformat(), now),
            "hace 3 días",
        )
        self.assertEqual(format_relative_date("basura", now), "—")
        self.assertEqual(format_relative_date(None, now), "—")

    def test_duration_and_remaining(self) -> None:
        self.assertEqual(format_duration_ms(45 * 60000), "45 min")
        self.assertEqual(format_duration_ms(102 * 60000), "1 h 42 min")
        self.assertEqual(format_duration_ms(None), "")
        self.assertEqual(remaining_text(45 * 60000, 102 * 60000), "Quedan 57 min")
        self.assertEqual(remaining_text(102 * 60000, 102 * 60000), "")
        self.assertEqual(remaining_text(None, 102 * 60000), "")


class MediaManagerBatchTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.mgr = MediaManager(history_path=str(Path(self._tmp.name) / "h.json"))
        self.addCleanup(self.mgr.shutdown_saves)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_delete_entries_batch(self) -> None:
        for i in range(3):
            self.mgr.mark_watched(f"/m/{i}.mkv", f"T{i}", "movie", progress_ms=1000)
        removed = self.mgr.delete_history_entries(["/m/0.mkv", "/m/2.mkv", "/nope.mkv"])
        self.assertEqual(removed, 2)
        remaining = self.mgr.get_history(limit=10)
        self.assertEqual([r["path"] for r in remaining], ["/m/1.mkv"])

    def test_restore_preserves_snapshot(self) -> None:
        self.mgr.mark_watched(
            "/m/x.mkv", "X", "movie", progress_ms=5000, duration_ms=10000,
            watched_at="2026-01-02T03:04:05+00:00",
        )
        snapshot = [dict(r) for r in self.mgr.get_history(limit=10)]
        self.mgr.delete_history_entries(["/m/x.mkv"])
        self.assertEqual(self.mgr.get_history(limit=10), [])
        applied = self.mgr.restore_history_entries(snapshot)
        self.assertEqual(applied, 1)
        restored = self.mgr.get_history(limit=10)
        self.assertEqual(restored[0]["watched_at"], "2026-01-02T03:04:05+00:00")
        self.assertEqual(restored[0]["progress_ms"], 5000)
        self.assertEqual(restored[0]["duration_ms"], 10000)

    def test_batch_empty_is_noop(self) -> None:
        self.assertEqual(self.mgr.delete_history_entries([]), 0)
        self.assertEqual(self.mgr.restore_history_entries([]), 0)
        self.assertEqual(self.mgr.restore_history_entries([{"sin": "path"}]), 0)

    # S1 (auditoría 2026-12): slice antes del overlay + ids cacheados.

    def test_get_history_limit_returns_newest(self) -> None:
        for i, day in enumerate(("01", "03", "02")):
            self.mgr.mark_watched(
                f"/m/{i}.mkv", f"T{i}", "movie",
                watched_at=f"2026-01-{day}T10:00:00+00:00",
            )
        newest = self.mgr.get_history(limit=2)
        self.assertEqual([r["path"] for r in newest], ["/m/1.mkv", "/m/2.mkv"])

    def test_get_history_overlay_applies_within_slice(self) -> None:
        from unittest import mock as _mock

        import core.media_manager as mm

        for i, day in enumerate(("01", "02")):
            self.mgr.mark_watched(
                f"/m/{i}.mkv", f"Local{i}", "movie",
                watched_at=f"2026-02-{day}T10:00:00+00:00",
            )
        official = {
            mm._stable_id(Path("/m/1.mkv")): {"title": "Oficial", "year": 1999}
        }
        with _mock.patch.object(
            mm, "_tmdb_cache_snapshot", return_value=official):
            top = self.mgr.get_history(limit=1)
        self.assertEqual(top[0]["title"], "Oficial")
        self.assertEqual(top[0]["year"], 1999)

    def test_history_paths_cheap_and_limited(self) -> None:
        for i, day in enumerate(("01", "03", "02")):
            self.mgr.mark_watched(
                f"/m/{i}.mkv", f"T{i}", "movie",
                watched_at=f"2026-03-{day}T10:00:00+00:00",
            )
        self.assertEqual(
            self.mgr.history_paths(limit=2), {"/m/1.mkv", "/m/2.mkv"})
        self.assertEqual(
            self.mgr.history_paths(limit=10),
            {"/m/0.mkv", "/m/1.mkv", "/m/2.mkv"},
        )

    # S2 (auditoría 2026-12): cola de guardados en segundo plano.

    def test_queue_applies_in_order_last_wins(self) -> None:
        # Sin coalescing (S2): dos guardados de la misma ruta se
        # aplican en orden; el último reflejado es el que queda.
        self.mgr.queue_mark_watched(
            "/m/a.mkv", "A", "movie", progress_ms=1000, duration_ms=9000)
        self.mgr.queue_mark_watched(
            "/m/a.mkv", "A", "movie", progress_ms=2000, duration_ms=9000)
        self.mgr.queue_mark_watched(
            "/m/b.mkv", "B", "movie", progress_ms=10, duration_ms=100)
        self.assertTrue(self.mgr.flush_pending_saves(timeout_s=5))
        by_path = {r["path"]: r for r in self.mgr.get_history(limit=10)}
        self.assertEqual(by_path["/m/a.mkv"]["progress_ms"], 2000)
        self.assertEqual(by_path["/m/b.mkv"]["progress_ms"], 10)

    def test_queue_vacuous_save_preserves_existing_progress(self) -> None:
        self.mgr.mark_watched(
            "/m/a.mkv", "A", "movie", progress_ms=5000, duration_ms=9000)
        self.mgr.queue_mark_watched(
            "/m/a.mkv", "A", "movie", progress_ms=0, duration_ms=None)
        self.assertTrue(self.mgr.flush_pending_saves(timeout_s=5))
        rec = self.mgr.get_history(limit=10)[0]
        self.assertEqual(rec["progress_ms"], 5000)
        self.assertEqual(rec["duration_ms"], 9000)

    def test_queue_seed_then_vacuous_preserves_progress(self) -> None:
        # Regresión S2: seed encolado SIN drenar + vacuo encolado no
        # debe degradar (el worker aplica en orden, no fusiona).
        self.mgr.queue_mark_watched(
            "/m/a.mkv", "A", "movie", progress_ms=120000, duration_ms=300000)
        self.mgr.queue_mark_watched(
            "/m/a.mkv", "A", "movie", progress_ms=0, duration_ms=None)
        self.assertTrue(self.mgr.flush_pending_saves(timeout_s=5))
        rec = self.mgr.get_history(limit=10)[0]
        self.assertEqual(rec["progress_ms"], 120000)
        self.assertEqual(rec["duration_ms"], 300000)

    def test_delete_flushes_queue_first(self) -> None:
        self.mgr.queue_mark_watched(
            "/m/a.mkv", "A", "movie", progress_ms=100, duration_ms=900)
        self.assertTrue(self.mgr.delete_history_entry("/m/a.mkv"))
        self.assertEqual(self.mgr.get_history(limit=10), [])

    def test_shutdown_applies_pending_and_queue_restarts(self) -> None:
        self.mgr.queue_mark_watched(
            "/m/a.mkv", "A", "movie", progress_ms=42, duration_ms=100)
        self.mgr.shutdown_saves(timeout_s=5)
        self.assertEqual(
            self.mgr.get_history(limit=10)[0]["progress_ms"], 42)
        # Tras shutdown, la cola puede volver a arrancar el worker.
        self.mgr.queue_mark_watched(
            "/m/a.mkv", "A", "movie", progress_ms=43, duration_ms=100)
        self.assertTrue(self.mgr.flush_pending_saves(timeout_s=5))
        self.assertEqual(
            self.mgr.get_history(limit=10)[0]["progress_ms"], 43)

    def test_flush_without_saves_is_true(self) -> None:
        self.assertTrue(self.mgr.flush_pending_saves(timeout_s=1))

    def test_queue_retries_transient_failure(self) -> None:
        # Un fallo transitorio de E/S no debe perder el lote: el
        # worker reintenta antes de rendirse (antes se descartaba).
        from unittest import mock as _mock

        real_apply = self.mgr._apply_mark_records
        attempts = {"n": 0}

        def flaky(records):
            attempts["n"] += 1
            if attempts["n"] < 3:
                raise OSError("usb parpadeó")
            return real_apply(records)

        self.mgr.queue_mark_watched(
            "/m/a.mkv", "A", "movie", progress_ms=777, duration_ms=9000)
        with _mock.patch.object(self.mgr, "_apply_mark_records", flaky):
            self.assertTrue(self.mgr.flush_pending_saves(timeout_s=10))
        self.assertGreaterEqual(attempts["n"], 3)
        rec = self.mgr.get_history(limit=10)[0]
        self.assertEqual(rec["progress_ms"], 777)

    def test_queue_requeues_batch_when_apply_keeps_failing(self) -> None:
        # Si el disco sigue caído tras los reintentos, el lote vuelve
        # a la cola (no se pierde) y se aplica al recuperarse el disco.
        from unittest import mock as _mock

        def broken(records):
            raise OSError("disco caído")

        self.mgr.queue_mark_watched(
            "/m/a.mkv", "A", "movie", progress_ms=555, duration_ms=9000)
        with _mock.patch.object(self.mgr, "_apply_mark_records", broken):
            # Con el disco caído el flush vence sin aplicar (no hay
            # espera de 10 s bloqueando al llamante en este camino).
            self.assertFalse(self.mgr.flush_pending_saves(timeout_s=0.5))
        # El disco "vuelve": el lote reencolado se aplica solo.
        self.assertTrue(self.mgr.flush_pending_saves(timeout_s=15))
        rec = self.mgr.get_history(limit=10)[0]
        self.assertEqual(rec["progress_ms"], 555)

    def test_stable_id_cached_and_consistent(self) -> None:
        import core.media_manager as mm

        mm._stable_id_str.cache_clear()
        first = mm._stable_id(Path("/media/../media/Peli.mkv"))
        second = mm._stable_id(Path("/media/../media/Peli.mkv"))
        self.assertEqual(first, second)
        self.assertEqual(first, mm._stable_id_str("/media/../media/Peli.mkv"))
        self.assertNotEqual(first, mm._stable_id(Path("/media/Otra.mkv")))
        self.assertGreaterEqual(mm._stable_id_str.cache_info().hits, 1)


if __name__ == "__main__":
    unittest.main()
