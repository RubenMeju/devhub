"""Ocio (Media Center) tab for devhub.

Provides a visual library browser for local movies/series and a watch history.

Features:
- Separate folder selection for movies and series
- Background scanning with live progress feedback
- Grid display with posters, search, and double-click to play
- History tab with recently watched items
- Download missing posters from TMDB
"""

from __future__ import annotations

import os
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QObject, Qt, QThread, QTimer, Signal, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from core import media_manager as _media_manager_module
from core.config import load_config, update_media_preferences
from core.history_progress import (
    find_next_episode,
    movie_progress,
    next_label,
    parse_history_episode,
    series_line,
    series_tracking,
)
from core.media_manager import (
    PARTIAL_PREFIX,
    MediaManager,
    MediaScanThread,
    build_series_groups,
    show_key,
)
from core.poster_downloader import PosterDownloaderThread
from ui.history_card import HistoryListWidget, format_history_date
from ui.media_card import MediaCard
from ui.player_widget import PlayerWidget, has_multimedia
from ui.theme import (
    ACCENT,
    ACCENT_HOVER,
    BG,
    BORDER,
    DANGER,
    OCIO_BG,
    SURFACE,
    SURFACE_ALT,
    SURFACE_HOVER,
    SUCCESS,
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


class _NovedadesFetchThread(QThread):
    """Worker de estrenos TMDB en fondo (Inicio de Ocio, Novedades).

    Resuelve el contexto desde el store compartido (guarda cooperativa:
    aborta si la bóveda se bloquea a mitad) y refresca la caché de
    ``core/tmdb_novedades.py``. Emite la lista final en el hilo GUI.
    Nunca expone la clave; ante cualquier fallo emite la caché previa
    (o lista vacía). Soporta ``cancel()`` cooperativa.
    """

    ready = Signal(list)

    def __init__(self, tmdb_store: Any | None, parent: QObject | None = None):
        super().__init__(parent)
        self._tmdb_store = tmdb_store
        self._stop_event = threading.Event()

    def cancel(self) -> None:
        self._stop_event.set()
        try:
            self.requestInterruption()
        except RuntimeError:
            pass

    def run(self) -> None:  # noqa: D401 - Qt API (hilo worker)
        from core.tmdb_novedades import load_cached_novedades, refresh_novedades
        from core.tmdb_provider import resolve_tmdb_context

        if self._stop_event.is_set():
            return
        try:
            ctx = resolve_tmdb_context(
                self._tmdb_store, self._stop_event.is_set
            )
        except Exception:
            ctx = None
        if self._stop_event.is_set():
            return
        try:
            client = ctx.client if ctx is not None else None
            items, _state = refresh_novedades(client)
        except Exception:
            try:
                items = load_cached_novedades()
            except Exception:
                items = []
        if self._stop_event.is_set():
            return
        try:
            self.ready.emit([dict(it) for it in items if isinstance(it, dict)])
        except RuntimeError:
            pass


class OcioTab(QWidget):
    """Main Ocio tab with Library and History sections.

    Layout:
    - Header: title, subtitle, folder buttons (movies + series), scan button, progress bar, poster download button
    - Main tabs: "Biblioteca" | "Últimos Vistos"
      - Biblioteca: internal tabs "Películas" | "Series" (each with grid + search)
      - Últimos Vistos: table with poster, title, type, date, progress, play button
    """

    def __init__(
        self,
        config: dict[str, Any] | None = None,
        parent: QWidget | None = None,
        tmdb_store: Any | None = None,
        worker_registry: Any | None = None,
        on_config_fresh: Callable[[dict[str, Any]], None] | None = None,
    ):
        super().__init__(parent)
        self.config = config if isinstance(config, dict) else load_config()
        # M-1a: callback de realineación inyectado por MainWindow. Tras
        # cada persistencia (éxito o fallo con relectura), Ocio notifica
        # el objeto vigente para que window/ocio/tasks compartan identidad
        # y no quede ninguna copia obsoleta.
        self._on_config_fresh = on_config_fresh
        # Fase 2B/2C: referencias al store compartido y al registro de
        # trabajadores. En esta fase el store es la única fuente TMDB.
        # Se evita importar TmdbKeyStore aquí para no acoplar la UI al
        # tipo en tiempo de importación; la identidad se verifica en tests.
        self._tmdb_store = tmdb_store
        self._tmdb_client_cache = None
        # Fase 2D.2-c: disponibilidad online aplicada (None = aún sin
        # calcular). Solo lectura local vía ``has_key()``; sin red.
        self._tmdb_online_available: bool | None = None
        self._worker_registry = worker_registry
        # Diálogos de detalle abiertos (para cerrarlos en cleanup, C2).
        self._open_detail_dialogs: list = []
        self._media_manager = MediaManager()
        self._scan_thread: MediaScanThread | None = None
        self._poster_thread: PosterDownloaderThread | None = None
        self._is_scanning = False
        # Fase 1 (F2): último resultado conocido para mantener un resumen
        # visible y ofrecer reintento tras un fallo. `error` es el mensaje
        # público (sin rutas); `partial` indica resultados conservados con
        # aviso. `pending_partial` acumula el aviso de la fase de
        # películas cuando el modo "both" encadena el escaneo de series.
        self._last_scan: dict[str, Any] = {
            "movies": 0,
            "series": 0,  # número de series (shows), no de episodios
            "episodes": 0,
            "at": None,
            "error": None,
            "partial": False,
            "note": "",
        }
        self._pending_partial: str | None = None
        # Raw series episodes (the series grid shows one card per show).
        self._series_episodes: list[dict[str, Any]] = []
        self._active_series_dialog = None
        self._series_pending_play: dict[str, Any] | None = None
        # Per-load indexes to resolve history posters / next episodes without
        # extra scans, plus a poster-path cache to avoid repeated disk hits.
        self._history_lib_by_path: dict[str, dict[str, Any]] = {}
        self._history_lib_by_show: dict[str, list[dict[str, Any]]] = {}
        self._history_poster_cache: dict[str, str | None] = {}
        # Reproducción integrada (Fase 14): un solo player activo.
        self._player_widget: PlayerWidget | None = None
        # Fase 1 (Home): servicio de imágenes con vida de aplicación.
        # Se crea aquí con padre QApplication y se conecta una sola vez
        # al coordinador de cierre en el primer showEvent.
        try:
            app_instance = QApplication.instance()
        except RuntimeError:
            app_instance = None
        self._image_service = None
        self._image_service_attached = False
        try:
            if app_instance is not None:
                from core.image_pipeline import ImagePipelineService

                self._image_service = ImagePipelineService(app_instance)
        except Exception:
            self._image_service = None
        self._player_item: dict[str, Any] | None = None
        # Inicio sencillo: modelos del Home + estrenos TMDB (Novedades).
        # La lista local pinta al instante; los estrenos llegan en fondo
        # y re-renderizan al recibirse (caché 12 h en disco).
        self._home_movies: list[dict[str, Any]] = []
        self._home_shows: list[dict[str, Any]] = []
        self._home_novedades: list[dict[str, Any]] = []
        self._novedades_thread: _NovedadesFetchThread | None = None
        # H6: rutas detenidas expresamente (Detener = reiniciar): la
        # siguiente reproducción empieza desde cero (solo en memoria).
        self._restart_paths: set[str] = set()
        # H5: último refresco visual del historial (el guardado persiste
        # siempre; la reconstrucción de tarjetas se limita en el tiempo).
        self._history_ui_last_ms: float | None = None

        self._build_ui()
        self._restore_folders()
        # Fase 2D.2-c: estado inicial de indicadores (solo lectura local).
        self.refresh_tmdb_state()
        # Fase 1: la pestaña nace oculta (Dashboard es la inicial), así que
        # el showEvent puede tardar. Reintentar el attach al arrancar, una
        # vez que el loop ya conoce a la ventana propietaria.
        try:
            QTimer.singleShot(0, self._try_attach_service)
        except (RuntimeError, TypeError):
            pass

    # ------------------------------------------------------------------
    # TMDB store (Fase 2B: plumbing mínimo)
    # ------------------------------------------------------------------
    def set_tmdb_store(self, store: Any | None) -> None:
        """Retiene el store compartido (o None). Suelta caché transitoria."""
        self._tmdb_store = store
        self._tmdb_client_cache = None
        self.refresh_tmdb_state()

    def set_worker_registry(self, registry: Any | None) -> None:
        """Retiene el registro de trabajadores de aplicación (o None)."""
        self._worker_registry = registry

    def _notify_config_fresh(self, fresh: dict[str, Any]) -> None:
        """M-1a: propaga el objeto vigente al propietario (best-effort)."""
        cb = getattr(self, "_on_config_fresh", None)
        if cb is None:
            return
        try:
            cb(fresh)
        except Exception:
            pass

    def on_vault_state_changed(self, unlocked: bool) -> None:
        """Slot ante bloqueo/desbloqueo (Fase 2C).

        Limpia referencias locales y pide cancelación cooperativa al
        hilo de portadas vivo (sin esperar aquí: el `completed`
        restaurará la UI). Nunca invalida el store compartido (nada de
        clear_memory(), invalidate_app_generations(), lock() ni unlock()).
        Fase 2D.2-c: además refresca los indicadores online (solo
        lectura local, sin red ni workers).
        """
        self._tmdb_client_cache = None
        if not unlocked:
            thread = getattr(self, "_poster_thread", None)
            if thread is not None:
                try:
                    thread.cancel()
                except RuntimeError:
                    pass
            worker = getattr(self, "_novedades_thread", None)
            if worker is not None:
                try:
                    worker.cancel()
                except RuntimeError:
                    pass
        self.refresh_tmdb_state()
        # Al desbloquear, los estrenos pueden cargarse: reprogramar.
        if unlocked:
            try:
                self._schedule_novedades_refresh()
            except Exception:
                pass

    def on_tmdb_key_state_changed(self, has_key: bool) -> None:
        """Slot ante guardar/sustituir/eliminar clave (Fase 2D.2-c).

        Re-consulta el estado real con ``has_key()`` (el argumento es
        solo informativo) y actualiza indicadores sin red, sin workers
        y sin crear clientes. Idempotente: repetir el mismo estado no
        crea conexiones, diálogos ni operaciones. Nunca invalida el
        store compartido (nada de clear_memory(), lock() ni unlock()).
        Además reprograma los estrenos TMDB (la clave puede ser nueva).
        """
        self.refresh_tmdb_state()
        try:
            self._schedule_novedades_refresh()
        except Exception:
            pass

    def refresh_tmdb_state(self) -> None:
        """Actualiza indicadores online solo con ``has_key()`` (sin red).

        Nunca llama a ``get_key()`` ni recupera snapshots ni crea el
        cliente TMDB: solo presencia booleana. Con bóveda bloqueada o
        sin store muestra modo local. No inicia peticiones ni workers.
        """
        store = getattr(self, "_tmdb_store", None)
        available = False
        locked = True
        if store is not None:
            try:
                available = bool(store.has_key())
                locked = False
            except Exception:
                try:
                    locked = not bool(store.is_available)
                except Exception:
                    locked = True
                available = False
        self._tmdb_online_available = available
        if available:
            status_text = "● TMDB online"
            tip = (
                "Funciones online disponibles (TMDB). "
                "Busca en TMDB las portadas que falten."
            )
        elif locked:
            status_text = "○ TMDB local · bóveda bloqueada"
            tip = (
                "Bóveda bloqueada: desbloquéala en Bóveda para usar TMDB. "
                "Ocio funciona en modo local."
            )
        else:
            status_text = "○ TMDB local · sin clave"
            tip = (
                "Sin clave TMDB en la bóveda: configúrala en Bóveda. "
                "Ocio funciona en modo local."
            )
        label = getattr(self, "tmdb_status_label", None)
        if label is not None:
            label.setText(status_text)
            label.setToolTip(tip)
        btn = getattr(self, "btn_posters", None)
        if btn is not None:
            btn.setToolTip(tip)

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        self.setObjectName("ocioTab")
        self.setStyleSheet(f"QWidget#ocioTab {{ background-color: {OCIO_BG}; }}")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 4, 10, 10)
        outer.setSpacing(8)

        # Sin cabecera de títulos: se gana espacio vertical. El estado TMDB
        # y el acceso a Ajustes viven en la barra de navegación (TopBar).
        # La configuración (carpetas, escaneo, portadas) vive en el diálogo
        # global de Ajustes (ui/settings_dialog.py).
        # Fase 2D.2-c: indicador online/local (solo lectura local).
        self.tmdb_status_label = QLabel("")
        self.tmdb_status_label.setObjectName("muted")
        self.tmdb_status_label.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
        self.tmdb_status_label.setWordWrap(False)
        self.tmdb_status_label.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )

        # Conteo de biblioteca: vive en la TopBar, justo debajo del estado TMDB.
        # Solo números de películas y series, sin "actualizado".
        # Pequeño spinner de actividad: solo visible durante escaneo o
        # descarga de portadas (sustituye a la antigua barra azul).
        self._scan_spinner = QLabel("")
        self._scan_spinner.setObjectName("scanSpinner")
        self._scan_spinner.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
        self._scan_spinner.setFixedWidth(18)
        self._scan_spinner.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        self._scan_spinner.setVisible(False)
        self._spinner_frames = ["⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏"]
        self._spinner_frame = 0
        self._spinner_timer = QTimer(self)
        self._spinner_timer.setInterval(100)
        self._spinner_timer.timeout.connect(self._tick_spinner)
        self.scan_label = QLabel("")
        self.scan_label.setObjectName("muted")
        self.scan_label.setWordWrap(False)
        self.scan_label.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        self.scan_label.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 11px;")

        self.btn_settings = QPushButton("⚙")
        self.btn_settings.setToolTip("Abrir Ajustes (carpetas, escaneo, portadas, general)")
        self.btn_settings.setFixedWidth(36)
        self.btn_settings.clicked.connect(self._open_settings)

        # Compatibilidad: los controles de configuración siguen existiendo
        # como objetos (tests + lógica delegada desde Ajustes) pero ya no
        # ocupan la cabecera. Se mantienen ocultos.
        self.movies_folder_label = QLabel("Películas: —")
        self.movies_folder_label.setVisible(False)
        self.series_folder_label = QLabel("Series: —")
        self.series_folder_label.setVisible(False)

        self.btn_select_movies = QPushButton("📁 Carpeta de películas")
        self.btn_select_movies.setToolTip("Selecciona la carpeta donde están tus películas")
        self.btn_select_movies.clicked.connect(self._select_movies_folder)
        self.btn_select_movies.setVisible(False)

        self.btn_select_series = QPushButton("📁 Carpeta de series")
        self.btn_select_series.setToolTip("Selecciona la carpeta donde están tus series")
        self.btn_select_series.clicked.connect(self._select_series_folder)
        self.btn_select_series.setVisible(False)

        self.btn_scan = QPushButton("🔄 Escanear bibliotecas")
        self.btn_scan.clicked.connect(self._start_scan)
        self.btn_scan.setVisible(False)

        self.btn_posters = QPushButton("🖼️ Descargar portadas")
        self.btn_posters.setToolTip("Busca en TMDB las portadas que falten")
        self.btn_posters.clicked.connect(self._download_missing_posters)
        self.btn_posters.setVisible(False)

        # Aviso discreto cuando no hay carpetas (con acceso a Ajustes)
        self._folders_banner = QLabel("")
        self._folders_banner.setWordWrap(True)
        self._folders_banner.setStyleSheet(
            f"color: {TEXT_MUTED}; font-size: 12px; "
            f"background-color: {SURFACE}; border: 1px solid {BORDER}; "
            "border-radius: 8px; padding: 8px 12px;"
        )
        self._folders_banner.setVisible(False)
        outer.addWidget(self._folders_banner)
        self._btn_banner_settings = QPushButton("Abrir Ajustes…")
        self._btn_banner_settings.setToolTip("Configurar carpetas de películas y series")
        self._btn_banner_settings.clicked.connect(self._open_settings)
        self._btn_banner_settings.setVisible(False)
        outer.addWidget(self._btn_banner_settings)

        # Estado de progreso (solo visible durante escaneo/descarga)
        status_row = QHBoxLayout()
        status_row.setSpacing(8)
        self.progress_bar = QProgressBar()
        self.progress_bar.setVisible(False)
        self.progress_bar.setMaximumWidth(400)
        self.progress_bar.setStyleSheet(f"""
            QProgressBar {{
                background-color: {SURFACE_ALT};
                border: 1px solid {BORDER};
                border-radius: 5px;
                text-align: center;
                color: {TEXT};
                font-size: 11px;
            }}
            QProgressBar::chunk {{
                background-color: {ACCENT};
                border-radius: 5px;
            }}
        """)
        self.progress_bar.setMaximum(100)
        self.progress_bar.setValue(0)
        self.progress_label = QLabel("")
        self.progress_label.setWordWrap(True)
        self.progress_label.setAlignment(Qt.AlignmentFlag.AlignCenter | Qt.AlignmentFlag.AlignVCenter)
        self.progress_label.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")

        status_row.addStretch(1)
        status_row.addWidget(self.progress_bar)
        status_row.addWidget(self.progress_label)
        # Fase 1 (F2): reintento visible solo tras fallo o aviso parcial.
        # No inicia un segundo worker: _retry_scan respeta _is_scanning.
        self._btn_scan_retry = QPushButton("Reintentar")
        self._btn_scan_retry.setToolTip("Volver a escanear las carpetas configuradas")
        self._btn_scan_retry.setVisible(False)
        self._btn_scan_retry.clicked.connect(self._retry_scan)
        status_row.addWidget(self._btn_scan_retry)

        outer.addLayout(status_row)

        # Vista conmutada (Fase 14): 0 = biblioteca/historial, 1 = reproductor.
        # El reproductor vive dentro de Ocio: no hay ventana externa ni
        # selector de aplicaciones del sistema en la ruta integrada.
        self.view_stack = QStackedWidget()
        self.view_stack.setObjectName("ocioViewStack")
        self.view_stack.setStyleSheet(
            f"QStackedWidget#ocioViewStack {{ background-color: {OCIO_BG}; }}"
        )
        outer.addWidget(self.view_stack, 1)

        self.library_page = QWidget()
        self.library_page.setObjectName("ocioLibraryPage")
        self.library_page.setStyleSheet(
            f"QWidget#ocioLibraryPage {{ background-color: {OCIO_BG}; }}"
        )
        library_page_layout = QVBoxLayout(self.library_page)
        library_page_layout.setContentsMargins(0, 0, 0, 0)
        library_page_layout.setSpacing(0)

        # Main tab widget: Biblioteca | Últimos Vistos
        self.main_tabs = QTabWidget()
        self.main_tabs.setDocumentMode(True)
        library_page_layout.addWidget(self.main_tabs, 1)

        # ---- Sub-tab 1: Biblioteca ----
        self.library_widget = QWidget()
        library_layout = QVBoxLayout(self.library_widget)
        library_layout.setContentsMargins(0, 0, 0, 0)
        library_layout.setSpacing(10)

        # Search bar
        search_layout = QHBoxLayout()
        search_layout.setSpacing(8)
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Buscar por título...")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setMaximumWidth(300)
        self.search_edit.textChanged.connect(self._on_search_changed)
        search_layout.addStretch(1)
        search_layout.addWidget(self.search_edit)
        library_layout.addLayout(search_layout)

        # Internal tabs: Películas | Series
        self.library_tabs = QTabWidget()
        self.library_tabs.setDocumentMode(True)
        library_layout.addWidget(self.library_tabs, 1)

        self.movies_grid = LibraryGridWidget(kind_filter="movie")
        self.movies_grid.card_double_clicked.connect(self._on_card_double_clicked)
        self.movies_grid.clicked.connect(self._on_card_clicked)
        self.library_tabs.addTab(self.movies_grid, "Películas")

        self.series_grid = LibraryGridWidget(kind_filter="series")
        self.series_grid.card_double_clicked.connect(self._on_card_double_clicked)
        self.series_grid.clicked.connect(self._on_card_clicked)
        self.library_tabs.addTab(self.series_grid, "Series")

        self.main_tabs.addTab(self.library_widget, "Biblioteca")

        # ---- Sub-tab 2: Últimos Vistos ----
        # Compact horizontal cards (poster, state, progress, next episode).
        self.history_widget = QWidget()
        history_layout = QVBoxLayout(self.history_widget)
        history_layout.setContentsMargins(0, 0, 0, 0)
        history_layout.setSpacing(10)

        self.history_list = HistoryListWidget()
        self.history_list.play_requested.connect(self._on_play_requested)
        self.history_list.next_requested.connect(self._on_next_requested)
        # Fase 3: gestión explícita del progreso (reiniciar/marcar).
        self.history_list.restart_requested.connect(self._on_history_restart)
        self.history_list.mark_seen_requested.connect(self._on_history_mark_seen)
        history_layout.addWidget(self.history_list, 1)

        history_toolbar = QHBoxLayout()
        history_toolbar.setSpacing(8)
        self.btn_clear_history = QPushButton("Limpiar historial")
        self.btn_clear_history.setObjectName("dangerButton")
        self.btn_clear_history.clicked.connect(self._clear_history)
        history_toolbar.addWidget(self.btn_clear_history)
        history_toolbar.addStretch(1)
        history_layout.addLayout(history_toolbar)

        self.main_tabs.addTab(self.history_widget, "Últimos Vistos")

        # Fase 1 (Home cinematográfico): la navegación clásica por pestañas
        # queda oculta como almacén de datos compatible; la interfaz visible
        # es la barra superior interna + el stack persistente de vistas.
        self.main_tabs.setVisible(False)
        try:
            from ui.ocio_home import OcioStack
            from ui.ocio_topbar import OcioTopBar

            self._home_topbar = OcioTopBar()
            self._home_topbar.home_requested.connect(self._show_home_view)
            self._home_topbar.movies_requested.connect(self._show_movies_view)
            self._home_topbar.series_requested.connect(self._show_series_view)
            self._home_topbar.stats_requested.connect(self._show_stats_view)
            self._home_topbar.search_changed.connect(self._on_home_search)
            # Estado TMDB + conteo debajo + Ajustes a la derecha de la TopBar.
            # El spinner de escaneo va junto al conteo (fila horizontal).
            try:
                from PySide6.QtWidgets import QHBoxLayout as _HB

                _tb_layout = self._home_topbar.layout()
                _right_texts = QVBoxLayout()
                _right_texts.setContentsMargins(0, 0, 0, 0)
                _right_texts.setSpacing(0)
                _right_texts.addWidget(self.tmdb_status_label)
                _scan_row = _HB()
                _scan_row.setContentsMargins(0, 0, 0, 0)
                _scan_row.setSpacing(4)
                _scan_row.addWidget(self._scan_spinner)
                _scan_row.addWidget(self.scan_label)
                _right_texts.addLayout(_scan_row)
                _tb_layout.addLayout(_right_texts)
                _tb_layout.addWidget(self.btn_settings)
            except (RuntimeError, TypeError, AttributeError):
                pass
            library_page_layout.addWidget(self._home_topbar)
            self._home_stack = OcioStack(image_service=self._image_service)
            self._home_stack.card_clicked.connect(self._on_card_clicked)
            self._home_stack.card_double_clicked.connect(self._on_card_double_clicked)
            self._home_stack.hero_play_requested.connect(self._on_card_double_clicked)
            self._home_stack.hero_info_requested.connect(self._on_card_clicked)
            library_page_layout.addWidget(self._home_stack, 1)
            self._search_debounce = QTimer(self)
            self._search_debounce.setSingleShot(True)
            self._search_debounce.setInterval(250)
            self._search_debounce.timeout.connect(self._apply_home_search)
            self._home_ready = True
        except Exception:
            self._home_ready = False

        self.view_stack.addWidget(self.library_page)

        # ---- Vista 2: Reproductor integrado ----
        self.player_page = QWidget()
        self.player_page.setObjectName("ocioPlayerPage")
        self.player_page.setStyleSheet(
            f"QWidget#ocioPlayerPage {{ background-color: {OCIO_BG}; }}"
        )
        player_page_layout = QVBoxLayout(self.player_page)
        player_page_layout.setContentsMargins(0, 0, 0, 0)
        player_page_layout.setSpacing(0)
        self._player_widget = PlayerWidget(parent=self.player_page)
        self._player_widget.back_requested.connect(self._hide_player)
        self._player_widget.save_progress.connect(self._on_player_save)
        self._player_widget.error_message.connect(self._on_player_error)
        self._player_widget.next_requested.connect(self._on_player_next)
        self._player_widget.stopped.connect(self._on_player_stopped)
        try:
            self._player_widget.file_dropped.connect(self._on_external_file_dropped)
        except Exception:
            pass
        try:
            self._player_widget.audio_output_changed.connect(
                self._on_player_audio_output
            )
        except Exception:
            pass
        player_page_layout.addWidget(self._player_widget, 1)
        self.view_stack.addWidget(self.player_page)
        self.view_stack.setCurrentWidget(self.library_page)
        # Arrastrar una película a Ocio (biblioteca o reproductor) la
        # reproduce de inmediato en el reproductor integrado.
        try:
            self.setAcceptDrops(True)
        except Exception:
            pass

        # Load initial history
        self._load_history()

    # ------------------------------------------------------------------
    # Home cinematográfico (Fase 1)
    # ------------------------------------------------------------------
    def showEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().showEvent(event)
        self._try_attach_service()
        # Carga perezosa de estrenos al mostrar Ocio (también cubre la
        # clave guardada mientras la pestaña estaba oculta).
        try:
            self._schedule_novedades_refresh()
        except Exception:
            pass

    def _try_attach_service(self) -> None:
        """Conecta el servicio una sola vez al coordinador de cierre."""
        if getattr(self, "_image_service_attached", False):
            return
        try:
            service = getattr(self, "_image_service", None)
            if service is None:
                return
            window = self.window()
            attach = getattr(window, "attach_image_pipeline", None)
            if callable(attach):
                attach(service)
                self._image_service_attached = True
        except (RuntimeError, TypeError, AttributeError):
            pass

    def _show_home_view(self) -> None:
        stack = getattr(self, "_home_stack", None)
        bar = getattr(self, "_home_topbar", None)
        if bar is not None:
            bar.set_section("home")
        if stack is not None:
            try:
                stack.show_home()
            except RuntimeError:
                pass

    def _show_movies_view(self) -> None:
        stack = getattr(self, "_home_stack", None)
        bar = getattr(self, "_home_topbar", None)
        if bar is not None:
            bar.set_section("movies")
        if stack is not None:
            try:
                stack.show_movies()
            except RuntimeError:
                pass

    def _show_series_view(self) -> None:
        stack = getattr(self, "_home_stack", None)
        bar = getattr(self, "_home_topbar", None)
        if bar is not None:
            bar.set_section("series")
        if stack is not None:
            try:
                stack.show_series()
            except RuntimeError:
                pass

    def _show_stats_view(self) -> None:
        """Muestra Estadísticas y recarga datos en 2º plano (Fase B)."""
        stack = getattr(self, "_home_stack", None)
        bar = getattr(self, "_home_topbar", None)
        if bar is not None:
            try:
                bar.set_section("stats")
            except RuntimeError:
                pass
        if stack is not None:
            try:
                stack.show_stats()
            except RuntimeError:
                return
        try:
            self._refresh_stats()
        except Exception:
            pass

    def _refresh_stats(self) -> None:
        """Lanza StatsLoader; resultados viejos se ignoran por token."""
        from ui.stats_view import StatsLoader

        stack = getattr(self, "_home_stack", None)
        page = getattr(stack, "stats_page", None) if stack is not None else None
        if page is None:
            return
        try:
            page.set_loading()
        except RuntimeError:
            pass
        old = getattr(self, "_stats_loader", None)
        try:
            if old is not None and old.isRunning():
                return  # una carga en curso basta; evita hilos encolados.
        except RuntimeError:
            pass
        try:
            loader = StatsLoader(
                getattr(self, "_media_manager", None), parent=self
            )
            token = int(getattr(self, "_stats_token", 0) or 0) + 1
            self._stats_token = token
            loader.stats_ready.connect(
                lambda data, _t=token: self._on_stats_ready(data, _t)
            )
            loader.stats_failed.connect(
                lambda _msg, _t=token: self._on_stats_failed(_t)
            )
            loader.finished.connect(loader.deleteLater)
            self._stats_loader = loader
            loader.start()
        except Exception:
            pass

    def _on_stats_ready(self, data: dict, token: int) -> None:
        try:
            if token != getattr(self, "_stats_token", None):
                return
            stack = getattr(self, "_home_stack", None)
            page = getattr(stack, "stats_page", None) if stack is not None else None
            if page is not None:
                page.set_stats(dict(data or {}))
        except (RuntimeError, TypeError, ValueError, AttributeError):
            pass

    def _on_stats_failed(self, token: int) -> None:
        try:
            if token != getattr(self, "_stats_token", None):
                return
            stack = getattr(self, "_home_stack", None)
            page = getattr(stack, "stats_page", None) if stack is not None else None
            if page is not None:
                page.set_failed()
        except (RuntimeError, AttributeError):
            pass

    def _on_home_search(self, _text: str) -> None:
        bar = getattr(self, "_home_topbar", None)
        if bar is not None:
            try:
                if bar.current_section() != "search":
                    bar.set_section("search")
            except RuntimeError:
                pass
        timer = getattr(self, "_search_debounce", None)
        if timer is not None:
            try:
                timer.start()
            except RuntimeError:
                self._apply_home_search()

    def _apply_home_search(self) -> None:
        stack = getattr(self, "_home_stack", None)
        bar = getattr(self, "_home_topbar", None)
        if stack is None or bar is None:
            return
        try:
            term = bar.search_text().strip().lower()
        except RuntimeError:
            return
        if not term:
            try:
                stack.search_page.set_model([])
                stack.show_search()
            except RuntimeError:
                pass
            return
        movies = getattr(self, "_home_movies", None) or []
        shows = getattr(self, "_home_shows", None) or []
        novedades = getattr(self, "_home_novedades", None) or []
        matches: list[dict[str, Any]] = []
        for item in list(movies) + list(shows) + list(novedades):
            try:
                if term in str(item.get("title", "")).lower():
                    matches.append(item)
            except (AttributeError, TypeError):
                continue
        try:
            stack.search_page.set_model(matches)
            stack.show_search()
        except RuntimeError:
            pass

    def _hero_meta_line(self, item: dict[str, Any]) -> str:
        parts: list[str] = []
        try:
            # Estreno TMDB: fecha de estreno primero (formato local).
            if isinstance(item, dict) and item.get("external"):
                release = str(item.get("release_date") or "")
                if len(release) >= 10 and release[4] == "-" and release[7] == "-":
                    parts.append(
                        f"Estreno {release[8:10]}/{release[5:7]}/{release[0:4]}"
                    )
                elif item.get("year"):
                    parts.append(f"Estreno {item.get('year')}")
            year = item.get("year")
            if isinstance(year, int) and not isinstance(year, bool):
                parts.append(str(year))
            rating = item.get("rating")
            if isinstance(rating, (int, float)) and not isinstance(rating, bool):
                parts.append(f"★ {float(rating):.1f}")
            genres = item.get("genres")
            if isinstance(genres, list):
                names = [str(g).strip() for g in genres[:3] if str(g).strip()]
                if names:
                    parts.append(" · ".join(names))
            if "seasons" in item:
                try:
                    seasons = item.get("seasons") or {}
                    episodes = sum(len(v) for v in seasons.values() if isinstance(v, list))
                    parts.append(f"{episodes} episodios · {len(seasons)} temp.")
                except (AttributeError, TypeError):
                    pass
        except AttributeError:
            pass
        return "  ·  ".join(parts)

    def _refresh_home(self, history: list[dict[str, Any]] | None = None) -> None:
        """Reconstruye el Home y programa los estrenos TMDB en fondo.

        El parámetro ``history`` se conserva por compatibilidad pero se
        ignora: "Vistos recientemente" ya no existe en el Inicio.
        Pinta al instante con la biblioteca local + la caché de
        Novedades y lanza el refresco de estrenos en un worker.
        """
        self._rebuild_home_rows()
        self._schedule_novedades_refresh()

    def _rebuild_home_rows(self) -> None:
        """Reconstruye el Home desde los modelos canónicos (sin rebuilds)."""
        try:
            self._try_attach_service()
        except Exception:
            pass
        if not getattr(self, "_home_ready", False):
            return
        stack = getattr(self, "_home_stack", None)
        if stack is None:
            return
        try:
            from core.row_model import build_rows, select_hero

            movies = [
                m for m in (getattr(self.movies_grid, "_all_items", None) or [])
                if isinstance(m, dict) and m.get("kind", "movie") == "movie"
            ]
            shows = build_series_groups(list(getattr(self, "_series_episodes", None) or []))
            for group in shows:
                try:
                    count = group.get("episode_count", 0)
                    seasons = group.get("season_count", 0)
                    group["subtitle"] = f"📺 {count} episodios · {seasons} temp."
                except (AttributeError, TypeError):
                    pass
            try:
                from core.tmdb_novedades import load_cached_novedades

                cached = load_cached_novedades()
            except Exception:
                cached = []
            if cached:
                self._home_novedades = cached
            self._home_movies = movies
            self._home_shows = shows
            rows = build_rows(movies, shows, list(self._home_novedades))
            # Hero = último estreno de cine TMDB; sin estrenos (offline
            # y sin caché) se recurre al destacado de la biblioteca.
            hero = None
            try:
                fresh = [n for n in self._home_novedades if isinstance(n, dict)]
                fresh.sort(
                    key=lambda n: (str(n.get("release_date") or ""),
                                   str(n.get("id") or "")),
                    reverse=True,
                )
                hero = fresh[0] if fresh else None
            except (AttributeError, TypeError, IndexError):
                hero = None
            if hero is None:
                hero = select_hero(movies, shows)
            stack.home.set_hero(hero, self._hero_meta_line(hero) if hero else "")
            stack.home.set_rows(rows)
            try:
                from core.row_model import norm_title

                stack.movies_page.set_model(
                    sorted(movies, key=lambda m: (norm_title(m.get("title")), str(m.get("id"))))
                )
                stack.series_page.set_model(
                    sorted(shows, key=lambda s: (norm_title(s.get("title")), str(s.get("id"))))
                )
            except RuntimeError:
                pass
            # Reaplicar la búsqueda activa sobre el modelo nuevo.
            try:
                bar = getattr(self, "_home_topbar", None)
                if bar is not None and bar.current_section() == "search" and bar.search_text().strip():
                    self._apply_home_search()
            except RuntimeError:
                pass
        except RuntimeError:
            pass
        except Exception:
            pass

    def _schedule_novedades_refresh(self, force: bool = False) -> None:
        """Lanza el worker de estrenos TMDB (uno solo; sin drenaje).

        Carga perezosa: solo con Ocio visible (no hay red en
        construcciones ocultas ni en tests offscreen). Si ya hay
        estrenos con caché vigente no se relanza salvo ``force``.
        """
        if not getattr(self, "_home_ready", False):
            return
        try:
            if not self.isVisible():
                return
        except RuntimeError:
            return
        if not force:
            try:
                from core.tmdb_novedades import is_cache_fresh

                if self._home_novedades and is_cache_fresh():
                    return
            except Exception:
                pass
        try:
            thread = getattr(self, "_novedades_thread", None)
            if thread is not None and thread.isRunning():
                return
        except RuntimeError:
            self._novedades_thread = None
        registry = getattr(self, "_worker_registry", None)
        try:
            if registry is not None and registry.is_draining:
                return
        except (RuntimeError, AttributeError):
            pass
        try:
            worker = _NovedadesFetchThread(
                getattr(self, "_tmdb_store", None), parent=self
            )
        except (RuntimeError, TypeError):
            return
        if registry is not None:
            try:
                if not registry.track(worker):
                    try:
                        worker.deleteLater()
                    except RuntimeError:
                        pass
                    return
            except (RuntimeError, AttributeError, TypeError):
                pass
        else:
            try:
                worker.finished.connect(worker.deleteLater)
            except RuntimeError:
                pass
        try:
            worker.ready.connect(self._on_novedades_ready)
        except RuntimeError:
            return
        self._novedades_thread = worker
        try:
            worker.start()
        except RuntimeError:
            self._novedades_thread = None

    def _on_novedades_ready(self, items: list[dict[str, Any]]) -> None:
        """Aplica los estrenos recibidos y re-renderiza solo las filas."""
        self._novedades_thread = None
        try:
            self._home_novedades = [dict(it) for it in items if isinstance(it, dict)]
        except (TypeError, AttributeError):
            return
        # Sin reprogramar el worker: la caché ya quedó actualizada.
        self._rebuild_home_rows()

    def _invalidate_home_posters(self, paths: list[Any]) -> None:
        service = getattr(self, "_image_service", None)
        if service is None:
            return
        for path in paths or []:
            if not path or not isinstance(path, str):
                continue
            try:
                service.invalidate(path)
            except (RuntimeError, TypeError, ValueError, OSError, AttributeError):
                continue

    # ------------------------------------------------------------------
    # Ajustes globales
    # ------------------------------------------------------------------
    def _open_settings(self) -> None:
        """Abre el diálogo global de Ajustes (delegando a MainWindow si existe)."""
        try:
            window = self.window()
            opener = getattr(window, "open_settings", None)
            if callable(opener):
                opener()
                return
        except Exception:
            pass
        try:
            from ui.settings_dialog import SettingsDialog

            dlg = SettingsDialog(
                parent=self,
                config=self.config,
                ocio_tab=self,
                on_config_fresh=self._notify_config_fresh,
            )
            dlg.exec()
            try:
                self._restore_folders()
            except Exception:
                pass
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Folder handling
    # ------------------------------------------------------------------
    def _restore_folders(self) -> None:
        media_config = self.config.get("media", {})
        if not isinstance(media_config, dict):
            media_config = {}
        movies_folder = media_config.get("movies_folder", "")
        series_folder = media_config.get("series_folder", "")

        if movies_folder:
            self.movies_folder_label.setText(f"Películas: {movies_folder}")
        else:
            self.movies_folder_label.setText("Películas: —")

        if series_folder:
            self.series_folder_label.setText(f"Series: {series_folder}")
        else:
            self.series_folder_label.setText("Series: —")

        # Banner discreto solo cuando no hay nada configurado
        try:
            banner = getattr(self, "_folders_banner", None)
            btn = getattr(self, "_btn_banner_settings", None)
            if banner is not None:
                if not movies_folder and not series_folder:
                    banner.setText(
                        "Sin carpetas configuradas. Abre Ajustes para elegir "
                        "dónde están tus películas y series."
                    )
                    banner.setVisible(True)
                    if btn is not None:
                        btn.setVisible(True)
                else:
                    banner.setVisible(False)
                    if btn is not None:
                        btn.setVisible(False)
        except Exception:
            pass

        # Auto-scan if folders exist (respeta scan_on_startup)
        scan_on_startup = media_config.get("scan_on_startup", True)
        if (movies_folder or series_folder) and scan_on_startup:
            self._start_scan()

    def _select_movies_folder(self) -> None:
        current = self.movies_folder_label.text().replace("Películas: ", "").replace("—", "")
        start_dir = Path(current).expanduser() if current else Path.home()
        folder = QFileDialog.getExistingDirectory(
            self,
            "Seleccionar carpeta de películas",
            str(start_dir),
            QFileDialog.Option.ShowDirsOnly | QFileDialog.Option.DontResolveSymlinks,
        )
        if not folder:
            return

        previous = self.movies_folder_label.text()
        self.movies_folder_label.setText(f"Películas: {folder}")
        if not self._save_media_config("movies_folder", folder):
            # M-1: fallo de persistencia: restaurar etiqueta y no escanear
            # una ruta que no quedó guardada.
            self.movies_folder_label.setText(previous)
            return
        self._start_scan()

    def _select_series_folder(self) -> None:
        current = self.series_folder_label.text().replace("Series: ", "").replace("—", "")
        start_dir = Path(current).expanduser() if current else Path.home()
        folder = QFileDialog.getExistingDirectory(
            self,
            "Seleccionar carpeta de series",
            str(start_dir),
            QFileDialog.Option.ShowDirsOnly | QFileDialog.Option.DontResolveSymlinks,
        )
        if not folder:
            return

        previous = self.series_folder_label.text()
        self.series_folder_label.setText(f"Series: {folder}")
        if not self._save_media_config("series_folder", folder):
            self.series_folder_label.setText(previous)
            return
        self._start_scan()

    def _save_media_config(self, key: str, value: Any) -> bool:
        """Parcial vía update_media_preferences (sin dict obsoleto).

        Retorna True si se persistió; False si falló (M-1: la etiqueta y
        el escaneo los decide el llamante; aquí se realinea la memoria
        al valor persistido y se avisa sin afirmar éxito).

        M-1a: en ambos casos se notifica ``_on_config_fresh`` para que el
        propietario (MainWindow) realinee window/ocio/tasks al mismo
        objeto y no quede ninguna copia obsoleta.
        """
        try:
            if key == "movies_folder":
                _fresh, _res = update_media_preferences(
                    movies_folder=value
                )
            elif key == "series_folder":
                _fresh, _res = update_media_preferences(
                    series_folder=value
                )
            else:
                from core.config import update_config as _uc

                def _mut(c: dict[str, Any], _k: str = key, _v: Any = value) -> None:
                    # M-1b: mutador explícito, sin `or` secuencial.
                    media = c.get("media")
                    if not isinstance(media, dict):
                        media = {}
                        c["media"] = media
                    media[_k] = _v

                _fresh, _res = _uc(_mut)
            self.config = _fresh
            self._notify_config_fresh(_fresh)
            return True
        except Exception:
            pass
        # M-1: no fingir guardado; realinear al valor persistido.
        try:
            from core.config import load_config as _load

            persisted = _load()
            if isinstance(persisted, dict):
                self.config = persisted
                self._notify_config_fresh(persisted)
        except Exception:
            pass
        try:
            QMessageBox.warning(
                self,
                "Carpeta multimedia",
                "No se pudo guardar la carpeta. "
                "Se mantiene el último valor guardado.",
            )
        except Exception:
            pass
        return False

    # ------------------------------------------------------------------
    # Scanning
    # ------------------------------------------------------------------
    def _start_scan(self) -> bool:
        """Inicia el escaneo si no hay otro en curso (Fase 1, F2).

        Retorna True si se inició un worker, False si no (ya en curso o
        sin carpetas). Los llamantes (Ajustes) usan el retorno para no
        dejar «Escaneando…» congelado cuando nada se inició.
        """
        if self._is_scanning:
            self._set_scan_busy_note()
            return False

        media_config = self.config.get("media", {})
        if not isinstance(media_config, dict):
            media_config = {}

        movies_folder = media_config.get("movies_folder", "")
        series_folder = media_config.get("series_folder", "")

        if not movies_folder and not series_folder:
            self._set_scan_no_folders_note()
            return False

        self._is_scanning = True
        self.btn_scan.setEnabled(False)
        self.btn_scan.setText("Escaneando...")
        self.progress_bar.setVisible(False)
        self.progress_label.setText("")
        self._set_scan_spinning(True, tip="Escaneando bibliotecas…")

        # Determine scan target
        if movies_folder and not series_folder:
            self._scan_target = Path(movies_folder)
            self._scan_mode = "movies"
        elif series_folder and not movies_folder:
            self._scan_target = Path(series_folder)
            self._scan_mode = "series"
        elif movies_folder and series_folder:
            self._scan_target = None
            self._scan_mode = "both"
            self._movies_folder = Path(movies_folder)
            self._series_folder = Path(series_folder)
        else:
            self._is_scanning = False
            self.btn_scan.setEnabled(True)
            self.btn_scan.setText("🔄 Escanear bibliotecas")
            self.progress_bar.setVisible(False)
            self._set_scan_spinning(False)
            return False

        # H6: no se limpia la biblioteca anterior al iniciar. Los grids
        # solo se actualizan al recibir resultados (éxito: reemplazo;
        # parcial: fusión sin duplicados). Ante fallo se conserva todo.

        # Start scanning
        self._pending_partial = None
        self._scan_movies_seen = 0
        self._scan_series_seen = 0
        try:
            self._btn_scan_retry.setVisible(False)
        except RuntimeError:
            pass
        if self._scan_mode == "both":
            # We'll scan movies first, then series
            self._scan_one(Path(movies_folder), "movies")
        else:
            self._scan_one(self._scan_target, self._scan_mode)
        return True

    def _scan_one(self, folder: Path, mode: str) -> None:
        kind = "movie" if mode == "movies" else "series"
        # No sobrescribir un worker en marcha: retirarlo y conservar la
        # referencia hasta finished evita destruir un QThread en run().
        old = getattr(self, "_scan_thread", None)
        try:
            if old is not None and old.isRunning():
                retired = getattr(self, "_retired_scan_threads", None)
                if not isinstance(retired, list):
                    retired = []
                    self._retired_scan_threads = retired
                try:
                    old.requestInterruption()
                except Exception:
                    pass
                retired.append(old)
                try:
                    old.finished.connect(lambda _r=retired, _t=old: _r.remove(_t) if _t in _r else None)
                except Exception:
                    pass
        except Exception:
            pass
        self._scan_thread = MediaScanThread(self._media_manager, folder, kind=kind, parent=self)
        self._scan_thread.progress.connect(self._on_scan_progress)
        self._scan_thread.scan_completed.connect(
            lambda e: self._on_scan_completed(e, mode)
        )
        self._scan_thread.start()

    def _shows_count(self, episodes: list[dict[str, Any]] | None = None) -> int:
        """Número de series (shows) a partir de la lista de episodios.

        El escáner devuelve un dict por capítulo; la parrilla agrupa
        por serie con ``build_series_groups``. Contar la lista plana
        daría capítulos (p. ej. 1777) en vez de series (p. ej. 13).
        """
        eps = episodes if episodes is not None else getattr(self, "_series_episodes", None) or []
        try:
            return len(build_series_groups([e for e in eps if isinstance(e, dict)]))
        except Exception:
            return 0

    def _on_scan_progress(self, files_seen: int, movies_count: int, series_count: int) -> None:
        # El progreso vive en la TopBar: spinner + conteo, sin barra azul.
        # ``series_count`` del worker son CAPÍTULOS vistos hasta ahora
        # (el escáner emite un dict por episodio), no series: se rotula
        # como episodios para no confundir. Se suman los acumulados de
        # la fase anterior en modo "both" (si no, al escanear series
        # pondría "0 películas").
        try:
            movies_total = int(getattr(self, "_scan_movies_seen", 0) or 0) + int(movies_count or 0)
        except (TypeError, ValueError):
            movies_total = int(movies_count or 0)
        try:
            episodes_total = int(getattr(self, "_scan_series_seen", 0) or 0) + int(series_count or 0)
        except (TypeError, ValueError):
            episodes_total = int(series_count or 0)
        self._set_scan_spinning(True, tip=f"Escaneando… {files_seen} archivos")
        self.scan_label.setText(f"{movies_total} películas · {episodes_total} episodios")

    def _retry_scan(self) -> None:
        """Reintento explícito tras fallo o aviso parcial (Fase 1, F2).

        Nunca duplica workers: si ya hay uno activo solo informa.
        """
        if self._is_scanning:
            self._set_scan_busy_note()
            return
        self._start_scan()

    def _set_scan_busy_note(self) -> None:
        """Avisa de que ya hay un escaneo en curso (sin tocar el progreso)."""
        try:
            self.scan_label.setText("Ya hay un escaneo en curso…")
        except RuntimeError:
            pass

    def _set_scan_no_folders_note(self) -> None:
        """Indica cómo configurar carpetas en vez de terminar en silencio."""
        try:
            self.scan_label.setText(
                "Sin carpetas configuradas. Abre Ajustes para elegir "
                "dónde están tus películas y series."
            )
        except RuntimeError:
            pass
        try:
            banner = getattr(self, "_folders_banner", None)
            btn = getattr(self, "_btn_banner_settings", None)
            if banner is not None:
                banner.setText(
                    "Sin carpetas configuradas. Abre Ajustes para elegir "
                    "dónde están tus películas y series."
                )
                banner.setVisible(True)
            if btn is not None:
                btn.setVisible(True)
        except RuntimeError:
            pass

    def _tick_spinner(self) -> None:
        """Avanza un paso del spinner de actividad de la TopBar."""
        try:
            frames = getattr(self, "_spinner_frames", None) or ["⟳"]
            self._spinner_frame = (getattr(self, "_spinner_frame", 0) + 1) % len(frames)
            spinner = getattr(self, "_scan_spinner", None)
            if spinner is not None and not spinner.isHidden():
                spinner.setText(frames[self._spinner_frame])
        except RuntimeError:
            pass

    def _set_scan_spinning(self, active: bool, tip: str = "") -> None:
        """Muestra u oculta el spinner junto al conteo (TopBar)."""
        try:
            spinner = getattr(self, "_scan_spinner", None)
            timer = getattr(self, "_spinner_timer", None)
            if spinner is None:
                return
            if active:
                frames = getattr(self, "_spinner_frames", None) or ["⟳"]
                spinner.setText(frames[0])
                if tip:
                    spinner.setToolTip(tip)
                    self.scan_label.setToolTip(tip)
                spinner.setVisible(True)
                if timer is not None and not timer.isActive():
                    try:
                        timer.start()
                    except RuntimeError:
                        pass
            else:
                if timer is not None:
                    try:
                        timer.stop()
                    except RuntimeError:
                        pass
                spinner.setVisible(False)
                spinner.setToolTip("")
        except RuntimeError:
            pass

    def _scan_summary_text(self, movies: int, series: int, partial: bool = False) -> str:
        """Resumen persistente del último escaneo (solo conteos).

        ``series`` es número de SERIES (shows, p. ej. 13), no de
        capítulos. El detalle de episodios va en el tooltip
        (ver ``_series_tooltip``).
        """
        base = (
            f"{movies} película{'s' if movies != 1 else ''} · "
            f"{series} serie{'s' if series != 1 else ''}"
        )
        if partial:
            return f"⚠ Escaneo parcial: {base}"
        return base

    @staticmethod
    def _series_tooltip(shows: int, episodes: int, note: str = "") -> str:
        """Detalle para el tooltip: capítulos agrupados en series."""
        if shows > 0:
            tip = f"{episodes} episodio{'s' if episodes != 1 else ''} en {shows} serie{'s' if shows != 1 else ''}"
        else:
            tip = ""
        if note:
            tip = f"{tip} ({note})" if tip else note
        return tip

    def _on_scan_completed(
        self,
        error: str | None,
        mode: str,
    ) -> None:
        # Los resultados viajan por atributo del hilo, no por la señal
        # (ver MediaScanThread): leer antes de encadenar el siguiente
        # escaneo, que sustituye self._scan_thread.
        thread = self._scan_thread
        results = getattr(thread, "results", None) if thread is not None else None
        if error is None and results is None:
            error = "Escaneo sin resultados (hilo interrumpido)."

        # Aviso parcial: conserva resultados válidos (prefijo PARTIAL_PREFIX).
        partial_note: str | None = None
        if isinstance(error, str) and error.startswith(PARTIAL_PREFIX):
            partial_note = error[len(PARTIAL_PREFIX):].strip() or "algunas carpetas no se pudieron leer"
            error = None

        # Handle errors
        if error:
            self.progress_bar.setVisible(False)
            self.progress_label.setText("")
            self._set_scan_spinning(False)
            try:
                self.scan_label.setText(f"No se pudo escanear: {error}")
                self._btn_scan_retry.setVisible(True)
            except RuntimeError:
                pass
            self.btn_scan.setEnabled(True)
            self.btn_scan.setText("🔄 Escanear bibliotecas")
            self._is_scanning = False
            self._pending_partial = None
            # En fallo se conserva lo ya conocido: las series son shows,
            # no capítulos (ver _shows_count).
            self._last_scan = {
                "movies": getattr(self, "_scan_movies_seen", 0),
                "series": self._shows_count(),
                "episodes": len(getattr(self, "_series_episodes", None) or []),
                "at": datetime.now().isoformat(timespec="seconds"),
                "error": str(error),
                "partial": False,
                "note": "",
            }
            return

        movies: list[dict[str, Any]] = results[0] if results else []
        series: list[dict[str, Any]] = results[1] if results else []
        self._scan_movies_seen = getattr(self, "_scan_movies_seen", 0) + len(movies)
        self._scan_series_seen = getattr(self, "_scan_series_seen", 0) + len(series)

        # H6: la vista solo se actualiza con resultados en mano. Éxito
        # completo: reemplazo (lo eliminado desaparece). Parcial: fusión
        # sin duplicados (lo anterior no comprobado se conserva). Las
        # películas y las series nunca se mezclan: cada fase toca su grid.
        movies_partial = partial_note is not None
        if mode == "movies" or mode == "both":
            if movies_partial:
                self.movies_grid.add_items(movies)
            else:
                self.movies_grid.set_items(movies)
        series_pending = getattr(self, "_pending_partial", None)
        if mode == "series" or mode == "both":
            if partial_note is None and not series_pending:
                self._series_episodes = list(series)
            else:
                for item in series:
                    if item not in self._series_episodes:
                        self._series_episodes.append(item)
            self._refresh_series_grid()

        # If scanning "both" (movies then series), start series scan after movies
        if mode == "movies" and hasattr(self, "_series_folder"):
            if partial_note:
                self._pending_partial = partial_note
            try:
                self.scan_label.setText("Películas listas… escaneando series…")
                self._set_scan_spinning(True, tip="Escaneando series…")
            except RuntimeError:
                pass
            self._scan_one(self._series_folder, "series")
            return

        # Scan completed: reset UI state, keep persistent summary (F2).
        # ``total_series`` son SERIES (shows agrupados, p. ej. 13), no
        # capítulos: el escáner devuelve un dict por episodio.
        notes = []
        if getattr(self, "_pending_partial", None):
            notes.append(self._pending_partial)
            self._pending_partial = None
        if partial_note:
            notes.append(partial_note)
        combined_note = "; ".join(n for n in notes if n)
        is_partial = bool(combined_note)
        total_movies = getattr(self, "_scan_movies_seen", 0)
        total_episodes = len(getattr(self, "_series_episodes", None) or [])
        total_shows = self._shows_count()
        try:
            text = self._scan_summary_text(total_movies, total_shows, is_partial)
            if is_partial and combined_note:
                text += f" ({combined_note})"
            self.scan_label.setText(text)
            self.scan_label.setToolTip(
                self._series_tooltip(total_shows, total_episodes, combined_note if is_partial else "")
            )
            self._btn_scan_retry.setVisible(is_partial)
        except RuntimeError:
            pass
        self.progress_bar.setVisible(False)
        self.progress_label.setText("")
        self._set_scan_spinning(False)
        self.btn_scan.setEnabled(True)
        self.btn_scan.setText("🔄 Escanear bibliotecas")
        self._is_scanning = False
        self._last_scan = {
            "movies": total_movies,
            "series": total_shows,
            "episodes": total_episodes,
            "at": datetime.now().isoformat(timespec="seconds"),
            "error": None,
            "partial": is_partial,
            "note": combined_note,
        }
        # The library is now known: refresh history cards so series can
        # resolve posters and "next episode" actions.
        try:
            self._load_history()
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Search
    # ------------------------------------------------------------------
    def _on_search_changed(self, term: str) -> None:
        self.movies_grid.filter(term)
        self.series_grid.filter(term)

    # ------------------------------------------------------------------
    # Series grouping
    # ------------------------------------------------------------------
    def _watched_paths(self, limit: int = 5000) -> set[str]:
        try:
            return {str(r.get("path") or "") for r in self._media_manager.get_history(limit=limit)}
        except Exception:
            return set()

    def _refresh_series_grid(self) -> None:
        """Rebuild the series grid: one card per show with episode counts."""
        groups = build_series_groups(self._series_episodes)
        for group in groups:
            count = group.get("episode_count", 0)
            seasons = group.get("season_count", 0)
            group["subtitle"] = f"📺 {count} episodios · {seasons} temp."
        self.series_grid.set_items(groups)

    def _first_unwatched_episode(self, show: dict[str, Any]) -> dict[str, Any] | None:
        # "Continuar" desde Inicio debe reanudar el episodio a medias
        # (p. ej. S07E24) antes que el primer episodio nunca abierto
        # (p. ej. S01E07). El episodio en curso ya está en el historial
        # y la lógica anterior lo saltaba siempre.
        seasons: dict[int, list[dict[str, Any]]] = show.get("seasons") or {}
        ordered: list[dict[str, Any]] = []
        for season in sorted(seasons):
            ordered.extend(seasons[season])
        try:
            from core.history_progress import select_resume_episode

            return select_resume_episode(ordered, self._watched_paths())
        except Exception:
            pass
        watched = self._watched_paths()
        for ep in ordered:
            if str(ep.get("path") or "") not in watched:
                return ep
        return ordered[0] if ordered else None

    # ------------------------------------------------------------------
    # Playback handling
    # ------------------------------------------------------------------
    def _tmdb_context_or_none(self) -> tuple[Any | None, str]:
        """Resuelve el contexto TMDB o None si degradado local (Fase 2C).

        Fuente única: ``resolve_tmdb_client(self._tmdb_store)``. Nunca
        consulta ``config["media"]["tmdb_api_key"]`` ni pregunta al
        usuario. Devuelve (contexto|None, estado "ok"|"locked"|"missing").
        No solicita la contraseña maestra: con bóveda bloqueada o sin
        clave, la ficha funciona con datos locales.
        """
        from core.tmdb_provider import resolve_tmdb_client, resolve_tmdb_context

        try:
            resolution = resolve_tmdb_client(self._tmdb_store)
        except Exception:
            return None, "locked"
        status = resolution.status
        if status != "ok":
            return None, status
        try:
            ctx = resolve_tmdb_context(self._tmdb_store)
        except Exception:
            return None, status
        if ctx is None:
            return None, status
        return ctx, "ok"

    def _on_card_clicked(self, item: dict[str, Any]) -> None:
        # Estreno TMDB externo: solo ficha informativa + tráiler.
        if isinstance(item, dict) and item.get("external"):
            self._open_external_detail(item)
            return
        if "seasons" in item:
            self._open_series_dialog(item)
            return

        from ui.media_detail_dialog import MediaDetailDialog

        # H-2C-03: durante el drenaje no se resuelve TMDB; la ficha abre
        # en modo local sin crear workers.
        registry = getattr(self, "_worker_registry", None)
        if registry is not None and registry.is_draining:
            tmdb, status = None, "locked"
        else:
            tmdb, status = self._tmdb_context_or_none()

        try:
            dialog = MediaDetailDialog(
                item=item,
                tmdb=tmdb,
                tmdb_status=status,
                parent=self,
                worker_registry=getattr(self, "_worker_registry", None),
            )
            dialog.play_requested.connect(self._on_card_double_clicked)
            dialog.poster_redownload_requested.connect(self._on_redownload_poster)
            self._open_detail_dialogs.append(dialog)
            try:
                dialog.exec()
            finally:
                try:
                    self._open_detail_dialogs.remove(dialog)
                except ValueError:
                    pass
        except Exception as exc:
            QMessageBox.critical(self, "Error", f"No se pudo abrir la ficha: {exc}")

    def _open_external_detail(self, item: dict[str, Any]) -> None:
        """Ficha de solo lectura para un estreno TMDB (info + tráiler).

        Los datos ya vienen resueltos por la caché de Novedades; no hay
        fetch ni reproducción. Si la bóveda está desbloqueada y hay
        clave, el diálogo puede mostrar el tráiler ya resuelto en fondo.
        """
        from ui.media_detail_dialog import MediaDetailDialog

        try:
            details = dict(item)
            dialog = MediaDetailDialog(
                item=item,
                tmdb=None,
                tmdb_status="ok",
                parent=self,
                worker_registry=getattr(self, "_worker_registry", None),
                external_details=details,
            )
            self._open_detail_dialogs.append(dialog)
            try:
                dialog.exec()
            finally:
                try:
                    self._open_detail_dialogs.remove(dialog)
                except ValueError:
                    pass
        except Exception as exc:
            QMessageBox.critical(self, "Error", f"No se pudo abrir la ficha: {exc}")

    def _open_series_dialog(self, show: dict[str, Any]) -> None:
        from ui.series_dialog import SeriesDetailDialog

        # H-2C-03: durante el drenaje no se resuelve TMDB; la ficha abre
        # en modo local sin crear workers.
        registry = getattr(self, "_worker_registry", None)
        if registry is not None and registry.is_draining:
            tmdb, status = None, "locked"
        else:
            tmdb, status = self._tmdb_context_or_none()

        try:
            dialog = SeriesDetailDialog(
                show=show,
                tmdb=tmdb,
                tmdb_status=status,
                watched_paths=self._watched_paths(),
                parent=self,
                worker_registry=getattr(self, "_worker_registry", None),
            )
            dialog.play_requested.connect(self._on_series_dialog_play)
            dialog.poster_redownload_requested.connect(self._on_redownload_poster)
            self._active_series_dialog = dialog
            self._series_pending_play = None
            try:
                dialog.exec()
            finally:
                self._active_series_dialog = None
            pending = getattr(self, "_series_pending_play", None)
            self._series_pending_play = None
            if isinstance(pending, dict) and pending:
                # Tras el cierre: una sola petición de reproducción.
                self._play_item(pending)
        except Exception as exc:
            self._active_series_dialog = None
            QMessageBox.critical(self, "Error", f"No se pudo abrir la ficha: {exc}")

    def _on_series_dialog_play(self, item: dict[str, Any]) -> None:
        """Ver en la ficha de serie: cierra el diálogo y reproduce tras el cierre.

        El diálogo se abre con ``exec()`` (bucle modal): aceptar aquí y
        reproducir después evita reentradas y dobles reproducciones.
        Si el archivo no existe, no se cierra: ``_play_item`` muestra el
        aviso actual con el diálogo aún abierto.
        """
        try:
            target = dict(item) if isinstance(item, dict) else {}
        except Exception:
            target = {}
        if "seasons" in target:
            try:
                episode = self._first_unwatched_episode(target)
            except Exception:
                episode = None
            if episode is None:
                return
            target = dict(episode)
        try:
            path = str(target.get("path") or "")
        except Exception:
            path = ""
        if path and not Path(path).is_file():
            self._play_item(target)
            return
        self._series_pending_play = target
        dlg = getattr(self, "_active_series_dialog", None)
        if dlg is not None:
            try:
                dlg.accept()
            except Exception:
                pass

    def _on_card_double_clicked(self, item: dict[str, Any]) -> None:
        # Estreno externo: el doble-clic abre la misma ficha informativa.
        if isinstance(item, dict) and item.get("external"):
            self._open_external_detail(item)
            return
        if "seasons" in item:
            episode = self._first_unwatched_episode(item)
            if episode is None:
                return
            self._play_item(episode)
            return
        self._play_item(item)

    def _tmdb_status_message(self, status: str) -> str:
        if status == "missing":
            return "No hay clave TMDB en la bóveda."
        return "Bóveda bloqueada: desbloquéala para usar TMDB."

    def _on_redownload_poster(self, item: dict[str, Any]) -> None:
        """Re-descarga el póster de un único elemento desde la ficha de detalle.

        Fase 2C: síncrono en el hilo GUI (decisión de alcance), protegido
        por las mismas puertas que el lote. Sin clave disponible no hay
        red ni escrituras.
        """
        from core.poster_downloader import PosterDownloader

        tmdb, status = self._tmdb_context_or_none()
        if tmdb is None:
            QMessageBox.information(
                self, "Re-descargar póster", self._tmdb_status_message(status)
            )
            return

        if "seasons" in item:
            result = PosterDownloader._download_show_poster(
                str(item.get("show_key") or ""),
                str(item.get("title") or ""),
                tmdb.snapshot,
                tmdb.store,
            )
            if result.get("error"):
                if result.get("stale"):
                    QMessageBox.information(
                        self, "Re-descargar póster", str(result["error"])
                    )
                else:
                    QMessageBox.warning(self, "Re-descargar póster", str(result["error"]))
                return
            if result.get("downloaded"):
                self._refresh_series_grid()
                # Fase 1: invalidar la entrada y regenerar el Home.
                self._invalidate_home_posters([item.get("poster")])
                self._refresh_home()
                if self._active_series_dialog is not None:
                    try:
                        self._active_series_dialog.accept()
                    except Exception:
                        pass
                    self._active_series_dialog = None
                QMessageBox.information(self, "Re-descargar póster", "Póster actualizado correctamente.")
            return

        result = PosterDownloader._download_single_poster(
            item, tmdb.snapshot, tmdb.store
        )
        if result.get("error"):
            if result.get("stale"):
                QMessageBox.information(
                    self, "Re-descargar póster", str(result["error"])
                )
            else:
                QMessageBox.warning(self, "Re-descargar póster", str(result["error"]))
            return
        if result.get("downloaded"):
            # Refrescar la tarjeta en la cuadrícula correspondiente
            grid = self.movies_grid if item.get("kind") == "movie" else self.series_grid
            items = list(grid._all_items)
            for i, existing in enumerate(items):
                if existing.get("id") == item.get("id"):
                    items[i] = item
                    break
            grid.set_items(items)
            # Fase 1: invalidar la entrada y regenerar el Home.
            self._invalidate_home_posters([item.get("poster")])
            self._refresh_home()
            QMessageBox.information(self, "Re-descargar póster", "Póster actualizado correctamente.")

    def _on_play_requested(self, item: dict[str, Any]) -> None:
        self._play_item(item)

    def _open_media_file(self, path: str) -> bool:
        """Open a media file with the system default app (multiplataforma Qt).

        Fallback externo cuando el reproductor integrado no está disponible
        (sin Qt Multimedia o reproducción sin registro). Solo lanza el
        reproductor externo; registrar el visionado es responsabilidad de
        :meth:`_play_item`.
        """
        file_path = Path(path)
        if not file_path.is_file():
            return False
        try:
            opened = QDesktopServices.openUrl(QUrl.fromLocalFile(str(file_path)))
        except Exception:
            opened = False
        if not opened:
            # Fallback por SO: os.startfile (Windows) / xdg-open (Linux).
            try:
                from core.platform_utils import is_windows, launch_detached

                if is_windows():
                    os.startfile(str(file_path))  # noqa: S606
                else:
                    launch_detached(["xdg-open", str(file_path)])
                opened = True
            except Exception:
                opened = False
        return bool(opened)

    def _play_item(self, item: dict[str, Any], *, record_watched: bool = True) -> None:
        path = item.get("path")
        if not path:
            return
        file_path = Path(path)
        if not file_path.is_file():
            try:
                QMessageBox.information(
                    self,
                    "Reproducir",
                    "El archivo ya no existe o fue eliminado de la biblioteca.",
                )
            except Exception:
                pass
            return

        # Ruta integrada (Fase 14.1/H3): reproductor dentro de DevHub.
        # Solo para reproducciones con registro; la vista previa sin
        # registro (record_watched=False) y los entornos sin Qt Multimedia
        # conservan la apertura externa histórica.
        # Con Multimedia disponible NO hay fallback externo: si el player
        # no abre el archivo, el error ya fue mostrado al usuario y se
        # vuelve a la biblioteca sin registros espurios ni diálogos dobles.
        player = getattr(self, "_player_widget", None)
        if record_watched and player is not None and has_multimedia():
            try:
                handled = self._open_in_player(item)
            except Exception:
                try:
                    QMessageBox.warning(
                        self, "Reproductor", "No se pudo abrir el archivo."
                    )
                except Exception:
                    pass
                return
            if handled:
                return
            return

        self._open_media_file(str(file_path))
        if not record_watched:
            return

        # R3: el reproductor externo no informa de su posición; abrir con
        # él no debe destruir el progreso guardado por el reproductor
        # integrado. Si ya existe registro con progreso, se re-marca con
        # sus mismos valores (solo refresca recencia/metadatos); la guarda
        # anti-degradado de MediaManager.mark_watched lo protege además.
        # Record in history (episodes keep their SxxExx label as subtitle;
        # item["title"] already holds the show name, official one if known).
        prev_progress = 0
        prev_duration: int | None = None
        try:
            prev = self._history_record_for(str(file_path))
        except Exception:
            prev = None
        if prev is not None:
            try:
                prev_progress = int(prev.get("progress_ms") or 0)
            except (TypeError, ValueError):
                prev_progress = 0
            try:
                raw_duration = prev.get("duration_ms")
                prev_duration = int(raw_duration) if raw_duration is not None else None
            except (TypeError, ValueError):
                prev_duration = None
        self._media_manager.mark_watched(
            path=str(file_path),
            title=item.get("title", ""),
            kind=item.get("kind", "movie"),
            progress_ms=prev_progress if prev_progress > 0 else 0,
            duration_ms=prev_duration,
            year=item.get("year"),
            subtitle=item.get("episode_label") if item.get("kind") == "series" else None,
        )

        # Refresh history cards and any open series dialog marks
        self._load_history()
        if self._active_series_dialog is not None:
            try:
                self._active_series_dialog.refresh_watched(self._watched_paths())
            except Exception:
                pass

    # ------------------------------------------------------------------
    # Reproducción integrada (Fase 14)
    # ------------------------------------------------------------------
    def _open_in_player(self, item: dict[str, Any]) -> bool:
        """Cede el item al reproductor integrado.

        Devuelve ``True`` cuando el player se encarga (abierto con éxito
        o error ya notificado al usuario): el llamante no debe abrir
        nada externamente. Solo devuelve ``False`` sin player o sin
        Qt Multimedia, único caso con fallback externo permitido (H3).

        R1: la orden de reinicio (``_restart_paths``, puesta por Detener
        expreso) se consume UNA sola vez: si la apertura tiene éxito, la
        ruta sale del conjunto para que el progreso nuevo posterior
        vuelva a reanudarse. Sin éxito se conserva (el reinicio sigue
        pendiente).
        """
        player = getattr(self, "_player_widget", None)
        if player is None or not has_multimedia():
            return False
        # H4: guardar el contenido actual antes de cambiar, sin ceros
        # espurios, y drenar sus señales pendientes mientras están
        # suprimidas por _stopping.
        try:
            if getattr(player, "_item", None):
                player.stop_and_save()
                try:
                    from PySide6.QtCore import QCoreApplication

                    QCoreApplication.sendPostedEvents(player, 0)
                except Exception:
                    pass
        except Exception:
            pass
        resume_ms = self._resume_position_ms(item)
        known_ms = self._known_duration_ms(item)
        next_item = self._next_for_player(item)
        try:
            from core.config import sanitize_autoplay_next

            media = self.config.get("media")
            raw = media.get("autoplay_next") if isinstance(media, dict) else None
            player.set_autoplay_enabled(sanitize_autoplay_next(raw))
        except Exception:
            pass
        # Salida de audio recordada (auriculares/monitor/sistema).
        try:
            from core.config import sanitize_audio_output

            media = self.config.get("media")
            raw_out = media.get("audio_output") if isinstance(media, dict) else None
            player.set_audio_output(sanitize_audio_output(raw_out))
        except Exception:
            pass
        try:
            opened = bool(
                player.open_item(
                    item,
                    resume_ms=resume_ms,
                    next_item=next_item,
                    known_duration_ms=known_ms,
                )
            )
        except Exception as exc:
            try:
                QMessageBox.warning(
                    self, "Reproductor", f"No se pudo abrir el archivo: {exc}"
                )
            except Exception:
                pass
            return True
        if not opened:
            # open_item ya emitió error_message (diálogo único): no fallback.
            return True
        # R1: reinicio consumido: la próxima vez este contenido ya puede
        # volver a reanudarse desde el progreso nuevo que genere.
        try:
            self._restart_paths.discard(str(item.get("path") or ""))
        except Exception:
            pass
        self._player_item = dict(item)
        try:
            self.view_stack.setCurrentWidget(self.player_page)
        except Exception:
            pass
        return True

    def _history_record_for(self, path: str) -> dict[str, Any] | None:
        """Registro previo del historial para ``path`` (o ``None``)."""
        if not path:
            return None
        try:
            for record in self._media_manager.get_history(limit=5000):
                if str(record.get("path") or "") == path:
                    return dict(record)
        except Exception:
            return None
        return None

    def _resume_position_ms(self, item: dict[str, Any]) -> int | None:
        """Posición anterior guardada, o ``None`` para empezar de cero."""
        path = str(item.get("path") or "")
        if not path:
            return None
        # H6: tras Detener expreso, la siguiente vez empieza desde cero.
        try:
            if path in getattr(self, "_restart_paths", ()):
                return None
        except Exception:
            pass
        record = self._history_record_for(path)
        if record is None:
            return None
        try:
            progress = int(record.get("progress_ms") or 0)
        except (TypeError, ValueError):
            return None
        if progress <= 0:
            return None
        try:
            duration = record.get("duration_ms")
            duration_n = int(duration) if duration is not None else None
        except (TypeError, ValueError):
            duration_n = None
        if duration_n and duration_n > 0 and progress / duration_n >= 0.95:
            return None  # ya vista: reiniciar desde el principio
        return progress

    def _known_duration_ms(self, item: dict[str, Any]) -> int | None:
        """Duración válida anterior (H1: no destruirla al reabrir)."""
        record = self._history_record_for(str(item.get("path") or ""))
        if record is None:
            return None
        try:
            duration = record.get("duration_ms")
            duration_n = int(duration) if duration is not None else None
        except (TypeError, ValueError):
            return None
        return duration_n if duration_n and duration_n > 0 else None

    def _next_for_player(self, item: dict[str, Any]) -> dict[str, Any] | None:
        """Siguiente episodio para el botón manual del reproductor."""
        if item.get("kind") != "series":
            return None
        try:
            record = {
                "path": str(item.get("path") or ""),
                "title": str(item.get("title") or ""),
                "subtitle": str(item.get("episode_label") or item.get("subtitle") or ""),
            }
            nxt, _known = self._find_next_episode(record)
            if not nxt:
                return None
            out = dict(nxt)
            # Póster para la tarjeta del siguiente (Fase 4, solo lectura):
            # si el episodio no trae, resolver el de la serie.
            try:
                if not out.get("poster"):
                    poster = self._resolve_history_poster(
                        {"path": out.get("path") or record.get("path") or "",
                         "title": out.get("title") or record.get("title") or "",
                         "kind": "series"}
                    )
                    if poster:
                        out["poster"] = poster
            except Exception:
                pass
            return out
        except Exception:
            return None

    def _on_player_save(self, payload: dict[str, Any]) -> None:
        """Persiste el progreso notificado por el reproductor (con throttling).

        Nunca corrompe el historial: cualquier fallo se ignora y se
        conserva el contenido anterior de ``media_history.json``.
        H5: el guardado persiste siempre, pero la reconstrucción visual
        de Últimos vistos se limita en el tiempo (al volver se refresca).
        """
        try:
            self._media_manager.mark_watched(
                path=str(payload.get("path") or ""),
                title=str(payload.get("title") or ""),
                kind=str(payload.get("kind") or "movie"),
                progress_ms=payload.get("progress_ms", 0),
                duration_ms=payload.get("duration_ms"),
                year=payload.get("year"),
                subtitle=payload.get("subtitle"),
            )
        except Exception:
            return
        now = time.monotonic()
        last = getattr(self, "_history_ui_last_ms", None)
        try:
            if last is not None and (now - float(last)) < 30.0:
                return  # solo persistido; la vista ya está al día o al volver
        except (TypeError, ValueError):
            pass
        self._history_ui_last_ms = now
        try:
            self._load_history()
        except Exception:
            pass
        try:
            if self._active_series_dialog is not None:
                self._active_series_dialog.refresh_watched(self._watched_paths())
        except Exception:
            pass

    def _on_player_stopped(self, item: dict[str, Any]) -> None:
        """Detener expreso (H6): la próxima vez ese contenido reinicia."""
        try:
            path = str(item.get("path") or "")
            if path:
                self._restart_paths.add(path)
        except Exception:
            pass

    def _on_player_error(self, message: str) -> None:
        try:
            QMessageBox.warning(self, "Reproductor", str(message))
        except Exception:
            pass
        try:
            self._hide_player()
        except Exception:
            pass

    def _on_player_next(self, next_item: dict[str, Any]) -> None:
        """El usuario pulsa «Reproducir siguiente»: decisión manual explícita."""
        self._play_item(dict(next_item))

    def _on_player_audio_output(self, pref: str) -> None:
        """El usuario eligió salida de audio: persistir la preferencia.

        Nunca muestra diálogos ni toca la reproducción (el player ya
        conmutó en caliente). Ante fallo de escritura se conserva el
        comportamiento en memoria y se realinea al estado persistido.
        """
        try:
            fresh, _res = update_media_preferences(audio_output=pref)
            self._notify_config_fresh(fresh)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Arrastrar y soltar: soltar una película la reproduce de inmediato.
    # ------------------------------------------------------------------
    def _on_external_file_dropped(self, path: str) -> None:
        """Slot de ``PlayerWidget.file_dropped``: reproduce el archivo."""
        try:
            self.play_external_file(str(path))
        except Exception:
            pass

    def play_external_file(self, path: str) -> bool:
        """Reproduce un archivo de vídeo arrastrado desde el explorador.

        Construye el item mínimo (título limpio + año + detección de
        episodio) y lo cede a :meth:`_play_item`, que ya gestiona el
        reproductor integrado, el historial y el cambio de vista.
        Devuelve ``True`` si se inició la reproducción. Nunca lanza.
        """
        try:
            from ui.player_widget import build_dropped_item, is_supported_video_path
        except Exception:
            build_dropped_item = None  # type: ignore[assignment]
            is_supported_video_path = None  # type: ignore[assignment]
        try:
            if not path:
                return False
            if callable(is_supported_video_path) and not is_supported_video_path(path):
                return False
            if not Path(path).is_file():
                return False
            item = build_dropped_item(path) if callable(build_dropped_item) else {
                "path": str(path),
                "title": Path(path).stem,
                "kind": "movie",
            }
            self._play_item(dict(item))
            return True
        except Exception:
            return False

    def dragEnterEvent(self, event) -> None:  # noqa: N802 - Qt API
        try:
            from ui.player_widget import extract_dropped_video_path

            if extract_dropped_video_path(event.mimeData()) is not None:
                event.acceptProposedAction()
                return
        except Exception:
            pass
        try:
            super().dragEnterEvent(event)
        except Exception:
            try:
                event.ignore()
            except Exception:
                pass

    def dragMoveEvent(self, event) -> None:  # noqa: N802 - Qt API
        try:
            from ui.player_widget import extract_dropped_video_path

            if extract_dropped_video_path(event.mimeData()) is not None:
                event.acceptProposedAction()
                return
        except Exception:
            pass
        try:
            super().dragMoveEvent(event)
        except Exception:
            try:
                event.ignore()
            except Exception:
                pass

    def dropEvent(self, event) -> None:  # noqa: N802 - Qt API
        try:
            from ui.player_widget import extract_dropped_video_path

            path = extract_dropped_video_path(event.mimeData())
        except Exception:
            path = None
        if not path:
            try:
                event.ignore()
            except Exception:
                pass
            return
        try:
            event.acceptProposedAction()
        except Exception:
            pass
        # Si el drop cayó sobre el reproductor, su propio dropEvent ya
        # emitió ``file_dropped`` y esto sería duplicado: OcioTab solo
        # reproduce aquí cuando el reproductor no lo gestionó (p. ej.
        # arrastrado a la biblioteca). Detectarlo es barato: si el
        # reproductor ya tiene ese path como item actual, no repetir.
        try:
            current = getattr(getattr(self, "_player_widget", None), "_item", None) or {}
            if str(current.get("path") or "") == str(path):
                return
        except Exception:
            pass
        try:
            self.play_external_file(str(path))
        except Exception:
            pass

    def save_player_progress(self) -> None:
        """Guardado pasivo del progreso (Fase 3: pestaña/minimizar).

        Persiste la posición actual sin detener la reproducción, sin
        destruir la sesión ni conmutar el ``VideoOutput``. Nunca lanza
        ni muestra diálogos.
        """
        try:
            player = getattr(self, "_player_widget", None)
            if player is None or getattr(player, "_item", None) is None:
                return
            save = getattr(player, "save_progress_now", None)
            if callable(save):
                save()
        except Exception:
            pass

    def _history_item_path(self, item: dict[str, Any]) -> str:
        try:
            return str((item or {}).get("path") or "")
        except Exception:
            return ""

    def _reload_history_views(self) -> None:
        """Recarga Últimos vistos + Home + marcas de series (best-effort)."""
        try:
            self._load_history()
        except Exception:
            pass
        try:
            if self._active_series_dialog is not None:
                self._active_series_dialog.refresh_watched(
                    self._watched_paths()
                )
        except Exception:
            pass

    def _on_history_restart(self, item: dict[str, Any]) -> None:
        """«Reiniciar progreso»: borra el registro con confirmación.

        Acción explícita del usuario: la próxima reproducción de ese
        contenido empieza desde cero. No toca ningún otro registro.
        """
        path = self._history_item_path(item)
        if not path:
            return
        try:
            answer = QMessageBox.question(
                self,
                "Reiniciar progreso",
                "¿Borrar el progreso guardado de este contenido?\n"
                "La próxima vez empezará desde el principio.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
        except Exception:
            return
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            removed = bool(self._media_manager.delete_history_entry(path))
        except Exception:
            return
        if removed:
            try:
                self._restart_paths.discard(path)
            except Exception:
                pass
            self._reload_history_views()

    def _on_history_mark_seen(self, item: dict[str, Any]) -> None:
        """«Marcar como visto»: fija el progreso a la duración conocida.

        Solo cuando el historial conserva una duración válida (> 0);
        sin duración conocida no se inventa ningún «visto» y se informa.
        """
        path = self._history_item_path(item)
        if not path:
            return
        record = self._history_record_for(path)
        duration: int | None = None
        if record is not None:
            try:
                raw = record.get("duration_ms")
                duration = int(raw) if raw is not None else None
            except (TypeError, ValueError):
                duration = None
        if duration is None or duration <= 0:
            try:
                QMessageBox.information(
                    self,
                    "Marcar como visto",
                    "Este contenido no tiene una duración conocida, "
                    "así que no se puede marcar como visto sin inventar datos.",
                )
            except Exception:
                pass
            return
        try:
            self._media_manager.mark_watched(
                path=path,
                title=str((item or {}).get("title") or (record or {}).get("title") or ""),
                kind=str((item or {}).get("kind") or (record or {}).get("kind") or "movie"),
                progress_ms=int(duration),
                duration_ms=int(duration),
                year=(item or {}).get("year", (record or {}).get("year")),
                subtitle=(item or {}).get("episode_label")
                or (item or {}).get("subtitle")
                or (record or {}).get("subtitle"),
            )
        except Exception:
            return
        self._reload_history_views()

    def _hide_player(self) -> None:
        """Detiene, guarda y vuelve a la vista de biblioteca/historial."""
        player = getattr(self, "_player_widget", None)
        if player is not None:
            try:
                player.stop_and_save()
            except Exception:
                pass
        self._player_item = None
        try:
            self.view_stack.setCurrentWidget(self.library_page)
        except Exception:
            pass
        try:
            self._load_history()
        except Exception:
            pass

    def _on_next_requested(self, next_item: dict[str, Any]) -> None:
        """Abre el siguiente episodio en el reproductor integrado.

        Usa el mismo flujo que «Reproducir»: con Qt Multimedia disponible
        se abre dentro de DevHub y se registra el progreso como cualquier
        reproducción normal; sin Multimedia conserva el fallback externo.
        """
        path = str(next_item.get("path") or "")
        if not path or not Path(path).is_file():
            QMessageBox.information(
                self,
                "Siguiente episodio",
                "El archivo del siguiente episodio ya no está disponible.",
            )
            self._load_history()
            return
        self._play_item(dict(next_item))

    # ------------------------------------------------------------------
    # History
    # ------------------------------------------------------------------
    def _rebuild_history_library_index(self) -> None:
        """Index the scanned library by path and show for history enrichment."""
        by_path: dict[str, dict[str, Any]] = {}
        by_show: dict[str, list[dict[str, Any]]] = {}
        for ep in self._series_episodes or []:
            path = str(ep.get("path") or "")
            if path:
                by_path[path] = ep
            key = str(ep.get("show_key") or "")
            if key:
                by_show.setdefault(key, []).append(ep)
        for movie in getattr(self.movies_grid, "_all_items", []) or []:
            path = str(movie.get("path") or "")
            if path and path not in by_path:
                by_path[path] = movie
        self._history_lib_by_path = by_path
        self._history_lib_by_show = by_show

    def _resolve_history_poster(self, record: dict[str, Any]) -> str | None:
        """Resolve a history poster using only existing on-disk caches.

        Order: image next to the file (or its cached download) first,
        then the library/show poster already in memory, then the
        downloaded series poster. Read-only: never touches the network
        (no ``TMDBClient``/``PosterDownloader`` calls here).
        """
        path = str(record.get("path") or "")
        kind = record.get("kind", "movie")
        if path and path in self._history_poster_cache:
            return self._history_poster_cache[path]

        poster: str | None = None
        if path:
            try:
                if Path(path).is_file():
                    poster = _media_manager_module._find_poster(Path(path))  # noqa: SLF001 - reuse existing lookup
            except Exception:
                poster = None
        if poster is None:
            known = self._history_lib_by_path.get(path) if path else None
            if known and known.get("poster"):
                poster = str(known["poster"])
        if poster is None and kind == "series":
            title = str(record.get("title") or "")
            if title:
                try:
                    poster = _media_manager_module.downloaded_show_poster(show_key(title))
                except Exception:
                    poster = None
        if path:
            self._history_poster_cache[path] = poster
        return poster

    def _find_next_episode(self, record: dict[str, Any]) -> tuple[dict[str, Any] | None, bool]:
        """Locate the real next episode for a series history record.

        Returns ``(next_episode_or_None, library_known)``. Matching is
        robust: by exact file path first, then by exact normalized show
        key plus (season, episode) — similar titles never get mixed.
        The next file must exist on disk, otherwise ``None`` is returned
        (no skipping to a later episode, nothing invented).
        """
        episodes = self._series_episodes or []
        if not episodes:
            return None, False

        rec_path = str(record.get("path") or "")
        candidates: list[dict[str, Any]] = []
        current: dict[str, Any] | None = None
        library_known = False

        if rec_path and rec_path in self._history_lib_by_path:
            lib_ep = self._history_lib_by_path[rec_path]
            key = str(lib_ep.get("show_key") or "")
            if key and key in self._history_lib_by_show:
                candidates = self._history_lib_by_show[key]
                library_known = True
                current = {
                    "season": lib_ep.get("season"),
                    "episode": lib_ep.get("episode"),
                    "path": rec_path,
                }
        if not library_known:
            try:
                key = show_key(str(record.get("title") or ""))
            except Exception:
                key = ""
            if key and key in self._history_lib_by_show:
                candidates = self._history_lib_by_show[key]
                library_known = True
                parsed = parse_history_episode(record)
                if parsed is not None:
                    current = {
                        "season": parsed["season"],
                        "episode": parsed["episode"],
                        "path": rec_path,
                    }

        if not library_known or current is None:
            return None, library_known
        nxt = find_next_episode(current, candidates)
        if nxt is None:
            return None, True
        nxt_path = str(nxt.get("path") or "")
        if not nxt_path or not Path(nxt_path).is_file():
            return None, True
        return nxt, True

    def _history_display(self, record: dict[str, Any]) -> dict[str, Any]:
        """Enrich a raw history record for :class:`HistoryCard` rendering."""
        kind = str(record.get("kind") or "movie")
        title = str(record.get("title") or "Sin título")
        display: dict[str, Any] = {
            "item": record,
            "title": title,
            "kind": kind,
            "year": record.get("year"),
            "date_text": format_history_date(record.get("watched_at")),
            "poster": self._resolve_history_poster(record),
            "progress": movie_progress(
                record.get("progress_ms"),
                record.get("duration_ms"),
                record.get("watched_at"),
            ),
            "series": None,
            "next_item": None,
        }
        if kind == "series":
            parsed = parse_history_episode(record)
            has_info = parsed is not None
            next_ep, library_known = self._find_next_episode(record)
            tracking = series_tracking(has_info, next_ep, library_known)
            info: dict[str, Any] = {"tracking": tracking, "has_info": has_info}
            if parsed is not None:
                info["season"] = parsed["season"]
                info["episode"] = parsed["episode"]
                info["episode_title"] = parsed.get("episode_title")
                info["line"] = series_line(parsed["season"], parsed["episode"])
            if next_ep is not None:
                try:
                    info["next_text"] = next_label(int(next_ep.get("season")), int(next_ep.get("episode")))
                except (TypeError, ValueError):
                    info["next_text"] = None
                display["next_item"] = next_ep
            display["series"] = info
        return display

    def _load_history(self) -> None:
        media_config = self.config.get("media", {})
        if not isinstance(media_config, dict):
            media_config = {}
        limit = int(media_config.get("history_limit", 200))
        history = self._media_manager.get_history(limit=limit)
        self._rebuild_history_library_index()
        self.history_list.set_items([self._history_display(record) for record in history])
        # El Home ya no consume el historial (sin "Vistos recientemente"):
        # solo re-renderiza sus filas (biblioteca + Novedades).
        try:
            self._refresh_home()
        except Exception:
            pass

    def _clear_history(self) -> None:
        removed = self._media_manager.clear_history()
        if removed:
            self._load_history()
            try:
                self._refresh_home()
            except Exception:
                pass

    # ------------------------------------------------------------------
    # Poster downloads
    # ------------------------------------------------------------------
    def _download_missing_posters(self) -> None:
        """Start downloading missing posters from TMDB, with user selection.

        Fase 2C: fuente única el store compartido. Sin contexto (bóveda
        bloqueada o sin clave) no hay hilo, ni red, ni escrituras, ni
        diálogos de clave. La antigua clave de ``config.json`` no se lee,
        no se pide y no se migra aquí (Fase 2E). Durante el drenaje de
        apagado (H-2C-03) no se inicia ningún worker: retorno silencioso.
        """
        from ui.poster_dialog import PosterDownloadDialog

        registry = getattr(self, "_worker_registry", None)
        if registry is not None and registry.is_draining:
            return

        tmdb, status = self._tmdb_context_or_none()
        if tmdb is None:
            QMessageBox.information(
                self, "Descarga de portadas", self._tmdb_status_message(status)
            )
            return

        media_config = self.config.get("media", {})
        if not isinstance(media_config, dict):
            media_config = {}

        # Determine scan target
        movies_folder = media_config.get("movies_folder", "")
        series_folder = media_config.get("series_folder", "")

        if not movies_folder and not series_folder:
            return

        # Count current items in grids
        movies_count = len(self.movies_grid._all_items)
        series_count = len(self.series_grid._all_items)

        dialog = PosterDownloadDialog(
            self,
            movies_count=movies_count,
            series_count=series_count,
        )
        if not dialog.exec():
            return

        selections = dialog.selections()
        if not selections["movies"] and not selections["series"]:
            QMessageBox.warning(self, "Descarga de portadas", "Selecciona al menos una categoría (Películas o Series).")
            return

        folders = []
        kinds = []
        if selections["movies"] and movies_folder:
            folders.append(Path(movies_folder))
            kinds.append("movie")
        if selections["series"] and series_folder:
            folders.append(Path(series_folder))
            kinds.append("series")

        if not folders:
            return

        self.btn_posters.setEnabled(False)
        self.btn_posters.setText("Descargando...")
        self.progress_bar.setVisible(False)
        self.progress_label.setText("")
        self._set_scan_spinning(True, tip="Descargando portadas…")

        from core.config import MEDIA_POSTERS_DIR

        poster_dir = Path(MEDIA_POSTERS_DIR)

        # No duplicar workers: si ya hay uno en marcha se informa y se sale.
        old_poster = getattr(self, "_poster_thread", None)
        try:
            if old_poster is not None and old_poster.isRunning():
                return
        except Exception:
            pass

        # Solo si el usuario marcó missing-only: filtramos dentro del
        # descargador (que omite pósteres locales existentes).
        only_missing = selections.get("only_missing", True)

        self._poster_thread = PosterDownloaderThread(
            self._media_manager,
            folders,
            snapshot=tmdb.snapshot,
            store=tmdb.store,
            poster_dir=poster_dir,
            timeout=15.0,
            kinds=kinds,
        )
        registry = getattr(self, "_worker_registry", None)
        if registry is not None:
            try:
                accepted = registry.track(self._poster_thread)
            except RuntimeError:
                accepted = False
            if not accepted:
                # Registro en drenaje (H-2C-03): no iniciar el hilo.
                # Se restaura la UI y la ficha sigue operativa en local.
                self._poster_thread = None
                self.btn_posters.setEnabled(True)
                self.btn_posters.setText("🖼️ Descargar portadas")
                self.progress_bar.setVisible(False)
                self._set_scan_spinning(False)
                return
        self._poster_thread.progress.connect(self._on_poster_progress)
        self._poster_thread.completed.connect(self._on_poster_completed)
        self._poster_thread.start()

    def _on_poster_progress(self, current: int, total: int, title: str) -> None:
        # Progreso en la TopBar junto al conteo, sin barra azul externa.
        self._set_scan_spinning(True, tip=f"Descargando {current} de {total}")
        short = f"{title[:40]}{'…' if len(title) > 40 else ''}"
        self.scan_label.setText(f"Descargando {current}/{total} · {short}")
        self.scan_label.setToolTip(title)

    def _on_poster_completed(self, payload: object) -> None:
        self.progress_bar.setVisible(False)
        self.progress_label.setText("")
        self._set_scan_spinning(False)
        try:
            last = getattr(self, "_last_scan", None) or {}
            movies = int(last.get("movies", 0) or 0)
            series = int(last.get("series", 0) or 0)
            episodes = int(last.get("episodes", 0) or 0)
            if not episodes:
                # Compatibilidad con cachés antiguos sin "episodes".
                episodes = len(getattr(self, "_series_episodes", None) or [])
            if movies or series:
                self.scan_label.setText(self._scan_summary_text(movies, series))
                self.scan_label.setToolTip(self._series_tooltip(series, episodes))
        except (RuntimeError, TypeError, ValueError):
            pass
        self.btn_posters.setEnabled(True)
        self.btn_posters.setText("🖼️ Descargar portadas")

        if isinstance(payload, dict):
            movies = payload.get("movies") or []
            series = payload.get("series") or []
            downloaded_paths = payload.get("downloaded") or []
            already_had = payload.get("already_had") or []
            errors = payload.get("errors") or []
            error = payload.get("error")
            cancelled = bool(payload.get("cancelled"))
            stale = bool(payload.get("stale"))
        else:
            downloaded_paths, error = [], str(payload) if payload else None
            already_had = []
            errors = []
            movies = []
            series = []
            cancelled = False
            stale = False

        if error and not cancelled and not stale:
            QMessageBox.warning(self, "Descarga de portadas", str(error))
            return
        # Fase 2C (H6): lote interrumpido u obsoleto: se conservan y
        # recargan los elementos ya completados; el mensaje informa de
        # que quedó incompleto, nunca éxito total ni error de red.

        # Contamos tipos de error para mostrar mensaje más útil
        movies_count = len(movies)
        series_count = len(series)
        shows = build_series_groups(series)
        total_videos = movies_count + series_count
        downloaded_count = len(downloaded_paths)
        already_count = len(already_had)
        errors_count = len(errors)
        total_items = len(already_had) + downloaded_count + errors_count

        summary_parts = [
            f"Total de vídeos: {total_items}",
            f"Películas: {movies_count}",
            f"Episodios: {series_count} ({len(shows)} series)",
            f"Portadas descargadas: {downloaded_count}",
            f"Ya tenían portada: {already_count}",
        ]
        if errors_count:
            summary_parts.append(f"Errores: {errors_count}")
        if error and (cancelled or stale):
            summary_parts.insert(0, str(error))

        # Fase 1: invalidar los pósteres descargados antes de recargar,
        # para que el Home no sirva imágenes obsoletas de la caché.
        try:
            self._invalidate_home_posters(downloaded_paths)
        except Exception:
            pass

        # Reload items with updated posters (series grouped per show)
        self.movies_grid.set_items(movies)
        self._series_episodes = series
        self._refresh_series_grid()
        try:
            self._load_history()
        except Exception:
            pass

        if downloaded_count > 0:
            QMessageBox.information(
                self,
                "Descarga de portadas completada",
                "\n".join(summary_parts),
            )
        elif already_count > 0 and not errors_count:
            QMessageBox.information(
                self,
                "Descarga de portadas completada",
                "\n".join(summary_parts),
            )
        elif errors_count and not downloaded_count and not already_count:
            QMessageBox.warning(
                self,
                "Descarga de portadas",
                "\n".join(summary_parts),
            )
        else:
            QMessageBox.information(
                self,
                "Descarga de portadas completada",
                "\n".join(summary_parts),
            )

    # ------------------------------------------------------------------
    # Cleanup
    # ------------------------------------------------------------------
    def cleanup(self) -> None:
        # Fase 1.1 (P6): cancelar solo las suscripciones propias de Ocio
        # (tarjetas + héroe del stack). Idempotente, sin drenar ni destruir
        # el servicio compartido de la aplicación; las cargas compartidas
        # con otros receptores continúan.
        try:
            service = getattr(self, "_image_service", None)
            stack = getattr(self, "_home_stack", None)
            if service is not None and stack is not None:
                from ui.ocio_home import cancel_stack_subscriptions

                cancel_stack_subscriptions(stack, service)
        except Exception:
            pass
        # Guardar el progreso y liberar el reproductor antes que los hilos.
        player = getattr(self, "_player_widget", None)
        if player is not None:
            try:
                player.shutdown()
            except Exception:
                pass
        # Fase 2C (C2/H-2C-02): cerrar fichas abiertas (sus closeEvent
        # abortan los fetch threads) y pedir cancelación cooperativa
        # antes de esperar (sin terminate, sin esperas indefinidas).
        # Cadena de custodia de cada fetch thread: abort() → disconnect
        # de slots UI → setParent(None) → ref fuerte en el diálogo y en
        # el registro global hasta ``finished`` → ``deleteLater`` solo
        # entonces. Durante el apagado diferido, el registro ya está
        # vacío al llegar aquí (el quit esperó al drenaje).
        for dialog in list(getattr(self, "_open_detail_dialogs", None) or []):
            try:
                dialog.close()
            except Exception:
                pass
        active_series = getattr(self, "_active_series_dialog", None)
        if active_series is not None:
            try:
                active_series.close()
            except Exception:
                pass
        thread = getattr(self, "_poster_thread", None)
        if thread is not None:
            try:
                thread.cancel()
            except RuntimeError:
                pass
        if self._scan_thread and self._scan_thread.isRunning():
            # run() no entra en exec(): quit() sería no-op. La cancelación
            # es cooperativa (isInterruptionRequested en scan_folder).
            self._scan_thread.requestInterruption()
            stopped = self._scan_thread.wait(2000)
            if not stopped:
                # No destruir un QThread en marcha al morir el padre:
                # se desvincula para que sobreviva al teardown.
                try:
                    self._scan_thread.setParent(None)
                except Exception:
                    pass
        if self._poster_thread and self._poster_thread.isRunning():
            try:
                self._poster_thread.cancel()
            except Exception:
                pass
            self._poster_thread.quit()
            stopped = self._poster_thread.wait(3000)
            if not stopped:
                try:
                    self._poster_thread.setParent(None)
                except Exception:
                    pass
        # Novedades: cancelación cooperativa del worker de estrenos.
        # Si sigue en red, se desvincula (el registro de aplicación
        # conserva la referencia hasta ``finished`` y lo destruye
        # entonces; las señales a este receptor se desconectan solas).
        worker = getattr(self, "_novedades_thread", None)
        if worker is not None:
            try:
                worker.cancel()
            except (RuntimeError, AttributeError):
                pass
            try:
                if worker.isRunning():
                    worker.setParent(None)
            except RuntimeError:
                pass
            self._novedades_thread = None
        # Fase 2B: soltar referencias transitorias locales sin invalidar
        # el store compartido (prohibido: clear_memory(),
        # invalidate_app_generations(), lock()).
        try:
            self._tmdb_client_cache = None
        except Exception:
            pass