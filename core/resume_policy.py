"""Política pura de reanudación (resume) del reproductor, sin Qt.

Extrae los umbrales que ``PlayerWidget`` aplicaba inline: tolerancia del
eco de posición para confirmar el seek de restauración y el clamp del
objetivo a la duración conocida. Los valores por defecto replican las
constantes históricas de ``ui/player_helpers.py``
(``RESUME_CONFIRM_TOLERANCE_MS``/``RESUME_CONFIRM_RATIO``); el widget
puede pasar otros si cambian las constantes.

Nunca lanza: entrada basura = tolerancia por defecto / objetivo inválido.
"""

from __future__ import annotations

from typing import Any, cast

#: Tolerancia mínima (ms) para confirmar el eco del seek de resume.
DEFAULT_TOLERANCE_MS = 500

#: Ratio sobre el objetivo que amplía la tolerancia en posiciones largas.
DEFAULT_RATIO = 0.02


def resume_tolerance_ms(
    target_ms: object,
    *,
    base_ms: int = DEFAULT_TOLERANCE_MS,
    ratio: float = DEFAULT_RATIO,
) -> int:
    """Margen para dar por confirmado el seek de reanudación."""
    try:
        base = int(base_ms)
    except (TypeError, ValueError, OverflowError):
        base = DEFAULT_TOLERANCE_MS
    if base < 0:
        base = 0
    try:
        target = int(cast(Any, target_ms))
    except (TypeError, ValueError, OverflowError):
        return base
    try:
        factor = float(ratio)
    except (TypeError, ValueError, OverflowError):
        factor = DEFAULT_RATIO
    if factor < 0:
        factor = 0.0
    return max(base, int(target * factor))


def position_confirms_resume(
    echo_ms: object,
    target_ms: object,
    *,
    base_ms: int = DEFAULT_TOLERANCE_MS,
    ratio: float = DEFAULT_RATIO,
) -> bool:
    """True si el eco de posición casa con el objetivo dentro de tolerancia."""
    try:
        echo = int(cast(Any, echo_ms))
        target = int(cast(Any, target_ms))
    except (TypeError, ValueError, OverflowError):
        return False
    return abs(echo - target) <= resume_tolerance_ms(target, base_ms=base_ms, ratio=ratio)


def clamp_resume_target(pending_ms: object, duration_ms: object) -> int | None:
    """Objetivo de resume acotado a ``[0, duration]``; ``None`` si inválido.

    Inválido = pendiente o duración no enteros, duración ≤ 0 (aún no
    seekeable) — el llamante abandona el resume sin tocar el historial,
    como hacía el código inline.
    """
    try:
        pending = int(cast(Any, pending_ms))
        duration = int(cast(Any, duration_ms))
    except (TypeError, ValueError, OverflowError):
        return None
    if duration <= 0:
        return None
    return max(0, min(pending, duration))


__all__ = [
    "DEFAULT_RATIO",
    "DEFAULT_TOLERANCE_MS",
    "clamp_resume_target",
    "position_confirms_resume",
    "resume_tolerance_ms",
]
