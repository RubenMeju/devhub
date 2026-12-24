"""Estadísticas de visionado (Fase B). Puro: sin Qt, sin I/O, sin red.

Entrada: sesiones de ``core.watch_sessions.read_sessions`` + historial
de ``MediaManager.get_history``. Salida: dict listo para la vista.

Definiciones (documentadas para la UI):

- Día activo: >= 10 min (600 s) reproducidos ese día, zona local. Se usa
  el campo ``date`` de la sesión (asignado al inicio en Fase A).
- Racha actual: días activos consecutivos terminando hoy; si hoy aún no
  es activo pero ayer sí, termina ayer. En otro caso es 0.
- Sesiones que cruzan medianoche: se asignan ENTERAS a la fecha de
  inicio (``date``). No se parten: es simple, honesto y auditable.
- Semana: últimos 7 días naturales incluyendo hoy. Mes/año: naturales.
- Comparativas: ventanas rolling de igual longitud que el periodo
  (7d vs 7d anteriores, 30d vs 30d anteriores, 12m vs 12m anteriores).
  Así el periodo actual, aún en curso, se compara con uno completo.
- Episodios por serie: retroactivo desde ``media_history.json``
  (registros ``kind == "series"`` con ``progress_ms > 0``, agrupados por
  título, episodios distintos por ``subtitle`` o ``path``). NO incluye
  horas anteriores: la UI lo etiqueta como retroactivo.
"""

from __future__ import annotations

import logging

from datetime import date as _date
from datetime import datetime as _datetime
from datetime import timedelta as _timedelta
from typing import Any, Iterable, Mapping

#: Segundos para que un día cuente como activo (10 min).
logger = logging.getLogger(__name__)

ACTIVE_DAY_SECONDS = 600

#: Orden de los periodos que ofrece la vista.
PERIODS = ("7d", "30d", "12m")

# Alias ES <-> EN de una misma serie (clave normalizada -> canónica).
# Duplica core.media_manager._SHOW_ALIASES sin importar Qt: stats debe
# seguir siendo puro. "Hijos de la anarquía" y "Sons of Anarchy" cuentan
# como la misma serie venga de Descargadas o de la biblioteca.
_SERIES_ALIASES = {
    "hijosdelaanarquia": "sonsofanarchy",
}


def _series_canonical(name: Any) -> str:
    """Clave canónica para agrupar una serie (alias ES/EN incluidos)."""
    try:
        import re as _re
        import unicodedata as _ud

        text = str(name or "")
        folded = "".join(
            ch for ch in _ud.normalize("NFKD", text) if not _ud.combining(ch)
        ).lower()
        key = _re.sub(r"[^a-z0-9]+", "", folded)
        return _SERIES_ALIASES.get(key, key) or key
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/stats.py:_series_canonical fallo ignorado: %r", exc)
        try:
            return str(name or "").strip().lower()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/stats.py:_series_canonical fallo ignorado: %r", exc)
            return ""

_MONTHS_ES = (
    "ene", "feb", "mar", "abr", "may", "jun",
    "jul", "ago", "sep", "oct", "nov", "dic",
)
_WEEKDAYS_ES = (
    "lunes", "martes", "miércoles", "jueves",
    "viernes", "sábado", "domingo",
)


def _parse_day(value: Any) -> _date | None:
    try:
        return _date.fromisoformat(str(value)[:10])
    except (ValueError, TypeError):
        return None


def _parse_started_at(value: Any) -> _datetime | None:
    """ISO 8601 con offset local. ``None`` si no se puede interpretar."""
    text = str(value or "").strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        return _datetime.fromisoformat(text)
    except (ValueError, TypeError):
        return None


def _shift_month(ref: _date, delta: int) -> tuple[int, int]:
    """Desplaza ``delta`` meses desde ``ref`` y devuelve ``(año, mes)``."""
    total = ref.year * 12 + (ref.month - 1) + int(delta)
    year, month = divmod(total, 12)
    return year, month + 1


def _month_key(ref: _date, delta: int) -> str:
    year, month = _shift_month(ref, delta)
    return f"{year:04d}-{month:02d}"


def _comparison(current: float, previous: float) -> dict[str, Any]:
    """Compara dos ventanas de igual longitud sin dividir entre cero."""
    try:
        current = float(current)
        previous = float(previous)
    except (TypeError, ValueError):
        current = previous = 0.0
    delta = current - previous
    if previous > 0:
        pct: float | None = round(delta / previous * 100.0, 1)
    else:
        pct = None
    if abs(delta) < 1e-9:
        direction = "flat"
    elif delta > 0:
        direction = "up"
    else:
        direction = "down"
    return {
        "current_seconds": current,
        "previous_seconds": previous,
        "delta_seconds": delta,
        "delta_pct": pct,
        "direction": direction,
    }


def _daily_buckets(days: list[_date], per_day: Mapping[str, float]) -> list[dict[str, Any]]:
    buckets: list[dict[str, Any]] = []
    for day in days:
        try:
            iso = day.isoformat()
            buckets.append(
                {
                    "key": iso,
                    "date": iso,
                    "label": str(day.day),
                    "seconds": per_day.get(iso, 0.0),
                }
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/stats.py:_daily_buckets fallo ignorado: %r", exc)
            continue
    return buckets


def _month_buckets(ref: _date, per_day: Mapping[str, float]) -> list[dict[str, Any]]:
    totals: dict[str, float] = {}
    for iso, total in per_day.items():
        try:
            totals[str(iso)[:7]] = totals.get(str(iso)[:7], 0.0) + float(total)
        except (TypeError, ValueError):
            continue
    buckets: list[dict[str, Any]] = []
    for delta in range(-11, 1):
        year, month = _shift_month(ref, delta)
        key = f"{year:04d}-{month:02d}"
        buckets.append(
            {
                "key": key,
                "date": key,
                "label": _MONTHS_ES[month - 1],
                "seconds": totals.get(key, 0.0),
            }
        )
    return buckets


def _sum_days(per_day: Mapping[str, float], start: _date, end: _date) -> float:
    total = 0.0
    cursor = start
    while cursor <= end:
        try:
            total += float(per_day.get(cursor.isoformat(), 0.0))
        except (TypeError, ValueError):
            pass
        cursor += _timedelta(days=1)
    return total


def _sum_months(per_day: Mapping[str, float], ref: _date, start_delta: int, end_delta: int) -> float:
    keys = {_month_key(ref, delta) for delta in range(start_delta, end_delta + 1)}
    total = 0.0
    for iso, seconds in per_day.items():
        if str(iso)[:7] in keys:
            try:
                total += float(seconds)
            except (TypeError, ValueError):
                continue
    return total


def compute_stats(
    sessions: Iterable[Mapping[str, Any]] | None,
    history: Iterable[Mapping[str, Any]] | None = None,
    today: _date | None = None,
) -> dict[str, Any]:
    """Calcula todas las cifras. Nunca lanza ante datos corruptos."""
    try:
        ref = today if today is not None else _date.today()
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/stats.py:<módulo> fallo ignorado: %r", exc)
        ref = _date.today()

    per_day: dict[str, float] = {}
    per_key: dict[tuple[str, str], float] = {}
    # Segundos por nombre original dentro de cada serie canónica
    # (alias ES/EN): "Hijos..." y "Sons..." suman juntas y se muestran
    # con el nombre con más segundos (estable ante empates).
    _series_name_secs: dict[str, dict[str, float]] = {}
    weekday_seconds: dict[int, float] = {}
    hour_seconds: dict[int, float] = {}
    session_lengths: list[float] = []
    try:
        items = list(sessions or [])
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/stats.py:<módulo> fallo ignorado: %r", exc)
        items = []
    for sess in items:
        try:
            if not isinstance(sess, Mapping):
                continue
            day = _parse_day(sess.get("date"))
            try:
                seconds = float(sess.get("seconds_played") or 0)
            except (TypeError, ValueError):
                continue
            if day is None or seconds <= 0:
                continue
            # Sin estadísticas de música: una sesión con kind explícito
            # distinto de movie/series (p. ej. "music") no suma a totales,
            # rachas ni rankings. Sin kind se conserva el histórico
            # (movie, como siempre).
            _sess_kind = sess.get("kind")
            if _sess_kind is not None and str(_sess_kind) not in ("movie", "series"):
                continue
            key = day.isoformat()
            per_day[key] = per_day.get(key, 0.0) + seconds
            session_lengths.append(seconds)
            started = _parse_started_at(sess.get("started_at"))
            if started is not None:
                weekday_seconds[started.weekday()] = (
                    weekday_seconds.get(started.weekday(), 0.0) + seconds
                )
                hour_seconds[started.hour] = (
                    hour_seconds.get(started.hour, 0.0) + seconds
                )
            kind = str(sess.get("kind") or "movie")
            if kind not in ("movie", "series"):
                kind = "movie"
            if kind == "series":
                name = str(sess.get("show") or sess.get("title") or "")
            else:
                name = str(sess.get("title") or "")
            name = name.strip()
            if name:
                if kind == "series":
                    key_name = _series_canonical(name)
                    k = (kind, key_name)
                    per_key[k] = per_key.get(k, 0.0) + seconds
                    try:
                        bucket = _series_name_secs.setdefault(key_name, {})
                        bucket[name] = bucket.get(name, 0.0) + seconds
                    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                        logger.debug("core/stats.py:<módulo> fallo ignorado: %r", exc)
                else:
                    k = (kind, name)
                    per_key[k] = per_key.get(k, 0.0) + seconds
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/stats.py:<módulo> fallo ignorado: %r", exc)
            continue

    active = {
        day for day, total in per_day.items() if total >= ACTIVE_DAY_SECONDS
    }

    def _is_active(day: _date) -> bool:
        return day.isoformat() in active

    # Racha actual: hoy, o ayer si hoy aún no es activo.
    end = ref if _is_active(ref) else None
    if end is None:
        yesterday = ref - _timedelta(days=1)
        if _is_active(yesterday):
            end = yesterday
    streak_current = 0
    if end is not None:
        cursor = end
        while _is_active(cursor):
            streak_current += 1
            cursor = cursor - _timedelta(days=1)

    # Mejor racha sobre días activos ordenados.
    streak_best = 0
    ordered = sorted(active)
    run = 0
    prev: _date | None = None
    for iso in ordered:
        day = _parse_day(iso)
        if day is None:
            continue
        if prev is not None and day == prev + _timedelta(days=1):
            run += 1
        else:
            run = 1
        prev = day
        streak_best = max(streak_best, run)

    def _sum_range(days: list[_date]) -> float:
        total = 0.0
        for day in days:
            try:
                total += per_day.get(day.isoformat(), 0.0)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("core/stats.py:_sum_range fallo ignorado: %r", exc)
                continue
        return total

    last7 = [ref - _timedelta(days=i) for i in range(6, -1, -1)]
    prev7 = [ref - _timedelta(days=i) for i in range(13, 6, -1)]
    last30 = [ref - _timedelta(days=i) for i in range(29, -1, -1)]
    prev30 = [ref - _timedelta(days=i) for i in range(59, 29, -1)]
    week_seconds = _sum_range(last7)
    prev_week_seconds = _sum_range(prev7)
    last30_seconds = _sum_range(last30)
    prev30_seconds = _sum_range(prev30)
    try:
        month_seconds = sum(
            total
            for iso, total in per_day.items()
            if iso[:7] == ref.isoformat()[:7]
        )
        year_seconds = sum(
            total
            for iso, total in per_day.items()
            if iso[:4] == ref.isoformat()[:4]
        )
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/stats.py:<módulo> fallo ignorado: %r", exc)
        month_seconds = 0.0
        year_seconds = 0.0
    prev_year_seconds = sum(
        total
        for iso, total in per_day.items()
        if iso[:4] == str(ref.year - 1)
    )
    last12m_seconds = _sum_months(per_day, ref, -11, 0)
    prev12m_seconds = _sum_months(per_day, ref, -23, -12)
    total_seconds = sum(per_day.values())

    # Display: la clave canónica vuelve al nombre con más segundos.
    def _best_series_name(canonical: str) -> str:
        try:
            bucket = _series_name_secs.get(canonical, {})
            if not bucket:
                return canonical
            return sorted(
                bucket.items(), key=lambda kv: (-float(kv[1]), str(kv[0]).lower())
            )[0][0]
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/stats.py:_best_series_name fallo ignorado: %r", exc)
            return canonical

    per_display: dict[tuple[str, str], float] = {}
    for (kind, key), total in per_key.items():
        try:
            disp = _best_series_name(key) if kind == "series" else key
            per_display[(kind, disp)] = per_display.get((kind, disp), 0.0) + float(total)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/stats.py:<módulo> fallo ignorado: %r", exc)
            continue

    most: dict[str, Any] = {"kind": None, "title": None, "seconds": 0}
    try:
        for (kind, name), total in per_display.items():
            if total > float(most["seconds"]):
                most = {"kind": kind, "title": name, "seconds": total}
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/stats.py:<módulo> fallo ignorado: %r", exc)

    top_rows = sorted(
        per_display.items(),
        key=lambda item: (-float(item[1]), str(item[0][1]).lower()),
    )[:5]

    movie_seconds = 0.0
    series_seconds = 0.0
    for (kind, _name), total in per_key.items():
        try:
            if kind == "series":
                series_seconds += float(total)
            else:
                movie_seconds += float(total)
        except (TypeError, ValueError):
            continue
    split_total = movie_seconds + series_seconds
    movie_pct = round(movie_seconds / split_total * 100.0, 1) if split_total > 0 else 0.0
    series_pct = round(100.0 - movie_pct, 1) if split_total > 0 else 0.0

    busiest_weekday: dict[str, Any] | None = None
    if weekday_seconds:
        index = max(weekday_seconds, key=lambda k: weekday_seconds[k])
        busiest_weekday = {
            "index": int(index),
            "name": _WEEKDAYS_ES[index],
            "seconds": weekday_seconds[index],
        }
    busiest_hour: dict[str, Any] | None = None
    if hour_seconds:
        hour = max(hour_seconds, key=lambda k: hour_seconds[k])
        busiest_hour = {"hour": int(hour), "seconds": hour_seconds[hour]}

    avg_per_active_day = (
        total_seconds / len(active) if active else 0.0
    )
    longest_session = max(session_lengths) if session_lengths else 0.0
    active_days_30d = sum(
        1 for day in last30 if _is_active(day)
    )

    buckets_7d = _daily_buckets(last7, per_day)
    buckets_30d = _daily_buckets(last30, per_day)
    buckets_12m = _month_buckets(ref, per_day)

    comparisons = {
        "7d": _comparison(week_seconds, prev_week_seconds),
        "30d": _comparison(last30_seconds, prev30_seconds),
        "12m": _comparison(last12m_seconds, prev12m_seconds),
        "year": _comparison(year_seconds, prev_year_seconds),
    }
    periods = {
        "7d": {
            "key": "7d",
            "title": "Últimos 7 días",
            "comparison_label": "vs 7 días anteriores",
            "buckets": buckets_7d,
            "total_seconds": week_seconds,
            "comparison": comparisons["7d"],
        },
        "30d": {
            "key": "30d",
            "title": "Últimos 30 días",
            "comparison_label": "vs 30 días anteriores",
            "buckets": buckets_30d,
            "total_seconds": last30_seconds,
            "comparison": comparisons["30d"],
        },
        "12m": {
            "key": "12m",
            "title": "Últimos 12 meses",
            "comparison_label": "vs 12 meses anteriores",
            "buckets": buckets_12m,
            "total_seconds": last12m_seconds,
            "comparison": comparisons["12m"],
        },
    }

    episodes = _episodes_by_show(history)

    def _hours(seconds: float) -> float:
        try:
            return round(float(seconds) / 3600.0, 1)
        except (TypeError, ValueError):
            return 0.0

    return {
        "total_seconds": total_seconds,
        "total_hours": _hours(total_seconds),
        "week_seconds": week_seconds,
        "week_hours": _hours(week_seconds),
        "month_seconds": month_seconds,
        "month_hours": _hours(month_seconds),
        "year_seconds": year_seconds,
        "year_hours": _hours(year_seconds),
        "most_watched": {
            "kind": most["kind"],
            "title": most["title"],
            "seconds": most["seconds"],
            "hours": _hours(most["seconds"]),
        },
        "top_content": [
            {
                "kind": kind,
                "title": name,
                "seconds": total,
                "hours": _hours(total),
            }
            for (kind, name), total in top_rows
        ],
        "split": {
            "movie_seconds": movie_seconds,
            "series_seconds": series_seconds,
            "movie_hours": _hours(movie_seconds),
            "series_hours": _hours(series_seconds),
            "movie_pct": movie_pct,
            "series_pct": series_pct,
            "has_data": split_total > 0,
        },
        "metrics": {
            "sessions_count": len(session_lengths),
            "longest_session_seconds": longest_session,
            "longest_session_hours": _hours(longest_session),
            "avg_per_active_day_seconds": avg_per_active_day,
            "avg_per_active_day_hours": _hours(avg_per_active_day),
            "active_days": len(active),
            "active_days_30d": active_days_30d,
            "busiest_weekday": busiest_weekday,
            "busiest_hour": busiest_hour,
        },
        "comparisons": comparisons,
        "periods": periods,
        "streak_current": streak_current,
        "streak_best": streak_best,
        "active_days": len(active),
        "buckets_7d": buckets_7d,
        "episodes_by_show": episodes,
        "has_sessions": total_seconds > 0,
        "ref_date": ref.isoformat(),
    }


def _episodes_by_show(
    history: Iterable[Mapping[str, Any]] | None,
) -> list[dict[str, Any]]:
    """Episodios vistos por serie desde el historial (retroactivo).

    Agrupa por clave canónica (alias ES/EN): "Hijos..." y "Sons..."
    cuentan como la misma serie venga de Descargadas o la biblioteca.
    """
    grouped: dict[str, set[str]] = {}
    names: dict[str, dict[str, int]] = {}
    try:
        records = list(history or [])
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/stats.py:<módulo> fallo ignorado: %r", exc)
        records = []
    for rec in records:
        try:
            if not isinstance(rec, Mapping):
                continue
            if str(rec.get("kind") or "") != "series":
                continue
            try:
                progress = int(rec.get("progress_ms") or 0)
            except (TypeError, ValueError):
                progress = 0
            if progress <= 0:
                continue
            show = str(rec.get("title") or "").strip()
            if not show:
                continue
            ep_id = str(rec.get("subtitle") or rec.get("path") or "").strip()
            if not ep_id:
                continue
            key = _series_canonical(show)
            grouped.setdefault(key, set()).add(ep_id)
            bucket = names.setdefault(key, {})
            bucket[show] = bucket.get(show, 0) + 1
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/stats.py:<módulo> fallo ignorado: %r", exc)
            continue
    shows: list[dict[str, Any]] = []
    for key, eps in grouped.items():
        try:
            bucket = names.get(key, {})
            display = (
                sorted(bucket.items(), key=lambda kv: (-int(kv[1]), str(kv[0]).lower()))[0][0]
                if bucket
                else key
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/stats.py:<módulo> fallo ignorado: %r", exc)
            display = key
        shows.append({"show": display, "episodes": len(eps)})
    shows.sort(key=lambda row: (-int(row["episodes"]), str(row["show"]).lower()))
    return shows
