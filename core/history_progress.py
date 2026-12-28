"""Pure helpers for the "Últimos vistos" history redesign (Fase 8).

Everything here is intentionally free of Qt, I/O and network access so the
logic can be unit-tested with fictitious data:

- :func:`movie_progress` interprets ``progress_ms``/``duration_ms``/
  ``watched_at`` with strict criteria: no percentages are invented and a
  movie is never labelled "Vista" just because it was opened.
- Series helpers parse the episode identity from the history ``subtitle``
  (``"S02E04 · Título"``) with a fallback to
  :func:`core.media_manager.parse_episode`, and locate the real next
  episode inside an already-known, numerically ordered episode list.

No function here reads or writes ``media_history.json``.
"""

from __future__ import annotations

import logging

import math
import re
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

logger = logging.getLogger(__name__)
COMPLETION_THRESHOLD = 0.95

_SUBTITLE_RE = re.compile(
    r"^[Ss](\d{1,2})[Ee](\d{1,3})\s*(?:[·\-–—]\s*(.*))?$"
)

_MOVIE_STATES = ("pendiente", "abierta", "en_progreso", "vista", "neutral")

_MOVIE_LABELS = {
    "pendiente": "Pendiente",
    "abierta": "Abierta",
    "en_progreso": "En progreso",
    "vista": "Vista",
    "neutral": "Sin datos",
}


def _to_int(value: Any) -> int | None:
    """Return ``value`` as int, or ``None`` when absent.

    ``None`` means "no data". Anything that is present but not a valid
    non-negative number (strings like ``"abc"``, dicts, negative values)
    raises :class:`ValueError` so callers can report a neutral state
    instead of inventing a percentage.
    """
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError(f"invalid numeric value: {value!r}")
    if isinstance(value, (int, float)):
        number = int(value)
        if isinstance(value, float) and not value.is_integer():
            raise ValueError(f"invalid numeric value: {value!r}")
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        if not re.fullmatch(r"[+-]?\d+", text):
            raise ValueError(f"invalid numeric value: {value!r}")
        number = int(text)
    else:
        raise ValueError(f"invalid numeric value: {value!r}")
    if number < 0:
        raise ValueError(f"negative value: {value!r}")
    return number


def movie_progress(
    progress_ms: Any,
    duration_ms: Any,
    watched_at: Any = None,
) -> dict[str, Any]:
    """Interpret movie playback data with strict, real-data-only criteria.

    Returns ``{"state", "label", "percent"}`` where ``percent`` is an int
    0-100 only when a valid duration exists and playback started,
    otherwise ``None`` (no bar must be shown).

    - ``pendiente``: no evidence of opening (no ``watched_at``, no position).
    - ``abierta``: opened (``watched_at`` present and/or position > 0) but
      nothing sufficient to know how much was watched (no duration).
      Never labelled "Vista".
    - ``en_progreso``: valid duration and position in (0, 95%).
    - ``vista``: valid duration and position >= 95% (position beyond the
      duration is clamped to Vista, never an error).
    - ``neutral``: corrupt/incomplete numeric data ("Sin datos").
    """
    try:
        progress = _to_int(progress_ms)
        duration = _to_int(duration_ms)
    except ValueError:
        return {"state": "neutral", "label": _MOVIE_LABELS["neutral"], "percent": None}

    opened = bool(watched_at) or (progress is not None and progress > 0)

    if duration is not None and duration > 0:
        position = progress or 0
        if position <= 0:
            state = "abierta" if opened else "pendiente"
            return {"state": state, "label": _MOVIE_LABELS[state], "percent": None}
        ratio = position / duration
        if ratio >= COMPLETION_THRESHOLD:
            percent = min(100, int(ratio * 100))
            return {"state": "vista", "label": _MOVIE_LABELS["vista"], "percent": percent}
        return {
            "state": "en_progreso",
            "label": _MOVIE_LABELS["en_progreso"],
            "percent": int(ratio * 100),
        }

    # No (valid) duration: no percentage, no bar, never "Vista".
    if opened:
        return {"state": "abierta", "label": _MOVIE_LABELS["abierta"], "percent": None}
    return {"state": "pendiente", "label": _MOVIE_LABELS["pendiente"], "percent": None}


def parse_history_episode(record: Mapping[str, Any]) -> dict[str, Any] | None:
    """Extract ``{season, episode, episode_title}`` from a history record.

    Primary source is the ``subtitle`` written by ``mark_watched``
    (``"S02E04 · Title"``). When it is missing or unparsable, falls back
    to :func:`core.media_manager.parse_episode` on the record path
    (filename only, guarded). Returns ``None`` when nothing reliable
    can be determined — never guesses.
    """
    subtitle = str(record.get("subtitle") or "").strip()
    if subtitle:
        match = _SUBTITLE_RE.match(subtitle)
        if match:
            season = int(match.group(1))
            episode = int(match.group(2))
            title = (match.group(3) or "").strip() or None
            return {"season": season, "episode": episode, "episode_title": title}

    path = str(record.get("path") or "").strip()
    if not path:
        return None
    try:
        from core.media_manager import parse_episode

        parsed = parse_episode(Path(path), Path(path).parent)
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/history_progress.py:parse_history_episode fallo ignorado: %r", exc)
        return None
    raw_season = parsed.get("season")
    raw_episode = parsed.get("episode")
    if raw_season is None or raw_episode is None:
        return None
    try:
        parsed_season = int(raw_season)
        parsed_episode = int(raw_episode)
    except (TypeError, ValueError):
        return None
    title = parsed.get("episode_title") or None
    return {"season": parsed_season, "episode": parsed_episode, "episode_title": title}


def series_line(season: int, episode: int) -> str:
    """Human-readable season/episode line, e.g. ``Temporada 2 · Episodio 4``."""
    return f"Temporada {season} · Episodio {episode}"


def next_label(season: int, episode: int) -> str:
    """Label for an identified next episode."""
    return f"Siguiente: Temporada {season} · Episodio {episode}"


def _episode_order_key(ep: Mapping[str, Any]) -> tuple[int, int, str]:
    """Numeric (season, episode) ordering; unknowns sort last."""

    def _num(value: Any, fallback: int) -> int:
        try:
            number = int(value)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return fallback
        return number if number >= 0 else fallback

    season = ep.get("season")
    episode = ep.get("episode")
    return (
        _num(season, 10**6) if season is not None else 1,
        _num(episode, 10**6) if episode is not None else 10**6,
        str(ep.get("path") or ""),
    )


def find_next_episode(
    current: Mapping[str, Any],
    episodes: Sequence[Mapping[str, Any]],
) -> dict[str, Any] | None:
    """Return the episode following ``current`` in real numeric order.

    ``episodes`` are the already-known episodes of the same show
    (typically from the scanned library, ordered here by
    ``(season, episode)``). ``current`` is matched by file ``path``
    first, then by ``(season, episode)`` as a fallback for moved files.
    Returns the literally next item (``ordered[i + 1]``) so season
    changes need no special casing and nothing is ever skipped or
    invented. ``None`` when there is no identifiable next episode.
    """
    if not episodes:
        return None
    ordered = sorted(episodes, key=_episode_order_key)

    current_path = str(current.get("path") or "")
    index: int | None = None
    if current_path:
        for i, ep in enumerate(ordered):
            if str(ep.get("path") or "") == current_path:
                index = i
                break
    if index is None:
        try:
            season = int(current.get("season"))  # type: ignore[arg-type]
            episode = int(current.get("episode"))  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return None
        for i, ep in enumerate(ordered):
            try:
                if int(ep.get("season")) == season and int(ep.get("episode")) == episode:  # type: ignore[arg-type]
                    index = i
                    break
            except (TypeError, ValueError):
                continue
    if index is None:
        return None
    if index + 1 < len(ordered):
        nxt = ordered[index + 1]
        return dict(nxt)
    return None


def series_tracking(
    has_info: bool,
    next_episode: Mapping[str, Any] | None,
    library_known: bool,
) -> dict[str, str]:
    """Tracking chip for a series history record.

    - ``en_curso`` ("En curso"): a real next episode was identified.
    - ``al_dia`` ("Al día"): episode info exists, the show is known in the
      library and there is nothing after the current episode.
    - ``desconocido`` ("Seguimiento no disponible"): anything else — never
      claim a position without data.
    """
    if has_info and next_episode is not None:
        return {"state": "en_curso", "label": "En curso"}
    if has_info and library_known and next_episode is None:
        return {"state": "al_dia", "label": "Al día"}
    return {"state": "desconocido", "label": "Seguimiento no disponible"}


def _watched_ts(value: Any) -> float:
    """Segundos epoch de ``watched_at``; -inf si ausente/inválido."""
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


def episode_in_progress(ep: Mapping[str, Any]) -> bool:
    """True si el episodio está a medias (``en_progreso`` 0-95%)."""
    try:
        state = movie_progress(
            ep.get("progress_ms"),
            ep.get("duration_ms"),
            ep.get("watched_at"),
        ).get("state")
        return state == "en_progreso"
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/history_progress.py:episode_in_progress fallo ignorado: %r", exc)
        return False


def select_resume_episode(
    episodes: Iterable[Mapping[str, Any]],
    watched_paths: set[str] | None = None,
) -> dict[str, Any] | None:
    """Episodio a reanudar/reproducir para una serie (lógica compartida).

    Orden canónico (S, E) y prioridades:

    1. Episodio a medias (``en_progreso``) más reciente por ``watched_at``.
       Es el caso "estaba viendo S07E24, salgo y vuelvo": antes se
       devolvía el primer episodio nunca abierto (p. ej. S01E07) porque
       el episodio en curso ya estaba en el historial y se saltaba.
    2. Primer episodio nunca abierto (conserva el comportamiento
       histórico para series nuevas).
    3. Como último recurso, el primero en orden (re-ver una serie ya
       completa en vez de devolver ``None`` y desactivar el botón).
    """
    ordered = sorted(
        [ep for ep in (episodes or []) if isinstance(ep, Mapping)],
        key=_episode_order_key,
    )
    if not ordered:
        return None
    best: Mapping[str, Any] | None = None
    best_ts = float("-inf")
    for ep in ordered:
        if not episode_in_progress(ep):
            continue
        ts = _watched_ts(ep.get("watched_at"))
        if best is None or ts > best_ts:
            best = ep
            best_ts = ts
    if best is not None:
        return dict(best)
    if watched_paths is not None:
        try:
            known = {str(p) for p in watched_paths if p is not None}
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/history_progress.py:<módulo> fallo ignorado: %r", exc)
            known = set()
        for ep in ordered:
            try:
                path = str(ep.get("path") or "")
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("core/history_progress.py:<módulo> fallo ignorado: %r", exc)
                continue
            if path and path not in known:
                return dict(ep)
            if not path:
                return dict(ep)
        # Todos vistos y ninguno a medias: re-ver desde el inicio.
        return dict(ordered[0])
    return dict(ordered[0])


# ----------------------------------------------------------------------
# Modelo de entradas del Historial (rediseño): agrupación de series,
# filtros, ordenación y paginación. Puro: sin Qt, sin E/S, sin red.
# Opera sobre los "display" de ``OcioTab._history_display`` y conserva
# los registros originales intactos (la agrupación es solo de vista).
# ----------------------------------------------------------------------

HISTORY_PAGE_SIZE = 50


def normalize_search_text(value: Any) -> str:
    """Texto de búsqueda: minúsculas, sin acentos, espacios colapsados."""
    text = str(value or "")
    folded = "".join(
        ch for ch in unicodedata.normalize("NFKD", text) if not unicodedata.combining(ch)
    ).lower()
    return re.sub(r"\s+", " ", folded).strip()


def _canonical_show_key(title: Any) -> str:
    """Clave canónica de serie (misma normalización que la biblioteca)."""
    try:
        from core.media_manager import show_key

        return str(show_key(str(title or "")) or "")
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/history_progress.py:_canonical_show_key fallo ignorado: %r", exc)
        return re.sub(r"[^a-z0-9]+", "", normalize_search_text(title))


def _parse_dt(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            return datetime.fromtimestamp(float(value), tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    else:
        text = str(value).strip()
        if not text:
            return None
        try:
            dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def format_relative_date(value: Any, now: datetime | None = None) -> str:
    """Fecha relativa en español: «Hoy 21:14», «Ayer 09:02», «hace 3 días».

    Fechas más viejas (≥7 días) o inválidas caen a ``dd/mm/aaaa`` / «—»:
    nunca se inventa una fecha.
    """
    dt = _parse_dt(value)
    if dt is None:
        return "—"
    try:
        local = dt.astimezone()
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/history_progress.py:format_relative_date fallo ignorado: %r", exc)
        local = dt
    ref = now or datetime.now().astimezone()
    if ref.tzinfo is None:
        ref_local = ref
    else:
        try:
            ref_local = ref.astimezone()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/history_progress.py:format_relative_date fallo ignorado: %r", exc)
            ref_local = ref
    delta_days = (ref_local.date() - local.date()).days
    time_text = local.strftime("%H:%M")
    if delta_days == 0:
        return f"Hoy {time_text}"
    if delta_days == 1:
        return f"Ayer {time_text}"
    if 2 <= delta_days < 7 and delta_days >= 0:
        return f"hace {delta_days} días"
    if delta_days < 0:
        return local.strftime("%d/%m/%Y")
    return local.strftime("%d/%m/%Y")


def format_duration_ms(duration_ms: Any) -> str:
    """«1 h 42 min» / «45 min» desde ms; vacío si no hay duración válida."""
    try:
        ms = _to_int(duration_ms)
    except ValueError:
        return ""
    if ms is None or ms <= 0:
        return ""
    total_min = int(round(ms / 60000.0))
    if total_min < 60:
        return f"{total_min} min"
    hours, minutes = divmod(total_min, 60)
    return f"{hours} h {minutes:02d} min"


def remaining_text(progress_ms: Any, duration_ms: Any) -> str:
    """«Quedan 18 min» solo con progreso+duración reales y en curso."""
    try:
        progress = _to_int(progress_ms)
        duration = _to_int(duration_ms)
    except ValueError:
        return ""
    if progress is None or duration is None or duration <= 0 or progress <= 0:
        return ""
    if progress / duration >= COMPLETION_THRESHOLD:
        return ""
    return f"Quedan {format_duration_ms(duration - progress)}"


def _display_watched_ts(display: Mapping[str, Any]) -> float:
    item = dict(display.get("item") or {}) if isinstance(display.get("item"), Mapping) else {}
    return _watched_ts(item.get("watched_at") or display.get("watched_at"))


def _display_progress(display: Mapping[str, Any]) -> dict[str, Any]:
    progress = display.get("progress")
    if isinstance(progress, dict):
        return dict(progress)
    item = dict(display.get("item") or {}) if isinstance(display.get("item"), Mapping) else {}
    return movie_progress(
        item.get("progress_ms"), item.get("duration_ms"), item.get("watched_at")
    )


def _display_episode_sort_key(display: Mapping[str, Any]) -> tuple[int, int, float]:
    series = dict(display.get("series") or {}) if isinstance(display.get("series"), Mapping) else {}
    season = series.get("season")
    episode = series.get("episode")
    item = dict(display.get("item") or {}) if isinstance(display.get("item"), Mapping) else {}

    def _num(value: Any, fallback: int) -> int:
        try:
            number = int(value)  # type: ignore[arg-type]
            return number if number >= 0 else fallback
        except (TypeError, ValueError):
            return fallback

    return (
        _num(season, 10**6) if season is not None else 10**6,
        _num(episode, 10**6) if episode is not None else 10**6,
        _display_watched_ts(display) if item else 0.0,
    )


def _entry_search_text(title: str, episodes: list[dict[str, Any]]) -> str:
    parts: list[str] = [title]
    for ep in episodes:
        item = dict(ep.get("item") or {}) if isinstance(ep.get("item"), Mapping) else {}
        series = dict(ep.get("series") or {}) if isinstance(ep.get("series"), Mapping) else {}
        parts.append(str(ep.get("title") or ""))
        parts.append(str(series.get("episode_title") or ""))
        parts.append(str(series.get("line") or ""))
        parts.append(str(item.get("path") or ""))
    return normalize_search_text(" ".join(parts))


def build_history_entries(
    displays: Iterable[Mapping[str, Any]] | None,
) -> list[dict[str, Any]]:
    """Agrupa displays en entradas de vista (1 por película/pista, 1 por serie).

    Cada entrada conserva ``display`` (representante), ``episodes`` (los
    displays del grupo, ordenados S/E), ``item``/``next_item`` listos para
    reproducir, estado agregado y textos de acción principal derivados
    solo de datos reales. Sin E/S: la disponibilidad del fichero llega ya
    calculada en ``file_exists`` cuando el llamante la conoce.
    """
    try:
        all_displays = [dict(d) for d in (displays or []) if isinstance(d, Mapping)]
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/history_progress.py:<módulo> fallo ignorado: %r", exc)
        return []

    groups: dict[str, list[dict[str, Any]]] = {}
    order: list[str] = []
    singles: list[dict[str, Any]] = []
    for display in all_displays:
        kind = str(display.get("kind") or "movie")
        if kind == "series":
            key = _canonical_show_key(display.get("title"))
            item = dict(display.get("item") or {}) if isinstance(display.get("item"), Mapping) else {}
            if not key:
                key = f"__path__:{item.get('path') or display.get('title')}"
            if key not in groups:
                groups[key] = []
                order.append(key)
            groups[key].append(display)
        else:
            singles.append(display)

    entries: list[dict[str, Any]] = []
    for display in singles:
        entries.append(_single_entry(display))
    for key in order:
        episodes_raw = groups[key]
        if len(episodes_raw) == 1:
            entries.append(_series_entry(episodes_raw[0], list(episodes_raw), key))
        else:
            entries.append(_series_entry(episodes_raw[0], episodes_raw, key))

    entries.sort(key=lambda e: (-_watched_ts(e.get("watched_at")), str(e.get("title") or "").lower()))
    return entries


def _single_entry(display: dict[str, Any]) -> dict[str, Any]:
    item = dict(display.get("item") or {}) if isinstance(display.get("item"), Mapping) else {}
    progress = _display_progress(display)
    state = str(progress.get("state") or "neutral")
    if state == "en_progreso":
        primary_action, primary_text = "continue", "▶ Continuar viendo"
    elif state == "vista":
        primary_action, primary_text = "replay", "▶ Ver de nuevo"
    else:
        primary_action, primary_text = "play", "▶ Reproducir"
    return {
        "entry_id": str(item.get("path") or display.get("title") or ""),
        "kind": str(display.get("kind") or item.get("kind") or "movie"),
        "title": str(display.get("title") or item.get("title") or "Sin título"),
        "year": display.get("year") or item.get("year"),
        "poster": display.get("poster"),
        "date_text": display.get("date_text") or "",
        "watched_at": item.get("watched_at") or display.get("watched_at"),
        "progress": progress,
        "state_key": state,
        "state_label": str(progress.get("label") or ""),
        "series": display.get("series"),
        "next_item": display.get("next_item"),
        "item": item,
        "display": display,
        "episodes": [display],
        "episode_count": 1,
        "watched_episode_count": 1 if (item.get("progress_ms") or 0) else 0,
        "primary_action": primary_action,
        "primary_text": primary_text,
        "primary_item": item,
        "file_exists": display.get("file_exists", True),
        "search_text": _entry_search_text(str(display.get("title") or ""), [display]),
    }


def _series_entry(
    _first: dict[str, Any], episodes_raw: list[dict[str, Any]], key: str
) -> dict[str, Any]:
    ordered = sorted(episodes_raw, key=_display_episode_sort_key)
    # Representante: episodio visto más recientemente.
    rep = max(episodes_raw, key=_display_watched_ts)
    rep_item = dict(rep.get("item") or {}) if isinstance(rep.get("item"), Mapping) else {}
    rep_progress = _display_progress(rep)
    rep_series = dict(rep.get("series") or {}) if isinstance(rep.get("series"), Mapping) else {}

    # Episodio a medias más reciente (prioridad de reanudación, como
    # ``select_resume_episode``): manda sobre el representativo.
    in_progress = [
        ep for ep in episodes_raw if _display_progress(ep).get("state") == "en_progreso"
    ]
    resume_ep = (
        max(in_progress, key=_display_watched_ts) if in_progress else None
    )
    next_item = rep.get("next_item") if isinstance(rep.get("next_item"), dict) else None
    # Si no hay resume a medias, el siguiente real del representative.
    if resume_ep is not None:
        primary_ep = resume_ep
        primary_action, primary_text = "continue", "▶ Continuar viendo"
        progress = _display_progress(resume_ep)
        state_key, state_label = "en_progreso", "En curso"
    elif next_item is not None:
        primary_ep = rep
        primary_action, primary_text = "next", "▶ Siguiente episodio"
        progress = rep_progress
        state_key, state_label = "en_curso", "En curso"
    elif str(rep_progress.get("state")) == "vista" or str(
        (rep_series.get("tracking") or {}).get("state") or ""
    ) == "al_dia":
        primary_ep = ordered[0] if ordered else rep
        primary_action, primary_text = "replay", "▶ Ver de nuevo"
        progress = rep_progress
        if str((rep_series.get("tracking") or {}).get("state") or "") == "al_dia":
            state_key, state_label = "al_dia", "Al día"
        else:
            state_key, state_label = "vista", "Vista"
    else:
        primary_ep = rep
        primary_action, primary_text = "play", "▶ Reproducir"
        progress = rep_progress
        state_key = str(rep_progress.get("state") or "neutral")
        state_label = str(rep_progress.get("label") or "")

    primary_item = (
        dict(next_item)
        if primary_action == "next" and next_item is not None
        else dict((primary_ep.get("item") or {}) if isinstance(primary_ep.get("item"), Mapping) else {})
    )
    watched_paths = {
        str((ep.get("item") or {}).get("path") or "")  # type: ignore[union-attr]
        for ep in episodes_raw
        if isinstance(ep.get("item"), Mapping) and (ep.get("item") or {}).get("progress_ms")
    }
    series_info: dict[str, Any] = dict(rep_series)
    series_info["episode_count"] = len({str((ep.get("item") or {}).get("path") or "") for ep in episodes_raw if isinstance(ep.get("item"), Mapping)})
    series_info["watched_episode_count"] = len(watched_paths)
    title = str(rep.get("title") or "Sin título")
    return {
        "entry_id": f"series:{key}",
        "kind": "series",
        "title": title,
        "year": rep.get("year") or rep_item.get("year"),
        "poster": rep.get("poster"),
        "date_text": rep.get("date_text") or "",
        "watched_at": rep_item.get("watched_at") or rep.get("watched_at"),
        "progress": progress,
        "state_key": state_key,
        "state_label": state_label,
        "series": series_info,
        "next_item": next_item,
        "item": rep_item,
        "display": rep,
        "episodes": ordered,
        "episode_count": len(ordered),
        "watched_episode_count": len(watched_paths),
        "primary_action": primary_action,
        "primary_text": primary_text,
        "primary_item": primary_item,
        "primary_display": primary_ep,
        "file_exists": rep.get("file_exists", True),
        "search_text": _entry_search_text(title, ordered),
    }


def entry_percent(entry: Mapping[str, Any]) -> int:
    progress = entry.get("progress") if isinstance(entry.get("progress"), Mapping) else {}
    percent = progress.get("percent")  # type: ignore[union-attr]
    if isinstance(percent, (int, float)) and not isinstance(percent, bool):
        return max(0, min(100, int(percent)))
    return 0


def _entry_in_continue(entry: Mapping[str, Any]) -> bool:
    # La música no tiene «continuar viendo»: una canción a medias no es
    # un visionado en curso (sale en la lista completa de Historial).
    if str(entry.get("kind") or "") == "music":
        return False
    return entry.get("primary_action") in ("continue", "next") or entry.get(
        "state_key"
    ) in ("en_progreso", "en_curso")


def filter_history_entries(
    entries: Iterable[Mapping[str, Any]] | None,
    *,
    kind: str = "all",
    state: str = "all",
    text: str = "",
) -> list[dict[str, Any]]:
    """Filtra entradas por tipo, estado y texto (sin acentos). Puro."""
    result = [dict(e) for e in (entries or []) if isinstance(e, Mapping)]
    kind_key = str(kind or "all")
    if kind_key != "all":
        result = [e for e in result if str(e.get("kind") or "") == kind_key]
    state_key = str(state or "all")
    if state_key == "continue":
        result = [e for e in result if _entry_in_continue(e)]
    elif state_key == "seen":
        result = [
            e for e in result if str(e.get("state_key") or "") in ("vista", "al_dia")
        ]
    elif state_key == "unfinished":
        result = [
            e
            for e in result
            if str(e.get("state_key") or "") not in ("vista", "al_dia")
        ]
    needle = normalize_search_text(text)
    if needle:
        result = [
            e
            for e in result
            if needle in str(e.get("search_text") or normalize_search_text(e.get("title")))
        ]
    return result


def sort_history_entries(
    entries: Iterable[Mapping[str, Any]] | None, mode: str = "recent"
) -> list[dict[str, Any]]:
    """Ordena copias: recent (defecto) | title | progress. Estable."""
    result = [dict(e) for e in (entries or []) if isinstance(e, Mapping)]
    mode_key = str(mode or "recent")
    if mode_key == "title":
        result.sort(
            key=lambda e: (
                normalize_search_text(e.get("title")),
                -_watched_ts(e.get("watched_at")),
            )
        )
    elif mode_key == "progress":
        result.sort(
            key=lambda e: (-entry_percent(e), -_watched_ts(e.get("watched_at")))
        )
    else:
        result.sort(
            key=lambda e: (
                -_watched_ts(e.get("watched_at")),
                normalize_search_text(e.get("title")),
            )
        )
    return result


def paginate_history_entries(
    entries: Iterable[Mapping[str, Any]] | None,
    page: int = 1,
    per_page: int = HISTORY_PAGE_SIZE,
) -> tuple[list[dict[str, Any]], int, int]:
    """Devuelve ``(items, page_acotada, total_paginas)``. Página 1-based."""
    items_all = [dict(e) for e in (entries or []) if isinstance(e, Mapping)]
    per = max(1, int(per_page or HISTORY_PAGE_SIZE))
    total_pages = max(1, (len(items_all) + per - 1) // per)
    try:
        current = int(page)
    except (TypeError, ValueError):
        current = 1
    current = max(1, min(total_pages, current))
    start = (current - 1) * per
    return items_all[start : start + per], current, total_pages
