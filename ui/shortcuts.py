"""Central keyboard-shortcut registry for DevHub (Fase 2).

Single source of truth for every application-wide shortcut:

- Closed minimal set: ``Ctrl+1..4`` (tabs), ``Ctrl+,`` (settings),
  ``Ctrl+R`` (contextual refresh), ``Ctrl+L`` (lock vault),
  ``F1`` (this help), ``Esc`` (contextual: close dialog / exit
  fullscreen — pre-existing behaviour, only documented here).
- Contextual entries (``context != "global"``): Ocio section/search/
  music-transport shortcuts and the embedded player's key map. They
  are documented here so the F1 help lists *every* implemented
  shortcut; the bindings themselves live where they always did
  (``OcioTab._install_ocio_shortcuts``, ``player_helpers``).
- Explicitly excluded: ``Ctrl+K`` and any global search (out of scope
  by requirement), ``Ctrl+B`` / ``Ctrl+F`` (not added).
- :func:`is_text_edit_focused` is the guard used by letter-based
  shortcuts (``?`` must never fire while the user is typing): shortcuts
  bound to plain keys are ignored when the focus widget is an editable
  field. ``Ctrl+<number>`` / ``Esc`` remain safe everywhere.

No widgets are created here and no application state is touched, so the
registry is unit-testable without a running DevHub instance.
"""

from __future__ import annotations

import logging

from typing import Any

# Closed set: id, key sequence (QKeySequence syntax), target description.
# ``context`` is informational: where the shortcut acts.
SHORTCUTS: tuple[dict[str, str], ...] = (
    {
        "id": "tab_dashboard",
        "sequence": "Ctrl+1",
        "description": "Ir a la pestaña Dashboard",
        "context": "global",
    },
    {
        "id": "tab_activity",
        "sequence": "Ctrl+2",
        "description": "Ir a la pestaña Actividad",
        "context": "global",
    },
    {
        "id": "tab_vault",
        "sequence": "Ctrl+3",
        "description": "Ir a la pestaña Bóveda",
        "context": "global",
    },
    {
        "id": "tab_ocio",
        "sequence": "Ctrl+4",
        "description": "Ir a la pestaña Ocio",
        "context": "global",
    },
    {
        "id": "open_settings",
        "sequence": "Ctrl+,",
        "description": "Abrir Ajustes",
        "context": "global",
    },
    {
        "id": "contextual_refresh",
        "sequence": "Ctrl+R",
        "description": (
            "Actualizar la sección visible (Ocio: re-escanear; "
            "Actividad: sincronizar; Dashboard: pedir métricas; "
            "Bóveda: sincronizar vista)"
        ),
        "context": "pestaña visible",
    },
    {
        "id": "lock_vault",
        "sequence": "Ctrl+L",
        "description": "Bloquear la bóveda (nunca la desbloquea)",
        "context": "global",
    },
    {
        "id": "shortcuts_help",
        "sequence": "F1",
        "description": "Mostrar esta ayuda de atajos",
        "context": "global",
    },
    {
        "id": "cancel_close",
        "sequence": "Esc",
        "description": (
            "Cerrar el diálogo abierto o salir de pantalla completa "
            "(comportamiento contextual existente)"
        ),
        "context": "diálogo / reproductor",
    },
    # --- Contextuales de Ocio (WidgetWithChildrenShortcut) ---
    {
        "id": "ocio_sections",
        "sequence": "Alt+1…Alt+6",
        "description": (
            "Secciones de Ocio: Inicio, Películas, Series, Música, "
            "Historial y Estadísticas"
        ),
        "context": "Ocio",
    },
    {
        "id": "ocio_search",
        "sequence": "/",
        "description": "Buscar en Ocio",
        "context": "Ocio",
    },
    {
        "id": "ocio_music_toggle",
        "sequence": "Ctrl+Alt+Espacio",
        "description": "Reproducir/pausar la música (solo actúa si hay música)",
        "context": "Ocio",
    },
    {
        "id": "ocio_music_prev_next",
        "sequence": "Ctrl+Alt+←/→",
        "description": "Canción anterior / siguiente (solo con música)",
        "context": "Ocio",
    },
    # --- Reproductor integrado (mapa en ui/player_helpers.py) ---
    {
        "id": "player_play_pause",
        "sequence": "Espacio",
        "description": "Reproducir/pausar el vídeo",
        "context": "reproductor",
    },
    {
        "id": "player_seek",
        "sequence": "← / →",
        "description": "Retroceder / avanzar (salto configurable en Ajustes)",
        "context": "reproductor",
    },
    {
        "id": "player_volume",
        "sequence": "↑ / ↓",
        "description": "Subir / bajar el volumen",
        "context": "reproductor",
    },
    {
        "id": "player_mute",
        "sequence": "M",
        "description": "Silenciar / restaurar el sonido",
        "context": "reproductor",
    },
    {
        "id": "player_fullscreen",
        "sequence": "F",
        "description": "Pantalla completa (salir con Esc o F)",
        "context": "reproductor",
    },
    {
        "id": "player_help",
        "sequence": "?",
        "description": "Ayuda de atajos del reproductor",
        "context": "reproductor",
    },
    {
        "id": "player_media_keys",
        "sequence": "Teclas multimedia",
        "description": (
            "Reproducir/pausar, siguiente y anterior (con música en "
            "segundo plano)"
        ),
        "context": "reproductor / música",
    },
)

#: Sequences that must never be registered (hard requirement).
logger = logging.getLogger(__name__)

FORBIDDEN_SEQUENCES = ("Ctrl+K",)


def shortcut_list() -> list[dict[str, str]]:
    """Return a copy of the registered shortcuts (in display order)."""
    return [dict(entry) for entry in SHORTCUTS]


def shortcut_sequences() -> list[str]:
    """Return just the key sequences, in display order."""
    return [entry["sequence"] for entry in SHORTCUTS]


def is_text_edit_focused(widget: Any | None) -> bool:
    """Tell whether ``widget`` is a text-editing control.

    Used to suppress plain-key shortcuts (``?``) while the user types.
    Anything that is not a recognised editor returns ``False`` (so
    ``Ctrl+*``/``Esc`` shortcuts stay active). Never raises: unknown
    objects are treated as non-editors.
    """
    if widget is None:
        return False
    try:
        from PySide6.QtWidgets import (
            QAbstractSpinBox,
            QComboBox,
            QLineEdit,
            QPlainTextEdit,
            QTextEdit,
        )

        return isinstance(
            widget,
            (QLineEdit, QTextEdit, QPlainTextEdit, QAbstractSpinBox, QComboBox),
        )
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("ui/shortcuts.py:is_text_edit_focused fallo ignorado: %r", exc)
        return False
