"""Máquina de estados pura del reproductor (sin Qt).

Describe el ciclo de vida de la reproducción con transiciones explícitas.
El widget la usa de forma consultiva: ante una transición no contemplada
se aplica el destino igualmente (nunca se bloquea la reproducción) pero
se registra, para que los flujos imprevistos sean visibles en el log en
vez de depender de flags sueltos.

Sin dependencias externas; testeable sin QApplication.
"""

from __future__ import annotations

from enum import Enum


class PlaybackState(Enum):
    IDLE = "idle"
    LOADING = "loading"
    RESUMING = "resuming"
    PLAYING = "playing"
    PAUSED = "paused"
    BUFFERING = "buffering"
    ENDED = "ended"
    STOPPING = "stopping"
    ERROR = "error"


#: Eventos aceptados por :func:`transition`.
EVENTS = frozenset(
    {
        "load_started",
        "resume_pending",
        "resume_confirmed",
        "resume_abandoned",
        "resume_abandoned_play",
        "playing",
        "paused",
        "buffering",
        "ended",
        "stop",
        "stopped",
        "error",
        "cleared",
    }
)

#: Destinos contemplados por estado y evento. ``stop``/``error``/``cleared``
#: son alcanzables desde casi cualquier estado a propósito: son salidas.
_TRANSITIONS: dict[PlaybackState, dict[str, PlaybackState]] = {
    PlaybackState.IDLE: {
        "load_started": PlaybackState.LOADING,
        "resume_pending": PlaybackState.RESUMING,
    },
    PlaybackState.LOADING: {
        "resume_pending": PlaybackState.RESUMING,
        "playing": PlaybackState.PLAYING,
        "paused": PlaybackState.PAUSED,
        "buffering": PlaybackState.BUFFERING,
        "ended": PlaybackState.ENDED,
    },
    PlaybackState.RESUMING: {
        "resume_confirmed": PlaybackState.PLAYING,
        "resume_abandoned": PlaybackState.LOADING,
        "resume_abandoned_play": PlaybackState.PLAYING,
        "playing": PlaybackState.PLAYING,
        "paused": PlaybackState.PAUSED,
        "buffering": PlaybackState.BUFFERING,
        "ended": PlaybackState.ENDED,
    },
    PlaybackState.PLAYING: {
        "playing": PlaybackState.PLAYING,
        "paused": PlaybackState.PAUSED,
        "buffering": PlaybackState.BUFFERING,
        "ended": PlaybackState.ENDED,
        "load_started": PlaybackState.LOADING,
        "resume_pending": PlaybackState.RESUMING,
    },
    PlaybackState.PAUSED: {
        "playing": PlaybackState.PLAYING,
        "paused": PlaybackState.PAUSED,
        "buffering": PlaybackState.BUFFERING,
        "ended": PlaybackState.ENDED,
        "load_started": PlaybackState.LOADING,
        "resume_pending": PlaybackState.RESUMING,
    },
    PlaybackState.BUFFERING: {
        "playing": PlaybackState.PLAYING,
        "paused": PlaybackState.PAUSED,
        "buffering": PlaybackState.BUFFERING,
        "ended": PlaybackState.ENDED,
    },
    PlaybackState.ENDED: {
        "load_started": PlaybackState.LOADING,
        "resume_pending": PlaybackState.RESUMING,
        "playing": PlaybackState.PLAYING,
        "ended": PlaybackState.ENDED,
    },
    PlaybackState.STOPPING: {
        "stopped": PlaybackState.IDLE,
        "load_started": PlaybackState.LOADING,
        "resume_pending": PlaybackState.RESUMING,
    },
    PlaybackState.ERROR: {
        "load_started": PlaybackState.LOADING,
        "resume_pending": PlaybackState.RESUMING,
        "cleared": PlaybackState.IDLE,
    },
}

_ALWAYS: dict[str, PlaybackState] = {
    "stop": PlaybackState.STOPPING,
    # El backend puede emitir StoppedState espontáneamente al cambiar de
    # fuente o al cerrar un medio: es una salida legítima a IDLE.
    "stopped": PlaybackState.IDLE,
    "error": PlaybackState.ERROR,
    "cleared": PlaybackState.IDLE,
}


def _coerce(state: PlaybackState | str) -> PlaybackState:
    if isinstance(state, PlaybackState):
        return state
    try:
        return PlaybackState(str(state))
    except (TypeError, ValueError):
        return PlaybackState.IDLE


def allowed_transitions(state: PlaybackState | str) -> frozenset[PlaybackState]:
    """Destinos contemplados desde ``state`` (incluye salidas globales)."""
    current = _coerce(state)
    dests = set(_TRANSITIONS.get(current, {}).values())
    dests.update(_ALWAYS.values())
    return frozenset(dests)


def transition(state: PlaybackState | str, event: str) -> tuple[PlaybackState, bool]:
    """Aplica ``event``: devuelve ``(nuevo_estado, contemplado)``.

    Si la transición no está en la tabla se devuelve el estado actual con
    ``contemplado=False``; el llamante decide si la fuerza (el widget la
    fuerza y la registra para no bloquear nunca la reproducción).
    Un evento desconocido deja el estado igual.
    """
    current = _coerce(state)
    name = str(event or "")
    if name not in EVENTS:
        return current, False
    if name in _ALWAYS:
        return _ALWAYS[name], True
    dest = _TRANSITIONS.get(current, {}).get(name)
    if dest is None:
        return current, False
    return dest, True


def forced_transition(state: PlaybackState | str, event: str) -> tuple[PlaybackState, bool]:
    """Como :func:`transition` pero aplica el destino razonable si la
    tabla no contempla el evento (salidas globales o destino por evento).
    Devuelve ``(nuevo_estado, contemplado)`` con ``contemplado=False``
    cuando hubo que forzar."""
    current = _coerce(state)
    dest, ok = transition(current, event)
    if ok:
        return dest, True
    fallback = {
        "load_started": PlaybackState.LOADING,
        "resume_pending": PlaybackState.RESUMING,
        "resume_confirmed": PlaybackState.PLAYING,
        "resume_abandoned": PlaybackState.LOADING,
        "resume_abandoned_play": PlaybackState.PLAYING,
        "playing": PlaybackState.PLAYING,
        "paused": PlaybackState.PAUSED,
        "buffering": PlaybackState.BUFFERING,
        "ended": PlaybackState.ENDED,
        "stop": PlaybackState.STOPPING,
        "stopped": PlaybackState.IDLE,
        "error": PlaybackState.ERROR,
        "cleared": PlaybackState.IDLE,
    }
    forced = fallback.get(str(event or ""))
    if forced is None:
        return current, False
    return forced, False


__all__ = [
    "EVENTS",
    "PlaybackState",
    "allowed_transitions",
    "forced_transition",
    "transition",
]
