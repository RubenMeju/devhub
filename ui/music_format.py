"""Formato compartido de líneas de pista (semántica ÚNICA).

Antes, biblioteca/cola/ficha formateaban «N · Título — Artista»
cada una a su manera, con cadenas de artista distintas según la
vista (la misma pista mostraba otro artista en la cola que en la
biblioteca). Aquí vive la única versión — y también el marcador
«sonando ahora» y la elisión de texto (antes copiados por vista).
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

from typing import Any

from core.music_schema import is_int_no_bool, visible_artist
from ui.player_time import format_time_ms


def playing_marker(playing: bool) -> str:
    """Marcador «sonando ahora»: ▶ en reproducción, ❚❚ en pausa."""
    return "▶ " if playing else "❚❚ "


def elide_text(
    widget: Any, full: str, *, reserve_px: int = 0,
    preserve_suffix: bool = False,
) -> str:
    """Elide ``full`` al ancho de ``widget`` (menos ``reserve_px``).

    Con ``preserve_suffix`` conserva el segmento tras el último
    « · » (duración ± ✓): elidir por la derecha a secas lo cortaba
    («3:…») con métricas anchas. Nunca lanza: devuelve ``full``.
    """
    try:
        from PySide6.QtCore import Qt

        text = str(full or "")
        width = int(widget.width() or 0)
        if width <= 0 or not text:
            return text
        avail = max(40, width - int(reserve_px or 0))
        metrics = widget.fontMetrics()
        if metrics.horizontalAdvance(text) <= avail:
            return text
        if preserve_suffix:
            head, sep, tail = text.rpartition(" · ")
            if sep and tail:
                suffix = sep + tail
                suffix_w = metrics.horizontalAdvance(suffix)
                if suffix_w < avail:
                    return metrics.elidedText(
                        head, Qt.TextElideMode.ElideRight, avail - suffix_w
                    ) + suffix
        return metrics.elidedText(text, Qt.TextElideMode.ElideRight, avail)
    except Exception:  # noqa: BLE001 - texto completo si falla
        return str(full or "")


def track_artist(track: dict[str, Any]) -> str:
    """Artista visible (delega en la cascada única de ``music_schema``)."""
    return visible_artist(track)


def format_track_no(track: dict[str, Any], index: int) -> str:
    """«NN» de pista: ``track_no`` válido o posición (base 1)."""
    try:
        no = track.get("track_no") if isinstance(track, dict) else None
        if is_int_no_bool(no):
            return f"{int(no):02d}"
    except Exception as exc:  # noqa: BLE001 - posición si falla
        logger.debug("ui/music_format.py: fallo ignorado %r", exc)
    try:
        return f"{int(index) + 1:02d}"
    except Exception:  # noqa: BLE001 - «01» si ni la posición sirve
        return "01"


def format_track_line(
    track: dict[str, Any],
    index: int,
    *,
    with_album: bool = False,
    marker: str = "",
) -> str:
    """«▶ NN · Título — Artista · Álbum · m:ss» (partes opcionales)."""
    is_dict = isinstance(track, dict)
    title = str(track.get("title") or "Sin título") if is_dict else "Sin título"
    artist = track_artist(track) if is_dict else ""
    text = f"{marker}{format_track_no(track, index)} · {title}"
    if artist:
        text += f" — {artist}"
    if with_album and is_dict:
        album = str(track.get("album") or "").strip()
        if album:
            text += f" · {album}"
    dur = ""
    try:
        d = track.get("duration_ms") if is_dict else None
        if is_int_no_bool(d) and d > 0:
            dur = format_time_ms(d)
    except Exception:  # noqa: BLE001 - sin duración si falla
        dur = ""
    if dur:
        text += f" · {dur}"
    return text
