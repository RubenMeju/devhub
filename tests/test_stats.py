"""Tests Fase B (puros + UI ligera): core/stats.py y sección en Ocio."""

from __future__ import annotations

import os
import sys
import unittest
from datetime import date, timedelta
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.stats import compute_stats  # noqa: E402


def _sess(day: date, seconds: float, **kw) -> dict:
    rec = {
        "v": 1,
        "path": kw.get("path", "/v/a.mp4"),
        "title": kw.get("title", "A"),
        "kind": kw.get("kind", "movie"),
        "show": kw.get("show"),
        "season": kw.get("season"),
        "episode": kw.get("episode"),
        "started_at": f"{day.isoformat()}T10:00:00+01:00",
        "date": day.isoformat(),
        "seconds_played": seconds,
    }
    return rec


class StatsTests(unittest.TestCase):
    def test_empty(self) -> None:
        out = compute_stats([], [], today=date(2026, 3, 10))
        self.assertFalse(out["has_sessions"])
        self.assertEqual(out["total_seconds"], 0)
        self.assertEqual(out["streak_current"], 0)
        self.assertEqual(out["streak_best"], 0)
        self.assertEqual(len(out["buckets_7d"]), 7)
        self.assertEqual(out["episodes_by_show"], [])

    def test_totals_week_month_year(self) -> None:
        today = date(2026, 3, 10)
        sessions = [
            _sess(today, 3600),
            _sess(today - timedelta(days=3), 1800),
            _sess(today - timedelta(days=8), 7200),  # mismo mes, fuera semana
            _sess(date(2026, 1, 5), 3600),  # mismo año, otro mes
        ]
        out = compute_stats(sessions, [], today=today)
        self.assertEqual(out["total_seconds"], 3600 + 1800 + 7200 + 3600)
        self.assertEqual(out["week_seconds"], 3600 + 1800)
        self.assertEqual(out["month_seconds"], 3600 + 1800 + 7200)
        self.assertEqual(out["year_seconds"], 3600 + 1800 + 7200 + 3600)

    def test_streak_ending_today(self) -> None:
        today = date(2026, 3, 10)
        sessions = [_sess(today - timedelta(days=i), 700) for i in range(4)]
        out = compute_stats(sessions, [], today=today)
        self.assertEqual(out["streak_current"], 4)
        self.assertEqual(out["streak_best"], 4)

    def test_streak_ending_yesterday(self) -> None:
        today = date(2026, 3, 10)
        sessions = [_sess(today - timedelta(days=i), 700) for i in (1, 2, 3)]
        out = compute_stats(sessions, [], today=today)
        # Hoy sin actividad pero ayer sí: la racha sigue viva en 3.
        self.assertEqual(out["streak_current"], 3)

    def test_streak_broken(self) -> None:
        today = date(2026, 3, 10)
        sessions = [
            _sess(today, 700),
            _sess(today - timedelta(days=2), 700),  # hueco ayer
            _sess(today - timedelta(days=3), 700),
        ]
        out = compute_stats(sessions, [], today=today)
        self.assertEqual(out["streak_current"], 1)
        self.assertEqual(out["streak_best"], 2)

    def test_day_boundary_10min(self) -> None:
        today = date(2026, 3, 10)
        out = compute_stats([_sess(today, 599)], [], today=today)
        self.assertEqual(out["streak_current"], 0)
        out = compute_stats([_sess(today, 600)], [], today=today)
        self.assertEqual(out["streak_current"], 1)

    def test_midnight_crossing_counts_on_start_date(self) -> None:
        # Sesión que empieza a las 23:50 del día 9: cuenta entera el día 9.
        day9 = date(2026, 3, 9)
        rec = _sess(day9, 1200)
        rec["started_at"] = "2026-03-09T23:50:00+01:00"
        out = compute_stats([rec], [], today=date(2026, 3, 10))
        days = {b["date"]: b["seconds"] for b in out["buckets_7d"]}
        self.assertEqual(days.get("2026-03-09"), 1200)
        self.assertEqual(days.get("2026-03-10"), 0)

    def test_most_watched_series_vs_movie(self) -> None:
        today = date(2026, 3, 10)
        sessions = [
            _sess(today, 5000, kind="series", title="Serie X", show="Serie X"),
            _sess(today, 3000, kind="series", title="Serie Y", show="Serie Y"),
            _sess(today, 4000, kind="movie", title="Peli Z"),
        ]
        out = compute_stats(sessions, [], today=today)
        self.assertEqual(out["most_watched"]["title"], "Serie X")
        self.assertEqual(out["most_watched"]["kind"], "series")

    def test_same_title_series_aggregate(self) -> None:
        today = date(2026, 3, 10)
        sessions = [
            _sess(today, 2000, kind="series", title="Show", show="Show",
                   season=1, episode=1),
            _sess(today, 2000, kind="series", title="Show", show="Show",
                   season=2, episode=1),
        ]
        out = compute_stats(sessions, [], today=today)
        self.assertEqual(out["most_watched"]["seconds"], 4000)

    def test_episodes_retroactive_from_history(self) -> None:
        history = [
            {"kind": "series", "title": "Show A", "subtitle": "S01E01",
             "path": "/a1", "progress_ms": 1000},
            {"kind": "series", "title": "Show A", "subtitle": "S01E02",
             "path": "/a2", "progress_ms": 1000},
            {"kind": "series", "title": "Show A", "subtitle": "S01E02",
             "path": "/a2", "progress_ms": 2000},  # duplicado: cuenta 1
            {"kind": "series", "title": "Show B", "subtitle": "S01E01",
             "path": "/b1", "progress_ms": 0},  # sin progreso: fuera
            {"kind": "movie", "title": "Peli", "path": "/p",
             "progress_ms": 5000},  # peli: fuera
        ]
        out = compute_stats([], history, today=date(2026, 3, 10))
        self.assertEqual(
            out["episodes_by_show"], [{"show": "Show A", "episodes": 2}]
        )

    def test_corrupt_data_tolerated(self) -> None:
        out = compute_stats(
            [{"date": "no-fecha", "seconds_played": 9999}, None, "x",
             {"date": "2026-03-10", "seconds_played": "abc"}],
            [{"kind": "series"}],
            today=date(2026, 3, 10),
        )
        self.assertEqual(out["total_seconds"], 0)
        self.assertEqual(out["episodes_by_show"], [])


class StatsUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def test_topbar_has_stats_section(self) -> None:
        from ui.ocio_topbar import OcioTopBar

        bar = OcioTopBar()
        self.assertIn("stats", OcioTopBar.SECTIONS)
        seen: list[str] = []
        bar.stats_requested.connect(lambda: seen.append("stats"))
        bar._on_section("stats")
        self.assertEqual(seen, ["stats"])
        self.assertEqual(bar.current_section(), "stats")

    def test_stack_keeps_five_views_and_empty_state(self) -> None:
        from ui.ocio_home import OcioStack

        stack = OcioStack(image_service=None)
        self.assertEqual(stack.count(), 5)
        stack.show_stats()
        self.assertEqual(stack.currentIndex(), OcioStack.STATS)
        page = stack.stats_page
        page.set_stats({})
        self.assertTrue(page._empty.isVisibleTo(page))
        # Las demás vistas siguen intactas.
        stack.show_home()
        self.assertEqual(stack.currentIndex(), OcioStack.HOME)
        stack.show_movies()
        stack.show_series()
        stack.show_search()

    def test_stats_view_renders_data(self) -> None:
        from ui.stats_view import StatsView

        view = StatsView()
        out = compute_stats(
            [_sess(date(2026, 3, 10), 3600, kind="series",
                    title="Show", show="Show")],
            [],
            today=date(2026, 3, 10),
        )
        view.set_stats(out)
        self.assertFalse(view._empty.isVisibleTo(view))
        self.assertEqual(view._cards["total"].text(), "1,0 h")


if __name__ == "__main__":
    unittest.main()
