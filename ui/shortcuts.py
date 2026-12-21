"""Central keyboard-shortcut registry for DevHub (Fase 2).

Single source of truth for every application-wide shortcut:

- Closed minimal set: ``Ctrl+1..4`` (tabs), ``Ctrl+,`` (settings),
  ``Ctrl+R`` (contextual refresh), ``Ctrl+L`` (lock vault),
  ``F1`` (this help), ``Esc`` (contextual: close dialog / exit
  fullscreen — pre-existing behaviour, only documented here).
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
