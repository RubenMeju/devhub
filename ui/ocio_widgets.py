"""Widgets de biblioteca de Ocio (Fase 2, auditoría 2026-12).

Extraído de ``ui.ocio_tab`` tal cual: la rejilla de tarjetas
``LibraryGridWidget``. (La tabla legacy ``HistoryTableWidget``,
deprecada desde Fase 8 y sin usos, se eliminó en la oleada 3.)
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QLabel,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ui.media_card import MediaCard
from ui.theme import (
    BG,
    TEXT_MUTED,
)


class LibraryGridWidget(QWidget):
    """A scrollable grid of MediaCard items with live filtering and loading state."""

    clicked = Signal(dict)  # emits the item dict on single click
    card_double_clicked = Signal(dict)  # emits the item dict on double click

    def __init__(
        self,
        kind_filter: str | None = None,
        parent: QWidget | None = None,
        image_service: Any | None = None,
    ):
        super().__init__(parent)
        self._kind_filter = kind_filter  # "movie", "series", or None
        # Pipeline de imágenes compartido (OcioTab): sin él cada tarjeta
        # decodificaba su póster síncrona en el hilo GUI.
        self._image_service = image_service
        self._all_items: list[dict[str, Any]] = []
        self._cards: list[MediaCard] = []
        self._last_columns = 1
        self._last_term = ""

        self._build_ui()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        self.container = QWidget()
        self.container.setStyleSheet(f"background-color: {BG};")
        self.grid = QGridLayout(self.container)
        self.grid.setContentsMargins(16, 16, 16, 16)
        self.grid.setHorizontalSpacing(20)
        self.grid.setVerticalSpacing(20)
        self.grid.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)

        self._scroll.setWidget(self.container)
        outer.addWidget(self._scroll, 1)

    def set_items(self, items: list[dict[str, Any]]) -> None:
        self._all_items = items
        self._apply_filter("")

    def add_items(self, items: list[dict[str, Any]]) -> None:
        """Incrementally add items without clearing existing ones."""
        for item in items:
            if item not in self._all_items:
                self._all_items.append(item)
        self._apply_filter("")

    def _apply_filter(self, term: str) -> None:
        term = term.strip().lower()
        self._last_term = term
        filtered = [
            item for item in self._all_items
            if (self._kind_filter is None or item.get("kind") == self._kind_filter)
            and (not term or term in item.get("title", "").lower())
        ]

        if not self.isVisible():
            # Fase 1 (Home): las rejillas clásicas quedan ocultas como
            # almacén de datos; no se crean tarjetas hasta volver a verse.
            self._clear_grid()
            self._hide_empty_state()
            self._last_columns = 1
            return

        if not filtered:
            self._clear_grid()
            self._show_empty_state()
            self._last_columns = 1
            return

        self._clear_grid()
        self._hide_empty_state()

        columns = max(1, self._scroll.width() // (MediaCard.POSTER_WIDTH + 20))
        for index, item in enumerate(filtered):
            row = index // columns
            col = index % columns
            card = MediaCard(
                item_id=item["id"],
                title=item["title"],
                kind=item["kind"],
                poster_path=item.get("cover") or item.get("poster"),
                subtitle=item.get("subtitle"),
                square=str(item.get("kind") or "").startswith("music"),
                image_service=self._image_service,
            )
            card.clicked.connect(lambda iid, it=item: self.clicked.emit(it))
            card.double_clicked.connect(lambda iid, it=item: self.card_double_clicked.emit(it))
            self._cards.append(card)
            self.grid.addWidget(card, row, col)

        self._last_columns = columns

    def _clear_grid(self) -> None:
        for card in self._cards:
            self.grid.removeWidget(card)
            card.deleteLater()
        self._cards.clear()

    def _show_empty_state(self) -> None:
        if not hasattr(self, "_empty_label"):
            self._empty_label = QLabel("No hay elementos que mostrar")
            self._empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self._empty_label.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 14px; padding: 40px;")
            self.grid.addWidget(self._empty_label, 0, 0, 1, 1)
        self._empty_label.setVisible(True)

    def _hide_empty_state(self) -> None:
        if hasattr(self, "_empty_label"):
            self._empty_label.setVisible(False)

    def filter(self, term: str) -> None:
        self._apply_filter(term)

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)
        if self._all_items:
            cols = max(1, self._scroll.width() // (MediaCard.POSTER_WIDTH + 20))
            if cols != self._last_columns:
                self._apply_filter(self._last_term)
                self._last_columns = cols

    def showEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().showEvent(event)
        # Al volver a verse (tras estar oculta como almacén), reconstruir
        # con el último filtro aplicado.
        if not self._cards and self._all_items:
            self._apply_filter(self._last_term)


