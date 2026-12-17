"""Modelo puro de filas y héroe para el Inicio de Ocio.

Sin Qt ni E/S: opera sobre los dicts que ya produce ``MediaManager``
(``scan_folder`` + ``build_series_groups``) y los estrenos de
``core/tmdb_novedades.py``. Toda fecha/valoración procede de datos reales;
nada se inventa.

Inicio sencillo: solo cinco filas posibles, en este orden:
1. "Continuar viendo" (progreso parcial real, ``en_progreso`` 0-95 %).
2. "Novedades · Estrenos de cine" (TMDB, externas a la biblioteca).
3. "Descargadas" (carpetas de descarga elegidas por el usuario).
4. "Películas" (todas, por título estable).
5. "Series" (todas, por título estable).

Sin "Vistos recientemente" (ocupaba demasiado), sin filas por género y
sin filas por década. Filas solo si tienen contenido (``len > 0``).
Héroe determinista en 5 niveles con ``item_id`` como desempate final.
"""

from __future__ import annotations

import math
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


# ----------------------------------------------------------------------
# Utilidades
# ----------------------------------------------------------------------

def norm_title(title: Any) -> str:
    """Título normalizado para ordenación estable (nunca falla)."""
    try:
        return str(title or "").casefold().strip()
    except Exception:
        return ""


def watched_ts(value: Any) -> float:
    """Segundos epoch de ``watched_at``; -inf si ausente/inválido.

    Acepta ISO-8601 con o sin zona, o epoch numérico. Nunca inventa:
    sin fecha válida devuelve ``-inf`` para que esos elementos queden
    siempre después de los fechados en orden descendente.
    """
    if value is None:
        return float("-inf")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            if math.isnan(float(value)):
                return float("-inf")
            return float(value)
        except (TypeError, ValueError):
            return float("-inf")
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return float("-inf")
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return float("-inf")
        try:
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.timestamp()
        except (OverflowError, OSError, ValueError):
            return float("-inf")
    return float("-inf")


def valid_rating(value: Any) -> float | None:
    """Valoración numérica válida o ``None`` (NaN/inf/cadenas → None)."""
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(number) or math.isinf(number):
        return None
    return number


def has_image(item: dict[str, Any]) -> bool:
    """True si el ítem declara un póster que existe en disco."""
    try:
        poster = item.get("poster")
    except AttributeError:
        return False
    if not poster or not isinstance(poster, str):
        return False
    try:
        return os.path.isfile(poster)
    except (OSError, ValueError):
        return False


def item_id_of(item: dict[str, Any]) -> str:
    try:
        return str(item.get("id") or item.get("path") or norm_title(item.get("title")))
    except Exception:
        return ""


def _movie_in_progress(item: dict[str, Any]) -> bool:
    """True solo con progreso parcial real (``en_progreso`` 0-95%).

    ``abierta`` (abierta sin posición conocida) no cuenta como "en
    reproducción": esos elementos compiten por fecha en el nivel 2.
    """
    try:
        from core.history_progress import movie_progress

        state = movie_progress(
            item.get("progress_ms"),
            item.get("duration_ms"),
            item.get("watched_at"),
        ).get("state")
        return state == "en_progreso"
    except Exception:
        return False


def show_in_progress(show: dict[str, Any]) -> bool:
    """True si algún episodio de la serie está en progreso/abierto."""
    try:
        seasons = show.get("seasons") or {}
    except AttributeError:
        return False
    if not isinstance(seasons, dict):
        return False
    for episodes in seasons.values():
        if not isinstance(episodes, list):
            continue
        for ep in episodes:
            if isinstance(ep, dict) and _movie_in_progress(ep):
                return True
    return False


def show_watched_ts(show: dict[str, Any]) -> float:
    """Actividad más reciente de la serie (máximo de sus episodios)."""
    try:
        seasons = show.get("seasons") or {}
    except AttributeError:
        return float("-inf")
    if not isinstance(seasons, dict):
        return float("-inf")
    best = float("-inf")
    for episodes in seasons.values():
        if not isinstance(episodes, list):
            continue
        for ep in episodes:
            if isinstance(ep, dict):
                best = max(best, watched_ts(ep.get("watched_at")))
    own = watched_ts(show.get("watched_at"))
    return max(best, own)


# ----------------------------------------------------------------------
# Filas
# ----------------------------------------------------------------------

@dataclass
class Row:
    """Una colección automática del Home. Solo existe si ``items`` no vacía."""

    row_id: str
    title: str
    items: list[dict[str, Any]] = field(default_factory=list)

    def __len__(self) -> int:
        return len(self.items)

    def __bool__(self) -> bool:
        return bool(self.items)


def _sorted_by_title(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(items, key=lambda it: (norm_title(it.get("title")), item_id_of(it)))


def _movies_in_progress(movies: list[dict[str, Any]]) -> list[dict[str, Any]]:
    flagged = [m for m in movies if isinstance(m, dict) and _movie_in_progress(m)]
    return sorted(flagged, key=lambda m: (-watched_ts(m.get("watched_at")), item_id_of(m)))


def _shows_in_progress(
    shows: list[dict[str, Any]],
) -> list[tuple[dict[str, Any], float]]:
    flagged: list[tuple[dict[str, Any], float]] = []
    for show in shows:
        if not isinstance(show, dict):
            continue
        if show_in_progress(show):
            flagged.append((show, show_watched_ts(show)))
    flagged.sort(key=lambda pair: (-pair[1], item_id_of(pair[0])))
    return flagged


def build_rows(
    movies: list[dict[str, Any]] | None,
    shows: list[dict[str, Any]] | None,
    novedades: list[dict[str, Any]] | None = None,
    downloads: list[dict[str, Any]] | None = None,
    max_continue: int = 10,
    max_novedades: int = 15,
) -> list[Row]:
    """Construye las filas automáticas del Inicio. Sin filas vacías.

    - ``movies``: dicts de ``scan_folder(kind="movie")``.
    - ``shows``: grupos de ``build_series_groups()``.
    - ``novedades``: estrenos de ``core/tmdb_novedades.py`` (externos,
      con ``external=True``). Por compatibilidad, si el tercer
      argumento es una lista de registros de historial antiguos
      (dicts sin ``external`` ni ``tmdb_id`` con ``watched_at``) se
      ignora: "Vistos recientemente" ya no existe.
    - ``downloads``: archivos de las carpetas de descarga del usuario
      (``media.download_folders``). No compiten por el héroe.
    """
    movies = [m for m in (movies or []) if isinstance(m, dict)]
    shows = [s for s in (shows or []) if isinstance(s, dict)]
    raw_third = [h for h in (novedades or []) if isinstance(h, dict)]
    # Compatibilidad: tercer argumento con registros de historial
    # antiguos (sin marca externa) -> se descarta.
    if raw_third and not any(
        isinstance(h, dict) and (h.get("external") or h.get("tmdb_id"))
        for h in raw_third
    ):
        raw_third = []
    novedades = raw_third

    rows: list[Row] = []

    # 1. Continuar viendo: biblioteca + Descargadas en progreso,
    #    ordenadas por actividad más reciente (estable por item_id).
    #    Las Descargadas llevan su ``source`` original para que la ficha
    #    ofrezca "Enviar a biblioteca" y el clic abra el diálogo correcto.
    continuing: list[tuple[float, str, dict[str, Any]]] = []
    for movie in _movies_in_progress(movies):
        continuing.append((watched_ts(movie.get("watched_at")), item_id_of(movie), movie))
    for show, ts in _shows_in_progress(shows):
        continuing.append((ts, item_id_of(show), show))
    try:
        dl_items = [d for d in (downloads or []) if isinstance(d, dict)]
    except Exception:
        dl_items = []
    if dl_items:
        dl_movies = [d for d in dl_items if not isinstance(d.get("seasons"), dict)]
        dl_shows = [d for d in dl_items if isinstance(d.get("seasons"), dict)]
        for movie in _movies_in_progress(dl_movies):
            continuing.append((watched_ts(movie.get("watched_at")), item_id_of(movie), movie))
        for show, ts in _shows_in_progress(dl_shows):
            continuing.append((ts, item_id_of(show), show))
    continuing.sort(key=lambda triple: (-triple[0], triple[1]))
    continue_items = [item for _, _, item in continuing[:max_continue]]
    if continue_items:
        rows.append(Row("continue", "Continuar viendo", continue_items))

    # 2. Novedades · Estrenos de cine (TMDB, externas a la biblioteca).
    # Ordenadas por fecha de estreno descendente (estable por item_id).
    fresh = [n for n in (novedades or []) if isinstance(n, dict)]
    if fresh:
        fresh.sort(
            key=lambda n: (str(n.get("release_date") or ""), item_id_of(n)),
            reverse=True,
        )
        rows.append(
            Row(
                "novedades",
                "Novedades · Estrenos de cine",
                fresh[: max(1, int(max_novedades))],
            )
        )

    # 3. Descargadas (carpetas del usuario, por título estable).
    fresh_downloads = [d for d in (downloads or []) if isinstance(d, dict)]
    if fresh_downloads:
        rows.append(
            Row(
                "downloads",
                "Descargadas",
                _sorted_by_title(fresh_downloads),
            )
        )

    # 4-5. Películas y Series (todas, por título estable).
    if movies:
        rows.append(Row("movies", "Películas", _sorted_by_title(movies)))
    if shows:
        rows.append(Row("series", "Series", _sorted_by_title(shows)))

    return [row for row in rows if len(row) > 0]


# ----------------------------------------------------------------------
# Héroe determinista
# ----------------------------------------------------------------------

@dataclass
class HeroCandidate:
    """Vista normalizada de un candidato al Hero (película o serie)."""

    item: dict[str, Any]
    item_id: str
    title_key: str
    watched: float
    rating: float | None
    in_progress: bool
    image: bool


def _candidates(
    movies: list[dict[str, Any]] | None,
    shows: list[dict[str, Any]] | None,
) -> list[HeroCandidate]:
    candidates: list[HeroCandidate] = []
    for movie in movies or []:
        if not isinstance(movie, dict):
            continue
        candidates.append(
            HeroCandidate(
                item=movie,
                item_id=item_id_of(movie),
                title_key=norm_title(movie.get("title")),
                watched=watched_ts(movie.get("watched_at")),
                rating=valid_rating(movie.get("rating")),
                in_progress=_movie_in_progress(movie),
                image=has_image(movie),
            )
        )
    for show in shows or []:
        if not isinstance(show, dict):
            continue
        candidates.append(
            HeroCandidate(
                item=show,
                item_id=item_id_of(show),
                title_key=norm_title(show.get("title")),
                watched=show_watched_ts(show),
                rating=valid_rating(show.get("rating")),
                in_progress=show_in_progress(show),
                image=has_image(show),
            )
        )
    return [c for c in candidates if c.image]


def select_hero(
    movies: list[dict[str, Any]] | None,
    shows: list[dict[str, Any]] | None,
) -> dict[str, Any] | None:
    """Héroe determinista. Mismo conjunto (cualquier orden) → mismo héroe.

    1. En progreso con imagen (actividad más reciente, desempate item_id).
    2. Visto recientemente con imagen (watched_at desc, desempate item_id).
    3. Mejor valoración válida con imagen (rating desc, watched desc con
       ausente al final, desempate item_id y título).
    4. Primero con imagen (título asc, desempate item_id).
    5. Sin imágenes → None (la UI muestra el estado alternativo).
    """
    imaged = _candidates(movies, shows)
    if not imaged:
        return None

    in_progress = [c for c in imaged if c.in_progress]
    if in_progress:
        best = min(in_progress, key=lambda c: (-c.watched, c.item_id))
        return best.item

    watched = [c for c in imaged if c.watched != float("-inf")]
    if watched:
        best = min(watched, key=lambda c: (-c.watched, c.item_id))
        return best.item

    rated = [c for c in imaged if c.rating is not None]
    if rated:
        best = min(
            rated,
            key=lambda c: (
                -c.rating,  # type: ignore[operator]
                -c.watched if c.watched != float("-inf") else float("inf"),
                c.item_id,
                c.title_key,
            ),
        )
        return best.item

    best = min(imaged, key=lambda c: (c.title_key, c.item_id))
    return best.item


def pick_hero(
    movies: list[dict[str, Any]] | None,
    shows: list[dict[str, Any]] | None,
    novedades: list[dict[str, Any]] | None,
) -> dict[str, Any] | None:
    """Héroe de Inicio (Fase 2): biblioteca local primero.

    1. ``select_hero(movies, shows)`` (en progreso → reciente → mejor
       valorada → alfabético, siempre con imagen local aprovechable).
    2. Solo sin héroe local: la novedad TMDB más reciente
       (``release_date`` desc, desempate ``id`` desc).
    3. Sin nada: None (la UI muestra el estado alternativo diseñado).
    """
    hero = select_hero(movies, shows)
    if hero is not None:
        return hero
    try:
        fresh = [n for n in (novedades or []) if isinstance(n, dict)]
        if not fresh:
            return None
        fresh.sort(
            key=lambda n: (str(n.get("release_date") or ""), str(n.get("id") or "")),
            reverse=True,
        )
        return fresh[0]
    except (AttributeError, TypeError):
        return None
