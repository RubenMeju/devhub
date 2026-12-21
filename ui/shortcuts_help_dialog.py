"""Shortcuts help dialog (Fase 2, read-only).

Lists the closed shortcut set from :mod:`ui.shortcuts` in a plain
table. No actions are triggered from here and no application state is
modified: it is strictly informational. ``Esc`` closes the dialog
(standard ``QDialog`` behaviour).
"""

from __future__ import annotations

import logging

from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QHeaderView,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ui.shortcuts import shortcut_list
from ui.theme import TEXT_MUTED


logger = logging.getLogger(__name__)
class ShortcutsHelpDialog(QDialog):
    """Read-only table with every registered application shortcut."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Atajos de teclado")
        self.setMinimumWidth(540)
        self.setMinimumHeight(380)
        self.setAccessibleName("Ayuda de atajos de teclado")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 12)
        layout.setSpacing(10)

        entries = shortcut_list()
        table = QTableWidget()
        table.setColumnCount(2)
        table.setRowCount(len(entries))
        table.setHorizontalHeaderLabels(["Atajo", "Acción"])
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        from PySide6.QtCore import Qt as _Qt

        table.setFocusPolicy(_Qt.FocusPolicy.StrongFocus)
        table.setShowGrid(False)
        table.setAlternatingRowColors(True)
        header = table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        table.setColumnWidth(0, 150)
        for row, entry in enumerate(entries):
            seq_item = QTableWidgetItem(entry["sequence"])
            seq_item.setToolTip(f"Atajo: {entry['sequence']}")
            table.setItem(row, 0, seq_item)
            desc_item = QTableWidgetItem(entry["description"])
            desc_item.setToolTip(entry["description"])
            table.setItem(row, 1, desc_item)
        table.setAccessibleName("Lista de atajos de teclado")
        layout.addWidget(table, 1)

        note = (
            "Los atajos de una sola tecla no actúan mientras escribes "
            "en un campo de texto. No existe búsqueda global (Ctrl+K)."
        )
        from PySide6.QtWidgets import QLabel

        hint = QLabel(note)
        hint.setWordWrap(True)
        hint.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
        layout.addWidget(hint)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.button(QDialogButtonBox.StandardButton.Close).setText("Cerrar")
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


def show_shortcuts_help(parent: QWidget | None = None) -> None:
    """Open the shortcuts help dialog (best-effort, never raises)."""
    try:
        ShortcutsHelpDialog(parent).exec()
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("ui/shortcuts_help_dialog.py:show_shortcuts_help fallo ignorado: %r", exc)
