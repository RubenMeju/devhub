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

import logging

import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

from PySide6.QtCore import Qt, QThread, QTimer, Signal
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QStackedWidget,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from core.config import (
    load_config,
    sanitize_music_ambient,
    sanitize_music_repeat,
    sanitize_music_shuffle,
)
from core.media_manager import (
    MediaManager,
    MediaScanThread,
    build_series_groups,
)
from core.poster_downloader import PosterDownloaderThread
from ui.history_card import HistoryListWidget

# PlayerWidget se importa perezoso en _ensure_player_widget
# (ui/ocio_player_bridge.py): importarlo aquí arrastraba QtMultimedia
# en cada arranque.
if TYPE_CHECKING:
    from ui.player_widget import PlayerWidget

from ui.ocio_workers import (
    _DETACHED_WORKERS,  # noqa: F401 - re-export (tests: mod._DETACHED_WORKERS)
    _detach_running_worker,
    _NovedadesFetchThread,
    _SinglePosterThread,
)
from ui.ocio_widgets import LibraryGridWidget
from ui.ocio_history import OcioHistoryMixin
from ui.ocio_music import OcioMusicMixin
from ui.ocio_pip import OcioPipMixin
from ui.ocio_player_bridge import OcioPlayerBridgeMixin
from ui.ocio_posters import OcioPostersMixin
from ui.ocio_scan import OcioScanMixin
from ui.ocio_send import OcioSendMixin
from ui.theme import (
    ACCENT,
    BORDER,
    OCIO_BG,
    OCIO_HOME_QSS,
    SURFACE,
    SURFACE_ALT,
    TEXT,
    TEXT_MUTED,
)


# Espera máxima a workers propios en cleanup() (ver _DETACHED_WORKERS
# y _detach_running_worker en ui.ocio_workers).
logger = logging.getLogger(__name__)

_CLEANUP_WAIT_S = 2.5


class OcioTab(
    QWidget,
    OcioScanMixin,
    OcioMusicMixin,
    OcioPostersMixin,
    OcioSendMixin,
    OcioHistoryMixin,
    OcioPlayerBridgeMixin,
    OcioPipMixin,
):
    """Main Ocio tab: TopBar + persistent stack (Inicio/biblioteca/Historial).

    Visible navigation is ``OcioTopBar`` + ``OcioStack`` (Inicio |
    Películas | Series | Música | Historial | Estadísticas + global
    search). The library/history widgets are kept as hidden data
    stores (scan/poster/history code writes through them); they are
    parented but never shown.
    """

    _toast: Any
    _toast_timer: Any

    # (activo, texto de estado): la ventana principal lo usa para
    # señalizar el escaneo en la pestaña Ocio sin visitarla.
    scan_state_changed = Signal(bool, str)
    # Estado musical para la mini-barra global (payload dict; vacío =
    # sin música activa). Lo consume MainWindow; nunca lanza al emitir.
    music_playback_changed = Signal(dict)
    # Cambios estructurales de la cola (encolar/saltar/quitar/limpiar/
    # cambio de tema): (copia de pistas, posición). Lo consume el modo
    # compacto estilo Winamp de MainWindow para pintar su lista.
    music_queue_changed = Signal(list, int)
    # «Volver» desde la miniatura PiP de vídeo: MainWindow muestra la
    # ventana principal (al hacerlo sale del modo PiP).
    pip_restore_requested = Signal()

    def __init__(
        self,
        config: dict[str, Any] | None = None,
        parent: QWidget | None = None,
        tmdb_store: Any | None = None,
        worker_registry: Any | None = None,
        on_config_fresh: Callable[[dict[str, Any]], None] | None = None,
        scrobble_store: Any | None = None,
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
        # Token de ListenBrainz para scrobbling (mismo patrón TMDB).
        self._scrobble_store = scrobble_store
        self._scrobbler = None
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
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_tab.py:<módulo> fallo ignorado: %r", exc)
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
        self._music_collections: list[dict[str, Any]] = []
        self._music_thread = None
        self._music_queue: list[dict[str, Any]] = []
        self._music_queue_pos: int = -1
        self._music_queue_active: bool = False
        # Modos de la cola musical (repeat/shuffle): se restauran desde
        # media.music_repeat / media.music_shuffle y se persisten al
        # cambiarlos desde los controles musicales (mini-barra/Now Playing).
        _media_cfg = self.config.get("media")
        _media_cfg = _media_cfg if isinstance(_media_cfg, dict) else {}
        try:
            self._music_repeat: str = sanitize_music_repeat(_media_cfg.get("music_repeat"))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_tab.py:__init__ fallo ignorado: %r", exc)
            self._music_repeat = "off"
        try:
            self._music_shuffle: bool = sanitize_music_shuffle(_media_cfg.get("music_shuffle"))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_tab.py:__init__ fallo ignorado: %r", exc)
            self._music_shuffle = False
        try:
            self._music_ambient: bool = sanitize_music_ambient(_media_cfg.get("music_ambient"))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_tab.py:__init__ fallo ignorado: %r", exc)
            self._music_ambient = True
        # Permutación de índices cuando shuffle está activo (None = se
        # reconstruye perezosamente al validar contra la cola actual).
        self._music_shuffle_order: list[int] | None = None
        # Posición desacoplada: la pista que suena fue eliminada de la
        # cola a mitad de reproducción; al terminar debe sonar la
        # sucesora que ocupó su hueco (ver _music_queue_remove).
        self._music_detached_pos: int | None = None
        # Caché de existencia en disco (TTL 30 s) para no hacer stat()
        # por pista en el hilo GUI al filtrar artistas/álbumes.
        self._music_exists_cache: dict[str, tuple[float, bool]] = {}
        # Pila de índices reproducidos (orden real) para «anterior».
        self._music_play_history: list[int] = []
        self._home_novedades: list[dict[str, Any]] = []
        self._novedades_thread: _NovedadesFetchThread | None = None
        # H6: rutas detenidas expresamente (Detener = reiniciar): la
        # siguiente reproducción empieza desde cero (solo en memoria).
        self._restart_paths: set[str] = set()
        # H5: último refresco visual del historial (el guardado persiste
        # siempre; la reconstrucción de tarjetas se limita en el tiempo).
        self._history_ui_last_ms: float | None = None
        # ✕ de la PiP de vídeo: no reaparece hasta volver a mostrar la ventana.
        self._pip_suppressed = False

        self._build_ui()
        self._restore_folders()
        # Biblioteca musical desde caché persistida: instantánea al
        # abrir; el escaneo de la carpeta es solo manual (página Música).
        try:
            self.load_cached_music()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: sin caché si falla
            logger.debug("ui/ocio_tab.py:__init__ caché musical fallo ignorado: %r", exc)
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

    def set_scrobble_store(self, store: Any | None) -> None:
        """Retiene el store de ListenBrainz (o None) para el scrobbler."""
        self._scrobble_store = store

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
        try:
            if isinstance(fresh, dict):
                self.config = fresh
            sync_folders = getattr(self, "_sync_player_library_folders", None)
            if callable(sync_folders):
                sync_folders(fresh)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_tab.py:_notify_config_fresh sync fallo ignorado: %r", exc)
        cb = getattr(self, "_on_config_fresh", None)
        if cb is None:
            return
        try:
            cb(fresh)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_tab.py:_notify_config_fresh fallo ignorado: %r", exc)

    def _sync_player_library_folders(self, fresh: dict[str, Any] | None = None) -> None:
        """Actualiza en caliente las carpetas que conoce el reproductor."""
        try:
            cfg = fresh if isinstance(fresh, dict) else getattr(self, "config", {})
            media = cfg.get("media") if isinstance(cfg, dict) else None
            if not isinstance(media, dict):
                media = {}
            player = getattr(self, "_player_widget", None)
            setter = getattr(player, "set_library_folders", None)
            if callable(setter):
                setter(
                    movies_folder=str(media.get("movies_folder") or ""),
                    series_folder=str(media.get("series_folder") or ""),
                )
        except Exception as exc:  # noqa: BLE001 - cosmético
            logger.debug("ui/ocio_tab.py:_sync_player_library_folders fallo ignorado: %r", exc)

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
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_tab.py:on_vault_state_changed fallo ignorado: %r", exc)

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
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_tab.py:on_tmdb_key_state_changed fallo ignorado: %r", exc)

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
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_tab.py:refresh_tmdb_state fallo ignorado: %r", exc)
                try:
                    locked = not bool(store.is_available)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/ocio_tab.py:refresh_tmdb_state fallo ignorado: %r", exc)
                    locked = True
                available = False
        self._tmdb_online_available = available
        if available:
            status_text = "● TMDB online"
            tip = "Funciones online disponibles (TMDB). Busca en TMDB las portadas que falten."
        elif locked:
            status_text = "○ TMDB local · bóveda bloqueada"
            tip = (
                "Bóveda bloqueada: desbloquéala en Bóveda para usar TMDB. "
                "Ocio funciona en modo local."
            )
        else:
            status_text = "○ TMDB local · sin clave"
            tip = "Sin clave TMDB en la bóveda: configúrala en Bóveda. Ocio funciona en modo local."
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
        self._build_status_header_widgets()
        # Los Ajustes globales viven en la barra de título (botón ⚙ siempre
        # visible) y en Ctrl+,; Ocio no duplica el botón. El banner
        # contextual de abajo aparece solo si no hay carpetas configuradas.

        self._build_legacy_controls(outer)
        self._build_progress_row(outer)
        self._build_library_page(outer)
        self._build_player_page()

        # Load initial history
        self._load_history()
        # Fase 1 fundación: atajos locales + última sección persistida.
        try:
            self._search_return_to = "home"
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_tab.py:_build_ui fallo ignorado: %r", exc)
        try:
            self._install_ocio_shortcuts()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_tab.py:_build_ui fallo ignorado: %r", exc)
        try:
            self._restore_ocio_section()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_tab.py:_build_ui fallo ignorado: %r", exc)

    def _build_status_header_widgets(self) -> None:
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
        self._scan_spinner.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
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
        self.scan_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.scan_label.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 11px;")

    def _build_legacy_controls(self, outer) -> None:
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
        self.btn_scan.setToolTip(
            "Escanea películas, series y descargas. La música se busca "
            "desde la página Música («Buscar música nueva»)."
        )
        self.btn_scan.clicked.connect(self._start_scan)
        self.btn_scan.setVisible(False)

        self.btn_posters = QPushButton("🖼️ Descargar portadas")
        self.btn_posters.setToolTip("Descarga portadas de películas, series, descargadas y música")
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

    def _build_progress_row(self, outer) -> None:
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
        self.progress_label.setAlignment(
            Qt.AlignmentFlag.AlignCenter | Qt.AlignmentFlag.AlignVCenter
        )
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

    def _build_library_page(self, outer) -> None:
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

        # Almacenes de datos (rejillas + historial): widgets reales
        # parentados pero nunca mostrados; la navegacion visible es
        # la del stack del Home. Sin contenedor de pestanas legacy.
        self._build_library_data_stores()
        self._build_home_stack(library_page_layout)
        self.view_stack.addWidget(self.library_page)

    def _build_library_data_stores(self) -> None:
        # ---- Biblioteca (almacen oculto) ----
        self.library_widget = QWidget(self.library_page)
        self.library_widget.setVisible(False)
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

        self.movies_grid = LibraryGridWidget(
            kind_filter="movie", image_service=getattr(self, "_image_service", None)
        )
        self.movies_grid.card_double_clicked.connect(self._on_card_double_clicked)
        self.movies_grid.clicked.connect(self._on_card_clicked)
        self.library_tabs.addTab(self.movies_grid, "Películas")

        self.series_grid = LibraryGridWidget(
            kind_filter="series", image_service=getattr(self, "_image_service", None)
        )
        self.series_grid.card_double_clicked.connect(self._on_card_double_clicked)
        self.series_grid.clicked.connect(self._on_card_clicked)
        self.library_tabs.addTab(self.series_grid, "Series")

        # Sin rejilla legacy de música (F2): la biblioteca musical
        # vive solo en MusicPage (stack de Ocio).

        # ---- Historial (almacen oculto) ----
        # Compact horizontal cards (poster, state, progress, next episode).
        self.history_widget = QWidget(self.library_page)
        self.history_widget.setVisible(False)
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
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_tab.py:_build_library_data_stores fallo ignorado: %r", exc)
        history_layout.addWidget(self.history_list, 1)

        history_toolbar = QHBoxLayout()
        history_toolbar.setSpacing(8)
        self.btn_clear_history = QPushButton("Limpiar historial")
        self.btn_clear_history.setObjectName("dangerButton")
        self.btn_clear_history.clicked.connect(self._clear_history)
        history_toolbar.addWidget(self.btn_clear_history)
        history_toolbar.addStretch(1)
        history_layout.addLayout(history_toolbar)

    def _build_home_stack(self, library_page_layout) -> None:
        # Fase 1 (Home cinematográfico): la interfaz visible es la
        # barra superior interna + el stack persistente de vistas.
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
                    self.scan_label.setSizePolicy(_SP.Policy.Expanding, _SP.Policy.Preferred)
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
                # Página Música dedicada: intenciones directas (sin modales).
                self._home_stack.music_play_track_requested.connect(self._on_music_dialog_play)
                self._home_stack.music_play_album_requested.connect(self._on_music_folder_play)
                self._home_stack.music_play_artist_requested.connect(self._on_music_artist_play)
                self._home_stack.music_enqueue_requested.connect(self._on_music_enqueue)
                self._home_stack.scan_music_requested.connect(
                    lambda _=False: self.start_music_scan()
                )
                # Gestión de playlists desde su página (renombrar/borrar):
                # señales directas de la página (no pasan por el stack).
                try:
                    _mpage = self._home_stack.music_page
                    _mpage.playlist_rename_requested.connect(self._on_music_playlist_rename)
                    _mpage.playlist_delete_requested.connect(self._on_music_playlist_delete)
                except (RuntimeError, AttributeError):
                    pass
            except (RuntimeError, AttributeError):
                pass
            try:
                self.scan_state_changed.connect(self._on_scan_state_music)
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
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_tab.py:_build_home_stack fallo ignorado: %r", exc)
                self._toast = None
                self._toast_timer = None
            self._search_debounce = QTimer(self)
            self._search_debounce.setSingleShot(True)
            self._search_debounce.setInterval(250)
            self._search_debounce.timeout.connect(self._apply_home_search)
            self._home_ready = True
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_tab.py:_build_home_stack fallo ignorado: %r", exc)
            self._home_ready = False

    def _build_player_page(self) -> None:
        # ---- Vista 2: Reproductor integrado ----
        self.player_page = QWidget()
        self.player_page.setObjectName("ocioPlayerPage")
        self.player_page.setStyleSheet(f"QWidget#ocioPlayerPage {{ background-color: {OCIO_BG}; }}")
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
        # Transporte musical Now Playing (variante "transport"): se
        # crea SIEMPRE (barato) y se inserta el PlayerWidget ANTES que
        # él en _ensure_player_widget (queda abajo del todo). Solo se
        # muestra con música activa (lo gobierna _music_push_state).
        self._music_transport = None
        try:
            from ui.music_mini_player import MusicMiniPlayer, wire_music_intents

            transport = MusicMiniPlayer(self.player_page, variant="transport")
            wire_music_intents(
                transport,
                # Protocolo único del controlador (tabla explícita).
                # Sin botones de modo: al compacto solo se entra con
                # «—» de la barra de título de la app.
                lambda name, *a: self._music_ctrl().dispatch_intent(name, *a),
            )
            player_page_layout.addWidget(transport)
            self._music_transport = transport
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_tab.py:_build_player_page fallo ignorado: %r", exc)
            self._music_transport = None
        self.view_stack.addWidget(self.player_page)
        self.view_stack.setCurrentWidget(self.library_page)
        # Arrastrar una película a Ocio (biblioteca o reproductor) la
        # reproduce de inmediato en el reproductor integrado.
        try:
            self.setAcceptDrops(True)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_tab.py:_build_player_page fallo ignorado: %r", exc)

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
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_tab.py:showEvent fallo ignorado: %r", exc)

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
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_tab.py:_show_history_view fallo ignorado: %r", exc)
        if str(intent or "") == "continue":
            try:
                page = getattr(stack, "history_page", None) if stack is not None else None
                if page is not None and hasattr(page, "set_state_filter"):
                    page.set_state_filter("continue")
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_tab.py:_show_history_view fallo ignorado: %r", exc)

    def _persist_ocio_section(self, section: str) -> None:
        """Guarda la última sección visible de Ocio (QSettings, best-effort)."""
        try:
            from PySide6.QtCore import QSettings

            QSettings("DevHub", "DevHub").setValue("ocio/last_section", section)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_tab.py:_persist_ocio_section fallo ignorado: %r", exc)

    def _restore_ocio_section(self) -> None:
        """Restaura la última sección tras construir la UI (sin red)."""
        try:
            from PySide6.QtCore import QSettings

            section = str(
                QSettings("DevHub", "DevHub").value("ocio/last_section", "home") or "home"
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_tab.py:_restore_ocio_section fallo ignorado: %r", exc)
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
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_tab.py:_restore_ocio_section fallo ignorado: %r", exc)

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
            # Transporte musical global de Ocio (solo actúa con música):
            # Ctrl+Alt+Espacio play/pausa, ← anterior, → siguiente.
            for seq, act in (
                ("Ctrl+Alt+Space", "toggle"),
                ("Ctrl+Alt+Left", "prev"),
                ("Ctrl+Alt+Right", "next"),
            ):
                try:
                    mus_sc = _QShortcut(seq, self)
                    mus_sc.setContext(_Qt.ShortcutContext.WidgetWithChildrenShortcut)
                    mus_sc.activated.connect(lambda _a=act: self._music_shortcut(_a))
                    self._ocio_shortcuts.append(mus_sc)
                except (RuntimeError, TypeError, AttributeError):
                    continue
            self._ocio_shortcuts_installed = True
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_tab.py:_install_ocio_shortcuts fallo ignorado: %r", exc)

    def _on_ocio_search_shortcut(self) -> None:
        """Foco al buscador salvo que ya se esté escribiendo en un editor."""
        try:
            from PySide6.QtWidgets import QApplication as _QApp

            from ui.shortcuts import is_text_edit_focused

            if is_text_edit_focused(_QApp.focusWidget()):
                return
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_tab.py:_on_ocio_search_shortcut fallo ignorado: %r", exc)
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
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_tab.py:_show_stats_view fallo ignorado: %r", exc)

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
            loader = StatsLoader(getattr(self, "_media_manager", None), parent=self)
            if not self._track_worker(loader):
                try:
                    loader.setParent(None)
                    loader.deleteLater()
                except RuntimeError:
                    pass
                return
            token = int(getattr(self, "_stats_token", 0) or 0) + 1
            self._stats_token = token
            loader.stats_ready.connect(lambda data, _t=token: self._on_stats_ready(data, _t))
            loader.stats_failed.connect(lambda _msg, _t=token: self._on_stats_failed(_t))
            loader.finished.connect(loader.deleteLater)
            self._stats_loader = loader
            loader.start()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_tab.py:_refresh_stats fallo ignorado: %r", exc)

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
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_tab.py:_on_home_search fallo ignorado: %r", exc)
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
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_tab.py:_on_search_escaped fallo ignorado: %r", exc)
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
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_tab.py:_on_search_escaped fallo ignorado: %r", exc)

    def _on_rail_more(self, row_id: str) -> None:
        """ "Ver todo" de una fila de Inicio → página completa (Fase 2)."""
        try:
            target = str(row_id or "")
        except (AttributeError, TypeError):
            return
        if target == "movies":
            self._show_movies_view()
        elif target == "series":
            self._show_series_view()
        elif target == "music":
            self._show_music_view()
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
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/ocio_tab.py:_on_stack_empty_action fallo ignorado: %r", exc)
            else:
                try:
                    # Música: solo su escaneo manual (nunca el global).
                    if page == "music":
                        self.start_music_scan()
                    else:
                        self._start_scan()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/ocio_tab.py:_on_stack_empty_action fallo ignorado: %r", exc)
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
            getattr(self, "_home_downloads", None) or getattr(self, "_downloads_items", None) or []
        )
        matches: list[dict[str, Any]] = []
        music_collections = getattr(self, "_music_collections", None) or []
        for item in (
            list(movies)
            + list(shows)
            + list(music_artists)
            + list(music_collections)
            + list(novedades)
            + list(downloads)
        ):
            try:
                hay = term in str(item.get("title", "")).lower()
                if not hay:
                    hay = term in str(item.get("artist", "")).lower()
                if not hay and item.get("kind") in (
                    "musicdir",
                    "musicartist",
                    "musiccollection",
                    "musicplaylist",
                ):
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
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_tab.py:_rebuild_home_rows fallo ignorado: %r", exc)
        if not getattr(self, "_home_ready", False):
            return
        stack = getattr(self, "_home_stack", None)
        if stack is None:
            return
        try:
            from core.row_model import build_rows

            movies = [
                m
                for m in (getattr(self.movies_grid, "_all_items", None) or [])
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
                        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                            logger.debug(
                                "ui/ocio_tab.py:_rebuild_home_rows fallo ignorado: %r", exc
                            )
                            continue
                    for ep in getattr(self, "_series_episodes", None) or []:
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
                        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                            logger.debug(
                                "ui/ocio_tab.py:_rebuild_home_rows fallo ignorado: %r", exc
                            )
                            continue
                    for d in getattr(self, "_downloads_items", None) or []:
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
                        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                            logger.debug(
                                "ui/ocio_tab.py:_rebuild_home_rows fallo ignorado: %r", exc
                            )
                            continue
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_tab.py:_rebuild_home_rows fallo ignorado: %r", exc)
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
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_tab.py:_rebuild_home_rows fallo ignorado: %r", exc)
                cached = []
            if cached:
                self._home_novedades = cached
            self._home_movies = movies
            self._home_shows = shows
            try:
                # Fuente principal: el modelo del escaneo musical
                # (la rejilla legacy se retiró en F2).
                music_artists = list(getattr(self, "_music_artists", None) or [])
                music_collections = list(getattr(self, "_music_collections", None) or [])
                if not music_artists:
                    # Compat: escaneo antiguo solo con pistas planas.
                    flat = list(getattr(self, "_music_items", None) or [])
                    if flat:
                        try:
                            from core.music_manager import build_music_library

                            lib = build_music_library(flat, root_name="Música")
                            music_artists = [dict(a) for a in (lib.get("artists") or [])]
                            if not music_collections:
                                music_collections = [
                                    dict(c) for c in (lib.get("collections") or [])
                                ]
                        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                            logger.debug(
                                "ui/ocio_tab.py:_rebuild_home_rows fallo ignorado: %r", exc
                            )
                            music_artists = []
                self._music_collections = music_collections
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_tab.py:_rebuild_home_rows fallo ignorado: %r", exc)
                music_artists = list(getattr(self, "_music_artists", None) or [])
            self._home_music = music_artists
            flat_downloads = [
                d for d in (getattr(self, "_downloads_items", None) or []) if isinstance(d, dict)
            ]
            # Descargadas: pelis sueltas + series agrupadas por show
            # (igual que la rejilla de Series de la biblioteca).
            dl_movies = [d for d in flat_downloads if d.get("kind", "movie") != "series"]
            dl_shows = build_series_groups([d for d in flat_downloads if d.get("kind") == "series"])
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
            # Externos en progreso («Abrir con»): historial a medias
            # fuera de biblioteca/descargadas, para «Continuar viendo».
            externals: list[dict[str, Any]] = []
            try:
                from core.row_model import external_continue_items

                _known_paths = [str(m.get("path") or "") for m in movies]
                _known_paths += [
                    str(ep.get("path") or "")
                    for ep in (getattr(self, "_series_episodes", None) or [])
                    if isinstance(ep, dict)
                ]
                _known_paths += [str(d.get("path") or "") for d in flat_downloads]
                externals = [
                    item
                    for item in external_continue_items(records, _known_paths)
                    if Path(str(item.get("path") or "")).is_file()
                ]
            except Exception as exc:  # noqa: BLE001 - nunca lanza: sin externos
                logger.debug("ui/ocio_tab.py:_rebuild_home_rows externos fallo ignorado: %r", exc)
                externals = []
            rows = build_rows(
                movies,
                shows,
                list(self._home_novedades),
                downloads,
                music=list(music_artists),
                externals=externals,
            )
            stack.home.set_rows(rows)
            try:
                from core.row_model import norm_title

                stack.movies_page.set_model(
                    sorted(movies, key=lambda m: (norm_title(m.get("title")), str(m.get("id"))))
                )
                stack.series_page.set_model(
                    sorted(shows, key=lambda s: (norm_title(s.get("title")), str(s.get("id"))))
                )
                # Página Música dedicada: cantantes, álbumes, canciones
                # y colecciones con su propia ordenación/búsqueda.
                try:
                    stack.music_page.set_library(
                        artists=list(getattr(self, "_home_music", None) or []),
                        albums=list(getattr(self, "_music_groups", None) or []),
                        tracks=list(getattr(self, "_music_items", None) or []),
                        collections=list(getattr(self, "_music_collections", None) or []),
                    )
                    watched_fn = getattr(self, "_watched_paths", None)
                    if callable(watched_fn):
                        stack.music_page.set_watched_paths(watched_fn())
                except AttributeError:
                    stack.music_page.set_model(list(getattr(self, "_home_music", None) or []))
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
                if (
                    bar is not None
                    and bar.current_section() == "search"
                    and bar.search_text().strip()
                ):
                    self._apply_home_search()
            except RuntimeError:
                pass
        except RuntimeError:
            pass
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_tab.py:_rebuild_home_rows fallo ignorado: %r", exc)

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
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_tab.py:_schedule_novedades_refresh fallo ignorado: %r", exc)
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
            worker = _NovedadesFetchThread(getattr(self, "_tmdb_store", None), parent=self)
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
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_tab.py:_open_settings fallo ignorado: %r", exc)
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
                dlg.tmdbKeyStateChanged.connect(self.on_tmdb_key_state_changed)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_tab.py:_open_settings fallo ignorado: %r", exc)
            dlg.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            dlg.exec()
            try:
                self._restore_folders()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_tab.py:_open_settings fallo ignorado: %r", exc)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_tab.py:_open_settings fallo ignorado: %r", exc)

    # ------------------------------------------------------------------
    # Folder handling
    # ------------------------------------------------------------------

    # Sin auto-scan aquí: el escaneo de arranque es explícito y
    # diferido (MainWindow lo programa tras mostrar la ventana vía
    # maybe_start_scan_on_startup), para no competir con la
    # construcción de la ventana ni depender del orden de __init__.

    # ------------------------------------------------------------------
    # Scanning
    # ------------------------------------------------------------------

    # ------------------------------------------------------------------
    # Música (MVP): hilo independiente en paralelo al de vídeo.
    # ------------------------------------------------------------------

    # ------------------------------------------------------------------
    # Search
    # ------------------------------------------------------------------
    def _on_search_changed(self, term: str) -> None:
        self.movies_grid.filter(term)
        self.series_grid.filter(term)
        # Música: la búsqueda vive en MusicPage (sin rejilla legacy).

    # ------------------------------------------------------------------
    # Series grouping
    # ------------------------------------------------------------------

    def _refresh_series_grid(self) -> None:
        """Rebuild the series grid: one card per show with episode counts."""
        groups = build_series_groups(self._series_episodes)
        for group in groups:
            count = group.get("episode_count", 0)
            seasons = group.get("season_count", 0)
            group["subtitle"] = f"📺 {count} episodios · {seasons} temp."
        self.series_grid.set_items(groups)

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
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_tab.py:_tmdb_context_or_none fallo ignorado: %r", exc)
            return None, "locked"
        status = resolution.status
        if status != "ok":
            return None, status
        try:
            ctx = resolve_tmdb_context(self._tmdb_store)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_tab.py:_tmdb_context_or_none fallo ignorado: %r", exc)
            return None, status
        if ctx is None:
            return None, status
        return ctx, "ok"

    # ------------------------------------------------------------------
    # Música por cantante/álbum: fichas + carpeta completa + cola.
    # ------------------------------------------------------------------

    # ------------------------------------------------------------------
    # Reproducción integrada (Fase 14)
    # ------------------------------------------------------------------

    # ------------------------------------------------------------------
    # Arrastrar y soltar: soltar una película la reproduce de inmediato.
    # ------------------------------------------------------------------

    # ------------------------------------------------------------------
    # History
    # ------------------------------------------------------------------

    # ------------------------------------------------------------------
    # Poster downloads
    # ------------------------------------------------------------------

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
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_tab.py:cleanup fallo ignorado: %r", exc)
        # Guardar el progreso y liberar el reproductor antes que los hilos.
        player = getattr(self, "_player_widget", None)
        if player is not None:
            try:
                player.shutdown()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_tab.py:cleanup fallo ignorado: %r", exc)
        # S2: aplicar y detener la cola de guardados de historial
        # (el shutdown del reproductor pudo encolar el último progreso).
        try:
            shutdown_saves = getattr(self._media_manager, "shutdown_saves", None)
            if callable(shutdown_saves):
                shutdown_saves()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_tab.py:cleanup fallo ignorado: %r", exc)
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
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_tab.py:cleanup fallo ignorado: %r", exc)
        active_series = getattr(self, "_active_series_dialog", None)
        if active_series is not None:
            try:
                active_series.close()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_tab.py:cleanup fallo ignorado: %r", exc)
        # Scrobbler (hilo daemon propio): parada limpia sin esperar
        # envíos largos; lo pendiente queda persistido en disco.
        try:
            _scrobbler = getattr(self, "_scrobbler", None)
            if _scrobbler is not None:
                _scrobbler.shutdown()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_tab.py:cleanup scrobbler fallo ignorado: %r", exc)
        # Todos los workers largos de Ocio: cancelación cooperativa, espera
        # acotada y, si alguno sigue vivo, desprendimiento seguro. Nunca
        # terminate() ni destrucción de un QThread en marcha.
        candidates: list[Any] = []
        for attr in (
            "_scan_thread",
            "_music_thread",
            "_music_build_thread",
            "_music_cache_thread",
            "_music_cover_thread",
            "_music_persist_thread",
            "_music_playlists_thread",
            "_copy_thread",
            "_copy_series_thread",
            "_move_thread",
            "_stats_loader",
            "_poster_thread",
            "_redownload_thread",
            "_novedades_thread",
            "_drop_expand_worker",
        ):
            try:
                candidates.append(getattr(self, attr, None))
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_tab.py:cleanup fallo ignorado: %r", exc)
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
            "_music_build_thread",
            "_music_cache_thread",
            "_music_cover_thread",
            "_music_persist_thread",
            "_music_playlists_thread",
            "_copy_thread",
            "_copy_series_thread",
            "_move_thread",
            "_stats_loader",
            "_poster_thread",
            "_redownload_thread",
            "_novedades_thread",
            "_drop_expand_worker",
        ):
            try:
                setattr(self, attr, None)
            except (RuntimeError, AttributeError):
                pass
        for move_attr in (
            "_move_src_path",
            "_move_prev_record",
            "_move_item_snapshot",
            "_move_meta",
        ):
            try:
                setattr(self, move_attr, None)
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
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_tab.py:cleanup fallo ignorado: %r", exc)
