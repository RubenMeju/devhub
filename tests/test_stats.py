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

    def test_periods_and_rolling_comparisons(self) -> None:
        today = date(2026, 3, 10)
        sessions = [
            _sess(today, 3600),
            _sess(today - timedelta(days=7), 1800),
            _sess(today - timedelta(days=29), 900),
        ]
        out = compute_stats(sessions, [], today=today)
        self.assertEqual(len(out["periods"]["7d"]["buckets"]), 7)
        self.assertEqual(len(out["periods"]["30d"]["buckets"]), 30)
        self.assertEqual(len(out["periods"]["12m"]["buckets"]), 12)
        comp7 = out["comparisons"]["7d"]
        self.assertEqual(comp7["current_seconds"], 3600)
        self.assertEqual(comp7["previous_seconds"], 1800)
        self.assertEqual(comp7["delta_pct"], 100.0)
        self.assertEqual(comp7["direction"], "up")
        comp30 = out["comparisons"]["30d"]
        self.assertEqual(comp30["current_seconds"], 6300)
        self.assertEqual(comp30["previous_seconds"], 0)
        self.assertIsNone(comp30["delta_pct"])
        self.assertEqual(comp30["direction"], "up")

    def test_12m_bucket_labels_are_month_names(self) -> None:
        out = compute_stats([], [], today=date(2026, 3, 10))
        buckets = out["periods"]["12m"]["buckets"]
        self.assertEqual(buckets[-1]["key"], "2026-03")
        self.assertEqual(buckets[-1]["label"], "mar")
        self.assertEqual(buckets[0]["key"], "2025-04")

    def test_top_content_split_and_metrics(self) -> None:
        today = date(2026, 3, 10)
        sessions = [
            _sess(today, 7200, title="Peli A"),
            _sess(today, 3600, title="Peli B"),
            _sess(today, 10800, kind="series", title="Show", show="Show"),
        ]
        out = compute_stats(sessions, [], today=today)
        top = out["top_content"]
        self.assertEqual(top[0]["title"], "Show")
        self.assertEqual(top[0]["kind"], "series")
        self.assertEqual([row["title"] for row in top], ["Show", "Peli A", "Peli B"])
        split = out["split"]
        self.assertTrue(split["has_data"])
        self.assertEqual(split["movie_seconds"], 10800)
        self.assertEqual(split["series_seconds"], 10800)
        self.assertEqual(split["movie_pct"], 50.0)
        self.assertEqual(split["series_pct"], 50.0)
        metrics = out["metrics"]
        self.assertEqual(metrics["sessions_count"], 3)
        self.assertEqual(metrics["longest_session_seconds"], 10800)
        self.assertEqual(metrics["active_days"], 1)
        self.assertEqual(metrics["avg_per_active_day_seconds"], 21600)
        self.assertIsNotNone(metrics["busiest_weekday"])
        self.assertEqual(metrics["busiest_weekday"]["index"], today.weekday())
        self.assertEqual(metrics["busiest_hour"]["hour"], 10)

    def test_zero_previous_comparison_has_no_percentage(self) -> None:
        today = date(2026, 3, 10)
        out = compute_stats([_sess(today, 600)], [], today=today)
        comp = out["comparisons"]["year"]
        self.assertEqual(comp["previous_seconds"], 0)
        self.assertIsNone(comp["delta_pct"])
        self.assertEqual(comp["direction"], "up")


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
        # 7 secciones base + páginas de Novedades y Descargadas.
        self.assertEqual(stack.count(), 9)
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
        stack.show_music()
        stack.show_history()
        self.assertEqual(stack.currentIndex(), OcioStack.HISTORY)
        stack.show_search()

    def test_home_has_no_featured_card(self) -> None:
        from ui.ocio_home import OcioStack

        stack = OcioStack(image_service=None)
        self.assertFalse(hasattr(stack.home, "set_hero"))
        self.assertFalse(hasattr(stack.home, "hero"))
        self.assertFalse(hasattr(stack.home, "spotlight"))
        self.assertFalse(hasattr(stack, "hero_play_requested"))
        self.assertFalse(hasattr(stack, "hero_info_requested"))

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

    def _sample_view(self):
        from ui.stats_view import StatsView

        today = date(2026, 3, 10)
        sessions = [
            _sess(today, 7200, title="Peli A"),
            _sess(today, 3600, title="Peli B"),
            _sess(today, 10800, kind="series", title="Show", show="Show"),
            _sess(today - timedelta(days=7), 3600, title="Peli A"),
        ]
        view = StatsView()
        view.set_stats(compute_stats(sessions, [], today=today))
        return view

    def test_period_selector_switches_chart(self) -> None:
        view = self._sample_view()
        self.assertEqual(view._current_period, "7d")
        self.assertEqual(len(view._chart._buckets), 7)
        view._period_switcher.set_section(1)
        self.assertEqual(view._current_period, "30d")
        self.assertEqual(len(view._chart._buckets), 30)
        view._period_switcher.set_section(2)
        self.assertEqual(view._current_period, "12m")
        self.assertEqual(len(view._chart._buckets), 12)

    def test_comparison_badge_and_sections(self) -> None:
        view = self._sample_view()
        self.assertIn("▲", view._sub_cards["week"].text())
        self.assertTrue(view._split_bar._has_data)
        self.assertIn("Películas", view._split_movie.text())
        self.assertEqual(view._top_list.layout().count(), 3)
        self.assertEqual(view._metric_values["sessions"].text(), "4")

    def test_top_and_episodes_side_by_side(self) -> None:
        from PySide6.QtWidgets import QApplication

        from ui.stats_view import _MiniBar

        view = self._sample_view()
        view.resize(1920, 900)
        view.show()
        QApplication.instance().processEvents()
        # Sin tope de contenedor: ocupa (casi) todo el viewport.
        self.assertGreater(view._container.width(), 1800)
        top_pos = view._top_list.mapTo(
            view, view._top_list.rect().topLeft()
        )
        epi_pos = view._episodes_list.mapTo(
            view, view._episodes_list.rect().topLeft()
        )
        # Series más vistas va a la derecha de Top 5, en la misma fila
        # (su lista empieza algo más abajo por la nota «retroactivo»).
        self.assertGreater(
            epi_pos.x(), top_pos.x() + view._top_list.width() // 2
        )
        self.assertLess(abs(epi_pos.y() - top_pos.y()), 80)
        # Las barras viven en media pantalla, no a todo lo ancho.
        bars = view.findChildren(_MiniBar)
        self.assertTrue(bars)
        self.assertTrue(all(0 < bar.width() <= 1000 for bar in bars))

    def test_failed_state_is_distinct_from_empty(self) -> None:
        view = self._sample_view()
        view.set_failed("detalle técnico")
        self.assertTrue(view._error.isVisibleTo(view))
        self.assertFalse(view._content.isVisibleTo(view))
        self.assertFalse(view._empty.isVisibleTo(view))
        self.assertIn("detalle técnico", view._error.text())

    def test_empty_state_hides_content(self) -> None:
        from ui.stats_view import StatsView

        view = StatsView()
        view.set_stats({})
        self.assertTrue(view._empty.isVisibleTo(view))
        self.assertFalse(view._content.isVisibleTo(view))


if __name__ == "__main__":
    unittest.main()
