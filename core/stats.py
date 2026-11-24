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
- Episodios por serie: retroactivo desde ``media_history.json``
  (registros ``kind == "series"`` con ``progress_ms > 0``, agrupados por
  título, episodios distintos por ``subtitle`` o ``path``). NO incluye
  horas anteriores: la UI lo etiqueta como retroactivo.
"""

from __future__ import annotations

from datetime import date as _date
from typing import Any, Iterable, Mapping

#: Segundos para que un día cuente como activo (10 min).
ACTIVE_DAY_SECONDS = 600


def _parse_day(value: Any) -> _date | None:
    try:
        return _date.fromisoformat(str(value)[:10])
    except (ValueError, TypeError):
        return None


def compute_stats(
    sessions: Iterable[Mapping[str, Any]] | None,
    history: Iterable[Mapping[str, Any]] | None = None,
    today: _date | None = None,
) -> dict[str, Any]:
    """Calcula todas las cifras. Nunca lanza ante datos corruptos."""
    try:
        ref = today if today is not None else _date.today()
    except Exception:
        ref = _date.today()

    per_day: dict[str, float] = {}
    per_key: dict[tuple[str, str], float] = {}
    try:
        items = list(sessions or [])
    except Exception:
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
            key = day.isoformat()
            per_day[key] = per_day.get(key, 0.0) + seconds
            kind = str(sess.get("kind") or "movie")
            if kind not in ("movie", "series"):
                kind = "movie"
            if kind == "series":
                name = str(sess.get("show") or sess.get("title") or "")
            else:
                name = str(sess.get("title") or "")
            name = name.strip()
            if name:
                k = (kind, name)
                per_key[k] = per_key.get(k, 0.0) + seconds
        except Exception:
            continue

    active = {
        day for day, total in per_day.items() if total >= ACTIVE_DAY_SECONDS
    }

    def _is_active(day: _date) -> bool:
        return day.isoformat() in active

    # Racha actual: hoy, o ayer si hoy aún no es activo.
    end = ref if _is_active(ref) else None
    if end is None:
        try:
            from datetime import timedelta as _td

            yesterday = ref - _td(days=1)
        except Exception:
            yesterday = None
        if yesterday is not None and _is_active(yesterday):
            end = yesterday
    streak_current = 0
    if end is not None:
        try:
            from datetime import timedelta as _td

            cursor = end
            while _is_active(cursor):
                streak_current += 1
                cursor = cursor - _td(days=1)
        except Exception:
            pass

    # Mejor racha sobre días activos ordenados.
    streak_best = 0
    try:
        from datetime import timedelta as _td

        ordered = sorted(active)
        run = 0
        prev: _date | None = None
        for iso in ordered:
            day = _parse_day(iso)
            if day is None:
                continue
            if prev is not None and day == prev + _td(days=1):
                run += 1
            else:
                run = 1
            prev = day
            streak_best = max(streak_best, run)
    except Exception:
        pass

    def _sum_range(days: list[_date]) -> float:
        total = 0.0
        for day in days:
            try:
                total += per_day.get(day.isoformat(), 0.0)
            except Exception:
                continue
        return total

    try:
        from datetime import timedelta as _td

        last7 = [ref - _td(days=i) for i in range(6, -1, -1)]
    except Exception:
        last7 = [ref]
    week_seconds = _sum_range(last7)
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
    except Exception:
        month_seconds = 0.0
        year_seconds = 0.0
    total_seconds = sum(per_day.values())

    most: dict[str, Any] = {"kind": None, "title": None, "seconds": 0}
    try:
        for (kind, name), total in per_key.items():
            if total > float(most["seconds"]):
                most = {"kind": kind, "title": name, "seconds": total}
    except Exception:
        pass

    buckets: list[dict[str, Any]] = []
    for day in last7:
        try:
            buckets.append(
                {"date": day.isoformat(), "seconds": per_day.get(day.isoformat(), 0.0)}
            )
        except Exception:
            continue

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
        "streak_current": streak_current,
        "streak_best": streak_best,
        "active_days": len(active),
        "buckets_7d": buckets,
        "episodes_by_show": episodes,
        "has_sessions": total_seconds > 0,
        "ref_date": ref.isoformat(),
    }


def _episodes_by_show(
    history: Iterable[Mapping[str, Any]] | None,
) -> list[dict[str, Any]]:
    """Episodios vistos por serie desde el historial (retroactivo)."""
    grouped: dict[str, set[str]] = {}
    try:
        records = list(history or [])
    except Exception:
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
            grouped.setdefault(show, set()).add(ep_id)
        except Exception:
            continue
    shows = [
        {"show": show, "episodes": len(eps)}
        for show, eps in grouped.items()
    ]
    shows.sort(key=lambda row: (-int(row["episodes"]), str(row["show"]).lower()))
    return shows
