"""Tests for history progress + next-episode pure logic (Fase 8, Ocio).

Uses only fictitious data; no Qt, no I/O, no network.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.history_progress import (  # noqa: E402
    find_next_episode,
    movie_progress,
    next_label,
    parse_history_episode,
    series_line,
    series_tracking,
)


def _eps(*specs: tuple[int, int, str]) -> list[dict]:
    return [
        {"season": s, "episode": e, "path": p} for s, e, p in specs
    ]


class MovieProgressTests(unittest.TestCase):
    def test_pendiente_sin_evidencia(self) -> None:
        r = movie_progress(None, None, None)
        self.assertEqual(r["state"], "pendiente")
        self.assertEqual(r["label"], "Pendiente")
        self.assertIsNone(r["percent"])

    def test_pendiente_con_ceros(self) -> None:
        r = movie_progress(0, None, None)
        self.assertEqual(r["state"], "pendiente")

    def test_abierta_con_watched_at_sin_duracion(self) -> None:
        r = movie_progress(0, None, "2026-11-18T14:02:18+00:00")
        self.assertEqual(r["state"], "abierta")
        self.assertEqual(r["label"], "Abierta")
        self.assertIsNone(r["percent"])

    def test_abierta_con_posicion_sin_duracion_no_es_vista(self) -> None:
        # Position without duration proves opening, but never "Vista"
        # and never a percentage.
        r = movie_progress(5000, None, "2026-11-18T14:02:18+00:00")
        self.assertEqual(r["state"], "abierta")
        self.assertIsNone(r["percent"])

    def test_en_progreso_con_barra(self) -> None:
        r = movie_progress(30000, 100000, "2026-11-18T10:00:00+00:00")
        self.assertEqual(r["state"], "en_progreso")
        self.assertEqual(r["label"], "En progreso")
        self.assertEqual(r["percent"], 30)

    def test_vista_en_el_umbral_95(self) -> None:
        r = movie_progress(95000, 100000, "2026-11-18T10:00:00+00:00")
        self.assertEqual(r["state"], "vista")
        self.assertEqual(r["percent"], 95)

    def test_en_progreso_justo_debajo_del_umbral(self) -> None:
        r = movie_progress(94000, 100000, "2026-11-18T10:00:00+00:00")
        self.assertEqual(r["state"], "en_progreso")
        self.assertEqual(r["percent"], 94)

    def test_completada(self) -> None:
        r = movie_progress(100000, 100000, "2026-11-18T10:00:00+00:00")
        self.assertEqual(r["state"], "vista")
        self.assertEqual(r["percent"], 100)

    def test_posicion_superior_a_duracion_se_satura_en_vista(self) -> None:
        r = movie_progress(120000, 100000, "2026-11-18T10:00:00+00:00")
        self.assertEqual(r["state"], "vista")
        self.assertEqual(r["percent"], 100)

    def test_sin_duracion_no_hay_barra(self) -> None:
        r = movie_progress(0, 0, "2026-11-18T10:00:00+00:00")
        self.assertIsNone(r["percent"])
        self.assertEqual(r["state"], "abierta")

    def test_duracion_none_y_sin_apertura(self) -> None:
        r = movie_progress(0, None, "")
        self.assertEqual(r["state"], "pendiente")

    def test_datos_corruptos_son_neutrales(self) -> None:
        for bad_progress, bad_duration in [
            ("abc", 100000),
            (5000, "mucho"),
            ({"ms": 5}, 100000),
            (-100, 100000),
            (5000, -100000),
            (10.5, 100000),
        ]:
            with self.subTest(progress=bad_progress, duration=bad_duration):
                r = movie_progress(bad_progress, bad_duration, "2026-11-18T10:00:00+00:00")
                self.assertEqual(r["state"], "neutral")
                self.assertEqual(r["label"], "Sin datos")
                self.assertIsNone(r["percent"])

    def test_cadenas_numericas_son_validas(self) -> None:
        r = movie_progress("30000", "100000", "2026-11-18T10:00:00+00:00")
        self.assertEqual((r["state"], r["percent"]), ("en_progreso", 30))


class ParseHistoryEpisodeTests(unittest.TestCase):
    def test_subtitle_completo(self) -> None:
        r = parse_history_episode({"subtitle": "S02E04 · El reencuentro", "path": "/x/y.mkv"})
        self.assertEqual(r, {"season": 2, "episode": 4, "episode_title": "El reencuentro"})

    def test_subtitle_sin_titulo(self) -> None:
        r = parse_history_episode({"subtitle": "S01E01", "path": "/x/y.mkv"})
        self.assertEqual(r, {"season": 1, "episode": 1, "episode_title": None})

    def test_subtitle_minusculas(self) -> None:
        r = parse_history_episode({"subtitle": "s03e07 · Algo", "path": "/x/y.mkv"})
        self.assertIsNotNone(r)
        assert r is not None
        self.assertEqual((r["season"], r["episode"]), (3, 7))

    def test_fallback_a_nombre_de_archivo(self) -> None:
        r = parse_history_episode({"path": "/shows/Aida/Aida.S01E02.algo.mkv"})
        self.assertIsNotNone(r)
        assert r is not None
        self.assertEqual((r["season"], r["episode"]), (1, 2))

    def test_registro_antiguo_sin_datos(self) -> None:
        self.assertIsNone(parse_history_episode({"title": "Algo", "path": ""}))
        self.assertIsNone(parse_history_episode({"title": "Algo"}))

    def test_pelicula_no_es_episodio(self) -> None:
        self.assertIsNone(parse_history_episode({"path": "/movies/Avatar (2009).mkv"}))


class FindNextEpisodeTests(unittest.TestCase):
    def test_siguiente_en_misma_temporada(self) -> None:
        eps = _eps((2, 3, "/s/Show.S02E03.mkv"), (2, 4, "/s/Show.S02E04.mkv"), (2, 5, "/s/Show.S02E05.mkv"))
        nxt = find_next_episode({"season": 2, "episode": 4, "path": "/s/Show.S02E04.mkv"}, eps)
        self.assertIsNotNone(nxt)
        assert nxt is not None
        self.assertEqual((nxt["season"], nxt["episode"]), (2, 5))

    def test_cambio_de_temporada(self) -> None:
        eps = _eps((1, 10, "/s/Show.S01E10.mkv"), (2, 1, "/s/Show.S02E01.mkv"), (2, 2, "/s/Show.S02E02.mkv"))
        nxt = find_next_episode({"season": 1, "episode": 10, "path": "/s/Show.S01E10.mkv"}, eps)
        assert nxt is not None
        self.assertEqual((nxt["season"], nxt["episode"]), (2, 1))

    def test_ultimo_episodio_no_tiene_siguiente(self) -> None:
        eps = _eps((1, 1, "/s/a.mkv"), (1, 2, "/s/b.mkv"))
        self.assertIsNone(find_next_episode({"season": 1, "episode": 2, "path": "/s/b.mkv"}, eps))

    def test_entrada_desordenada_se_ordena_numericamente(self) -> None:
        eps = _eps((2, 1, "/s/c.mkv"), (1, 10, "/s/b.mkv"), (1, 9, "/s/a.mkv"))
        nxt = find_next_episode({"season": 1, "episode": 9, "path": "/s/a.mkv"}, eps)
        assert nxt is not None
        self.assertEqual((nxt["season"], nxt["episode"]), (1, 10))

    def test_numeracion_irregular_no_salta(self) -> None:
        eps = _eps((1, 1, "/s/a.mkv"), (1, 3, "/s/c.mkv"), (1, 7, "/s/g.mkv"))
        nxt = find_next_episode({"season": 1, "episode": 3, "path": "/s/c.mkv"}, eps)
        assert nxt is not None
        self.assertEqual(nxt["episode"], 7)

    def test_fallback_por_temporada_episodio_si_cambio_la_ruta(self) -> None:
        eps = _eps((1, 1, "/new/a.mkv"), (1, 2, "/new/b.mkv"))
        nxt = find_next_episode({"season": 1, "episode": 1, "path": "/old/a.mkv"}, eps)
        assert nxt is not None
        self.assertEqual(nxt["path"], "/new/b.mkv")

    def test_actual_desconocido_y_lista_vacia(self) -> None:
        eps = _eps((1, 1, "/s/a.mkv"), (1, 2, "/s/b.mkv"))
        self.assertIsNone(find_next_episode({"season": 9, "episode": 9, "path": "/s/z.mkv"}, eps))
        self.assertIsNone(find_next_episode({"season": 1, "episode": 1, "path": "/s/a.mkv"}, []))
        self.assertIsNone(find_next_episode({}, eps))


class SeriesLabelsTests(unittest.TestCase):
    def test_lines(self) -> None:
        self.assertEqual(series_line(2, 4), "Temporada 2 · Episodio 4")
        self.assertEqual(next_label(2, 5), "Siguiente: Temporada 2 · Episodio 5")

    def test_tracking(self) -> None:
        self.assertEqual(
            series_tracking(True, {"episode": 5}, True),
            {"state": "en_curso", "label": "En curso"},
        )
        self.assertEqual(
            series_tracking(True, None, True),
            {"state": "al_dia", "label": "Al día"},
        )
        # Known episode but unknown library: do not claim "Al día".
        self.assertEqual(
            series_tracking(True, None, False)["state"], "desconocido"
        )
        self.assertEqual(
            series_tracking(False, None, False),
            {"state": "desconocido", "label": "Seguimiento no disponible"},
        )


if __name__ == "__main__":
    unittest.main()
