"""Modelo puro de filas para el Inicio de Ocio.

Sin Qt ni E/S: opera sobre los dicts que ya produce ``MediaManager``
(``scan_folder`` + ``build_series_groups``) y los estrenos de
``core/tmdb_novedades.py``. Toda fecha/valoración procede de datos reales;
nada se inventa.

Inicio sencillo: solo seis filas posibles, en este orden:
1. "Continuar viendo" (progreso parcial real, ``en_progreso`` 0-95 %;
   incluye cantantes con alguna pista a medias).
2. "Novedades · Estrenos de cine" (TMDB, externas a la biblioteca).
3. "Descargadas" (carpetas de descarga elegidas por el usuario).
4. "Tu música" (cantantes de la biblioteca, por título estable).
5. "Películas" (todas, por título estable).
6. "Series" (todas, por título estable).

Sin "Vistos recientemente" (ocupaba demasiado), sin filas por género y
sin filas por década. Filas solo si tienen contenido (``len > 0``).
"""

from __future__ import annotations

import math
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
    except Exception:  # noqa: BLE001 - helper total sobre datos no fiables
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


def item_id_of(item: dict[str, Any]) -> str:
    try:
        return str(item.get("id") or item.get("path") or norm_title(item.get("title")))
    except Exception:  # noqa: BLE001 - helper total sobre dicts no fiables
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
    except Exception:  # noqa: BLE001 - helper total: sin progreso legible → False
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


def external_continue_items(
    records: list[dict[str, Any]] | None,
    known_paths: list[Any] | None = None,
) -> list[dict[str, Any]]:
    """Historial en progreso fuera de biblioteca/descargadas, para «Continuar».

    Archivos abiertos con «Abrir con DevHub» (o arrastrados) guardan
    progreso en el historial pero no pertenecen a ninguna carpeta
    escaneada: sin esto, su «Continuar viendo» no existe aunque el
    Historial sí los liste. Se excluyen los que ya están en
    ``known_paths`` (biblioteca/descargadas ya los cubren) y la música.
    No se marca ``external`` (esa clave abre la ficha TMDB sin archivo);
    ``history_external`` solo documenta el origen. Puro, sin E/S: la
    existencia del fichero la filtra el llamante.
    """
    try:
        known = {str(p) for p in (known_paths or []) if p}
    except Exception:  # noqa: BLE001 - helper total: sin exclusiones
        known = set()
    out: list[dict[str, Any]] = []
    for record in records or []:
        if not isinstance(record, dict):
            continue
        kind = str(record.get("kind") or "movie")
        if kind not in ("movie", "series"):
            continue
        path = str(record.get("path") or "")
        if not path or path in known:
            continue
        if not _movie_in_progress(record):
            continue
        out.append({
            "path": path,
            "id": path,
            "title": str(record.get("title") or "Sin título"),
            "kind": kind,
            "year": record.get("year"),
            "poster": None,
            "progress_ms": record.get("progress_ms"),
            "duration_ms": record.get("duration_ms"),
            "watched_at": record.get("watched_at"),
            "history_external": True,
        })
    return out


def build_rows(
    movies: list[dict[str, Any]] | None,
    shows: list[dict[str, Any]] | None,
    novedades: list[dict[str, Any]] | None = None,
    downloads: list[dict[str, Any]] | None = None,
    max_continue: int = 10,
    max_novedades: int = 15,
    *,
    music: list[dict[str, Any]] | None = None,
    max_music: int = 0,
    externals: list[dict[str, Any]] | None = None,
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
    # La música nunca entra en «Continuar viendo» (las canciones no se
    # reanudan a medias como una película; su fila propia es «Tu música»).
    try:
        dl_items = [d for d in (downloads or []) if isinstance(d, dict)]
    except TypeError:
        dl_items = []
    if dl_items:
        dl_movies = [d for d in dl_items if not isinstance(d.get("seasons"), dict)]
        dl_shows = [d for d in dl_items if isinstance(d.get("seasons"), dict)]
        for movie in _movies_in_progress(dl_movies):
            continuing.append((watched_ts(movie.get("watched_at")), item_id_of(movie), movie))
        for show, ts in _shows_in_progress(dl_shows):
            continuing.append((ts, item_id_of(show), show))
    # Externos en progreso (historial sin carpeta escaneada): entran
    # solo en «Continuar» —nunca en la fila Descargadas— y se deduplican
    # por identidad/path frente a biblioteca y descargas.
    try:
        ext_items = [d for d in (externals or []) if isinstance(d, dict)]
    except TypeError:
        ext_items = []
    if ext_items:
        seen_ids = {
            item_id_of(item) for _ts, _id, item in continuing
        } | {
            str(item.get("path") or "") for _ts, _id, item in continuing
        }
        ext_movies = [d for d in ext_items if not isinstance(d.get("seasons"), dict)]
        for movie in _movies_in_progress(ext_movies):
            mid = item_id_of(movie)
            mpath = str(movie.get("path") or "")
            if mid in seen_ids or (mpath and mpath in seen_ids):
                continue
            seen_ids.add(mid)
            if mpath:
                seen_ids.add(mpath)
            continuing.append(
                (watched_ts(movie.get("watched_at")), mid, movie))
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

    # 4. Tu música (cantantes, por título estable). Solo si se pasa la
    # biblioteca musical: sin argumento, el Inicio no cambia.
    music_items = [m for m in (music or []) if isinstance(m, dict)]
    if music_items:
        ordered_music = _sorted_by_title(music_items)
        if int(max_music) > 0:
            ordered_music = ordered_music[: int(max_music)]
        rows.append(Row("music", "Tu música", ordered_music))

    # 5-6. Películas y Series (todas, por título estable).
    if movies:
        rows.append(Row("movies", "Películas", _sorted_by_title(movies)))
    if shows:
        rows.append(Row("series", "Series", _sorted_by_title(shows)))

    return [row for row in rows if len(row) > 0]
