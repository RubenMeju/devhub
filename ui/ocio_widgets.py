"""Widgets de biblioteca/historial de Ocio (Fase 2, auditoría 2026-12).

Extraídos de ``ui.ocio_tab`` tal cual: la rejilla de tarjetas
``LibraryGridWidget`` y la tabla legacy ``HistoryTableWidget``
(deprecada desde Fase 8, conservada para imports externos).
``ocio_tab`` los importa y re-exporta.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QGridLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ui.media_card import MediaCard
from ui.theme import (
    ACCENT,
    ACCENT_HOVER,
    BG,
    BORDER,
    SURFACE,
    SURFACE_ALT,
    TEXT,
    TEXT_MUTED,
)

PLACEHOLDER = "—"


class LibraryGridWidget(QWidget):
    """A scrollable grid of MediaCard items with live filtering and loading state."""

    clicked = Signal(dict)  # emits the item dict on single click
    card_double_clicked = Signal(dict)  # emits the item dict on double click

    def __init__(self, kind_filter: str | None = None, parent: QWidget | None = None):
        super().__init__(parent)
        self._kind_filter = kind_filter  # "movie", "series", or None
        self._all_items: list[dict[str, Any]] = []
        self._cards: list[MediaCard] = []
        self._last_columns = 1
        self._last_term = ""

        self._build_ui()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        self.container = QWidget()
        self.container.setStyleSheet(f"background-color: {BG};")
        self.grid = QGridLayout(self.container)
        self.grid.setContentsMargins(16, 16, 16, 16)
        self.grid.setHorizontalSpacing(20)
        self.grid.setVerticalSpacing(20)
        self.grid.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)

        self.scroll.setWidget(self.container)
        outer.addWidget(self.scroll, 1)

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

        columns = max(1, self.scroll.width() // (MediaCard.POSTER_WIDTH + 20))
        for index, item in enumerate(filtered):
            row = index // columns
            col = index % columns
            card = MediaCard(
                item_id=item["id"],
                title=item["title"],
                kind=item["kind"],
                poster_path=item.get("poster"),
                subtitle=item.get("subtitle"),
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
            cols = max(1, self.scroll.width() // (MediaCard.POSTER_WIDTH + 20))
            if cols != self._last_columns:
                self._apply_filter(self._last_term)
                self._last_columns = cols

    def showEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().showEvent(event)
        # Al volver a verse (tras estar oculta como almacén), reconstruir
        # con el último filtro aplicado.
        if not self._cards and self._all_items:
            self._apply_filter(self._last_term)


class HistoryTableWidget(QTableWidget):
    """Legacy table showing recently watched items (kept for compatibility).

    Deprecated since Fase 8: :class:`OcioTab` now renders history with
    :class:`ui.history_card.HistoryListWidget` (compact cards with posters,
    real progress and a next-episode action). This class is no longer used
    by the UI but is kept so external imports do not break.
    """

    play_requested = Signal(dict)  # emits the item dict

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._items: list[dict[str, Any]] = []

        self.setColumnCount(6)
        self.setHorizontalHeaderLabels(["", "Título", "Tipo", "Fecha", "Progreso", ""])
        self.verticalHeader().setVisible(False)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setShowGrid(False)
        self.setAlternatingRowColors(True)
        self.setWordWrap(False)
        self.setTextElideMode(Qt.TextElideMode.ElideRight)

        header = self.horizontalHeader()
        header.setHighlightSections(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        self.setColumnWidth(0, 64)
        self.setColumnWidth(2, 80)
        self.setColumnWidth(3, 150)
        self.setColumnWidth(4, 160)
        self.setColumnWidth(5, 100)

        self.setStyleSheet(f"""
            QTableWidget {{
                background-color: {SURFACE};
                alternate-background-color: {SURFACE_ALT};
                color: {TEXT};
                border: 1px solid {BORDER};
                border-radius: 9px;
                gridline-color: {BORDER};
            }}
            QTableWidget::item {{
                padding: 6px 8px;
                border: none;
            }}
            QHeaderView::section {{
                background-color: {SURFACE_ALT};
                color: {TEXT_MUTED};
                padding: 7px 8px;
                border: none;
                border-bottom: 1px solid {BORDER};
                font-weight: 600;
            }}
        """)

    def set_items(self, items: list[dict[str, Any]]) -> None:
        self._items = items
        self._rebuild()

    def _rebuild(self) -> None:
        self.setUpdatesEnabled(False)
        self.blockSignals(True)
        try:
            self.setRowCount(0)
            for item in self._items:
                self._append_row(item)
        finally:
            self.blockSignals(False)
            self.setUpdatesEnabled(True)

    def _append_row(self, item: dict[str, Any]) -> None:
        row = self.rowCount()
        self.insertRow(row)

        # Poster thumbnail
        thumb_label = QLabel()
        thumb_label.setFixedSize(48, 72)
        thumb_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        thumb_label.setStyleSheet(f"background-color: {SURFACE_ALT}; border-radius: 4px;")
        poster_path = item.get("poster")
        if poster_path:
            pixmap = QPixmap(poster_path)
            if not pixmap.isNull():
                pixmap = pixmap.scaled(48, 72, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
                thumb_label.setPixmap(pixmap)
        else:
            kind = item.get("kind", "movie")
            thumb_label.setText("🎬" if kind == "movie" else "📺")
            thumb_label.setStyleSheet(f"background-color: {SURFACE_ALT}; border-radius: 4px; font-size: 24px;")
        self.setCellWidget(row, 0, thumb_label)

        # Title (+ episode label for series, e.g. "Aida · S01E03 · ...")
        title_text = str(item.get("title", ""))
        subtitle = str(item.get("subtitle") or "").strip()
        if subtitle:
            title_text = f"{title_text} · {subtitle}"
        title_item = QTableWidgetItem(title_text)
        title_item.setToolTip(title_text)
        self.setItem(row, 1, title_item)

        # Kind
        kind_text = "Película" if item.get("kind") == "movie" else "Serie"
        kind_item = QTableWidgetItem(kind_text)
        kind_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter | Qt.AlignmentFlag.AlignVCenter)
        kind_item.setForeground(QColor(TEXT_MUTED))
        self.setItem(row, 2, kind_item)

        # Date
        watched_at = item.get("watched_at")
        date_text = self._format_date(watched_at)
        date_item = QTableWidgetItem(date_text)
        date_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter | Qt.AlignmentFlag.AlignVCenter)
        date_item.setForeground(QColor(TEXT_MUTED))
        self.setItem(row, 3, date_item)

        # Progress
        progress_ms = item.get("progress_ms") or 0
        duration_ms = item.get("duration_ms")
        progress_text = self._format_progress(progress_ms, duration_ms)
        progress_item = QTableWidgetItem(progress_text)
        progress_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter | Qt.AlignmentFlag.AlignVCenter)
        progress_item.setForeground(QColor(TEXT_MUTED))
        self.setItem(row, 4, progress_item)

        # Play button
        btn_play = QPushButton("▶ Reproducir")
        btn_play.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_play.setStyleSheet(f"""
            QPushButton {{
                background-color: {ACCENT};
                color: #08111c;
                border: none;
                border-radius: 6px;
                padding: 6px 12px;
                font-weight: 700;
                font-size: 11px;
            }}
            QPushButton:hover {{
                background-color: {ACCENT_HOVER};
            }}
        """)
        btn_play.clicked.connect(lambda _, it=item: self.play_requested.emit(it))
        self.setCellWidget(row, 5, btn_play)

    @staticmethod
    def _format_date(value: str | None) -> str:
        if not value:
            return PLACEHOLDER
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return dt.strftime("%d/%m/%Y %H:%M")
        except Exception:
            return PLACEHOLDER

    @staticmethod
    def _format_progress(progress_ms: int, duration_ms: int | None) -> str:
        if duration_ms is None or duration_ms <= 0:
            if progress_ms <= 0:
                return "No reproducido"
            return "Visto"
        p = progress_ms / duration_ms
        if p <= 0:
            return "No reproducido"
        if p >= 0.95:
            return "Completado"
        return f"{int(p * 100)}%"

