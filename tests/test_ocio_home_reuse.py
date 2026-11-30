"""Tests de reutilización de vistas del Home (Fase 1). Sin datos reales."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _movie(i: int) -> dict:
    return {
        "id": f"m{i:04d}",
        "title": f"Title {i:04d}",
        "kind": "movie",
        "poster": None,
        "year": 2000 + (i % 20),
        "genres": ["Acción"],
        "rating": 6.0,
        "progress_ms": None,
        "duration_ms": 3600000,
        "watched_at": None,
    }


class HomeReuseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        from core.image_pipeline import ImagePipelineService

        self.service = ImagePipelineService(parent=self._app)
        self.addCleanup(self._pump_service)

    def _pump_service(self) -> None:
        try:
            self.service.cancel_all()
        except Exception:
            pass
        for _ in range(60):
            self._app.processEvents()
        try:
            self.service.deleteLater()
        except Exception:
            pass
        self._app.processEvents()

    def _pump(self, rounds: int = 40) -> None:
        for _ in range(rounds):
            self._app.processEvents()

    def test_switching_views_reuses_widgets(self) -> None:
        from core.row_model import build_rows
        from ui.ocio_home import OcioStack

        stack = OcioStack(image_service=self.service)
        stack.resize(1200, 800)
        stack.show()
        self._pump(5)
        movies = [_movie(i) for i in range(60)]
        rows = build_rows(movies, [], [])
        stack.home.set_hero(None)
        stack.home.set_rows(rows)
        stack.movies_page.set_model(movies)
        self._pump()
        rails_before = {rid: rail for rid, rail in stack.home._rails.items()}
        # Primera pasada de estabilización: parrillas y rails corrigen
        # su ventana al volverse visibles (el viewport oculto mide
        # menos y da menos columnas). La base se toma ya estabilizada.
        stack.show_movies()
        self._pump()
        stack.show_home()
        self._pump()
        home_alive = stack.home.alive_widgets()
        grid_alive = stack.movies_page.alive_widgets()
        misses_before = self.service.stats()["decodes"]

        stack.show_series()
        self._pump()
        stack.show_home()
        self._pump()
        stack.show_movies()
        self._pump()

        # Mismas rails (reutilizadas por row_id), mismos widgets vivos.
        self.assertEqual(set(stack.home._rails.keys()), set(rails_before.keys()))
        for rid, rail in rails_before.items():
            self.assertIs(stack.home._rails[rid], rail)
        self.assertEqual(stack.home.alive_widgets(), home_alive)
        self.assertEqual(stack.movies_page.alive_widgets(), grid_alive)
        # Sin nuevas decodificaciones al volver (caché + reutilización).
        self.assertEqual(self.service.stats()["decodes"], misses_before)
        stack.deleteLater()

    def test_rows_update_without_rebuild(self) -> None:
        from core.row_model import build_rows
        from ui.ocio_home import OcioStack

        stack = OcioStack(image_service=self.service)
        stack.resize(1200, 800)
        stack.show()
        self._pump(5)
        movies = [_movie(i) for i in range(30)]
        stack.home.set_rows(build_rows(movies, [], []))
        self._pump()
        rails_before = dict(stack.home._rails)
        alive_before = stack.home.alive_widgets()
        # Añadir elementos: las rails existentes se conservan.
        movies2 = movies + [_movie(30), _movie(31)]
        stack.home.set_rows(build_rows(movies2, [], []))
        self._pump()
        for rid, rail in rails_before.items():
            if rid in stack.home._rails:
                self.assertIs(stack.home._rails[rid], rail)
        self.assertLessEqual(stack.home.alive_widgets(), alive_before + 8)
        stack.deleteLater()

    def test_late_novedades_keep_canonical_order(self) -> None:
        """Novedades tardías (worker TMDB) van segundas, no al final."""
        from core.row_model import build_rows
        from ui.ocio_home import OcioStack

        stack = OcioStack(image_service=self.service)
        stack.resize(1200, 800)
        stack.show()
        self._pump(5)
        movies = [_movie(i) for i in range(10)]
        # Primer pintado sin estrenos: solo biblioteca.
        stack.home.set_rows(build_rows(movies, [], []))
        self._pump()
        self.assertEqual(
            [stack.home._rails[r] for r in ("movies",)],
            [stack.home._rails["movies"]],
        )
        # Llegan los estrenos: orden Continuar no hay, Novedades segunda.
        nov = {"id": "tmdb-1", "title": "Estreno", "kind": "movie",
               "poster": None, "release_date": "2026-12-01", "external": True}
        stack.home.set_rows(build_rows(movies, [], [nov]))
        self._pump()
        layout = stack.home.rows_layout
        visual = [layout.itemAt(i).widget() for i in range(layout.count())]
        rail_ids = [rid for rid, rail in stack.home._rails.items()
                    if rail in visual]
        # El orden visual debe seguir al canónico de las filas.
        positions = {rail: visual.index(rail)
                     for rail in stack.home._rails.values()}
        self.assertLess(positions[stack.home._rails["novedades"]],
                        positions[stack.home._rails["movies"]])
        stack.deleteLater()

    def test_scroll_position_preserved(self) -> None:
        from core.row_model import build_rows
        from ui.ocio_home import OcioStack

        stack = OcioStack(image_service=self.service)
        stack.resize(1200, 800)
        stack.show()
        self._pump(5)
        movies = [_movie(i) for i in range(120)]
        stack.movies_page.set_model(movies)
        stack.show_movies()
        self._pump()
        bar = stack.movies_page.grid.scroll.verticalScrollBar()
        bar.setValue(bar.maximum())
        self._pump(40)
        pos_before = bar.value()
        self.assertGreater(pos_before, 0)
        stack.show_home()
        self._pump()
        stack.show_movies()
        self._pump()
        self.assertEqual(bar.value(), pos_before)
        stack.deleteLater()


if __name__ == "__main__":
    unittest.main()
