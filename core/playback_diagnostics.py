"""Texto de diagnóstico del reproductor para informes de error, sin Qt.

Puro: recibe los valores ya leídos por la UI y compone las líneas.
Nunca incluye rutas de archivos (posibles datos personales): solo el
tipo de contenido, tiempos y estado. Nunca lanza.
"""

from __future__ import annotations

import logging
import re
from typing import Any, cast

logger = logging.getLogger(__name__)

_URL_RE = re.compile(r"(?:file|https?|ftp)://[^\s'\"<>]+", re.IGNORECASE)
_WIN_PATH_RE = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:\\[^\s'\"<>]+")
_UNC_PATH_RE = re.compile(r"\\\\[^\s'\"<>]+")
_HOME_PATH_RE = re.compile(r"~/[^\s'\"<>]+")
_POSIX_PATH_RE = re.compile(r"(?<![\w.~-])/(?:[^\s'\"<>/]+/)*[^\s'\"<>/]+")


def _sanitize_diagnostic_text(value: Any, *, limit: int = 400) -> str:
    """Texto de diagnóstico sin rutas/URLs locales y con longitud acotada."""
    try:
        text = "" if value is None else str(value)
    except Exception:  # noqa: BLE001 - nunca lanza: sin texto
        return ""
    try:
        text = _URL_RE.sub("<url>", text)
        text = _WIN_PATH_RE.sub("<ruta>", text)
        text = _UNC_PATH_RE.sub("<ruta>", text)
        text = _HOME_PATH_RE.sub("<ruta>", text)
        text = _POSIX_PATH_RE.sub("<ruta>", text)
        text = " ".join(text.split())
        if len(text) > limit:
            text = text[:limit] + "…"
    except Exception:  # noqa: BLE001 - nunca lanza: fallback vacío
        logger.debug("core/playback_diagnostics.py:_sanitize_diagnostic_text fallo")
        return ""
    return text


def build_playback_diagnostics(
    *,
    qt_version: str = "",
    platform: str = "",
    backend: str = "",
    screens: int = 0,
    state: str = "",
    audio_output: str = "",
    volume_percent: Any = -1,
    muted: bool = False,
    last_error: str = "",
    item_kind: str = "",
    duration_ms: int = 0,
    position_ms: int = 0,
) -> str:
    """Compone el bloque de diagnóstico (una línea por dato)."""
    lines = [
        "Diagnóstico del reproductor de DevHub",
        f"Qt: {qt_version or 'desconocida'}",
        f"Plataforma: {platform or 'desconocida'}",
        f"Pantallas: {int(screens) if _is_int(screens) else 0}",
        f"Backend multimedia: {backend or 'desconocido'}",
        f"Estado: {state or 'desconocido'}",
        f"Salida de audio: {_sanitize_diagnostic_text(audio_output, limit=120) or '—'}",
    ]
    try:
        volume = int(volume_percent)
    except (TypeError, ValueError, OverflowError):
        volume = -1
    if volume >= 0:
        lines.append(f"Volumen: {volume} %{' (silenciado)' if muted else ''}")
    if item_kind:
        lines.append(f"Contenido: {item_kind}")
    try:
        lines.append(f"Posición/duración (ms): {int(position_ms)} / {int(duration_ms)}")
    except (TypeError, ValueError, OverflowError) as exc:
        logger.debug(
            "core/playback_diagnostics.py:build_playback_diagnostics tiempos ignorados: %r", exc
        )
    error_text = _sanitize_diagnostic_text(last_error)
    lines.append(f"Último error: {error_text or 'ninguno'}")
    return "\n".join(lines)


def _is_int(value: object) -> bool:
    try:
        int(cast(Any, value))
        return True
    except (TypeError, ValueError, OverflowError):
        return False


__all__ = ["build_playback_diagnostics"]
