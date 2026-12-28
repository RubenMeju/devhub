"""Vista completa del Historial de Ocio (rediseño).

Espejo de ``StatsView`` dentro del ``OcioStack``: cabecera con
contadores y menú de página, buscador local, filtros por tipo/estado,
orden, franja «Continuar viendo», lista paginada (50/página) con
modo lista (``HistoryListWidget``) o cuadrícula (``MediaCard``),
estados vacíos con ``OcioEmptyState`` y barra de Deshacer.

La vista no toca datos: recibe entradas ya construidas por
``core.history_progress.build_history_entries`` vía ``set_entries``
y emite señales (reproducir/siguiente/reiniciar/marcar/quitar/
restaurar/limpiar) que ``OcioStack`` reenvía a ``OcioTab``, dueño de
la confirmación, la persistencia y el snapshot de deshacer.
"""

from __future__ import annotations

import logging

from typing import Any

from PySide6.QtCore import Qt, QSettings, QTimer, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from core.history_progress import (
    HISTORY_PAGE_SIZE,
    entry_percent,
    filter_history_entries,
    paginate_history_entries,
    sort_history_entries,
)
from ui.history_card import HistoryListWidget
from ui.media_card import MediaCard
from ui.ocio_empty import OcioEmptyState
from ui.theme import (
    ACCENT,
    ACCENT_HOVER,
    OCIO_HISTORY_QSS,
)

logger = logging.getLogger(__name__)
_KIND_OPTIONS = (
    ("all", "Todo"),
    ("movie", "Películas"),
    ("series", "Series"),
    ("music", "Música"),
)
_STATE_OPTIONS = (
    ("all", "Todos los estados"),
    ("continue", "En curso"),
    ("seen", "Vistos"),
    ("unfinished", "Sin terminar"),
)
_SORT_OPTIONS = (
    ("recent", "Recientes"),
    ("title", "Título (A-Z)"),
    ("progress", "Mayor progreso"),
)


def _transparent_scroll(scroll: QScrollArea) -> None:
    """Viewport transparente: el fondo lo pone la página, no el tema."""
    try:
        from PySide6.QtGui import QColor as _QColor
        from PySide6.QtGui import QPalette as _QPalette

        viewport = scroll.viewport()
        viewport.setAutoFillBackground(False)
        palette = viewport.palette()
        palette.setColor(_QPalette.ColorRole.Base, _QColor(0, 0, 0, 0))
        palette.setColor(_QPalette.ColorRole.Window, _QColor(0, 0, 0, 0))
        viewport.setPalette(palette)
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("ui/history_view.py:_transparent_scroll fallo ignorado: %r", exc)


def _is_continue(entry: dict[str, Any]) -> bool:
    # Sin música en la franja «Continuar viendo» (sí en la lista completa).
    if str(entry.get("kind") or "") == "music":
        return False
    return str(entry.get("primary_action") or "") in ("continue", "next") or str(
        entry.get("state_key") or ""
    ) in ("en_progreso", "en_curso")


def _grid_subtitle(entry: dict[str, Any]) -> str:
    kind = str(entry.get("kind") or "movie")
    state = str(entry.get("state_label") or "")
    percent = entry_percent(entry)
    tail = f" · {percent}%" if percent else (f" · {state}" if state else "")
    if kind == "series":
        _series = entry.get("series")
        series: dict[str, Any] = _series if isinstance(_series, dict) else {}
        line = str(series.get("line") or "").replace("Temporada ", "T").replace(
            " · Episodio ", "E"
        )
        base = f"📺 {line}" if line else "📺 Serie"
        return base + tail
    if kind == "music":
        return "🎵 Música" + tail
    year = entry.get("year")
    base = f"🎬 {year}" if year else "🎬 Película"
    return base + tail


class HistoryView(QWidget):
    """Página Historial del stack de Ocio (cabecera + filtros + lista)."""

    play_requested = Signal(dict)
    next_requested = Signal(dict)
    restart_requested = Signal(dict)
    mark_seen_requested = Signal(dict)
    delete_requested = Signal(list)
    restore_requested = Signal(list)
    clear_requested = Signal(str)
    home_requested = Signal()

    def __init__(
        self, image_service: Any | None = None, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.setObjectName("ocioHistoryView")
        self.setStyleSheet(OCIO_HISTORY_QSS)
        self._image_service = image_service
        self._entries: list[dict[str, Any]] = []
        self._filtered: list[dict[str, Any]] = []
        self._page_items: list[dict[str, Any]] = []
        self._page = 1
        self._total_pages = 1
        self._kind = "all"
        self._state = "all"
        self._sort = "recent"
        self._text = ""
        self._continue_ids: set[str] = set()
        self._mode = "list"
        self._undo_records: list[dict[str, Any]] | None = None
        self._empty_mode = "home"
        self._grid_columns = 0
        self._grid_cards: list[MediaCard] = []

        try:
            settings = QSettings("DevHub", "DevHub")
            saved_mode = str(settings.value("ocio/history_mode", "list") or "list")
            if saved_mode in ("list", "grid"):
                self._mode = saved_mode
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/history_view.py:<módulo> fallo ignorado: %r", exc)

        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(250)
        self._search_timer.timeout.connect(self._apply_search_debounced)

        self._undo_timer = QTimer(self)
        self._undo_timer.setSingleShot(True)
        self._undo_timer.setInterval(15000)
        self._undo_timer.timeout.connect(self._hide_undo)

        self._build_ui()
        self._sync_mode_buttons()

    # -- construcción -------------------------------------------------
    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 12, 16, 16)
        outer.setSpacing(10)

        outer.addLayout(self._build_header())
        outer.addLayout(self._build_search_row())
        outer.addLayout(self._build_filter_row())
        outer.addWidget(self._build_undo_bar())

        # Continuar viendo -------------------------------------------
        self._continue_wrap = QWidget()
        continue_layout = QVBoxLayout(self._continue_wrap)
        continue_layout.setContentsMargins(0, 0, 0, 0)
        continue_layout.setSpacing(6)
        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        self._continue_title = QLabel("Continuar viendo")
        self._continue_title.setObjectName("ocioHistoryContinueTitle")
        head.addWidget(self._continue_title)
        self._continue_count = QLabel("")
        self._continue_count.setObjectName("ocioHistoryCount")
        head.addWidget(self._continue_count)
        head.addStretch(1)
        btn_all_continue = QPushButton("Ver todos ›")
        btn_all_continue.setObjectName("ghostButton")
        btn_all_continue.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_all_continue.setToolTip("Mostrar solo lo que está en curso")
        btn_all_continue.clicked.connect(lambda _c=False: self.set_state_filter("continue"))
        head.addWidget(btn_all_continue)
        continue_layout.addLayout(head)

        self._continue_scroll = QScrollArea()
        self._continue_scroll.setObjectName("ocioHistoryContinueScroll")
        self._continue_scroll.setWidgetResizable(True)
        self._continue_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._continue_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        self._continue_scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self._continue_container = QWidget()
        self._continue_layout = QHBoxLayout(self._continue_container)
        self._continue_layout.setContentsMargins(0, 0, 0, 0)
        self._continue_layout.setSpacing(10)
        self._continue_layout.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop
        )
        self._continue_scroll.setWidget(self._continue_container)
        _transparent_scroll(self._continue_scroll)
        continue_layout.addWidget(self._continue_scroll)
        outer.addWidget(self._continue_wrap)
        self._continue_wrap.setVisible(False)

        # Contenido ---------------------------------------------------
        self._stack = QStackedWidget()
        self._stack.setObjectName("ocioHistoryStack")

        self.history_list = HistoryListWidget(self, image_service=self._image_service)
        self.history_list.play_requested.connect(self.play_requested.emit)
        self.history_list.next_requested.connect(self.next_requested.emit)
        self.history_list.restart_requested.connect(self.restart_requested.emit)
        self.history_list.mark_seen_requested.connect(self.mark_seen_requested.emit)
        self.history_list.delete_requested.connect(self.delete_requested.emit)
        self._stack.addWidget(self.history_list)

        self._grid_scroll = QScrollArea()
        self._grid_scroll.setObjectName("ocioHistoryGridScroll")
        self._grid_scroll.setWidgetResizable(True)
        self._grid_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._grid_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self._grid_container = QWidget()
        self._grid_layout = QGridLayout(self._grid_container)
        self._grid_layout.setContentsMargins(0, 0, 0, 0)
        self._grid_layout.setHorizontalSpacing(28)
        self._grid_layout.setVerticalSpacing(16)
        self._grid_layout.setAlignment(
            Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft
        )
        self._grid_scroll.setWidget(self._grid_container)
        _transparent_scroll(self._grid_scroll)
        self._stack.addWidget(self._grid_scroll)

        self._empty_state = OcioEmptyState(
            title="Sin visionados todavía",
            subtitle="Cuando reproduzcas algo, aparecerá aquí para poder seguir donde lo dejaste.",
            icon="🕘",
            primary_text="Ir al Inicio",
            parent=self,
        )
        self._empty_state.primary_clicked.connect(self._on_empty_primary)
        self._stack.addWidget(self._empty_state)

        outer.addWidget(self._stack, 1)

        # Paginación --------------------------------------------------
        outer.addLayout(self._build_pagination())

    def _build_header(self) -> QHBoxLayout:
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(12)
        texts = QVBoxLayout()
        texts.setContentsMargins(0, 0, 0, 0)
        texts.setSpacing(2)
        title = QLabel("Historial")
        title.setObjectName("ocioHistoryTitle")
        self._subtitle = QLabel("Aquí irá tu actividad de visionado.")
        self._subtitle.setObjectName("ocioHistorySubtitle")
        self._subtitle.setWordWrap(True)
        texts.addWidget(title)
        texts.addWidget(self._subtitle)
        header.addLayout(texts, 1)

        self._btn_page_menu = QPushButton("⋯")
        self._btn_page_menu.setObjectName("ghostButton")
        self._btn_page_menu.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_page_menu.setFixedWidth(38)
        self._btn_page_menu.setToolTip("Más acciones del historial")
        try:
            self._btn_page_menu.setAccessibleName("Más acciones del historial")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/history_view.py:_build_header fallo ignorado: %r", exc)
        self._btn_page_menu.clicked.connect(self._show_page_menu)
        header.addWidget(self._btn_page_menu, 0, Qt.AlignmentFlag.AlignTop)
        return header

    def _build_search_row(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        self._search_edit = QLineEdit()
        self._search_edit.setObjectName("ocioHistorySearch")
        self._search_edit.setPlaceholderText("Buscar en el historial…")
        self._search_edit.setClearButtonEnabled(True)
        self._search_edit.setMaximumWidth(360)
        try:
            self._search_edit.setAccessibleName("Buscar en el historial")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/history_view.py:_build_search_row fallo ignorado: %r", exc)
        self._search_edit.textChanged.connect(self._on_search_text_changed)
        row.addWidget(self._search_edit)

        segment, group, buttons = self._make_segmented(
            (("list", "≡ Lista"), ("grid", "▦ Cuadrícula")), self._mode
        )
        self._mode_group = group
        self._mode_buttons = buttons
        group.idClicked.connect(self._on_mode_changed)
        row.addWidget(segment)
        row.addStretch(1)
        return row

    def _build_filter_row(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        segment, group, buttons = self._make_segmented(_KIND_OPTIONS, "all")
        self._kind_group = group
        self._kind_buttons = buttons
        group.idClicked.connect(self._on_kind_changed)
        row.addWidget(segment)

        self._state_combo = self._make_combo(_STATE_OPTIONS)
        self._state_combo.currentIndexChanged.connect(self._on_state_changed)
        row.addWidget(self._state_combo)

        self._sort_combo = self._make_combo(_SORT_OPTIONS)
        self._sort_combo.currentIndexChanged.connect(self._on_sort_changed)
        row.addWidget(self._sort_combo)

        row.addStretch(1)
        self._count_label = QLabel("")
        self._count_label.setObjectName("ocioHistoryCount")
        row.addWidget(self._count_label)
        return row

    def _build_pagination(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        self._btn_prev = QPushButton("‹ Anterior")
        self._btn_prev.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_prev.clicked.connect(self._go_prev_page)
        row.addWidget(self._btn_prev)

        self._page_label = QLabel("Página 1 de 1")
        self._page_label.setObjectName("ocioHistoryPageLabel")
        row.addWidget(self._page_label)

        self._btn_next = QPushButton("Siguiente ›")
        self._btn_next.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_next.clicked.connect(self._go_next_page)
        row.addWidget(self._btn_next)

        row.addStretch(1)
        self._range_label = QLabel("")
        self._range_label.setObjectName("ocioHistoryPageLabel")
        row.addWidget(self._range_label)
        self._pagination_wrap = row
        return row

    def _build_undo_bar(self) -> QFrame:
        bar = QFrame()
        bar.setObjectName("ocioHistoryUndoBar")
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(12, 6, 8, 6)
        layout.setSpacing(8)
        self._undo_label = QLabel("")
        self._undo_label.setObjectName("ocioHistoryUndoText")
        layout.addWidget(self._undo_label, 1)
        self._btn_undo = QPushButton("Deshacer")
        self._btn_undo.setObjectName("ocioHistoryUndoButton")
        self._btn_undo.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_undo.clicked.connect(self._on_undo_clicked)
        layout.addWidget(self._btn_undo)
        self._undo_bar = bar
        bar.setVisible(False)
        return bar

    # -- helpers de construcción --------------------------------------
    def _make_segmented(self, options, checked: str):
        frame = QFrame()
        frame.setObjectName("segmentBar")
        layout = QHBoxLayout(frame)
        layout.setContentsMargins(2, 2, 2, 2)
        layout.setSpacing(2)
        group = QButtonGroup(frame)
        group.setExclusive(True)
        buttons: dict[str, QPushButton] = {}
        for index, (value, label) in enumerate(options):
            button = QPushButton(str(label))
            button.setObjectName("segmentButton")
            button.setCheckable(True)
            button.setChecked(str(value) == str(checked))
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setSizePolicy(
                QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed
            )
            group.addButton(button, index)
            button.setProperty("filterValue", str(value))
            layout.addWidget(button)
            buttons[str(value)] = button
        return frame, group, buttons

    def _make_combo(self, options) -> QComboBox:
        combo = QComboBox()
        combo.setObjectName("ocioHistoryCombo")
        for value, label in options:
            combo.addItem(str(label), str(value))
        combo.setCursor(Qt.CursorShape.PointingHandCursor)
        return combo

    def _combo_value(self, combo: QComboBox) -> str:
        try:
            return str(combo.currentData() or "all")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/history_view.py:_combo_value fallo ignorado: %r", exc)
            return "all"

    def _set_combo_value(self, combo: QComboBox, value: str) -> None:
        for index in range(combo.count()):
            if str(combo.itemData(index) or "") == str(value):
                combo.blockSignals(True)
                combo.setCurrentIndex(index)
                combo.blockSignals(False)
                return

    # -- API pública --------------------------------------------------
    def set_entries(
        self, entries: list[dict[str, Any]] | None, *, preserve_page: bool = True
    ) -> None:
        """Recibe las entradas del modelo puro y repinta (conserva página)."""
        self._entries = [dict(e) for e in (entries or []) if isinstance(e, dict)]
        self._apply_filters(reset_page=not preserve_page)

    def set_image_service(self, service: Any | None) -> None:
        self._image_service = service
        try:
            self.history_list.set_image_service(service)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/history_view.py:set_image_service fallo ignorado: %r", exc)

    def set_search_text(self, text: str) -> None:
        """Fija el texto del buscador local (lo usa la búsqueda global)."""
        current = self._search_edit.text() if hasattr(self, "_search_edit") else ""
        if str(text or "") == current:
            return
        self._search_edit.setText(str(text or ""))

    def set_state_filter(self, state: str) -> None:
        self._set_combo_value(self._state_combo, str(state or "all"))
        self._state = str(state or "all")
        self._apply_filters(reset_page=True)

    def clear_filters(self) -> None:
        self._kind = "all"
        self._state = "all"
        for button in self._kind_buttons.values():
            button.setChecked(False)
        if "all" in self._kind_buttons:
            self._kind_buttons["all"].setChecked(True)
        self._set_combo_value(self._state_combo, "all")
        if self._search_edit.text():
            self._search_edit.blockSignals(True)
            self._search_edit.clear()
            self._search_edit.blockSignals(False)
        self._text = ""
        self._apply_filters(reset_page=True)

    def kind_filter(self) -> str:
        return self._kind

    def state_filter(self) -> str:
        return self._state

    def search_text(self) -> str:
        return self._search_edit.text() if hasattr(self, "_search_edit") else ""

    def page(self) -> int:
        return int(self._page)

    def total_pages(self) -> int:
        return int(self._total_pages)

    def page_items(self) -> list[dict[str, Any]]:
        return list(self._page_items)

    def mode(self) -> str:
        return self._mode

    def show_undo(self, records: list[dict[str, Any]], message: str) -> None:
        """Muestra la barra de Deshacer con el snapshot previo (15 s)."""
        snapshot = [dict(r) for r in (records or []) if isinstance(r, dict) and r.get("path")]
        if not snapshot:
            return
        self._undo_records = snapshot
        self._undo_label.setText(str(message or "Cambio aplicado"))
        self._undo_bar.setVisible(True)
        self._undo_timer.start()

    def hide_undo(self) -> None:
        self._hide_undo()

    def focus_entry(self, entry_id: str) -> bool:
        self._ensure_list_mode()
        try:
            return bool(self.history_list.focus_entry(str(entry_id or "")))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/history_view.py:focus_entry fallo ignorado: %r", exc)
            return False

    def alive_widgets(self) -> int:
        total = 0
        try:
            total += int(self.history_list.alive_widgets())
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/history_view.py:alive_widgets fallo ignorado: %r", exc)
        total += len(self._grid_cards)
        return total

    def cancel_image_requests(self) -> None:
        try:
            self.history_list.cancel_image_requests()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/history_view.py:cancel_image_requests fallo ignorado: %r", exc)
        for card in list(self._grid_cards):
            try:
                card.unbind()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/history_view.py:cancel_image_requests fallo ignorado: %r", exc)

    def refresh(self) -> None:
        """Reaplica filtros/página con el ancho ya visible (al mostrar)."""
        self._render()

    # Compatibilidad con la antigua lista (alojada en el stack).
    def set_items(self, displays: list[dict[str, Any]]) -> None:  # noqa: D102
        try:
            from core.history_progress import build_history_entries

            entries = build_history_entries(displays or [])
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/history_view.py:set_items fallo ignorado: %r", exc)
            entries = []
        self.set_entries(entries)

    # -- eventos de controles -----------------------------------------
    def _on_search_text_changed(self, _text: str) -> None:
        self._search_timer.start()

    def _apply_search_debounced(self) -> None:
        self._text = self._search_edit.text()
        self._apply_filters(reset_page=True)

    def _on_kind_changed(self, index: int) -> None:
        options = _KIND_OPTIONS
        if 0 <= index < len(options):
            self._kind = str(options[index][0])
        self._apply_filters(reset_page=True)

    def _on_state_changed(self, _index: int) -> None:
        self._state = self._combo_value(self._state_combo)
        self._apply_filters(reset_page=True)

    def _on_sort_changed(self, _index: int) -> None:
        self._sort = self._combo_value(self._sort_combo) or "recent"
        self._apply_filters(reset_page=True)

    def _on_mode_changed(self, index: int) -> None:
        mode = "grid" if index == 1 else "list"
        self._set_mode(mode)

    def _sync_mode_buttons(self) -> None:
        buttons = getattr(self, "_mode_buttons", {})
        if not buttons:
            return
        for value, button in buttons.items():
            button.blockSignals(True)
            button.setChecked(value == self._mode)
            button.blockSignals(False)

    def _set_mode(self, mode: str) -> None:
        self._mode = "grid" if mode == "grid" else "list"
        try:
            QSettings("DevHub", "DevHub").setValue("ocio/history_mode", self._mode)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/history_view.py:_set_mode fallo ignorado: %r", exc)
        self._sync_mode_buttons()
        self._render()

    def _ensure_list_mode(self) -> None:
        if self._mode != "list":
            self._set_mode("list")

    def _go_prev_page(self) -> None:
        if self._page > 1:
            self._page -= 1
            self._render()
            self._scroll_to_top()

    def _go_next_page(self) -> None:
        if self._page < self._total_pages:
            self._page += 1
            self._render()
            self._scroll_to_top()

    def _scroll_to_top(self) -> None:
        try:
            if self._mode == "grid":
                self._grid_scroll.verticalScrollBar().setValue(0)
            else:
                self.history_list.verticalScrollBar().setValue(0)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/history_view.py:_scroll_to_top fallo ignorado: %r", exc)

    def _on_empty_primary(self) -> None:
        if self._empty_mode == "clear":
            self.clear_filters()
        else:
            self.home_requested.emit()

    def _on_undo_clicked(self) -> None:
        records = self._undo_records
        self._hide_undo()
        if records:
            self.restore_requested.emit([dict(r) for r in records])

    def _hide_undo(self) -> None:
        self._undo_records = None
        try:
            self._undo_bar.setVisible(False)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/history_view.py:_hide_undo fallo ignorado: %r", exc)

    def _show_page_menu(self) -> None:
        menu = QMenu(self)
        act_seen = menu.addAction("Limpiar solo los vistos…")
        act_seen.setToolTip(
            "Borra las entradas ya vistas (con confirmación y Deshacer)."
        )
        act_seen.triggered.connect(
            lambda _c=False: self.clear_requested.emit("seen")
        )
        act_all = menu.addAction("Limpiar todo el historial…")
        act_all.setToolTip("Borra todo el historial (con confirmación y Deshacer).")
        act_all.triggered.connect(
            lambda _c=False: self.clear_requested.emit("all")
        )
        menu.addSeparator()
        act_clear_filters = menu.addAction("Restablecer filtros")
        act_clear_filters.triggered.connect(lambda _c=False: self.clear_filters())
        try:
            pos = self._btn_page_menu.mapToGlobal(
                self._btn_page_menu.rect().bottomRight()
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/history_view.py:_show_page_menu fallo ignorado: %r", exc)
            pos = self.mapToGlobal(self.rect().topRight())
        menu.exec(pos)

    # -- filtrado / render --------------------------------------------
    def _apply_filters(self, *, reset_page: bool = False) -> None:
        if reset_page:
            self._page = 1
        filtered = filter_history_entries(
            self._entries, kind=self._kind, state=self._state, text=self._text
        )
        self._filtered = sort_history_entries(filtered, self._sort)
        self._render()

    def _continue_visible(self) -> bool:
        return (
            self._page == 1
            and self._kind == "all"
            and self._state == "all"
            and not str(self._text or "").strip()
            and self._sort == "recent"
            and bool(self._continue_ids)
        )

    def _render(self) -> None:
        if not hasattr(self, "_stack"):
            return
        all_entries = self._entries
        continue_entries = [e for e in all_entries if _is_continue(e)]
        self._continue_ids = {str(e.get("entry_id") or "") for e in continue_entries}

        show_continue = bool(continue_entries) and (
            self._kind == "all"
            and self._state == "all"
            and not str(self._text or "").strip()
            and self._sort == "recent"
        )
        visible_source = list(self._filtered)
        if show_continue:
            # La franja decora la primera página, pero la exclusión se
            # mantiene en todas para que la paginación sea estable.
            visible_source = [
                e
                for e in visible_source
                if str(e.get("entry_id") or "") not in self._continue_ids
            ]

        page_items, current_page, total_pages = paginate_history_entries(
            visible_source, self._page, HISTORY_PAGE_SIZE
        )
        self._page = current_page
        self._total_pages = total_pages
        self._page_items = page_items

        self._update_header_counts()
        self._render_continue(continue_entries if show_continue else [])
        self._continue_wrap.setVisible(
            bool(show_continue and continue_entries and page_items is not None)
        )

        has_entries = bool(all_entries)
        has_results = bool(self._filtered)
        if not has_entries:
            self._empty_mode = "home"
            self._empty_state.set_texts(
                "Sin visionados todavía",
                "Cuando reproduzcas algo, aparecerá aquí para poder seguir donde lo dejaste.",
            )
            self._set_empty_primary("Ir al Inicio")
            self._stack.setCurrentWidget(self._empty_state)
        elif not has_results or not page_items:
            self._empty_mode = "clear"
            self._empty_state.set_texts(
                "Sin resultados para este filtro",
                "Prueba con otro término o restablece los filtros.",
            )
            self._set_empty_primary("Limpiar filtros")
            self._stack.setCurrentWidget(self._empty_state)
        elif self._mode == "grid":
            self._stack.setCurrentWidget(self._grid_scroll)
            self._render_grid()
        else:
            self._stack.setCurrentWidget(self.history_list)
            self.history_list.set_date_headings(
                self._sort == "recent" and not str(self._text or "").strip()
            )
            self.history_list.set_items(page_items, preserve_scroll=True)

        self._update_pagination()
        self._count_label.setText(
            f"{len(self._filtered)} de {len(all_entries)}"
            if has_entries
            else ""
        )

    def _set_empty_primary(self, text: str) -> None:
        try:
            self._empty_state.primary_button.setText(str(text))
            self._empty_state.primary_button.setVisible(bool(text))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/history_view.py:_set_empty_primary fallo ignorado: %r", exc)

    def _update_header_counts(self) -> None:
        total = len(self._entries)
        if not total:
            self._subtitle.setText("Aquí irá tu actividad de visionado.")
            return
        continuing = sum(1 for e in self._entries if _is_continue(e))
        seen = sum(
            1
            for e in self._entries
            if str(e.get("state_key") or "") in ("vista", "al_dia")
        )
        label = f"{total} {'título' if total == 1 else 'títulos'}"
        if continuing:
            label += f" · {continuing} en curso"
        if seen:
            label += f" · {seen} vistos"
        self._subtitle.setText(label)

    def _update_pagination(self) -> None:
        total = len(self._filtered)
        if total:
            visible_total = total - (
                len(self._continue_ids)
                if self._continue_wrap.isVisible()
                else 0
            )
            start = (self._page - 1) * HISTORY_PAGE_SIZE
            end = min(visible_total, start + HISTORY_PAGE_SIZE)
            range_text = f"{start + 1}–{end} de {visible_total}" if visible_total else ""
        else:
            visible_total = 0
            range_text = ""
        self._page_label.setText(f"Página {self._page} de {self._total_pages}")
        self._range_label.setText(range_text)
        self._btn_prev.setEnabled(self._page > 1)
        self._btn_next.setEnabled(self._page < self._total_pages)

    # -- Continuar viendo ---------------------------------------------
    def _render_continue(self, entries: list[dict[str, Any]]) -> None:
        self._clear_layout(self._continue_layout)
        self._continue_count.setText(
            f"({len(entries)})" if entries else ""
        )
        for entry in entries[:10]:
            card = QFrame()
            card.setObjectName("ocioHistoryContinueCard")
            card.setFixedWidth(248)
            layout = QVBoxLayout(card)
            layout.setContentsMargins(10, 8, 10, 8)
            layout.setSpacing(4)
            title = QLabel(str(entry.get("title") or "Sin título"))
            title.setObjectName("ocioHistoryContinueTitle")
            title.setWordWrap(True)
            title.setMaximumHeight(38)
            layout.addWidget(title)
            sub = QLabel(self._continue_subtitle(entry))
            sub.setObjectName("ocioHistoryContinueSub")
            sub.setWordWrap(True)
            layout.addWidget(sub)
            btn = QPushButton(str(entry.get("primary_text") or "▶ Continuar viendo"))
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setStyleSheet(
                f"QPushButton {{ background-color: {ACCENT}; color: #08111c;"
                " border: none; border-radius: 6px; padding: 6px 10px;"
                " font-weight: 700; font-size: 12px; }"
                f"QPushButton:hover {{ background-color: {ACCENT_HOVER}; }}"
            )
            btn.setEnabled(entry.get("file_exists") is not False)
            btn.clicked.connect(
                lambda _c=False, e=dict(entry): self._activate_entry(e)
            )
            layout.addWidget(btn)
            self._continue_layout.addWidget(card)
        self._continue_layout.addStretch(1)
        if entries:
            # Altura de una mini-tarjeta (título+sub+botón+márgenes);
            # el sizeHint del contenedor aún no está plegado al crear.
            self._continue_scroll.setFixedHeight(108)
        else:
            self._continue_scroll.setFixedHeight(0)

    def _continue_subtitle(self, entry: dict[str, Any]) -> str:
        kind = str(entry.get("kind") or "")
        if kind == "series":
            _series = entry.get("series")
            series: dict[str, Any] = _series if isinstance(_series, dict) else {}
            parts = []
            if series.get("line"):
                parts.append(str(series["line"]))
            elif series.get("next_text"):
                parts.append(str(series["next_text"]))
            percent = entry_percent(entry)
            return " · ".join(parts + ([f"{percent}%"] if percent else []))
        percent = entry_percent(entry)
        year = entry.get("year")
        parts = [str(year)] if year else []
        if percent:
            parts.append(f"{percent}%")
        return " · ".join(parts)

    def _activate_entry(self, entry: dict[str, Any]) -> None:
        if entry.get("file_exists") is False and str(
            entry.get("primary_action") or ""
        ) != "next":
            return
        if str(entry.get("primary_action") or "") == "next" and isinstance(
            entry.get("primary_item"), dict
        ):
            self.next_requested.emit(dict(entry["primary_item"]))
            return
        item = entry.get("primary_item") or entry.get("item")
        if isinstance(item, dict) and item:
            self.play_requested.emit(dict(item))

    # -- cuadrícula ----------------------------------------------------
    def _grid_columns_count(self) -> int:
        try:
            width = max(1, int(self._grid_scroll.viewport().width()))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/history_view.py:_grid_columns_count fallo ignorado: %r", exc)
            width = 800
        return max(1, width // 232)

    def _render_grid(self) -> None:
        self._clear_layout(self._grid_layout)
        self._grid_cards = []
        columns = self._grid_columns_count()
        self._grid_columns = columns
        for position, entry in enumerate(self._page_items):
            row, col = divmod(position, columns)
            entry_id = str(entry.get("entry_id") or "")
            card = MediaCard(
                item_id=entry_id,
                title=str(entry.get("title") or "Sin título"),
                kind=str(entry.get("kind") or "movie"),
                poster_path=None,
                parent=self._grid_container,
                image_service=self._image_service,
                card_width=200,
            )
            card.set_content(
                str(entry.get("title") or "Sin título"),
                str(entry.get("kind") or "movie"),
                _grid_subtitle(entry),
            )
            percent = entry_percent(entry)
            card.set_progress(percent if percent else None)
            poster = entry.get("poster")
            try:
                card.bind(entry_id, str(poster) if poster else None)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/history_view.py:_render_grid fallo ignorado: %r", exc)
            if not poster:
                try:
                    card._title = str(entry.get("title") or "")
                    card._generate_placeholder()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/history_view.py:_render_grid fallo ignorado: %r", exc)
            # MediaCard.clicked emite el item_id enlazado.
            card.clicked.connect(
                lambda item_id="", _eid=entry_id: self._on_grid_clicked(_eid)
            )
            card.double_clicked.connect(
                lambda item_id="", _eid=entry_id: self._on_grid_double_clicked(_eid)
            )
            self._grid_cards.append(card)
            self._grid_layout.addWidget(card, row, col)

    def _entry_by_id(self, entry_id: str) -> dict[str, Any] | None:
        for entry in self._page_items:
            if str(entry.get("entry_id") or "") == str(entry_id or ""):
                return entry
        for entry in self._entries:
            if str(entry.get("entry_id") or "") == str(entry_id or ""):
                return entry
        return None

    def _on_grid_clicked(self, entry_id: str) -> None:
        # Un clic en cuadrícula = ir a la tarjeta de lista (con foco y
        # episodios desplegados si es una serie), como «abrir detalle».
        self._ensure_list_mode()
        self.focus_entry(entry_id)

    def _on_grid_double_clicked(self, entry_id: str) -> None:
        entry = self._entry_by_id(entry_id)
        if entry is not None:
            self._activate_entry(entry)

    def _clear_layout(self, layout) -> None:
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                layout.removeWidget(widget)
                try:
                    widget.deleteLater()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/history_view.py:_clear_layout fallo ignorado: %r", exc)

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)
        if self._mode == "grid" and self._page_items:
            columns = self._grid_columns_count()
            if columns != self._grid_columns:
                self._render_grid()

    def showEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().showEvent(event)
        if self._mode == "grid" and self._page_items:
            self._render_grid()
