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
    build_history_entries,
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
    OCIO_HOME_QSS,
    SURFACE,
    SURFACE_ALT,
    SURFACE_HOVER,
    SUCCESS,
    TEXT,
    TEXT_MUTED,
)


PLACEHOLDER = "—"

# Workers que sobreviven al teardown del widget: la referencia fuerte
# evita que Python/Qt destruya un QThread todavía en ejecución. Se
# liberan solos al llegar ``finished``.
_DETACHED_WORKERS: set[QThread] = set()
_CLEANUP_WAIT_S = 2.5


def _detach_running_worker(worker: QThread) -> None:
    """Desvincula un worker en marcha y lo libera solo al terminar."""
    _DETACHED_WORKERS.add(worker)

    def _release(_worker_ref: QThread = worker) -> None:
        _DETACHED_WORKERS.discard(_worker_ref)
        try:
            _worker_ref.deleteLater()
        except RuntimeError:
            pass

    try:
        worker.setParent(None)
    except RuntimeError:
        pass
    try:
        worker.finished.connect(_release)
    except (RuntimeError, TypeError):
        pass
    try:
        if not worker.isRunning():
            _release()
    except RuntimeError:
        pass


class _SinglePosterThread(QThread):
    """Re-descarga de UN póster en segundo plano (red fuera del hilo GUI).

    Usa las mismas funciones de ``PosterDownloader`` que el camino
    síncrono anterior (``_download_show_poster`` /
    ``_download_single_poster``, con sus guardas de sesión TMDB) y
    emite el dict de resultado ya construido; OcioTab aplica los
    efectos de UI en el hilo GUI al recibir ``finished_result``.
    """

    finished_result = Signal(object)  # dict de resultado de PosterDownloader

    def __init__(
        self,
        item: dict[str, Any],
        snapshot: Any,
        store: Any,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._item = item
        self._snapshot = snapshot
        self._store = store

    def run(self) -> None:  # noqa: D401 - QThread entry point
        from core.poster_downloader import PosterDownloader

        try:
            if isinstance(self._item, dict) and "seasons" in self._item:
                result = PosterDownloader._download_show_poster(
                    str(self._item.get("show_key") or ""),
                    str(self._item.get("title") or ""),
                    self._snapshot,
                    self._store,
                )
            else:
                result = PosterDownloader._download_single_poster(
                    self._item, self._snapshot, self._store
                )
        except Exception as exc:  # noqa: BLE001 - se reporta como error
            result = {"error": str(exc)}
        try:
            self.finished_result.emit(result)
        except RuntimeError:
            pass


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


class _CopyDownloadThread(QThread):
    """Copia un archivo de Descargadas a la biblioteca sin congelar la UI."""

    done = Signal(str)
    failed = Signal(str)
    cancelled = Signal()

    def __init__(
        self,
        src: str,
        dest_dir: str,
        parent: QObject | None = None,
    ):
        super().__init__(parent)
        self._src = src
        self._dest_dir = dest_dir
        self._stop_event = threading.Event()

    def cancel(self) -> None:
        self._stop_event.set()
        try:
            self.requestInterruption()
        except RuntimeError:
            pass

    def run(self) -> None:  # noqa: D401 - Qt API (hilo worker)
        try:
            from core.downloads_service import CopyCancelled, copy_to_library

            final = copy_to_library(
                self._src,
                self._dest_dir,
                is_cancelled=self._stop_event.is_set,
            )
        except CopyCancelled:
            try:
                self.cancelled.emit()
            except RuntimeError:
                pass
            return
        except Exception as exc:
            try:
                message = str(exc) or "No se pudo copiar el archivo."
            except Exception:
                message = "No se pudo copiar el archivo."
            try:
                self.failed.emit(message)
            except RuntimeError:
                pass
            return
        if self._stop_event.is_set():
            try:
                self.cancelled.emit()
            except RuntimeError:
                pass
            return
        try:
            self.done.emit(str(final))
        except RuntimeError:
            pass


class _CopySeriesThread(QThread):
    """Copia una serie completa a Serie/T1, T2… sin congelar la UI."""

    progress = Signal(int, int, str)
    done = Signal(object)
    failed = Signal(str)

    def __init__(
        self,
        show_title: str,
        episodes: list[dict[str, Any]],
        series_root: str,
        parent: QObject | None = None,
    ):
        super().__init__(parent)
        self._show_title = show_title
        self._episodes = [dict(e) for e in (episodes or []) if isinstance(e, dict)]
        self._series_root = series_root

    def cancel(self) -> None:
        try:
            self.requestInterruption()
        except RuntimeError:
            pass

    def run(self) -> None:  # noqa: D401 - Qt API (hilo worker)
        try:
            from core.downloads_service import copy_series_to_library

            def _progress(index: int, total: int, name: str) -> None:
                try:
                    self.progress.emit(index, total, name)
                except RuntimeError:
                    pass

            payload = copy_series_to_library(
                self._show_title,
                self._episodes,
                self._series_root,
                on_progress=_progress,
                is_cancelled=self.isInterruptionRequested,
            )
            payload["show_title"] = self._show_title
            try:
                self.done.emit(payload)
            except RuntimeError:
                pass
        except Exception as exc:
            try:
                message = str(exc) or "No se pudo copiar la serie."
            except Exception:
                message = "No se pudo copiar la serie."
            try:
                self.failed.emit(message)
            except RuntimeError:
                pass


class OcioTab(QWidget):
    """Main Ocio tab: TopBar + persistent stack (Inicio/biblioteca/Historial).

    Visible navigation is ``OcioTopBar`` + ``OcioStack`` (Inicio |
    Películas | Series | Música | Historial | Estadísticas + global
    search). The legacy hidden ``main_tabs`` remain only as a compatible
    data store during the strangler migration and are not user-visible.
    """

    # (activo, texto de estado): la ventana principal lo usa para
    # señalizar el escaneo en la pestaña Ocio sin visitarla.
    scan_state_changed = Signal(bool, str)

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
        self._closing = False
        # Diálogos de detalle abiertos (para cerrarlos en cleanup, C2).
        self._open_detail_dialogs: list = []
        self._media_manager = MediaManager()
        self._scan_thread: MediaScanThread | None = None
        self._poster_thread: PosterDownloaderThread | None = None
        self._redownload_thread: _SinglePosterThread | None = None
        self._redownload_item: dict[str, Any] | None = None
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
        # Descargadas: archivos de las carpetas de descarga del usuario
        # (media.download_folders). Mezcla pelis+episodios con source="downloads".
        self._downloads_items: list[dict[str, Any]] = []
        # Vista agrupada para el Home/búsqueda (pelis + shows con seasons).
        self._home_downloads: list[dict[str, Any]] = []
        self._scan_queue: list[tuple[Path, str]] = []
        self._scan_downloads_seen = 0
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
        self._home_music: list[dict[str, Any]] = []
        self._music_items: list[dict[str, Any]] = []
        self._music_groups: list[dict[str, Any]] = []
        self._music_artists: list[dict[str, Any]] = []
        self._music_thread = None
        self._music_queue: list[dict[str, Any]] = []
        self._music_queue_pos: int = -1
        self._music_queue_active: bool = False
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

    def _track_worker(self, worker: QThread) -> bool:
        """Registra un worker en el coordinador de apagado compartido.

        Sin registro (tests/standalone) el worker sigue viviendo bajo
        ``self``; con registro, ``track`` lo mantiene vivo hasta
        ``finished`` y rechaza arranques durante el drenaje.
        """
        registry = getattr(self, "_worker_registry", None)
        if registry is None:
            return True
        track = getattr(registry, "track", None)
        if not callable(track):
            return True
        try:
            return bool(track(worker))
        except (RuntimeError, TypeError, AttributeError):
            return False

    def _is_closing(self) -> bool:
        """True durante cleanup o drenaje global (sin diálogos ni UI)."""
        if getattr(self, "_closing", False):
            return True
        registry = getattr(self, "_worker_registry", None)
        try:
            return bool(getattr(registry, "is_draining", False))
        except (RuntimeError, AttributeError):
            return False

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
        # Reservar el hueco desde el inicio (texto vacío pero visible):
        # así el primer escaneo no desplaza el conteo ni la TopBar.
        self._scan_spinner.setText("")
        self._scan_spinner.setVisible(True)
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

        # Los Ajustes globales viven en la barra de título (botón ⚙ siempre
        # visible) y en Ctrl+,; Ocio no duplica el botón. El banner
        # contextual de abajo aparece solo si no hay carpetas configuradas.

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

        self.music_grid = LibraryGridWidget(kind_filter=None)
        self.music_grid.card_double_clicked.connect(self._on_card_double_clicked)
        self.music_grid.clicked.connect(self._on_card_clicked)
        self.library_tabs.addTab(self.music_grid, "Música")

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
        try:
            self.history_list.delete_requested.connect(self._on_history_delete)
        except Exception:
            pass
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
            self._home_topbar.music_requested.connect(self._show_music_view)
            self._home_topbar.history_requested.connect(self._show_history_view)
            self._home_topbar.stats_requested.connect(self._show_stats_view)
            self._home_topbar.search_changed.connect(self._on_home_search)
            try:
                self._home_topbar.search_escaped.connect(self._on_search_escaped)
            except (RuntimeError, AttributeError):
                pass
            library_page_layout.addWidget(self._home_topbar)
            # Franja de estado compacta, separada de la navegación para que
            # las pestañas y el buscador conserven todo el ancho útil.
            try:
                from PySide6.QtWidgets import QSizePolicy as _SP

                self._status_bar = QFrame()
                self._status_bar.setObjectName("ocioStatusBar")
                self._status_bar.setStyleSheet(OCIO_HOME_QSS)
                self._status_bar.setFixedHeight(28)
                _status_layout = QHBoxLayout(self._status_bar)
                _status_layout.setContentsMargins(12, 0, 8, 0)
                _status_layout.setSpacing(6)
                _status_layout.addWidget(self.tmdb_status_label)
                _status_layout.addWidget(self._scan_spinner)
                try:
                    self.scan_label.setSizePolicy(
                        _SP.Policy.Expanding, _SP.Policy.Preferred
                    )
                except (RuntimeError, AttributeError):
                    pass
                _status_layout.addWidget(self.scan_label, 1)
                library_page_layout.addWidget(self._status_bar)
            except (RuntimeError, TypeError, AttributeError):
                pass
            self._home_stack = OcioStack(image_service=self._image_service)
            self._home_stack.card_clicked.connect(self._on_card_clicked)
            self._home_stack.card_double_clicked.connect(self._on_card_double_clicked)
            try:
                self._home_stack.history_play_requested.connect(self._on_play_requested)
                self._home_stack.history_next_requested.connect(self._on_next_requested)
                self._home_stack.history_restart_requested.connect(self._on_history_restart)
                self._home_stack.history_mark_seen_requested.connect(self._on_history_mark_seen)
                self._home_stack.history_delete_requested.connect(self._on_history_delete)
                self._home_stack.history_restore_requested.connect(self._on_history_restore)
                self._home_stack.history_clear_requested.connect(self._clear_history)
                self._home_stack.history_home_requested.connect(self._show_home_view)
                self._home_stack.empty_action_requested.connect(self._on_stack_empty_action)
                self._home_stack.home_more_requested.connect(self._on_rail_more)
            except (RuntimeError, AttributeError):
                pass
            library_page_layout.addWidget(self._home_stack, 1)
            # Toast efímero (Fase 1): un solo canal para avisos no críticos
            # (cola musical, copias, atajos). El scan_label queda reservado
            # al progreso de escaneo/descargas.
            try:
                from PySide6.QtWidgets import QLabel as _ToastLabel

                self._toast = _ToastLabel("")
                self._toast.setObjectName("ocioToast")
                self._toast.setWordWrap(True)
                self._toast.setStyleSheet(
                    f"color: {TEXT}; font-size: 12px; "
                    f"background-color: {SURFACE_ALT}; border: 1px solid {BORDER}; "
                    "border-radius: 8px; padding: 6px 10px;"
                )
                self._toast.setVisible(False)
                library_page_layout.addWidget(self._toast)
                self._toast_timer = QTimer(self)
                self._toast_timer.setSingleShot(True)
                self._toast_timer.setInterval(4000)
                self._toast_timer.timeout.connect(lambda: self._toast.setVisible(False))
            except Exception:
                self._toast = None
                self._toast_timer = None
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
        # PlayerWidget LAZY: construir el reproductor completo (decenas
        # de widgets + QMediaPlayer) costaba ~230 ms de cada arranque
        # aunque nunca se reprodujera nada. Se crea en el primer play
        # vía _ensure_player_widget(); hasta entonces _player_widget
        # es None y todos los usos toleran ese estado. La página queda
        # vacía (nunca visible sin player: solo se muestra al abrir).
        self._player_widget = None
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
        # Fase 1 fundación: atajos locales + última sección persistida.
        try:
            self._search_return_to = "home"
        except Exception:
            pass
        try:
            self._install_ocio_shortcuts()
        except Exception:
            pass
        try:
            self._restore_ocio_section()
        except Exception:
            pass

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
        self._persist_ocio_section("home")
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
        self._persist_ocio_section("movies")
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
        self._persist_ocio_section("series")
        if stack is not None:
            try:
                stack.show_series()
            except RuntimeError:
                pass

    def _show_music_view(self) -> None:
        stack = getattr(self, "_home_stack", None)
        bar = getattr(self, "_home_topbar", None)
        if bar is not None:
            bar.set_section("music")
        self._persist_ocio_section("music")
        if stack is not None:
            try:
                stack.show_music()
            except RuntimeError:
                pass

    def _show_history_view(self, intent: str = "") -> None:
        """Muestra el Historial como página visible del stack (Fase 1).

        ``intent="continue"`` (desde «Ver historial ›» de la fila
        Continuar del Home) aterriza con el filtro En curso aplicado;
        el acceso normal desde la TopBar conserva los filtros previos.
        Al entrar se refrescan los datos (antes la página podía quedar
        desactualizada tras reproducir desde otra vista).
        """
        stack = getattr(self, "_home_stack", None)
        bar = getattr(self, "_home_topbar", None)
        if bar is not None:
            try:
                bar.set_section("history")
            except RuntimeError:
                pass
        self._persist_ocio_section("history")
        if stack is not None:
            try:
                stack.show_history()
            except (RuntimeError, AttributeError):
                pass
        try:
            self._load_history()
        except Exception:
            pass
        if str(intent or "") == "continue":
            try:
                page = getattr(stack, "history_page", None) if stack is not None else None
                if page is not None and hasattr(page, "set_state_filter"):
                    page.set_state_filter("continue")
            except Exception:
                pass

    def _persist_ocio_section(self, section: str) -> None:
        """Guarda la última sección visible de Ocio (QSettings, best-effort)."""
        try:
            from PySide6.QtCore import QSettings

            QSettings("DevHub", "DevHub").setValue("ocio/last_section", section)
        except Exception:
            pass

    def _restore_ocio_section(self) -> None:
        """Restaura la última sección tras construir la UI (sin red)."""
        try:
            from PySide6.QtCore import QSettings

            section = str(QSettings("DevHub", "DevHub").value("ocio/last_section", "home") or "home")
        except Exception:
            section = "home"
        show = {
            "home": self._show_home_view,
            "movies": self._show_movies_view,
            "series": self._show_series_view,
            "music": self._show_music_view,
            "history": self._show_history_view,
            "stats": self._show_stats_view,
        }.get(section)
        if show is None:
            return
        try:
            show()
        except Exception:
            pass

    def show_toast(self, text: str) -> None:
        """Aviso efímero no modal (Fase 1). No pisa el progreso de escaneo."""
        toast = getattr(self, "_toast", None)
        if toast is None:
            return
        try:
            toast.setText(text)
            toast.setToolTip(text)
            toast.setVisible(True)
            timer = getattr(self, "_toast_timer", None)
            if timer is not None:
                timer.start()
        except RuntimeError:
            pass

    def focus_ocio_search(self) -> None:
        """Lleva el foco al buscador global de Ocio."""
        bar = getattr(self, "_home_topbar", None)
        if bar is not None:
            try:
                bar.focus_search()
            except (RuntimeError, AttributeError):
                pass

    def _install_ocio_shortcuts(self) -> None:
        """Atajos locales de Ocio: Alt+1..6 secciones, '/' buscar.

        Locales (QShortcut con contexto WidgetWithChildren): no tocan el
        registro global de ui/shortcuts.py ni sus tests.
        """
        if getattr(self, "_ocio_shortcuts_installed", False):
            return
        try:
            from PySide6.QtCore import Qt as _Qt
            from PySide6.QtGui import QShortcut as _QShortcut

            targets = (
                ("Alt+1", self._show_home_view),
                ("Alt+2", self._show_movies_view),
                ("Alt+3", self._show_series_view),
                ("Alt+4", self._show_music_view),
                ("Alt+5", self._show_history_view),
                ("Alt+6", self._show_stats_view),
            )
            self._ocio_shortcuts = []
            for seq, slot in targets:
                try:
                    sc = _QShortcut(seq, self)
                    sc.setContext(_Qt.ShortcutContext.WidgetWithChildrenShortcut)
                    sc.activated.connect(slot)
                    self._ocio_shortcuts.append(sc)
                except (RuntimeError, TypeError, AttributeError):
                    continue
            try:
                search_sc = _QShortcut("/", self)
                search_sc.setContext(_Qt.ShortcutContext.WidgetWithChildrenShortcut)
                search_sc.activated.connect(self._on_ocio_search_shortcut)
                self._ocio_shortcuts.append(search_sc)
            except (RuntimeError, TypeError, AttributeError):
                pass
            self._ocio_shortcuts_installed = True
        except Exception:
            pass

    def _on_ocio_search_shortcut(self) -> None:
        """Foco al buscador salvo que ya se esté escribiendo en un editor."""
        try:
            from PySide6.QtWidgets import QApplication as _QApp

            from ui.shortcuts import is_text_edit_focused

            if is_text_edit_focused(_QApp.focusWidget()):
                return
        except Exception:
            pass
        self.focus_ocio_search()

    def _show_stats_view(self) -> None:
        """Muestra Estadísticas y recarga datos en 2º plano (Fase B)."""
        stack = getattr(self, "_home_stack", None)
        bar = getattr(self, "_home_topbar", None)
        if bar is not None:
            try:
                bar.set_section("stats")
            except RuntimeError:
                pass
        self._persist_ocio_section("stats")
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
            if not self._track_worker(loader):
                try:
                    loader.setParent(None)
                    loader.deleteLater()
                except RuntimeError:
                    pass
                return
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
            if self._is_closing():
                return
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
            if self._is_closing():
                return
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
        # Estando en Historial, la búsqueda global filtra el propia
        # historial en local (rediseño) en vez de saltar a Buscar.
        try:
            if bar is not None and bar.current_section() == "history":
                stack = getattr(self, "_home_stack", None)
                page = getattr(stack, "history_page", None) if stack is not None else None
                if page is not None and hasattr(page, "set_search_text"):
                    page.set_search_text(str(_text or bar.search_text() or ""))
                return
        except Exception:
            pass
        if bar is not None:
            try:
                if bar.current_section() != "search":
                    # Recordar de dónde venía la búsqueda para volver
                    # con el scroll intacto al limpiar/Esc.
                    try:
                        self._search_return_to = bar.current_section()
                    except (RuntimeError, AttributeError):
                        self._search_return_to = "home"
                    bar.set_section("search")
            except RuntimeError:
                pass
        timer = getattr(self, "_search_debounce", None)
        if timer is not None:
            try:
                timer.start()
            except RuntimeError:
                self._apply_home_search()

    def _on_search_escaped(self) -> None:
        """Esc con búsqueda vacía: volver a la sección anterior."""
        bar = getattr(self, "_home_topbar", None)
        try:
            if bar is not None and bar.current_section() == "history":
                stack = getattr(self, "_home_stack", None)
                page = getattr(stack, "history_page", None) if stack is not None else None
                if page is not None and hasattr(page, "set_search_text"):
                    page.set_search_text("")
                return
        except Exception:
            pass
        if bar is not None:
            try:
                if bar.search_text():
                    return
            except (RuntimeError, AttributeError):
                pass
        target = getattr(self, "_search_return_to", None) or "home"
        show = {
            "home": self._show_home_view,
            "movies": self._show_movies_view,
            "series": self._show_series_view,
            "music": self._show_music_view,
            "history": self._show_history_view,
            "stats": self._show_stats_view,
        }.get(target, self._show_home_view)
        try:
            show()
        except Exception:
            pass

    def _on_rail_more(self, row_id: str) -> None:
        """"Ver todo" de una fila de Inicio → página completa (Fase 2)."""
        try:
            target = str(row_id or "")
        except (AttributeError, TypeError):
            return
        if target == "movies":
            self._show_movies_view()
        elif target == "series":
            self._show_series_view()
        elif target == "continue":
            self._show_history_view(intent="continue")
        elif target in ("novedades", "downloads"):
            stack = getattr(self, "_home_stack", None)
            bar = getattr(self, "_home_topbar", None)
            if bar is not None:
                try:
                    bar.set_section("home")
                except RuntimeError:
                    pass
            if stack is not None:
                try:
                    if target == "novedades":
                        stack.show_novedades()
                    else:
                        stack.show_downloads()
                except (RuntimeError, AttributeError):
                    pass

    def _on_stack_empty_action(self, action: str) -> None:
        """CTA de los estados vacíos: Ajustes / Escanear / Limpiar."""
        try:
            page, _sep, _kind = action.partition(":")
        except (AttributeError, TypeError):
            return
        if page in ("movies", "series", "music", "downloads"):
            if action.endswith("primary"):
                try:
                    self._open_settings()
                except Exception:
                    pass
            else:
                try:
                    self._start_scan()
                except Exception:
                    pass
        elif page == "search":
            bar = getattr(self, "_home_topbar", None)
            if bar is not None:
                try:
                    bar.search_edit.clear()
                except (RuntimeError, AttributeError):
                    pass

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
            # Búsqueda global vacía: volver a la sección anterior
            # (conserva modelos y scroll) en vez de página vacía.
            target = getattr(self, "_search_return_to", None) or "home"
            show = {
                "home": stack.show_home,
                "movies": stack.show_movies,
                "series": stack.show_series,
                "music": stack.show_music,
                "history": stack.show_history,
                "stats": stack.show_stats,
            }.get(target)
            bar_set = {
                "home": "home",
                "movies": "movies",
                "series": "series",
                "music": "music",
                "history": "history",
                "stats": "stats",
            }.get(target, "home")
            try:
                stack.search_page.set_model([])
                if show is not None:
                    show()
                bar.set_section(bar_set)
            except RuntimeError:
                pass
            return
        movies = getattr(self, "_home_movies", None) or []
        shows = getattr(self, "_home_shows", None) or []
        music_artists = getattr(self, "_home_music", None) or []
        music_albums = getattr(self, "_music_groups", None) or []
        music_tracks = getattr(self, "_music_items", None) or []
        novedades = getattr(self, "_home_novedades", None) or []
        downloads = (
            getattr(self, "_home_downloads", None)
            or getattr(self, "_downloads_items", None)
            or []
        )
        matches: list[dict[str, Any]] = []
        for item in list(movies) + list(shows) + list(music_artists) + list(novedades) + list(downloads):
            try:
                hay = term in str(item.get("title", "")).lower()
                if not hay:
                    hay = term in str(item.get("artist", "")).lower()
                if not hay and item.get("kind") in ("musicdir", "musicartist"):
                    hay = term in str(item.get("rel_dir", "")).lower()
                if hay:
                    matches.append(item)
            except (AttributeError, TypeError):
                continue
        for item in list(music_albums):
            try:
                if not isinstance(item, dict) or item in matches:
                    continue
                if (
                    term in str(item.get("title", "")).lower()
                    or term in str(item.get("artist", "")).lower()
                ):
                    matches.append(item)
            except (AttributeError, TypeError):
                continue
        for track in music_tracks:
            try:
                if not isinstance(track, dict):
                    continue
                if (
                    term in str(track.get("title", "")).lower()
                    or term in str(track.get("artist", "")).lower()
                ):
                    if track not in matches:
                        matches.append(track)
            except (AttributeError, TypeError):
                continue
        try:
            stack.search_page.set_model(matches)
            stack.show_search()
        except RuntimeError:
            pass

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
            from core.row_model import build_rows

            movies = [
                m for m in (getattr(self.movies_grid, "_all_items", None) or [])
                if isinstance(m, dict) and m.get("kind", "movie") == "movie"
            ]
            # Progreso fresco del historial sobre los modelos en memoria:
            # el escáner pinta el progreso de ese momento, pero ver desde
            # Descargadas o la biblioteca guarda historial después sin
            # reescanear. Sin este overlay, "Continuar viendo" quedaba
            # congelado hasta el próximo escaneo.
            try:
                records = self._media_manager.get_history(limit=5000)
                by_path = {
                    str(r.get("path") or ""): r
                    for r in (records or [])
                    if isinstance(r, dict) and r.get("path")
                }
                if by_path:
                    for m in movies:
                        try:
                            rec = by_path.get(str(m.get("path") or ""))
                            if rec:
                                if rec.get("progress_ms") is not None:
                                    m["progress_ms"] = rec.get("progress_ms")
                                if rec.get("duration_ms") is not None:
                                    m["duration_ms"] = rec.get("duration_ms")
                                if rec.get("watched_at"):
                                    m["watched_at"] = rec.get("watched_at")
                        except Exception:
                            continue
                    for ep in (getattr(self, "_series_episodes", None) or []):
                        try:
                            if not isinstance(ep, dict):
                                continue
                            rec = by_path.get(str(ep.get("path") or ""))
                            if rec:
                                if rec.get("progress_ms") is not None:
                                    ep["progress_ms"] = rec.get("progress_ms")
                                if rec.get("duration_ms") is not None:
                                    ep["duration_ms"] = rec.get("duration_ms")
                                if rec.get("watched_at"):
                                    ep["watched_at"] = rec.get("watched_at")
                        except Exception:
                            continue
                    for d in (getattr(self, "_downloads_items", None) or []):
                        try:
                            if not isinstance(d, dict):
                                continue
                            rec = by_path.get(str(d.get("path") or ""))
                            if rec:
                                if rec.get("progress_ms") is not None:
                                    d["progress_ms"] = rec.get("progress_ms")
                                if rec.get("duration_ms") is not None:
                                    d["duration_ms"] = rec.get("duration_ms")
                                if rec.get("watched_at"):
                                    d["watched_at"] = rec.get("watched_at")
                        except Exception:
                            continue
            except Exception:
                pass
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
            try:
                music_artists = [
                    m for m in (getattr(self.music_grid, "_all_items", None) or [])
                    if isinstance(m, dict)
                    and m.get("kind", "musicartist") in ("musicartist", "musicdir", "music")
                ]
                if not music_artists:
                    music_artists = list(getattr(self, "_music_artists", None) or [])
                if not music_artists:
                    # Compat: escaneo antiguo solo con pistas planas.
                    flat = list(getattr(self, "_music_items", None) or [])
                    if flat:
                        try:
                            from core.music_manager import build_music_library

                            lib = build_music_library(flat, root_name="Música")
                            music_artists = [dict(a) for a in (lib.get("artists") or [])]
                        except Exception:
                            music_artists = []
                # La página de Música muestra cantantes (1 tarjeta = 1 cantante).
                music_artists = [
                    m for m in music_artists
                    if isinstance(m, dict) and m.get("kind") == "musicartist"
                ] or music_artists
            except Exception:
                music_artists = list(getattr(self, "_music_artists", None) or [])
            self._home_music = music_artists
            flat_downloads = [d for d in (getattr(self, "_downloads_items", None) or []) if isinstance(d, dict)]
            # Descargadas: pelis sueltas + series agrupadas por show
            # (igual que la rejilla de Series de la biblioteca).
            dl_movies = [d for d in flat_downloads if d.get("kind", "movie") != "series"]
            dl_shows = build_series_groups(
                [d for d in flat_downloads if d.get("kind") == "series"]
            )
            downloads: list[dict[str, Any]] = list(dl_movies)
            for group in dl_shows:
                try:
                    if isinstance(group, dict):
                        group["source"] = "downloads"
                        count = group.get("episode_count", 0)
                        seasons = group.get("season_count", 0)
                        group["subtitle"] = f"📺 {count} episodios · {seasons} temp."
                        downloads.append(group)
                except (AttributeError, TypeError):
                    continue
            self._home_downloads = downloads
            rows = build_rows(movies, shows, list(self._home_novedades), downloads)
            stack.home.set_rows(rows)
            try:
                from core.row_model import norm_title

                stack.movies_page.set_model(
                    sorted(movies, key=lambda m: (norm_title(m.get("title")), str(m.get("id"))))
                )
                stack.series_page.set_model(
                    sorted(shows, key=lambda s: (norm_title(s.get("title")), str(s.get("id"))))
                )
                stack.music_page.set_model(
                    sorted(
                        list(getattr(self, "_home_music", None) or []),
                        key=lambda s: (
                            norm_title(s.get("title")),
                            str(s.get("rel_dir") or ""),
                            str(s.get("id")),
                        ),
                    )
                )
                novedades_sorted = sorted(
                    list(getattr(self, "_home_novedades", None) or []),
                    key=lambda n: (
                        str(n.get("release_date") or ""),
                        str(n.get("id") or n.get("title") or ""),
                    ),
                    reverse=True,
                )
                stack.novedades_page.set_model(novedades_sorted)
                stack.downloads_page.set_model(
                    sorted(
                        list(getattr(self, "_home_downloads", None) or []),
                        key=lambda d: (
                            norm_title(d.get("title")),
                            str(d.get("id") or d.get("path") or ""),
                        ),
                    )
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
        if self._is_closing():
            return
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

            _store = getattr(self, "_tmdb_store", None)
            dlg = SettingsDialog(
                parent=self,
                config=self.config,
                ocio_tab=self,
                on_config_fresh=self._notify_config_fresh,
                vault=getattr(_store, "vault", None),
                tmdb_store=_store,
            )
            try:
                dlg.tmdbKeyStateChanged.connect(
                    self.on_tmdb_key_state_changed
                )
            except Exception:
                pass
            dlg.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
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
        from core.config import sanitize_download_folders

        media_config = self.config.get("media", {})
        if not isinstance(media_config, dict):
            media_config = {}
        movies_folder = media_config.get("movies_folder", "")
        series_folder = media_config.get("series_folder", "")
        music_folder = media_config.get("music_folder", "")
        try:
            download_folders = sanitize_download_folders(media_config.get("download_folders", []))
        except Exception:
            download_folders = []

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
                if not movies_folder and not series_folder and not music_folder and not download_folders:
                    banner.setText(
                        "Sin carpetas configuradas. Abre Ajustes para elegir "
                        "dónde están tus películas, series, música y descargas."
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

        # Sin auto-scan aquí: el escaneo de arranque es explícito y
        # diferido (MainWindow lo programa tras mostrar la ventana vía
        # maybe_start_scan_on_startup), para no competir con la
        # construcción de la ventana ni depender del orden de __init__.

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
            elif key == "music_folder":
                _fresh, _res = update_media_preferences(
                    music_folder=value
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
    def maybe_start_scan_on_startup(self) -> bool:
        """Escaneo de arranque diferido (lo programa MainWindow tras
        mostrar la ventana). Respeta ``scan_on_startup`` y la presencia
        de carpetas; idempotente (no-op si ya hay un escaneo en curso,
        en cierre o sin nada que escanear). Nunca lanza."""
        try:
            if self._is_closing() or self._is_scanning:
                return False
            from core.config import sanitize_download_folders

            media_config = self.config.get("media", {})
            if not isinstance(media_config, dict):
                media_config = {}
            if not media_config.get("scan_on_startup", True):
                return False
            try:
                download_folders = sanitize_download_folders(
                    media_config.get("download_folders", [])
                )
            except Exception:
                download_folders = []
            if not (
                media_config.get("movies_folder", "")
                or media_config.get("series_folder", "")
                or media_config.get("music_folder", "")
                or download_folders
            ):
                return False
            return bool(self._start_scan())
        except Exception:
            return False

    def _emit_scan_state(self) -> None:
        """Avisa a la ventana si hay escaneo (vídeo o música) en curso.
        Best-effort: nunca lanza ni toca la UI de Ocio."""
        try:
            active = bool(getattr(self, "_is_scanning", False))
            if not active:
                thread = getattr(self, "_music_thread", None)
                if thread is not None:
                    try:
                        active = bool(thread.isRunning())
                    except (RuntimeError, AttributeError):
                        active = False
            text = ""
            label = getattr(self, "scan_label", None)
            if label is not None:
                try:
                    text = str(label.text() or "")
                except (RuntimeError, AttributeError):
                    text = ""
            self.scan_state_changed.emit(active, text)
        except (RuntimeError, AttributeError, TypeError):
            pass

    def _start_scan(self) -> bool:
        """Inicia el escaneo si no hay otro en curso (Fase 1, F2).

        Retorna True si se inició un worker, False si no (ya en curso o
        sin carpetas). Los llamantes (Ajustes) usan el retorno para no
        dejar «Escaneando…» congelado cuando nada se inició.

        Cadena: películas → series → descargas (una fase por carpeta;
        las descargas autodetectan peli/episodio con kind=None).
        """
        if self._is_scanning:
            self._set_scan_busy_note()
            return False
        if self._is_closing():
            return False

        from core.config import sanitize_download_folders

        media_config = self.config.get("media", {})
        if not isinstance(media_config, dict):
            media_config = {}

        movies_folder = media_config.get("movies_folder", "")
        series_folder = media_config.get("series_folder", "")
        music_folder = media_config.get("music_folder", "")
        try:
            download_folders = sanitize_download_folders(
                media_config.get("download_folders", [])
            )
        except Exception:
            download_folders = []

        if not movies_folder and not series_folder and not music_folder and not download_folders:
            self._set_scan_no_folders_note()
            return False

        self._is_scanning = True
        self.btn_scan.setEnabled(False)
        self.btn_scan.setText("Escaneando...")
        self.progress_bar.setVisible(False)
        self.progress_label.setText("")
        self._set_scan_spinning(True, tip="Escaneando bibliotecas…")

        # Cola de fases: la biblioteca nunca se limpia al iniciar (H6).
        queue: list[tuple[Path, str]] = []
        if movies_folder and series_folder:
            self._scan_mode = "both"
            self._movies_folder = Path(movies_folder)
            self._series_folder = Path(series_folder)
            queue.append((Path(movies_folder), "movies"))
            queue.append((Path(series_folder), "series"))
        elif movies_folder:
            self._scan_target = Path(movies_folder)
            self._scan_mode = "movies"
            queue.append((Path(movies_folder), "movies"))
        elif series_folder:
            self._scan_target = Path(series_folder)
            self._scan_mode = "series"
            queue.append((Path(series_folder), "series"))
        else:
            self._scan_mode = "downloads"
        for folder in download_folders:
            try:
                queue.append((Path(str(folder)).expanduser(), "downloads"))
            except Exception:
                continue
        if not queue:
            # Solo música: no hay fases de vídeo, pero sí escaneo musical.
            try:
                started_music = bool(self._start_music_scan(music_folder))
            except Exception:
                started_music = False
            self._is_scanning = False
            self.btn_scan.setEnabled(True)
            self.btn_scan.setText("🔄 Escanear bibliotecas")
            self.progress_bar.setVisible(False)
            if not started_music:
                self._set_scan_spinning(False)
            self._emit_scan_state()
            return started_music

        # H6: no se limpia la biblioteca anterior al iniciar. Los grids
        # solo se actualizan al recibir resultados (éxito: reemplazo;
        # parcial: fusión sin duplicados). Ante fallo se conserva todo.

        # Start scanning
        self._pending_partial = None
        self._scan_movies_seen = 0
        self._scan_series_seen = 0
        self._scan_downloads_seen = 0
        self._scan_queue = queue[1:]
        try:
            self._btn_scan_retry.setVisible(False)
        except RuntimeError:
            pass
        first_folder, first_mode = queue[0]
        self._scan_one(first_folder, first_mode)
        # Música: hilo independiente en paralelo (no bloquea vídeo).
        try:
            self._start_music_scan(music_folder)
        except Exception:
            pass
        self._emit_scan_state()
        return True

    def _scan_one(self, folder: Path, mode: str) -> None:
        # Descargas: kind=None (autodetecta peli/episodio por nombre).
        kind = "movie" if mode == "movies" else ("series" if mode == "series" else None)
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
        thread = MediaScanThread(self._media_manager, folder, kind=kind, parent=self)
        if not self._track_worker(thread):
            try:
                thread.setParent(None)
                thread.deleteLater()
            except RuntimeError:
                pass
            self._scan_thread = None
            self._is_scanning = False
            try:
                self._set_scan_spinning(False)
                self.btn_scan.setEnabled(True)
                self.btn_scan.setText("🔄 Escanear bibliotecas")
            except RuntimeError:
                pass
            self._emit_scan_state()
            return
        self._scan_thread = thread
        self._scan_current_mode = mode
        self._scan_current_folder = folder
        self._scan_thread.progress.connect(self._on_scan_progress)
        self._scan_thread.scan_completed.connect(
            lambda e: self._on_scan_completed(e, mode)
        )
        self._scan_thread.start()

    # ------------------------------------------------------------------
    # Música (MVP): hilo independiente en paralelo al de vídeo.
    # ------------------------------------------------------------------
    def _start_music_scan(self, music_folder: str) -> bool:
        """Escanea la carpeta musical sin bloquear el escaneo de vídeo."""
        if not music_folder or self._is_closing():
            return False
        old = getattr(self, "_music_thread", None)
        try:
            if old is not None and old.isRunning():
                return False
        except RuntimeError:
            self._music_thread = None
        try:
            from core.music_manager import MusicScanThread

            thread = MusicScanThread(music_folder, parent=self)
        except Exception:
            return False
        if not self._track_worker(thread):
            try:
                thread.setParent(None)
                thread.deleteLater()
            except RuntimeError:
                pass
            return False
        self._music_thread = thread
        try:
            self._scan_current_music_folder = str(music_folder)
        except Exception:
            pass
        try:
            thread.progress.connect(self._on_music_progress)
        except RuntimeError:
            pass
        try:
            thread.scan_completed.connect(self._on_music_completed)
        except RuntimeError:
            pass
        try:
            self._set_scan_spinning(True, tip="Escaneando música…")
        except Exception:
            pass
        try:
            thread.start()
        except RuntimeError:
            self._music_thread = None
            return False
        return True

    def _on_music_progress(self, files_seen: int, tracks_found: int) -> None:
        try:
            self._set_scan_spinning(True, tip=f"Escaneando música… {files_seen} archivos")
            base = (self.scan_label.text() or "").strip()
            if "🎵" not in base:
                suffix = f" · 🎵 {tracks_found} canciones"
                self.scan_label.setText(f"{base}{suffix}" if base else f"🎵 {tracks_found} canciones")
        except RuntimeError:
            pass

    def _on_music_completed(self, error: str | None) -> None:
        thread = getattr(self, "_music_thread", None)
        results = getattr(thread, "results", None) if thread is not None else None
        self._music_thread = None
        if self._is_closing():
            return
        if error:
            try:
                self.scan_label.setText(f"No se pudo escanear música: {error}")
            except RuntimeError:
                pass
            self._emit_scan_state()
            return
        tracks = [dict(t) for t in (results or []) if isinstance(t, dict)]
        self._music_items = tracks
        try:
            from core.music_manager import build_music_groups, build_music_library
        except Exception:
            build_music_groups = None  # type: ignore[assignment]
            build_music_library = None  # type: ignore[assignment]
        groups: list[dict[str, Any]] = []
        artists: list[dict[str, Any]] = []
        try:
            try:
                from pathlib import Path as _P

                _root = _P(str(getattr(self, "_scan_current_music_folder", None) or "")).name
            except Exception:
                _root = ""
            if callable(build_music_library):
                lib = build_music_library(tracks, root_name=_root or "Música")
                artists = [dict(a) for a in (lib.get("artists") or []) if isinstance(a, dict)]
                groups = [dict(g) for g in (lib.get("albums") or []) if isinstance(g, dict)]
            elif callable(build_music_groups):
                groups = build_music_groups(tracks, root_name=_root or "Música")
        except Exception:
            groups = []
            artists = []
        self._music_groups = groups
        self._music_artists = artists
        try:
            self.music_grid.set_items(artists or groups or tracks)
        except RuntimeError:
            pass
        try:
            self._refresh_home_music()
        except Exception:
            pass
        try:
            base = (self.scan_label.text() or "").strip()
            if tracks:
                extra = f"🎵 {len(tracks)} canciones"
                if "🎵" not in base:
                    self.scan_label.setText(f"{base} · {extra}" if base else extra)
                    self.scan_label.setToolTip(extra)
        except RuntimeError:
            pass
        self._emit_scan_state()

    def _refresh_home_music(self) -> None:
        """Refresca solo el modelo musical del Home (sin rebuild completo)."""
        try:
            self._rebuild_home_rows()
        except Exception:
            pass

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
        # las fases anteriores. La fase de descargas suma a su propio
        # contador (no infla películas/episodios de la biblioteca).
        current_mode = getattr(self, "_scan_current_mode", None)
        if current_mode == "downloads":
            try:
                movies_total = int(getattr(self, "_scan_movies_seen", 0) or 0)
            except (TypeError, ValueError):
                movies_total = 0
            try:
                episodes_total = int(getattr(self, "_scan_series_seen", 0) or 0)
            except (TypeError, ValueError):
                episodes_total = 0
        else:
            try:
                movies_total = int(getattr(self, "_scan_movies_seen", 0) or 0) + int(movies_count or 0)
            except (TypeError, ValueError):
                movies_total = int(movies_count or 0)
            try:
                episodes_total = int(getattr(self, "_scan_series_seen", 0) or 0) + int(series_count or 0)
            except (TypeError, ValueError):
                episodes_total = int(series_count or 0)
        try:
            downloads_total = int(getattr(self, "_scan_downloads_seen", 0) or 0) + int(movies_count or 0) + int(series_count or 0)
        except (TypeError, ValueError):
            downloads_total = int(movies_count or 0) + int(series_count or 0)
        self._set_scan_spinning(True, tip=f"Escaneando… {files_seen} archivos")
        text = f"{movies_total} películas · {episodes_total} episodios"
        if downloads_total:
            text += f" · {downloads_total} descargadas"
        self.scan_label.setText(text)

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
            # Texto corto en la TopBar (el bloque derecho es de ancho fijo):
            # el detalle largo vive en el banner + tooltip, sin saltos.
            self.scan_label.setText("Sin carpetas. Abre Ajustes.")
            self.scan_label.setToolTip(
                "Abre Ajustes para elegir dónde están tus películas, "
                "series, música y descargas."
            )
        except RuntimeError:
            pass
        try:
            banner = getattr(self, "_folders_banner", None)
            btn = getattr(self, "_btn_banner_settings", None)
            if banner is not None:
                banner.setText(
                    "Sin carpetas configuradas. Abre Ajustes para elegir "
                    "dónde están tus películas, series, música y descargas."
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
            timer = getattr(self, "_spinner_timer", None)
            # El spinner reserva su hueco siempre (ancho fijo): solo anima
            # cuando el timer está activo, sin mostrar/ocultar el widget
            # (evita saltos de 22 px en la fila de conteo).
            if spinner is not None and timer is not None and timer.isActive():
                spinner.setText(frames[self._spinner_frame])
        except RuntimeError:
            pass

    def _set_scan_spinning(self, active: bool, tip: str = "") -> None:
        """Activa o para el spinner junto al conteo (TopBar).

        El widget NUNCA se oculta: su ancho (18 px fijos) queda siempre
        reservado dentro del bloque derecho de ancho fijo, así activar o
        parar el spinner no desplaza ni el conteo ni los botones de la
        TopBar. En reposo solo se vacía el texto.
        """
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
                try:
                    spinner.setVisible(True)
                except RuntimeError:
                    pass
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
                spinner.setText("")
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
        if self._is_closing():
            try:
                self._is_scanning = False
            except Exception:
                pass
            self._emit_scan_state()
            return
        thread = self._scan_thread
        results = getattr(thread, "results", None) if thread is not None else None
        if error is None and results is None:
            error = "Escaneo sin resultados (hilo interrumpido)."

        # Aviso parcial: conserva resultados válidos (prefijo PARTIAL_PREFIX).
        partial_note: str | None = None
        if isinstance(error, str) and error.startswith(PARTIAL_PREFIX):
            partial_note = error[len(PARTIAL_PREFIX):].strip() or "algunas carpetas no se pudieron leer"
            error = None

        # Error en fase de descargas: no aborta la biblioteca; se anota
        # y se continúa con la siguiente carpeta (o se finaliza).
        if error and mode == "downloads":
            note = str(error).strip() or "no se pudo leer una carpeta de descargas"
            pending = getattr(self, "_pending_partial", None)
            self._pending_partial = f"{pending}; {note}" if pending else note
            queue = list(getattr(self, "_scan_queue", None) or [])
            if queue:
                next_folder, next_mode = queue[0]
                self._scan_queue = queue[1:]
                try:
                    self.scan_label.setText("Descargas parciales… continuando…")
                except RuntimeError:
                    pass
                self._scan_one(next_folder, next_mode)
                return
            # Sin más fases: finaliza con lo acumulado hasta ahora.
            error = None
            partial_note = None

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
            self._emit_scan_state()
            return

        movies: list[dict[str, Any]] = results[0] if results else []
        series: list[dict[str, Any]] = results[1] if results else []
        self._scan_movies_seen = getattr(self, "_scan_movies_seen", 0) + (len(movies) if mode in ("movies", "both") else 0)
        self._scan_series_seen = getattr(self, "_scan_series_seen", 0) + (len(series) if mode in ("series", "both") else 0)

        # H6: la vista solo se actualiza con resultados en mano. Éxito
        # completo: reemplazo (lo eliminado desaparece). Parcial: fusión
        # sin duplicados (lo anterior no comprobado se conserva). Las
        # películas y las series nunca se mezclan: cada fase toca su grid.
        movies_partial = partial_note is not None
        if mode in ("movies", "both"):
            if movies_partial:
                self.movies_grid.add_items(movies)
            else:
                self.movies_grid.set_items(movies)
        series_pending = getattr(self, "_pending_partial", None)
        if mode in ("series", "both"):
            if partial_note is None and not series_pending:
                self._series_episodes = list(series)
            else:
                for item in series:
                    if item not in self._series_episodes:
                        self._series_episodes.append(item)
            self._refresh_series_grid()
        if mode == "downloads":
            combined = list(movies) + list(series)
            # Solo cine/series: fuera vídeos de juegos, samples y trailers.
            try:
                from core.downloads_service import is_excluded_download

                roots = [getattr(self, "_scan_current_folder", None) or ""]
                combined = [
                    item for item in combined
                    if not (
                        isinstance(item, dict)
                        and is_excluded_download(item.get("path") or "", roots)
                    )
                ]
            except Exception:
                pass
            for item in combined:
                if isinstance(item, dict):
                    item["source"] = "downloads"
            self._scan_downloads_seen = getattr(self, "_scan_downloads_seen", 0) + len(combined)
            if partial_note is None and not series_pending:
                if not getattr(self, "_scan_downloads_accumulating", False):
                    # Primera fase de descargas sin aviso: reemplazo.
                    self._scan_downloads_accumulating = True
                    self._downloads_items = list(combined)
                else:
                    for item in combined:
                        if item not in self._downloads_items:
                            self._downloads_items.append(item)
            else:
                self._scan_downloads_accumulating = True
                for item in combined:
                    if item not in self._downloads_items:
                        self._downloads_items.append(item)

        # Fases encadenadas (cola): películas → series → descargas.
        queue = list(getattr(self, "_scan_queue", None) or [])
        if queue:
            if partial_note:
                self._pending_partial = partial_note
            next_folder, next_mode = queue[0]
            self._scan_queue = queue[1:]
            try:
                if next_mode == "downloads":
                    self.scan_label.setText("Biblioteca lista… escaneando descargas…")
                    self._set_scan_spinning(True, tip="Escaneando descargas…")
                elif mode == "movies":
                    self.scan_label.setText("Películas listas… escaneando series…")
                    self._set_scan_spinning(True, tip="Escaneando series…")
            except RuntimeError:
                pass
            # Refresh incremental: el Inicio/«Continuar viendo» refleja
            # esta fase ya, sin esperar al final de la cadena (antes
            # todo aparecía de golpe al terminar la última fase). Lo
            # no escaneado aún conserva lo anterior (H6): películas ya
            # están en movies_grid y las series anteriores siguen en
            # _series_episodes hasta que llegue su fase.
            try:
                self._refresh_home()
            except Exception:
                pass
            self._emit_scan_state()
            self._scan_one(next_folder, next_mode)
            return
        try:
            self._scan_downloads_accumulating = False
        except Exception:
            pass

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
        total_downloads = len(getattr(self, "_downloads_items", None) or [])
        total_music = len(getattr(self, "_music_items", None) or [])
        try:
            text = self._scan_summary_text(total_movies, total_shows, is_partial)
            if total_downloads:
                text += f" · {total_downloads} descargada{'s' if total_downloads != 1 else ''}"
            if total_music:
                text += f" · 🎵 {total_music}"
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
        # No apagar el spinner si la música sigue escaneando en paralelo.
        try:
            _music_running = bool(
                getattr(self, "_music_thread", None) is not None
                and self._music_thread.isRunning()
            )
        except RuntimeError:
            _music_running = False
        if not _music_running:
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
        self._emit_scan_state()

    # ------------------------------------------------------------------
    # Search
    # ------------------------------------------------------------------
    def _on_search_changed(self, term: str) -> None:
        self.movies_grid.filter(term)
        self.series_grid.filter(term)
        try:
            self.music_grid.filter(term)
        except (AttributeError, RuntimeError):
            pass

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
        # Música por cantante: la tarjeta abre su ficha con álbumes;
        # el álbum abre su ficha; la pista suelta reproduce.
        if isinstance(item, dict) and item.get("kind") == "musicartist":
            self._open_music_artist_dialog(dict(item))
            return
        if isinstance(item, dict) and item.get("kind") == "musicdir":
            self._open_music_folder_dialog(dict(item))
            return
        if isinstance(item, dict) and item.get("kind") == "music":
            self._play_music_track(dict(item))
            return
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
            dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            dialog.play_requested.connect(self._on_card_double_clicked)
            dialog.poster_redownload_requested.connect(self._on_redownload_poster)
            try:
                dialog.send_to_movies_requested.connect(
                    lambda it: self._on_send_download(it, "movies")
                )
                dialog.send_to_series_requested.connect(
                    lambda it: self._on_send_download(it, "series")
                )
            except (AttributeError, RuntimeError):
                pass
            dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            self._open_detail_dialogs.append(dialog)
            try:
                dialog.exec()
            finally:
                try:
                    self._open_detail_dialogs.remove(dialog)
                except ValueError:
                    pass
                # La ficha es modal: si se lanzó la reproducción desde ella,
                # el showEvent del player ocurrió con el modal aún abierto y
                # la OSD embebida (seek + botones + pantalla completa) quedó
                # oculta. Re-sincronizar al cerrarse la deja visible al acto
                # (el sondeo de respaldo también la recuperaría a los ~500ms).
                try:
                    player = getattr(self, "_player_widget", None)
                    if player is not None:
                        player._sync_emb_overlay()
                except Exception:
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
            dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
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
            dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            dialog.play_requested.connect(self._on_series_dialog_play)
            dialog.poster_redownload_requested.connect(self._on_redownload_poster)
            try:
                dialog.send_requested.connect(
                    lambda it: self._on_send_download(it, "series")
                )
            except (AttributeError, RuntimeError):
                pass
            try:
                dialog.send_show_requested.connect(self._on_send_show)
            except (AttributeError, RuntimeError):
                pass
            self._active_series_dialog = dialog
            self._series_pending_play = None
            # Modal más grande y centrada sobre la ventana principal
            # (en lugar de dejar la posición al gestor de ventanas).
            try:
                win = self.window()
            except Exception:
                win = None
            if win is not None:
                try:
                    avail = win.geometry()
                    dw = max(960, min(1200, int(avail.width() * 0.82)))
                    dh = max(680, min(860, int(avail.height() * 0.86)))
                    dialog.resize(dw, dh)
                    frame = dialog.frameGeometry()
                    frame.moveCenter(avail.center())
                    dialog.move(frame.topLeft())
                except Exception:
                    pass
            # Velo oscuro tras la modal: enfoca la ficha atenuando lo
            # que queda debajo (ventana principal completa). El diálogo
            # es una ventana top-level y queda por encima del velo.
            backdrop = None
            try:
                host = win or self
                backdrop = QWidget(host)
                backdrop.setObjectName("seriesDialogDim")
                backdrop.setStyleSheet(
                    "QWidget#seriesDialogDim { background-color: rgba(0, 0, 0, 185); }"
                )
                try:
                    backdrop.setGeometry(host.rect())
                except Exception:
                    pass
                backdrop.show()
                backdrop.raise_()
            except Exception:
                backdrop = None
            try:
                dialog.exec()
            finally:
                self._active_series_dialog = None
                try:
                    if backdrop is not None:
                        backdrop.hide()
                        backdrop.deleteLater()
                except Exception:
                    pass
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

    # ------------------------------------------------------------------
    # Música por cantante/álbum: fichas + carpeta completa + cola.
    # ------------------------------------------------------------------
    def _close_music_dialogs(self) -> None:
        for child in self.findChildren(QWidget):
            try:
                if child.__class__.__name__ in ("MusicFolderDialog", "MusicArtistDialog"):
                    child.accept()
            except (RuntimeError, AttributeError):
                continue

    def _open_music_artist_dialog(self, artist: dict[str, Any]) -> None:
        from ui.music_artist_dialog import MusicArtistDialog

        try:
            dialog = MusicArtistDialog(
                artist=artist,
                watched_paths=self._watched_paths(),
                parent=self,
            )
            dialog.play_requested.connect(self._on_music_dialog_play)
            dialog.play_album_requested.connect(self._on_music_folder_play)
            dialog.open_album_requested.connect(self._on_music_album_open)
            dialog.play_artist_requested.connect(self._on_music_artist_play)
            dialog.enqueue_requested.connect(self._on_music_enqueue)
            try:
                win = self.window()
            except Exception:
                win = None
            if win is not None:
                try:
                    avail = win.geometry()
                    dw = max(640, min(900, int(avail.width() * 0.62)))
                    dh = max(560, min(760, int(avail.height() * 0.78)))
                    dialog.resize(dw, dh)
                    frame = dialog.frameGeometry()
                    frame.moveCenter(avail.center())
                    dialog.move(frame.topLeft())
                except Exception:
                    pass
            dialog.exec()
        except Exception as exc:
            try:
                QMessageBox.critical(self, "Error", f"No se pudo abrir el cantante: {exc}")
            except Exception:
                pass

    def _on_music_album_open(self, album: dict[str, Any]) -> None:
        """Abrir la ficha del álbum encima de la del cantante."""
        try:
            self._open_music_folder_dialog(dict(album) if isinstance(album, dict) else {})
        except Exception:
            pass

    def _on_music_artist_play(self, artist: dict[str, Any]) -> None:
        self._close_music_dialogs()
        try:
            self._play_music_artist(dict(artist) if isinstance(artist, dict) else {})
        except Exception:
            pass

    @staticmethod
    def _artist_all_tracks(artist: dict[str, Any]) -> list[dict[str, Any]]:
        """Todas las pistas del cantante: álbumes en orden + sueltas."""
        ordered: list[dict[str, Any]] = []
        try:
            for album in (artist.get("albums") or []):
                if not isinstance(album, dict):
                    continue
                for t in (album.get("tracks") or []):
                    if isinstance(t, dict) and t.get("path"):
                        ordered.append(dict(t))
            for t in (artist.get("loose_tracks") or []):
                if isinstance(t, dict) and t.get("path"):
                    ordered.append(dict(t))
        except Exception:
            pass
        return ordered

    def _play_music_artist(self, artist: dict[str, Any]) -> None:
        """Reproduce un cantante completo (álbumes ordenados + sueltas)."""
        tracks = self._artist_all_tracks(artist)
        tracks = [t for t in tracks if t.get("path") and Path(str(t["path"])).is_file()]
        if not tracks:
            try:
                QMessageBox.information(self, "Música", "Este cantante no tiene canciones reproducibles.")
            except Exception:
                pass
            return
        self._music_queue = tracks
        self._music_queue_pos = 0
        self._music_queue_active = True
        self._play_item(dict(tracks[0]))
    def _open_music_folder_dialog(self, group: dict[str, Any]) -> None:
        from ui.music_folder_dialog import MusicFolderDialog

        try:
            dialog = MusicFolderDialog(
                group=group,
                watched_paths=self._watched_paths(),
                parent=self,
            )
            dialog.play_requested.connect(self._on_music_dialog_play)
            dialog.play_folder_requested.connect(self._on_music_folder_play)
            dialog.enqueue_requested.connect(self._on_music_enqueue)
            try:
                win = self.window()
            except Exception:
                win = None
            if win is not None:
                try:
                    avail = win.geometry()
                    dw = max(620, min(860, int(avail.width() * 0.6)))
                    dh = max(520, min(720, int(avail.height() * 0.75)))
                    dialog.resize(dw, dh)
                    frame = dialog.frameGeometry()
                    frame.moveCenter(avail.center())
                    dialog.move(frame.topLeft())
                except Exception:
                    pass
            dialog.exec()
        except Exception as exc:
            try:
                QMessageBox.critical(self, "Error", f"No se pudo abrir la carpeta: {exc}")
            except Exception:
                pass

    def _on_music_dialog_play(self, track: dict[str, Any]) -> None:
        """Reproducir una canción desde la ficha: cierra y reproduce."""
        try:
            target = dict(track) if isinstance(track, dict) else {}
        except Exception:
            target = {}
        # Cerrar todas las fichas de música abiertas (modal exec).
        self._close_music_dialogs()
        if target:
            self._play_music_track(target)

    def _on_music_folder_play(self, group: dict[str, Any]) -> None:
        self._close_music_dialogs()
        try:
            self._play_music_folder(dict(group) if isinstance(group, dict) else {})
        except Exception:
            pass

    def _on_music_enqueue(self, item: dict[str, Any]) -> None:
        """Añade pista, carpeta o cantante entero a la cola (sin reproducir)."""
        try:
            if not isinstance(item, dict):
                return
            if item.get("kind") == "musicartist":
                tracks = self._artist_all_tracks(item)
                added = 0
                for t in tracks:
                    if self._enqueue_track(t, notify=False):
                        added += 1
                self._notify_music_queue(f"Añadidas {added} canciones a la cola.")
            elif item.get("kind") == "musicdir":
                tracks = [dict(t) for t in (item.get("tracks") or []) if isinstance(t, dict)]
                added = 0
                for t in tracks:
                    if self._enqueue_track(t, notify=False):
                        added += 1
                self._notify_music_queue(f"Añadidas {added} canciones a la cola.")
            else:
                if self._enqueue_track(dict(item), notify=True):
                    pass
        except Exception:
            pass

    def _enqueue_track(self, track: dict[str, Any], notify: bool = True) -> bool:
        try:
            path = str(track.get("path") or "")
            if not path or not Path(path).is_file():
                return False
            queue = getattr(self, "_music_queue", None)
            if not isinstance(queue, list):
                queue = []
                self._music_queue = queue
            known = {str(t.get("path") or "") for t in queue if isinstance(t, dict)}
            if path in known:
                if notify:
                    self._notify_music_queue("Ya está en la cola.")
                return False
            queue.append(dict(track))
            if notify:
                self._notify_music_queue(f"Añadida a la cola ({len(queue)}).")
            return True
        except Exception:
            return False

    def _notify_music_queue(self, text: str) -> None:
        # Fase 1: la cola musical avisa por toast, no por scan_label
        # (reservado al progreso de escaneo). Fallback al label si el
        # toast aún no existe (p. ej. tests sin _build_ui completo).
        try:
            toast = getattr(self, "_toast", None)
            if toast is not None:
                self.show_toast(f"🎵 {text}")
                return
            self.scan_label.setText(f"🎵 {text}")
            self.scan_label.setToolTip(f"Cola de música: {len(getattr(self, '_music_queue', None) or [])} canciones")
        except (RuntimeError, AttributeError):
            pass

    def _play_music_track(self, track: dict[str, Any]) -> None:
        """Reproduce una canción suelta (reinicia la cola a ese punto)."""
        try:
            target = dict(track) if isinstance(track, dict) else {}
        except Exception:
            return
        if not target.get("path"):
            return
        # Cola = carpeta de la pista si se conoce, si no la pista sola.
        group = self._find_music_group_for(target)
        if group is not None:
            tracks = [dict(t) for t in (group.get("tracks") or []) if isinstance(t, dict)]
            if target.get("path") in {str(t.get("path") or "") for t in tracks}:
                self._music_queue = tracks
                self._music_queue_active = True
                self._music_queue_pos = next(
                    (i for i, t in enumerate(tracks) if str(t.get("path") or "") == str(target.get("path") or "")),
                    0,
                )
                self._play_item(target)
                return
        self._music_queue = [target]
        self._music_queue_pos = 0
        self._music_queue_active = True
        self._play_item(target)

    def _play_music_folder(self, group: dict[str, Any]) -> None:
        """Reproduce una carpeta completa en orden (nº pista → título)."""
        try:
            tracks = [dict(t) for t in (group.get("tracks") or []) if isinstance(t, dict)]
        except Exception:
            tracks = []
        tracks = [t for t in tracks if t.get("path") and Path(str(t["path"])).is_file()]
        if not tracks:
            try:
                QMessageBox.information(self, "Música", "Esta carpeta no tiene canciones reproducibles.")
            except Exception:
                pass
            return
        self._music_queue = tracks
        self._music_queue_pos = 0
        self._music_queue_active = True
        self._play_item(dict(tracks[0]))

    def _find_music_group_for(self, track: dict[str, Any]) -> dict[str, Any] | None:
        try:
            path = str(track.get("path") or "")
            rel = str(track.get("rel_dir") or "")
            for g in (getattr(self, "_music_groups", None) or []):
                if not isinstance(g, dict):
                    continue
                if rel and str(g.get("rel_dir") or "") == rel:
                    return g
                for t in (g.get("tracks") or []):
                    if isinstance(t, dict) and str(t.get("path") or "") == path:
                        return g
        except Exception:
            pass
        return None

    def _advance_music_queue(self) -> bool:
        """Avanza a la siguiente canción de la cola musical, si la hay."""
        try:
            if not getattr(self, "_music_queue_active", False):
                return False
            queue = getattr(self, "_music_queue", None) or []
            pos = int(getattr(self, "_music_queue_pos", -1) or -1)
            nxt = pos + 1
            if 0 <= nxt < len(queue):
                self._music_queue_pos = nxt
                self._play_item(dict(queue[nxt]))
                return True
            self._music_queue_active = False
            self._music_queue_pos = -1
        except Exception:
            pass
        return False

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
        if isinstance(item, dict) and item.get("kind") == "musicartist":
            self._play_music_artist(dict(item))
            return
        if isinstance(item, dict) and item.get("kind") == "musicdir":
            tracks = [dict(t) for t in (item.get("tracks") or []) if isinstance(t, dict)]
            if tracks:
                self._play_music_folder(dict(item))
            return
        if isinstance(item, dict) and item.get("kind") == "music":
            self._play_music_track(dict(item))
            return
        self._play_item(item)

    def _tmdb_status_message(self, status: str) -> str:
        if status == "missing":
            return "No hay clave TMDB en la bóveda."
        return "Bóveda bloqueada: desbloquéala para usar TMDB."

    def _on_redownload_poster(self, item: dict[str, Any]) -> None:
        """Re-descarga el póster de un único elemento desde la ficha de detalle.

        Asíncrono: la descarga (TMDB + escritura) corre en
        ``_SinglePosterThread`` con las mismas puertas que el lote; el
        resultado se aplica en el hilo GUI vía
        ``_on_redownload_finished``. Sin clave disponible no hay red
        ni escrituras. Una sola re-descarga a la vez.
        """
        tmdb, status = self._tmdb_context_or_none()
        if tmdb is None:
            QMessageBox.information(
                self, "Re-descargar póster", self._tmdb_status_message(status)
            )
            return

        existing = getattr(self, "_redownload_thread", None)
        try:
            already_running = existing is not None and existing.isRunning()
        except RuntimeError:
            already_running = False
        if already_running:
            QMessageBox.information(
                self,
                "Re-descargar póster",
                "Ya hay una re-descarga de póster en curso.",
            )
            return

        thread = _SinglePosterThread(item, tmdb.snapshot, tmdb.store, parent=self)
        registry = getattr(self, "_worker_registry", None)
        if registry is not None:
            try:
                accepted = registry.track(thread)
            except RuntimeError:
                accepted = False
            if not accepted:
                QMessageBox.information(
                    self,
                    "Re-descargar póster",
                    "La aplicación se está cerrando: no se inicia la descarga.",
                )
                return
        self._redownload_thread = thread
        self._redownload_item = item
        # El item se captura en la conexión: aunque `finished` limpie
        # los atributos antes de entregar `finished_result`, el
        # resultado se aplica siempre al elemento correcto.
        thread.finished_result.connect(
            lambda result, _item=item: self._on_redownload_finished(result, _item)
        )
        thread.finished.connect(self._on_redownload_thread_finished)
        try:
            self._set_scan_spinning(True, tip="Descargando póster…")
        except Exception:
            pass
        thread.start()

    def _on_redownload_finished(
        self, result: Any, item: dict[str, Any] | None = None
    ) -> None:
        """Aplica el resultado de la re-descarga (hilo GUI)."""
        if item is None:
            item = getattr(self, "_redownload_item", None) or {}
        self._apply_redownload_result(
            item,
            result if isinstance(result, dict) else {"error": "Resultado no válido."},
        )

    def _on_redownload_thread_finished(self) -> None:
        self._redownload_thread = None
        self._redownload_item = None
        try:
            self._set_scan_spinning(False)
        except Exception:
            pass

    def _apply_redownload_result(
        self, item: dict[str, Any], result: dict[str, Any]
    ) -> None:
        """Efectos de UI de una re-descarga terminada (antes inline síncrono)."""
        if "seasons" in item:
            if result.get("error"):
                if result.get("stale"):
                    QMessageBox.information(
                        self, "Re-descargar póster", str(result["error"])
                    )
                else:
                    QMessageBox.warning(self, "Re-descargar póster", str(result["error"]))
                return
            if result.get("downloaded"):
                if isinstance(item, dict) and item.get("source") == "downloads":
                    # Show de Descargadas: el póster compartido vive en
                    # caché; propagarlo a los episodios planos y regenerar.
                    try:
                        from core.media_manager import downloaded_show_poster

                        poster = downloaded_show_poster(str(item.get("show_key") or ""))
                    except Exception:
                        poster = None
                    if poster:
                        try:
                            current = list(getattr(self, "_downloads_items", None) or [])
                        except Exception:
                            current = []
                        for ep in current:
                            try:
                                if (
                                    isinstance(ep, dict)
                                    and ep.get("kind") == "series"
                                    and str(ep.get("show_key") or "") == str(item.get("show_key") or "")
                                    and (not ep.get("poster") or not Path(str(ep["poster"])).is_file())
                                ):
                                    ep["poster"] = poster
                            except Exception:
                                continue
                        self._downloads_items = current
                        item["poster"] = poster
                else:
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

        if result.get("error"):
            if result.get("stale"):
                QMessageBox.information(
                    self, "Re-descargar póster", str(result["error"])
                )
            else:
                QMessageBox.warning(self, "Re-descargar póster", str(result["error"]))
            return
        if result.get("downloaded"):
            if isinstance(item, dict) and item.get("source") == "downloads":
                # No pertenece a la biblioteca: actualizar solo Descargadas.
                try:
                    current = list(getattr(self, "_downloads_items", None) or [])
                except Exception:
                    current = []
                replaced = False
                for i, existing in enumerate(current):
                    try:
                        if isinstance(existing, dict) and existing.get("id") == item.get("id"):
                            current[i] = item
                            replaced = True
                            break
                    except Exception:
                        continue
                if not replaced:
                    current.append(item)
                self._downloads_items = current
            else:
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

    def _on_send_download(self, item: dict[str, Any], kind: str) -> None:
        """Copiar un archivo de Descargadas a Películas/Series (hilo + re-escaneo).

        ``kind``: ``"movies"`` o ``"series"``. El original se conserva
        (copia, no movimiento); ante colisión se renombra ``(1)``.
        """
        try:
            src = str((item or {}).get("path") or "")
        except Exception:
            src = ""
        if not src or not Path(src).is_file():
            try:
                QMessageBox.information(
                    self, "Enviar", "El archivo ya no existe o no es accesible."
                )
            except Exception:
                pass
            return
        media_config = self.config.get("media", {})
        if not isinstance(media_config, dict):
            media_config = {}
        dest = str(media_config.get("movies_folder" if kind == "movies" else "series_folder", "") or "")
        if not dest:
            try:
                reply = QMessageBox.question(
                    self,
                    "Enviar",
                    "No hay carpeta de "
                    f"{'películas' if kind == 'movies' else 'series'} configurada. "
                    "¿Abrir Ajustes para elegirla?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.Yes,
                )
            except Exception:
                return
            if reply == QMessageBox.StandardButton.Yes:
                self._open_settings()
            return
        if getattr(self, "_copy_thread", None) is not None:
            try:
                if self._copy_thread.isRunning():  # type: ignore[union-attr]
                    QMessageBox.information(self, "Enviar", "Ya hay una copia en curso…")
                    return
            except RuntimeError:
                pass
        try:
            self._set_scan_spinning(True, tip="Copiando archivo…")
            self.scan_label.setText("Copiando archivo…")
        except RuntimeError:
            pass
        label = "películas" if kind == "movies" else "series"
        worker = _CopyDownloadThread(src, dest, parent=self)
        if not self._track_worker(worker):
            try:
                worker.setParent(None)
                worker.deleteLater()
                self._set_scan_spinning(False)
            except RuntimeError:
                pass
            return
        self._copy_thread = worker
        try:
            worker.done.connect(
                lambda final, _label=label: self._on_send_download_done(final, _label)
            )
            worker.failed.connect(self._on_send_download_failed)
            worker.finished.connect(worker.deleteLater)
        except RuntimeError:
            self._copy_thread = None
            try:
                worker.setParent(None)
                worker.deleteLater()
            except RuntimeError:
                pass
            return
        try:
            worker.start()
        except RuntimeError:
            self._copy_thread = None
            try:
                self._set_scan_spinning(False)
            except RuntimeError:
                pass

    def _on_send_download_done(self, final: str, label: str) -> None:
        self._copy_thread = None
        try:
            self._set_scan_spinning(False)
        except RuntimeError:
            pass
        if self._is_closing():
            return
        try:
            name = Path(final).name
        except Exception:
            name = str(final)
        try:
            QMessageBox.information(
                self, "Enviar", f"Copiado a {label}: {name}"
            )
        except Exception:
            pass
        # Re-escanear la biblioteca para que aparezca en su sitio.
        try:
            self._start_scan()
        except Exception:
            try:
                self._refresh_home()
            except Exception:
                pass

    def _on_send_download_failed(self, message: str) -> None:
        self._copy_thread = None
        try:
            self._set_scan_spinning(False)
        except RuntimeError:
            pass
        if self._is_closing():
            return
        try:
            QMessageBox.warning(self, "Enviar", str(message))
        except Exception:
            pass
        try:
            self._refresh_home()
        except Exception:
            pass

    def _send_busy(self) -> bool:
        """True si ya hay una copia en curso (avisa y evita duplicados)."""
        for attr in ("_copy_thread", "_copy_series_thread"):
            try:
                worker = getattr(self, attr, None)
                if worker is not None and worker.isRunning():
                    try:
                        QMessageBox.information(self, "Enviar", "Ya hay una copia en curso…")
                    except Exception:
                        pass
                    return True
            except RuntimeError:
                pass
        return False

    def _on_send_show(self, show: dict[str, Any]) -> None:
        """Enviar serie completa de Descargadas a la carpeta de series.

        Crea ``<series>/<Serie>/T1, T2…`` y copia cada episodio (hilo).
        Al terminar re-escanea y pregunta si borrar los originales.
        """
        try:
            show = dict(show or {})
        except Exception:
            show = {}
        try:
            seasons = show.get("seasons") or {}
            episodes = [
                ep for eps in seasons.values()
                if isinstance(eps, list) for ep in eps
                if isinstance(ep, dict) and ep.get("path")
            ]
        except Exception:
            episodes = []
        if not episodes:
            try:
                QMessageBox.information(self, "Enviar serie", "No hay episodios para enviar.")
            except Exception:
                pass
            return
        media_config = self.config.get("media", {})
        if not isinstance(media_config, dict):
            media_config = {}
        dest = str(media_config.get("series_folder") or "")
        if not dest:
            try:
                reply = QMessageBox.question(
                    self,
                    "Enviar serie",
                    "No hay carpeta de series configurada. "
                    "¿Abrir Ajustes para elegirla?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.Yes,
                )
            except Exception:
                return
            if reply == QMessageBox.StandardButton.Yes:
                self._open_settings()
            return
        if self._send_busy():
            return
        try:
            self._set_scan_spinning(True, tip="Copiando serie…")
            self.scan_label.setText("Copiando serie…")
        except RuntimeError:
            pass
        title = str(show.get("title") or "Serie")
        worker = _CopySeriesThread(title, episodes, dest, parent=self)
        if not self._track_worker(worker):
            try:
                worker.setParent(None)
                worker.deleteLater()
                self._set_scan_spinning(False)
            except RuntimeError:
                pass
            return
        self._copy_series_thread = worker
        try:
            worker.progress.connect(self._on_send_show_progress)
            worker.done.connect(self._on_send_show_done)
            worker.failed.connect(self._on_send_show_failed)
            worker.finished.connect(worker.deleteLater)
        except RuntimeError:
            self._copy_series_thread = None
            try:
                worker.setParent(None)
                worker.deleteLater()
            except RuntimeError:
                pass
            return
        try:
            worker.start()
        except RuntimeError:
            self._copy_series_thread = None
            try:
                self._set_scan_spinning(False)
            except RuntimeError:
                pass

    def _on_send_show_progress(self, index: int, total: int, name: str) -> None:
        try:
            short = f"{name[:40]}{'…' if len(name) > 40 else ''}"
            self.scan_label.setText(f"Copiando serie {index}/{total} · {short}")
        except RuntimeError:
            pass

    def _on_send_show_failed(self, message: str) -> None:
        self._copy_series_thread = None
        try:
            self._set_scan_spinning(False)
        except RuntimeError:
            pass
        if self._is_closing():
            return
        try:
            QMessageBox.warning(self, "Enviar serie", str(message))
        except Exception:
            pass
        try:
            self._refresh_home()
        except Exception:
            pass

    def _on_send_show_done(self, payload: object) -> None:
        self._copy_series_thread = None
        try:
            self._set_scan_spinning(False)
        except RuntimeError:
            pass
        if self._is_closing():
            return
        try:
            data = dict(payload or {})  # type: ignore[arg-type]
        except Exception:
            data = {}
        copied = [tuple(p) for p in (data.get("copied") or []) if isinstance(p, (list, tuple)) and len(p) == 2]
        errors = list(data.get("errors") or [])
        dest_show = str(data.get("dest_show_dir") or "")
        title = str(data.get("show_title") or "Serie")
        if data.get("cancelled"):
            try:
                QMessageBox.information(self, "Enviar serie", "Copia cancelada.")
            except Exception:
                pass
        # Re-escanear para que la serie aparezca en Series y salga de Descargadas.
        try:
            self._start_scan()
        except Exception:
            try:
                self._refresh_home()
            except Exception:
                pass
        if not copied:
            return
        self._ask_delete_sources(title, dest_show, copied, errors)

    def _ask_delete_sources(
        self,
        title: str,
        dest_show: str,
        copied: list[tuple[str, str]],
        errors: list[str],
    ) -> None:
        """Pregunta qué hacer con los originales tras copiar la serie.

        Solo se borra lo ya copiado y solo dentro de las carpetas de
        descarga configuradas. Por defecto se conserva todo.
        """
        try:
            from core.config import sanitize_download_folders

            media_config = self.config.get("media", {})
            if not isinstance(media_config, dict):
                media_config = {}
            roots = sanitize_download_folders(media_config.get("download_folders", []))
        except Exception:
            roots = []
        detail = f"Serie copiada en:\n{dest_show}\n({len(copied)} episodios"
        if errors:
            detail += f", {len(errors)} con errores"
        detail += ").\n\n¿Qué hacer con los originales de Descargas?"
        try:
            box = QMessageBox(self)
            box.setWindowTitle("Enviar serie")
            box.setText(detail)
            box.setIcon(QMessageBox.Icon.Question)
            btn_keep = box.addButton("Conservar originales", QMessageBox.ButtonRole.AcceptRole)
            btn_files = box.addButton("Borrar vídeos copiados", QMessageBox.ButtonRole.DestructiveRole)
            btn_all = box.addButton("Borrar vídeos y carpetas vacías", QMessageBox.ButtonRole.DestructiveRole)
            box.setDefaultButton(btn_keep)
            box.exec()
            clicked = box.clickedButton()
        except Exception:
            return
        if clicked not in (btn_files, btn_all):
            return
        try:
            from core.downloads_service import delete_copied_sources

            report = delete_copied_sources(
                [src for src, _dst in copied],
                roots,
                remove_empty_parents=(clicked == btn_all),
            )
        except Exception as exc:
            try:
                QMessageBox.warning(self, "Enviar serie", f"No se pudo borrar: {exc}.")
            except Exception:
                pass
            return
        deleted = list(report.get("deleted") or [])
        removed = list(report.get("removed_dirs") or [])
        report_errors = list(report.get("errors") or [])
        if report_errors and not deleted:
            try:
                QMessageBox.warning(
                    self, "Enviar serie",
                    "No se pudo borrar:\n" + "\n".join(report_errors[:5]),
                )
            except Exception:
                pass
            return
        summary = f"Eliminados {len(deleted)} vídeos"
        if removed:
            summary += f" y {len(removed)} carpetas"
        summary += " de Descargas."
        if report_errors:
            summary += "\n\nAvisos:\n" + "\n".join(report_errors[:5])
        try:
            QMessageBox.information(self, "Enviar serie", summary)
        except Exception:
            pass
        # Re-escanear para que Descargadas refleje el borrado.
        try:
            self._start_scan()
        except Exception:
            try:
                self._refresh_home()
            except Exception:
                pass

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
        # Al reproducir vídeo/serie fuera de la cola musical, la cola deja
        # de estar activa (evita un "siguiente" musical fantasma).
        try:
            if item.get("kind") != "music" and getattr(self, "_music_queue_active", False):
                # Solo se desactiva si el item no pertenece a la cola actual.
                cur_paths = {
                    str(t.get("path") or "")
                    for t in (getattr(self, "_music_queue", None) or [])
                    if isinstance(t, dict)
                }
                if str(path) not in cur_paths:
                    self._music_queue_active = False
        except Exception:
            pass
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
        # Player lazy: la primera reproducción construye el widget; si
        # la construcción fallara se conserva el fallback externo.
        if record_watched and has_multimedia() and self._ensure_player_widget() is not None:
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
            subtitle=(
                item.get("episode_label")
                if item.get("kind") == "series"
                else (item.get("subtitle") or item.get("artist"))
                if item.get("kind") == "music"
                else None
            ),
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
    def _ensure_player_widget(self) -> PlayerWidget | None:
        """Devuelve el reproductor integrado, creándolo en el primer uso.

        Perezoso a propósito: `PlayerWidget` tarda ~230 ms en construirse
        y la inmensa mayoría de sesiones no reproduce nada; construirlo
        en `_build_ui` penalizaba cada arranque. Idempotente: si ya
        existe (creado aquí o inyectado por tests) se devuelve tal cual
        sin re-conectar señales. Ante fallo de construcción devuelve
        `None` (el llamante aplica el fallback externo de siempre).
        Nunca lanza.
        """
        player = getattr(self, "_player_widget", None)
        if player is not None:
            return player
        try:
            page = getattr(self, "player_page", None)
            widget = PlayerWidget(parent=page)
        except Exception:
            self._player_widget = None
            return None
        try:
            widget.back_requested.connect(self._hide_player)
            widget.save_progress.connect(self._on_player_save)
            widget.error_message.connect(self._on_player_error)
            widget.next_requested.connect(self._on_player_next)
            widget.stopped.connect(self._on_player_stopped)
            try:
                widget.file_dropped.connect(self._on_external_file_dropped)
            except Exception:
                pass
            try:
                widget.audio_output_changed.connect(
                    self._on_player_audio_output
                )
            except Exception:
                pass
            # Volumen persistido (media.volume): el slider emite muchos
            # valores seguidos al arrastrar; se guarda con debounce.
            try:
                if getattr(self, "_player_volume_timer", None) is None:
                    self._player_volume_pending: int | None = None
                    self._player_volume_timer = QTimer(self)
                    self._player_volume_timer.setSingleShot(True)
                    self._player_volume_timer.setInterval(500)
                    self._player_volume_timer.timeout.connect(
                        self._save_player_volume_pending
                    )
            except Exception:
                pass
            try:
                widget.volume_changed.connect(self._on_player_volume)
            except Exception:
                pass
            # Instalación en la página del reproductor (su layout se
            # creó en _build_ui; si falta —p. ej. tabs sintéticas de
            # test—, se crea aquí sin márgenes).
            if page is not None:
                layout = page.layout()
                if layout is None:
                    layout = QVBoxLayout(page)
                    layout.setContentsMargins(0, 0, 0, 0)
                    layout.setSpacing(0)
                layout.addWidget(widget, 1)
        except Exception:
            try:
                widget.deleteLater()
            except Exception:
                pass
            self._player_widget = None
            return None
        self._player_widget = widget
        return widget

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
        if not has_multimedia():
            return False
        player = self._ensure_player_widget()
        if player is None:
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
        # Fase 1: una sola lectura del historial por apertura (antes
        # dos completas, cada una con overlay TMDB por registro).
        _record = self._history_record_for(str(item.get("path") or ""))
        resume_ms = self._resume_position_ms(item, _record)
        known_ms = self._known_duration_ms(item, _record)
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
        # Volumen recordado (media.volume).
        try:
            from core.config import sanitize_player_volume

            media = self.config.get("media")
            raw_vol = media.get("volume") if isinstance(media, dict) else None
            setter = getattr(player, "set_volume_percent", None)
            if callable(setter):
                setter(sanitize_player_volume(raw_vol))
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
        """Registro previo del historial para ``path`` (o ``None``).

        Fase 1: lectura directa sin overlay TMDB ni ordenación (el
        resume solo necesita path/progreso/duración/marca restart);
        antes se leía el historial completo dos veces por apertura.
        """
        if not path:
            return None
        try:
            records = None
            reader = getattr(self._media_manager, "_history_records", None)
            if callable(reader):
                records = reader()
            if records is None:
                records = self._media_manager.get_history(limit=5000)
            for record in records or []:
                if str(record.get("path") or "") == path:
                    return dict(record)
        except Exception:
            return None
        return None

    def _resume_position_ms(
        self, item: dict[str, Any], _record: Any = ...
    ) -> int | None:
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
        record = self._history_record_for(path) if _record is ... else _record
        if record is None:
            return None
        # Fase 1: Detener expreso persistido en el propio historial
        # (sobrevive al reinicio de la app, no solo a la sesión).
        try:
            if record.get("restart"):
                return None
        except Exception:
            pass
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

    def _known_duration_ms(
        self, item: dict[str, Any], _record: Any = ...
    ) -> int | None:
        """Duración válida anterior (H1: no destruirla al reabrir)."""
        record = (
            self._history_record_for(str(item.get("path") or ""))
            if _record is ...
            else _record
        )
        if record is None:
            return None
        try:
            duration = record.get("duration_ms")
            duration_n = int(duration) if duration is not None else None
        except (TypeError, ValueError):
            return None
        return duration_n if duration_n and duration_n > 0 else None

    def _next_for_player(self, item: dict[str, Any]) -> dict[str, Any] | None:
        """Siguiente episodio / canción para el reproductor."""
        if item.get("kind") == "music":
            try:
                queue = getattr(self, "_music_queue", None) or []
                pos = int(getattr(self, "_music_queue_pos", -1) or -1)
                if not getattr(self, "_music_queue_active", False):
                    return None
                # Sincronizar posición con el item actual (por si se abrió
                # directo sin pasar por _play_music_track).
                try:
                    cur = str(item.get("path") or "")
                    for i, t in enumerate(queue):
                        if isinstance(t, dict) and str(t.get("path") or "") == cur:
                            pos = i
                            self._music_queue_pos = i
                            break
                except Exception:
                    pass
                nxt = pos + 1
                if 0 <= nxt < len(queue) and isinstance(queue[nxt], dict):
                    out = dict(queue[nxt])
                    if not out.get("poster") and out.get("cover"):
                        out["poster"] = out["cover"]
                    return out
            except Exception:
                pass
            return None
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
                restart=bool(payload.get("restart")),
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
        # Modo cine: mientras el reproductor está en pantalla NO se
        # reconstruye el historial (caro: relee el archivo, reindexa la
        # biblioteca y recrea hasta 200 tarjetas en el hilo GUI; el
        # vídeo tropezaba con el audio perfecto). El progreso ya quedó
        # persistido arriba; al volver, _hide_player recarga todo.
        try:
            _stack = getattr(self, "view_stack", None)
            _page = getattr(self, "player_page", None)
            if (
                _stack is not None
                and _page is not None
                and _stack.currentWidget() is _page
                and getattr(self, "_player_item", None) is not None
            ):
                return
        except Exception:
            pass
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
        try:
            nxt = dict(next_item) if isinstance(next_item, dict) else {}
            if nxt.get("kind") == "music" and getattr(self, "_music_queue_active", False):
                try:
                    queue = getattr(self, "_music_queue", None) or []
                    for i, t in enumerate(queue):
                        if isinstance(t, dict) and str(t.get("path") or "") == str(nxt.get("path") or ""):
                            self._music_queue_pos = i
                            break
                except Exception:
                    pass
        except Exception:
            pass
        self._play_item(dict(next_item))

    def _on_player_volume(self, value: int) -> None:
        """El usuario cambió el volumen: persistir ``media.volume``.

        Con debounce de 500 ms (el slider emite por cada paso al
        arrastrar). Nunca muestra diálogos ni toca la reproducción;
        ante fallo de escritura conserva el comportamiento en memoria.
        """
        try:
            from core.config import sanitize_player_volume

            percent = sanitize_player_volume(value)
        except Exception:
            return
        self._player_volume_pending = percent
        timer = getattr(self, "_player_volume_timer", None)
        if timer is not None:
            try:
                timer.start()
                return
            except Exception:
                pass
        self._save_player_volume_pending()

    def _save_player_volume_pending(self) -> None:
        pending = getattr(self, "_player_volume_pending", None)
        if pending is None:
            return
        self._player_volume_pending = None
        try:
            fresh, _res = update_media_preferences(volume=int(pending))
            self._notify_config_fresh(fresh)
        except Exception:
            pass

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
        """Reproduce un archivo de vídeo/audio arrastrado desde el explorador.

        Construye el item mínimo (título limpio + año + detección de
        episodio / artista-título) y lo cede a :meth:`_play_item`, que ya
        gestiona el reproductor integrado, el historial y el cambio de vista.
        Devuelve ``True`` si se inició la reproducción. Nunca lanza.
        """
        try:
            from ui.player_widget import build_dropped_item, is_supported_media_path
        except Exception:
            build_dropped_item = None  # type: ignore[assignment]
            is_supported_media_path = None  # type: ignore[assignment]
        try:
            if not path:
                return False
            if callable(is_supported_media_path) and not is_supported_media_path(path):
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

    def _snapshot_history_records(self, paths: Any) -> list[dict[str, Any]]:
        """Copia exacta de los registros para poder deshacer."""
        snapshot: list[dict[str, Any]] = []
        seen: set[str] = set()
        for raw in paths or []:
            path = str(raw or "")
            if not path or path in seen:
                continue
            seen.add(path)
            record = None
            try:
                record = self._history_record_for(path)
            except Exception:
                record = None
            if record is not None:
                snapshot.append(dict(record))
        return snapshot

    def _show_history_undo(self, records: list[dict[str, Any]], message: str) -> None:
        try:
            stack = getattr(self, "_home_stack", None)
            page = getattr(stack, "history_page", None) if stack is not None else None
            if page is not None and hasattr(page, "show_undo"):
                page.show_undo([dict(r) for r in records], str(message))
                return
        except Exception:
            pass
        try:
            self.show_toast(str(message))
        except Exception:
            pass

    def _on_history_restart(self, item: dict[str, Any]) -> None:
        """«Reiniciar progreso»: borra el registro (con Deshacer).

        Acción explícita del usuario: la próxima reproducción de ese
        contenido empieza desde cero. Sin modal: la barra de
        Deshacer de la página permite recuperar el snapshot exacto.
        No toca ningún otro registro.
        """
        path = self._history_item_path(item)
        if not path:
            return
        snapshot = self._snapshot_history_records([path])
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
            if snapshot:
                self._show_history_undo(snapshot, "Progreso reiniciado")

    def _on_history_delete(self, records: Any) -> None:
        """«Quitar del historial»: borra registros en lote (con Deshacer)."""
        try:
            items = [dict(r) for r in (records or []) if isinstance(r, dict)]
        except Exception:
            return
        # Las tarjetas emiten registros o ítems con ``path``; forma
        # tolerante si llega un único dict.
        if isinstance(records, dict):
            items = [dict(records)]
        paths = [str(it.get("path") or "") for it in items if it.get("path")]
        if not paths:
            return
        snapshot = self._snapshot_history_records(paths)
        if not snapshot:
            snapshot = [dict(it) for it in items if it.get("path")]
        try:
            removed = int(self._media_manager.delete_history_entries(paths) or 0)
        except Exception:
            # Fallback por si un manager antiguo no tiene el lote.
            removed = 0
            for path in paths:
                try:
                    if self._media_manager.delete_history_entry(path):
                        removed += 1
                except Exception:
                    continue
        if not removed:
            return
        for path in paths:
            try:
                self._restart_paths.discard(path)
            except Exception:
                pass
        self._reload_history_views()
        message = (
            "Serie quitada del historial" if removed > 1 else "Quitado del historial"
        )
        if snapshot:
            self._show_history_undo(snapshot, message)

    def _on_history_restore(self, records: Any) -> None:
        """Deshacer: restaura el snapshot conservando fecha/progreso."""
        try:
            items = [dict(r) for r in (records or []) if isinstance(r, dict) and r.get("path")]
        except Exception:
            return
        if not items:
            return
        try:
            self._media_manager.restore_history_entries(items)
        except Exception:
            return
        for it in items:
            try:
                self._restart_paths.discard(str(it.get("path") or ""))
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
        snapshot = [dict(record)] if record is not None else []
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
        if snapshot:
            self._show_history_undo(snapshot, "Marcado como visto")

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
        # Descargadas: rellenan huecos (póster/next) sin desplazar a la
        # biblioteca: solo entran rutas y (show, temporada, episodio) nuevos.
        try:
            known_eps = {
                (
                    str(ep.get("show_key") or ""),
                    ep.get("season"),
                    ep.get("episode"),
                )
                for eps in by_show.values()
                for ep in eps
                if isinstance(ep, dict)
            }
        except Exception:
            known_eps = set()
        for item in getattr(self, "_downloads_items", None) or []:
            if not isinstance(item, dict):
                continue
            path = str(item.get("path") or "")
            if path and path not in by_path:
                by_path[path] = item
            if item.get("kind") == "series":
                try:
                    key = (
                        str(item.get("show_key") or ""),
                        item.get("season"),
                        item.get("episode"),
                    )
                except Exception:
                    continue
                if key not in known_eps:
                    known_eps.add(key)
                    show_key = str(item.get("show_key") or "")
                    if show_key:
                        by_show.setdefault(show_key, []).append(item)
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
        try:
            _exists = bool(record.get("path")) and Path(str(record.get("path"))).is_file()
        except Exception:
            _exists = False
        display: dict[str, Any] = {
            "item": record,
            "title": title,
            "kind": kind,
            "year": record.get("year"),
            "date_text": format_history_date(record.get("watched_at")),
            "file_exists": _exists,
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
        # Rediseño: se cargan las entradas conservadas (tope de disco
        # 5000) y la vista pagina 50 a la vez; ya no se recorta en
        # silencio a ``history_limit`` (ese ajuste queda como
        # compatibilidad de Ajustes). Una sola renderización: la
        # página visible del stack; la lista legacy oculta solo se
        # alimenta si el stack no está listo (fallback pre-Fase 1).
        try:
            history = self._media_manager.get_history(limit=5000)
        except Exception:
            history = []
        self._rebuild_history_library_index()
        displays = [self._history_display(record) for record in history]
        try:
            entries = build_history_entries(displays)
        except Exception:
            entries = []
        self._history_entries = entries
        rendered = False
        try:
            stack = getattr(self, "_home_stack", None)
            page = getattr(stack, "history_page", None) if stack is not None else None
            if page is not None:
                if hasattr(page, "set_entries"):
                    page.set_entries(entries)
                else:
                    page.set_items(displays)
                rendered = True
        except (RuntimeError, AttributeError):
            rendered = False
        if not rendered:
            try:
                self.history_list.set_items(displays)
            except Exception:
                pass
        # El Home ya no consume el historial (sin "Vistos recientemente"):
        # solo re-renderiza sus filas (biblioteca + Novedades).
        # Con vídeo abierto se omite ese re-render: es el tramo más caro
        # (reenumera la biblioteca y toca Novedades) y la página del
        # reproductor ni lo muestra. Al volver (_hide_player) se recarga
        # de todos modos porque ya estamos en la biblioteca.
        try:
            stack = getattr(self, "view_stack", None)
            page = getattr(self, "player_page", None)
            playing_page = (
                stack is not None
                and page is not None
                and stack.currentWidget() is page
                and getattr(self, "_player_item", None) is not None
            )
        except Exception:
            playing_page = False
        if playing_page:
            return
        try:
            self._refresh_home()
        except Exception:
            pass

    def _clear_history(self, scope: Any = "all") -> None:
        """Limpiar por ámbitos desde el menú ⋯ de Historial (con Deshacer).

        ``scope="seen"`` borra solo los registros en estado «vista»
        (>=95 % con duración real); cualquier otro valor borra todo.
        El botón legacy de la pestaña oculta pasa ``checked`` (bool)
        como argumento: se trata como «all», comportamiento anterior.
        """
        try:
            all_records = list(self._media_manager.get_history(limit=5000) or [])
        except Exception:
            all_records = []
        if str(scope or "") == "seen":
            selected = [
                r
                for r in all_records
                if movie_progress(
                    r.get("progress_ms"), r.get("duration_ms"), r.get("watched_at")
                ).get("state")
                == "vista"
            ]
            title = "Limpiar vistos"
            noun = "entradas ya vistas"
        else:
            selected = list(all_records)
            title = "Limpiar historial"
            noun = "todo el historial de visionado"
        if not selected:
            try:
                self.show_toast("No hay nada que limpiar.")
            except Exception:
                pass
            return
        count = len(selected)
        try:
            answer = QMessageBox.question(
                self,
                title,
                f"¿Borrar {count} {'entrada' if count == 1 else 'entradas'} "
                f"({noun})?\nPodrás deshacerlo durante unos segundos.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        except (RuntimeError, AttributeError, TypeError):
            pass
        snapshot = [dict(r) for r in selected]
        paths = [str(r.get("path") or "") for r in selected if r.get("path")]
        try:
            if str(scope or "") == "seen":
                removed = int(self._media_manager.delete_history_entries(paths) or 0)
            else:
                removed = int(self._media_manager.clear_history() or 0)
        except Exception:
            return
        if not removed:
            return
        for path in paths:
            try:
                self._restart_paths.discard(path)
            except Exception:
                pass
        self._load_history()
        try:
            self._refresh_home()
        except Exception:
            pass
        self._show_history_undo(snapshot, "Historial borrado")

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

        try:
            from core.config import sanitize_download_folders

            download_folders = sanitize_download_folders(
                media_config.get("download_folders", [])
            )
        except Exception:
            download_folders = []

        if not movies_folder and not series_folder and not download_folders:
            return

        # Count current items in grids
        movies_count = len(self.movies_grid._all_items)
        series_count = len(self.series_grid._all_items)
        downloads_count = len(getattr(self, "_downloads_items", None) or [])

        dialog = PosterDownloadDialog(
            self,
            movies_count=movies_count,
            series_count=series_count,
            downloads_count=downloads_count,
        )
        if not dialog.exec():
            return

        selections = dialog.selections()
        if not selections["movies"] and not selections["series"] and not selections.get("downloads"):
            QMessageBox.warning(self, "Descarga de portadas", "Selecciona al menos una categoría (Películas, Series o Descargadas).")
            return

        folders = []
        kinds = []
        exclude: list[bool] = []
        if selections["movies"] and movies_folder:
            folders.append(Path(movies_folder))
            kinds.append("movie")
            exclude.append(False)
        if selections["series"] and series_folder:
            folders.append(Path(series_folder))
            kinds.append("series")
            exclude.append(False)
        # Descargadas: autodetección peli/episodio (kind=None) y filtro
        # anti-juegos/samples (exclude=True).
        download_roots: list[str] = []
        if selections.get("downloads"):
            for folder in download_folders:
                try:
                    path = Path(str(folder)).expanduser()
                except Exception:
                    continue
                folders.append(path)
                kinds.append(None)
                exclude.append(True)
                try:
                    download_roots.append(os.path.realpath(str(path)))
                except Exception:
                    pass
        self._poster_download_roots = download_roots
        self._poster_scopes = {
            "movies": bool(selections["movies"] and movies_folder),
            "series": bool(selections["series"] and series_folder),
            "downloads": bool(selections.get("downloads") and download_roots),
        }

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
            exclude=exclude,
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

    def _is_poster_download_path(self, path: Any) -> bool:
        """True si ``path`` está bajo las carpetas de descarga del lote actual."""
        try:
            roots = list(getattr(self, "_poster_download_roots", None) or [])
        except Exception:
            return False
        if not roots or not path:
            return False
        try:
            real = os.path.realpath(str(path))
        except Exception:
            return False
        for root in roots:
            try:
                if real == root or real.startswith(root + os.sep):
                    return True
            except Exception:
                continue
        return False

    def _on_poster_progress(self, current: int, total: int, title: str) -> None:
        # Progreso en la TopBar junto al conteo, sin barra azul externa.
        self._set_scan_spinning(True, tip=f"Descargando {current} de {total}")
        short = f"{title[:40]}{'…' if len(title) > 40 else ''}"
        self.scan_label.setText(f"Descargando {current}/{total} · {short}")
        self.scan_label.setToolTip(title)

    def _on_poster_completed(self, payload: object) -> None:
        if self._is_closing():
            return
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
                try:
                    downloads_total = len(getattr(self, "_downloads_items", None) or [])
                except Exception:
                    downloads_total = 0
                text = self._scan_summary_text(movies, series)
                if downloads_total:
                    text += f" · {downloads_total} descargada{'s' if downloads_total != 1 else ''}"
                self.scan_label.setText(text)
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

        # El lote puede incluir Descargadas: repartir por ruta para no
        # mezclarlas con la biblioteca.
        lib_movies: list[dict[str, Any]] = []
        lib_series: list[dict[str, Any]] = []
        dl_items: list[dict[str, Any]] = []
        for item in list(movies):
            if isinstance(item, dict) and self._is_poster_download_path(item.get("path")):
                item["source"] = "downloads"
                dl_items.append(item)
            else:
                lib_movies.append(item)
        for item in list(series):
            if isinstance(item, dict) and self._is_poster_download_path(item.get("path")):
                item["source"] = "downloads"
                dl_items.append(item)
            else:
                lib_series.append(item)
        movies, series = lib_movies, lib_series
        # El lote tampoco trae junk a Descargadas (juegos/samples/trailers).
        if dl_items:
            try:
                from core.downloads_service import is_excluded_download

                roots = list(getattr(self, "_poster_download_roots", None) or [])
                dl_items = [
                    item for item in dl_items
                    if not is_excluded_download(item.get("path") or "", roots)
                ]
            except Exception:
                pass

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
        ]
        if dl_items or (getattr(self, "_poster_scopes", None) or {}).get("downloads"):
            summary_parts.append(f"Descargadas: {len(dl_items)}")
        summary_parts.extend(
            [
                f"Portadas descargadas: {downloaded_count}",
                f"Ya tenían portada: {already_count}",
            ]
        )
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

        # Reload items with updated posters (series grouped per show).
        # Solo se reemplaza la categoría incluida en el lote: el resto
        # se conserva intacto (p. ej. solo Descargadas no vacía Películas).
        scopes = getattr(self, "_poster_scopes", None) or {}
        if scopes.get("movies", True):
            self.movies_grid.set_items(movies)
        if scopes.get("series", True):
            self._series_episodes = series
            self._refresh_series_grid()
        if dl_items or scopes.get("downloads"):
            by_id: dict[str, int] = {}
            try:
                current = list(getattr(self, "_downloads_items", None) or [])
            except Exception:
                current = []
            for index, existing in enumerate(current):
                try:
                    key = str(existing.get("id") or existing.get("path") or "")
                    if key:
                        by_id[key] = index
                except Exception:
                    continue
            for item in dl_items:
                if not isinstance(item, dict):
                    continue
                try:
                    key = str(item.get("id") or item.get("path") or "")
                except Exception:
                    key = ""
                if key and key in by_id:
                    current[by_id[key]] = item
                else:
                    current.append(item)
            self._downloads_items = current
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
        self._closing = True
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
        # Todos los workers largos de Ocio: cancelación cooperativa, espera
        # acotada y, si alguno sigue vivo, desprendimiento seguro. Nunca
        # terminate() ni destrucción de un QThread en marcha.
        candidates: list[Any] = []
        for attr in (
            "_scan_thread",
            "_music_thread",
            "_copy_thread",
            "_copy_series_thread",
            "_stats_loader",
            "_poster_thread",
            "_redownload_thread",
            "_novedades_thread",
        ):
            try:
                candidates.append(getattr(self, attr, None))
            except Exception:
                candidates.append(None)
        try:
            retired = getattr(self, "_retired_scan_threads", None) or []
            candidates.extend(list(retired))
        except (RuntimeError, TypeError):
            pass
        seen: set[int] = set()
        workers: list[QThread] = []
        for worker in candidates:
            if not isinstance(worker, QThread):
                continue
            ident = id(worker)
            if ident in seen:
                continue
            seen.add(ident)
            workers.append(worker)
        running_workers: list[QThread] = []
        for worker in workers:
            try:
                running = bool(worker.isRunning())
            except RuntimeError:
                running = False
            if not running:
                continue
            running_workers.append(worker)
            cancel = getattr(worker, "cancel", None)
            try:
                if callable(cancel):
                    cancel()
                else:
                    worker.requestInterruption()
            except (RuntimeError, AttributeError, TypeError):
                try:
                    worker.requestInterruption()
                except RuntimeError:
                    pass
            try:
                worker.quit()
            except RuntimeError:
                pass
        deadline = time.monotonic() + _CLEANUP_WAIT_S
        for worker in running_workers:
            try:
                if not worker.isRunning():
                    continue
            except RuntimeError:
                continue
            remaining = max(0.0, deadline - time.monotonic())
            try:
                stopped = bool(worker.wait(int(remaining * 1000)))
            except RuntimeError:
                stopped = False
            if not stopped and remaining > 0:
                try:
                    stopped = bool(worker.wait(50))
                except RuntimeError:
                    stopped = False
            if not stopped:
                _detach_running_worker(worker)
        # Soltar referencias locales a los workers ya gestionados.
        for attr in (
            "_scan_thread",
            "_music_thread",
            "_copy_thread",
            "_copy_series_thread",
            "_stats_loader",
            "_poster_thread",
            "_redownload_thread",
            "_novedades_thread",
        ):
            try:
                setattr(self, attr, None)
            except (RuntimeError, AttributeError):
                pass
        try:
            self._retired_scan_threads = []
        except (RuntimeError, AttributeError):
            pass
        try:
            for timer_name in ("_spinner_timer", "_toast_timer", "_search_debounce"):
                timer = getattr(self, timer_name, None)
                if timer is not None:
                    timer.stop()
        except (RuntimeError, AttributeError):
            pass
        # Fase 2B: soltar referencias transitorias locales sin invalidar
        # el store compartido (prohibido: clear_memory(),
        # invalidate_app_generations(), lock()).
        try:
            self._tmdb_client_cache = None
        except Exception:
            pass