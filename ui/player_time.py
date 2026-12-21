"""Formato de tiempos del reproductor (puro, sin Qt).

Extraído de ``ui.player_widget`` en la Fase 2 (auditoría 2026-12) para
romper el ciclo ``player_widget <-> player_overlay``: overlay y
seek_slider importaban ``format_time_ms`` de forma diferida desde
player_widget, que a su vez los importa en top-level. Aquí no hay
dependencias de UI: cualquiera puede importar en top-level.
``player_widget`` lo reimporta, así que ``pw.format_time_ms`` sigue
funcionando para callers/tests existentes.
"""

from __future__ import annotations


def format_time_ms(value_ms: int | None) -> str:
    """Formatea milisegundos como ``m:ss`` o ``h:mm:ss`` (``—`` sin datos)."""
    if value_ms is None:
        return "—"
    try:
        total_s = max(0, int(value_ms) // 1000)
    except (TypeError, ValueError):
        return "—"
    hours, rest = divmod(total_s, 3600)
    minutes, seconds = divmod(rest, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{seconds:02d}"
    return f"{minutes}:{seconds:02d}"
