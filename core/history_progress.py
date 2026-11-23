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

import math
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping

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
    except Exception:
        return None
    season = parsed.get("season")
    episode = parsed.get("episode")
    if season is None or episode is None:
        return None
    try:
        season_n = int(season)
        episode_n = int(episode)
    except (TypeError, ValueError):
        return None
    title = parsed.get("episode_title") or None
    return {"season": season_n, "episode": episode_n, "episode_title": title}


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
    episodes: list[Mapping[str, Any]],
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
    except Exception:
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
        except Exception:
            known = set()
        for ep in ordered:
            try:
                path = str(ep.get("path") or "")
            except Exception:
                continue
            if path and path not in known:
                return dict(ep)
            if not path:
                return dict(ep)
        # Todos vistos y ninguno a medias: re-ver desde el inicio.
        return dict(ordered[0])
    return dict(ordered[0])
