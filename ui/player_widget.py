"""Reproductor multimedia integrado de DevHub (Fase 14, pestaña Ocio).

Arquitectura:
- Importación OPCIONAL de Qt Multimedia: si ``QMediaPlayer`` /
  ``QAudioOutput`` / ``QVideoWidget`` no están disponibles (distribuciones
  oficiales basadas en ``PySide6_Essentials``), el módulo sigue importándose
  sin romper DevHub y :class:`PlayerWidget` muestra un aviso con fallback.
- :class:`PlayerWidget` es el ÚNICO dueño de ``QMediaPlayer``: una sola
  reproducción activa, conexiones creadas una vez en ``__init__``, recursos
  liberados en :meth:`stop_and_save` / :meth:`shutdown`.
- La persistencia en ``media_history.json`` NO se hace aquí: el widget emite
  :attr:`save_progress` con ``{path,title,kind,progress_ms,duration_ms,
  year,subtitle}`` y es ``OcioTab`` quien llama a ``mark_watched()`` de
  forma segura (sin corromper el historial si el player falla).
- Lógica pura testeable sin Qt: :func:`format_time_ms`,
  :func:`should_throttled_save` y :const:`SAVE_INTERVAL_MS`.
"""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any

from PySide6.QtCore import QProcess, Qt, QTimer, Signal, QUrl
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ui.player_overlay import HIDE_DELAY_MS, POLL_INTERVAL_MS
from ui.player_helpers import (
    AUDIO_OUTPUT_DEFAULT,
    FS_FLASH_SUPPRESS_S,
    INHIBIT_RELEASE_GRACE_MS,
    ITEM_EXISTS_CACHE_MS,
    MANUAL_SEEK_THROTTLE_MS,
    NEXT_SUGGEST_GRACE_MS,
    POSITION_JUMP_MS,
    POSITION_UI_THROTTLE_AUDIO_MS,
    POSITION_UI_THROTTLE_MS,
    RESUME_CONFIRM_RATIO,
    RESUME_CONFIRM_TOLERANCE_MS,
    RESUME_TIMEOUT_MS,
    SKIP_MS,
    _PLAYER_KEY_ACTIONS,
    _action_style,
    build_dropped_item,
    extract_dropped_video_path,
    should_throttled_save,
)
from core.playback_state import PlaybackState, forced_transition
from core.resume_policy import (
    clamp_resume_target,
    position_confirms_resume,
    resume_tolerance_ms as _core_resume_tolerance_ms,
)
from ui.player_time import format_time_ms
from ui.theme import (
    BG,
    TEXT,
    TEXT_MUTED,
    player_icon_button_qss,
    player_play_button_qss,
)

logger = logging.getLogger(__name__)
_CHAPTERS_TIMEOUT_MS = 5000
from ui.player_fullscreen import PlayerFullscreenMixin
from ui.player_idle import PlayerIdleMixin
from ui.player_next import PlayerNextMixin
from ui.player_pip import PlayerPipMixin
from ui.player_sessions import PlayerSessionMixin
from ui.player_tracks import PlayerTracksMixin

try:  # Import opcional: las distribuciones oficiales no incluyen Multimedia.
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
    from PySide6.QtMultimediaWidgets import QVideoWidget

    HAS_MULTIMEDIA = True
except ImportError:  # pragma: no cover - depende del entorno
    QAudioOutput = None  # type: ignore[assignment,misc]
    QMediaPlayer = None  # type: ignore[assignment,misc]
    QVideoWidget = None  # type: ignore[assignment,misc]
    HAS_MULTIMEDIA = False


class PlayerWidget(
    QWidget,
    PlayerSessionMixin,
    PlayerNextMixin,
    PlayerIdleMixin,
    PlayerTracksMixin,
    PlayerFullscreenMixin,
    PlayerPipMixin,
):
    """Vista de reproducción integrada (zona de vídeo + controles).

    Señales:
    - ``back_requested``: el usuario pulsa «Volver».
    - ``save_progress(dict)``: pide a ``OcioTab`` persistir
      ``{path,title,kind,progress_ms,duration_ms,year,subtitle}``.
    - ``error_message(str)``: error comprensible para mostrar en Ocio.
    - ``next_requested(dict)``: el usuario pulsa «Reproducir siguiente».
    - ``audio_output_changed(str)``: el usuario eligió otra salida de
      audio (``"default"`` = sistema, o id de ``QAudioDevice``).
    - ``volume_changed(int)``: el usuario cambió el volumen (0-200)
      desde los controles; OcioTab lo persiste en ``media.volume``.
    """

    back_requested = Signal()
    save_progress = Signal(dict)
    error_message = Signal(str)
    next_requested = Signal(dict)
    stopped = Signal(dict)  # Detener expreso: guarda y la próxima vez reinicia
    file_dropped = Signal(str)  # Archivo de vídeo arrastrado al reproductor
    audio_output_changed = Signal(str)  # Nueva salida de audio elegida
    volume_changed = Signal(int)  # Volumen elegido por el usuario (0-200)
    move_to_library_requested = Signal()  # Mover el archivo a la biblioteca
    playback_rate_changed = Signal(float)  # Velocidad elegida (persistir en media.*)
    track_finished = Signal(dict)  # EndOfMedia (autoplay musical lo consume OcioTab)
    prev_requested = Signal()  # «Anterior» (solo música; decide OcioTab)

    # -- Doble reproductor (gapless musical) --------------------------
    # ``_player``/``_audio`` son propiedades al par ACTIVO. El gemelo
    # (``_player_twin``/``_audio_twin``) precarga el siguiente tema
    # mientras suena el actual; en el EOF musical se intercambian sin
    # recargar el backend. Los slots discriminan por emisor
    # (``_sender_is_active_player``): los eventos del libre se ignoran.
    @property
    def _player(self):  # type: ignore[no-untyped-def]
        return getattr(self, "_player_active", None)

    @_player.setter
    def _player(self, value) -> None:  # type: ignore[no-untyped-def]
        self._player_active = value

    @property
    def _audio(self):  # type: ignore[no-untyped-def]
        return getattr(self, "_audio_active", None)

    @_audio.setter
    def _audio(self, value) -> None:  # type: ignore[no-untyped-def]
        self._audio_active = value

    def _sender_is_active_player(self) -> bool:
        """True si el emisor de la señal actual es el player activo.

        Sin emisor (llamada directa, p. ej. tests) se acepta: conserva
        el comportamiento histórico de los slots.
        """
        try:
            sender = self.sender()
        except Exception:  # noqa: BLE001 - sin sender usable: aceptar
            return True
        if sender is None:
            return True
        return sender is getattr(self, "_player_active", None)

    # Foto ligera del estado para la mini-barra global (throttled como la UI).
    playback_state_changed = Signal(dict)
    # «Volver» desde la miniatura flotante (PiP): OcioTab la reenvía a
    # la ventana principal, que se muestra y sale del modo PiP.
    pip_restore_requested = Signal()
    # ✕ desde la miniatura: OcioTab oculta la PiP y suprime su reaparición
    # hasta volver a mostrar la ventana principal (sigue sonando).
    pip_close_requested = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        # Arrastrar una película al reproductor la reproduce de inmediato
        # (ver ``dragEnterEvent``/``dropEvent`` + señal ``file_dropped``).
        try:
            self.setAcceptDrops(True)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:__init__ fallo ignorado: %r", exc)
        self._item: dict[str, Any] | None = None
        self._next_item: dict[str, Any] | None = None
        self._next_source: str = ""  # proveedor: "series" | "music" | ""
        # Modo audio (Now Playing musical): carátula en vez de vídeo,
        # sin pantalla completa ni OSD de vídeo (manda la de Ocio).
        self._is_audio_mode = False
        self._cover_cache_key: tuple[str, int, float] | None = None
        self._player: Any | None = None
        self._audio: Any | None = None
        self._video: Any | None = None
        self._duration_ms = 0
        self._position_ms = 0
        self._ended = False
        self._pending_resume_ms: int | None = None
        # Restauración de posición en curso (seek sincronizado):
        # - ``_seeking_resume``: hay un resume pendiente de aplicar/confirmar.
        #   Mientras está activo NO se reproduce (el ``play()`` se difiere
        #   hasta confirmar el seek) y los ecos transitorios de posición
        #   (0, primeros ms) se ignoran: ni machacan ``_position_ms`` ni
        #   generan guardados. Así la reapertura nunca suena desde 00:00
        #   ni persiste valores transitorios.
        # - ``_resume_target_ms``: objetivo protegido que se muestra y guarda.
        # - ``_seek_issued``: el ``setPosition()`` ya se envió una sola vez.
        # - ``_media_loaded``: el backend informa de medio cargado
        #   (``LoadedMedia``/``BufferedMedia``), condición para seekear.
        self._seeking_resume = False
        self._resume_target_ms: int | None = None
        self._seek_issued = False
        self._media_loaded = False
        # Fase 1: máquina de estados consultiva (core.playback_state) y
        # último error visible/diagnóstico. Los flags históricos se
        # conservan; el estado los resume sin sustituirlos todavía.
        self._playback_state = PlaybackState.IDLE
        self._last_error_text = ""
        self._last_error_category = ""
        # H1: duración válida conocida (del historial) para no destruirla
        # mientras el backend aún no informa de la duración real.
        self._known_duration_ms: int | None = None
        # H2: parada en curso. QMediaPlayer.stop() resetea la posición a 0 y
        # las señales tardías (positionChanged/stateChanged) llegarían con
        # ese cero; el flag las ignora para no sobrescribir el progreso real.
        self._stopping = False
        self._last_save_wall_ms: float | None = None
        # Rendimiento: positionChanged llega a decenas de Hz. El valor
        # interno (_position_ms) se actualiza siempre, pero el repintado
        # (slider/labels/overlay) se limita a ~4 Hz para no robar el hilo
        # UI al decodificador (se notaba como vídeo "ralentizado" en FS
        # con audio perfecto). Monotonic en ms.
        self._last_ui_update_ms: float = 0.0
        self._last_ui_position_ms: int = 0
        # Caché de existencia del archivo: _emit_save se llama en cada
        # positionChanged y hacer Path.is_file() (stat) a 30 Hz es
        # desperdicio. Se revalida como mucho cada 30 s o al cambiar item.
        self._item_path_cache: str = ""
        self._item_exists_cache: bool = False
        self._item_exists_check_ms: float = 0.0
        # Evita re-ocultar las tarjetas del siguiente capítulo en cada
        # positionChanged cuando falta mucho para el final (eran
        # hide_card()/setVisible() repetidos decenas de veces por segundo).
        self._next_cards_hidden: bool = True
        # Sesiones de visionado (Fase A): SOLO ESCUCHA. El tracker se
        # alimenta al final de los slots ya conectados y se escribe en
        # puntos de cierre; nunca altera guardado, resume ni señales.
        # ``_session_file`` permite a los tests usar un jsonl temporal
        # (None = ruta de core/config.py).
        self._session_tracker = None
        self._session_meta: dict[str, Any] | None = None
        self._session_open = False
        self._session_file = None
        # Heartbeat de sesiones (Fase 1): checkpoint periódico para que
        # un crash/cierre abrupto no pierda todo lo visto desde el
        # último checkpoint en pausa (el progreso ya sobrevivía cada
        # 7 s, pero las Estadísticas no). Lo crea _start_session.
        self._session_heartbeat_timer = None
        # Objetivo de resume abandonado (Fase 1): si el backend no honró
        # el seek y se reproduce desde 0, los guardados protegen este
        # objetivo hasta que el usuario haga un seek manual (decisión
        # explícita), para que un cierre inmediato no sobrescriba el
        # progreso previo con ~0.
        self._abandoned_resume_ms: int | None = None
        # Autoplay del siguiente episodio (Fase 4): ON por defecto;
        # OcioTab lo sincroniza desde media.autoplay_next al abrir.
        self._autoplay_enabled = True
        # Segundos de cuenta atrás (media.autoplay_countdown_seconds):
        # 8 histórico; 0 = siguiente episodio inmediato sin cuenta.
        self._autoplay_countdown_seconds = 8
        # Tarjeta del siguiente (Fase 4): la cuenta vive en la tarjeta
        # activa; al cambiar de modo se traslada el restante (no reinicia).
        # ``_next_dismissed``: descartada en este episodio (no reaparece).
        # ``_next_no_rearm``: seek atrás durante la cuenta (no rearmar).
        self._next_card = None
        self._next_card_fs = None
        self._next_dismissed = False
        self._next_no_rearm = False
        self._is_fullscreen = False
        self._muted_before = 0.7
        # Salida de audio (auriculares/monitor/sistema): "default" sigue
        # la predeterminada del sistema; otro valor es el id de un
        # QAudioDevice concreto (persistido en media.audio_output).
        self._audio_output_pref = AUDIO_OUTPUT_DEFAULT
        # Volumen recordado (media.volume, 0-100): OcioTab lo sincroniza
        # al abrir; 70 es el valor histórico del slider.
        self._volume_percent = 70
        # Salto rápido ± (media.skip_interval_seconds): 20 s histórico.
        # OcioTab lo sincroniza al abrir; Ajustes lo aplica en caliente
        # (botones del overlay, teclado embebido y teclado FS).
        self._skip_ms = SKIP_MS
        # QMediaDevices vivo (para audioOutputsChanged): se crea en
        # _build_player; None sin Multimedia.
        self._media_devices: Any = None
        # Caché ligera de pistas para tests/regresión (el menú lee el
        # backend en cada apertura; esto solo refleja el último
        # ``tracksChanged`` sin tocar reproducción ni historial).
        self._cached_audio_entries: list[tuple[int, str]] = []
        self._cached_subs_entries: list[tuple[int, str]] = []
        self._cached_active_audio: int | None = None
        self._cached_active_subs: int | None = None
        # Pistas preferidas (media.audio_language / subtitle_preference):
        # "" / "auto" = backend; código = forzar ese idioma al cargar;
        # subs "off" = desactivados al cargar. Se aplica una vez por
        # fuente (ver PlayerTracksMixin._apply_preferred_tracks).
        self._preferred_audio_language = ""
        self._preferred_subtitle_preference = "auto"
        self._track_prefs_applied_source: str | None = None
        # Ventana dedicada de pantalla completa (opción A): se crea de
        # forma perezosa al primer uso y se reutiliza. El QMediaPlayer
        # sigue siendo único; solo conmuta su VideoOutput.
        self._fs_window = None
        # Ventana flotante PiP (minimizar/ocultar la app): perezosa como
        # la de fullscreen; el VideoOutput se mueve entre ambas/widgets.
        self._pip_window = None
        self._is_pip = False
        self._fs_overlay = None
        self._fs_title = None
        self._fs_flash = None
        self._fs_flash_suppress_until = 0.0
        self._fs_key_value = -1
        # Inhibición de bloqueo/suspensión (FS + Playing/Paused).
        # Se crea de forma perezosa para no tocar el arranque si el
        # módulo fallara; todos los usos van con try/except.
        self._idle_inhibitor = None
        # Modo de inhibición (media.idle_inhibit_mode): "fullscreen"
        # (histórico), "playing" (también embebido) o "never".
        self._idle_inhibit_mode = "fullscreen"
        # LED del ratón G203 (FS + Playing/Paused): mismo ciclo de
        # vida que la inhibición (ver core/mouse_led.py). Perezoso,
        # idempotente y silencioso; sin hardware soportado es no-op.
        self._mouse_led = None
        # Apagar el LED en FS (media.mouse_led_off_in_fullscreen): ON
        # por defecto (comportamiento histórico); OcioTab lo sincroniza
        # desde config al abrir y Ajustes lo aplica en caliente.
        self._mouse_led_off_in_fullscreen = True
        # Backoff de watchdogs (ver FS_WATCHDOG_RETRY_MS): instante
        # monotonic en ms hasta el que NO se reintenta cada mecanismo
        # tras un fallo. 0 = reintentar en el próximo sync/poll.
        self._inhibit_retry_at_ms: float = 0.0
        self._led_retry_at_ms: float = 0.0
        # Gracia anti-bloqueo: al dejar de cumplirse la condición (fin
        # de episodio, stop, cambio de fuente, salida de FS) la
        # inhibición NO se suelta al instante, sino pasados
        # INHIBIT_RELEASE_GRACE_MS. Si la sesión ya superó el
        # idle-delay, un hueco de milisegundos bastaría para que el
        # salvapantallas pidiera contraseña en plena reproducción.
        self._inhibit_grace_timer = QTimer(self)
        self._inhibit_grace_timer.setSingleShot(True)
        self._inhibit_grace_timer.setInterval(INHIBIT_RELEASE_GRACE_MS)
        try:
            self._inhibit_grace_timer.setTimerType(Qt.TimerType.CoarseTimer)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:__init__ fallo ignorado: %r", exc)
        self._inhibit_grace_timer.timeout.connect(self._release_idle_inhibit_now)
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.setInterval(HIDE_DELAY_MS)
        try:
            self._hide_timer.setTimerType(Qt.TimerType.CoarseTimer)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:__init__ fallo ignorado: %r", exc)
        self._hide_timer.timeout.connect(self._on_hide_timeout)
        # Sondeo de respaldo (B): periódico, solo muestra.
        # Activo exclusivamente en fullscreen; nunca oculta controles.
        # CoarseTimer: basta precisión de cientos de ms y despierta menos
        # al hilo UI mientras se decodifica vídeo.
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(POLL_INTERVAL_MS)
        try:
            self._poll_timer.setTimerType(Qt.TimerType.CoarseTimer)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:__init__ fallo ignorado: %r", exc)
        self._poll_timer.timeout.connect(self._on_fs_poll)
        self._fs_last_cursor_pos = None
        # Overlay embebido: los mismos botones (mismo tamaño/estilo) pero
        # como ventana OSD top-level sobre el vídeo, para que el vídeo
        # aproveche todo el alto. Sin esto, seek+controles en el layout
        # restaban ~110px al vídeo en ventana normal.
        self._emb_overlay = None
        self._emb_bar: Any = None
        self._emb_win_tracked = None
        self._emb_follow_timer = QTimer(self)
        self._emb_follow_timer.setInterval(500)
        try:
            self._emb_follow_timer.setTimerType(Qt.TimerType.CoarseTimer)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:__init__ fallo ignorado: %r", exc)
        try:
            self._emb_follow_timer.timeout.connect(self._on_emb_follow)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:__init__ fallo ignorado: %r", exc)
        # Vía única de seeks manuales (Fase 3): arrastre embebido/FS,
        # botones ±20 s, teclado en FS y flush al soltar convergen en
        # request_seek(). Estado anti-tormenta + timeout de resume.
        self._pending_manual_seek_ms: int | None = None
        self._last_sent_seek_ms: int | None = None
        # Capítulos (Fase 3): ffprobe asíncrono vía QProcess; vacíos si
        # no hay ffprobe o el archivo no tiene capítulos.
        self._chapters: list = []
        self._chapters_process = None
        self._chapters_for_path = ""
        self._chapters_timer = QTimer(self)
        self._chapters_timer.setSingleShot(True)
        self._chapters_timer.setInterval(_CHAPTERS_TIMEOUT_MS)
        self._chapters_timer.timeout.connect(self._on_chapters_timeout)
        self._resume_timer = QTimer(self)
        self._resume_timer.setSingleShot(True)
        self._resume_timer.setInterval(RESUME_TIMEOUT_MS)
        try:
            self._resume_timer.setTimerType(Qt.TimerType.CoarseTimer)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:__init__ fallo ignorado: %r", exc)
        try:
            self._resume_timer.timeout.connect(self._on_resume_timeout)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:__init__ fallo ignorado: %r", exc)
        # Sin filtros colgando: al morir el widget se retiran filtros,
        # se paran timers y se destruyen las ventanas fs/OSD.
        try:
            self.destroyed.connect(self._cleanup_fs)
            self.destroyed.connect(self._cleanup_pip)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:__init__ fallo ignorado: %r", exc)

        self._build_ui()
        if HAS_MULTIMEDIA:
            self._build_player()
        else:
            self._show_unavailable()

    # ------------------------------------------------------------------
    # UI
    # ------------------------------------------------------------------
    def _btn(self, text: str = "", tooltip: str = "") -> QPushButton:
        btn = QPushButton(text)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        if tooltip:
            btn.setToolTip(tooltip)
            # Boton solo-icono: el tooltip es su nombre accesible
            # para lectores de pantalla y navegacion por teclado.
            btn.setAccessibleName(tooltip)
        elif text:
            btn.setAccessibleName(text)
        return btn

    def _icon_btn(
        self,
        icon_name: str,
        tooltip: str,
        *,
        size_px: int = 52,
        icon_px: int = 26,
        fallback_text: str = "",
        accent: bool = False,
    ) -> QPushButton:
        """Botón solo-icono (SVG monocromo) con fallback a texto simple."""
        from ui.icons import set_button_icon

        btn = self._btn("", tooltip)
        if accent:
            btn.setStyleSheet(player_play_button_qss(size_px=size_px))
        else:
            btn.setStyleSheet(player_icon_button_qss(size_px=size_px, radius_px=size_px // 2))
        btn.setFixedSize(size_px, size_px)
        try:
            if not set_button_icon(btn, icon_name, size_px=icon_px):
                btn.setText(fallback_text or icon_name)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:<módulo> fallo ignorado: %r", exc)
            btn.setText(fallback_text or icon_name)
        return btn

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(12)

        # Cabecera: Volver (icono) + título en dos niveles. Sin colores.
        top = QHBoxLayout()
        top.setSpacing(12)
        self.btn_back = self._icon_btn(
            "back", "Volver a la biblioteca (Esc)", fallback_text="Volver"
        )
        self.btn_back.setObjectName("playerBackButton")
        self.btn_back.clicked.connect(self._on_back)
        top.addWidget(self.btn_back, 0)
        title_col = QVBoxLayout()
        title_col.setSpacing(0)
        title_col.setContentsMargins(0, 0, 0, 0)
        self.title_series = QLabel("")
        self.title_series.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
        self.title_series.setVisible(False)
        title_col.addWidget(self.title_series)
        self.title_label = QLabel("Sin reproducción")
        self.title_label.setWordWrap(True)
        self.title_label.setStyleSheet(f"color: {TEXT}; font-size: 15px; font-weight: 700;")
        title_col.addWidget(self.title_label)
        top.addLayout(title_col, 1)
        outer.addLayout(top)

        # Zona de vídeo + tarjeta inferior (Fase 4): la tarjeta es un
        # panel REAL bajo el vídeo (nada sobre QVideoWidget: en X11 el
        # vídeo nativo taparía cualquier hija). Ocupa solo lo necesario
        # (tope ~420 px) alineada a la derecha; el hueco izquierdo es el
        # fondo del reproductor, sin bloques extra.
        from ui.next_episode_card import NextEpisodeCard

        video_row = QHBoxLayout()
        video_row.setContentsMargins(0, 0, 0, 0)
        video_row.setSpacing(12)
        self.video_container = QWidget()
        self.video_container.setMinimumHeight(280)
        self.video_container.setStyleSheet("background-color: #000000;")
        video_layout = QVBoxLayout(self.video_container)
        video_layout.setContentsMargins(0, 0, 0, 0)
        if HAS_MULTIMEDIA:
            self._video = QVideoWidget()
            self._video.setStyleSheet("background-color: #000000;")
            try:
                from PySide6.QtWidgets import QSizePolicy as _SP

                self._video.setSizePolicy(_SP.Policy.Expanding, _SP.Policy.Expanding)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_widget.py:_build_ui fallo ignorado: %r", exc)
            video_layout.addWidget(self._video)
        # Carátula musical (modo audio): ocupa el hueco del vídeo y se
        # muestra solo con música; el sink de vídeo queda intacto.
        # Caja propia: carátula + metadatos (título/artista/álbum·año)
        # estilados por MUSIC_QSS (#musicNow*), en vez de foto sobre
        # negro sin contexto.
        self.audio_box = QWidget()
        self.audio_box.setObjectName("musicAudioBox")
        # Sin esto Qt no pinta el background del stylesheet (tinte ambiental).
        self.audio_box.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        _audio_layout = QVBoxLayout(self.audio_box)
        _audio_layout.setContentsMargins(12, 16, 12, 16)
        _audio_layout.setSpacing(8)
        _audio_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.cover_label = QLabel("♪")
        self.cover_label.setObjectName("musicNowCover")
        self.cover_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        # Transparente: deja ver el tinte ambiental de la caja.
        self.cover_label.setStyleSheet(
            f"background: transparent; color: {TEXT_MUTED}; font-size: 64px;"
        )
        self.cover_label.setVisible(False)
        _audio_layout.addWidget(self.cover_label)
        self.audio_title_label = QLabel("")
        self.audio_title_label.setObjectName("musicNowTitle")
        self.audio_title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.audio_title_label.setWordWrap(False)
        _audio_layout.addWidget(self.audio_title_label)
        self.audio_artist_label = QLabel("")
        self.audio_artist_label.setObjectName("musicNowArtist")
        self.audio_artist_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.audio_artist_label.setWordWrap(False)
        _audio_layout.addWidget(self.audio_artist_label)
        self.audio_album_label = QLabel("")
        self.audio_album_label.setObjectName("musicNowAlbum")
        self.audio_album_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.audio_album_label.setWordWrap(False)
        _audio_layout.addWidget(self.audio_album_label)
        try:
            from PySide6.QtWidgets import QSizePolicy as _SP2

            for _lbl in (self.audio_title_label, self.audio_artist_label, self.audio_album_label):
                _lbl.setSizePolicy(_SP2.Policy.Expanding, _SP2.Policy.Preferred)
                # Sin fondo propio: debe verse el tinte de la caja.
                _lbl.setStyleSheet("background: transparent;")
        except Exception as exc:  # noqa: BLE001 - sin política si falla
            logger.debug("ui/player_widget.py:_build_ui meta policy fallo ignorado: %r", exc)
        self.audio_box.setVisible(False)
        video_layout.addWidget(self.audio_box)
        try:
            # El contenedor es fondo negro opaco: no necesita repintar
            # el fondo bajo el vídeo nativo en cada frame (X11).
            self.video_container.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_build_ui fallo ignorado: %r", exc)
        self.fallback_label = QLabel("")
        self.fallback_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.fallback_label.setWordWrap(True)
        self.fallback_label.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 13px; padding: 24px;")
        self.fallback_label.setVisible(False)
        video_layout.addWidget(self.fallback_label)
        video_row.addWidget(self.video_container, 1)
        outer.addLayout(video_row, 1)
        self._next_card = NextEpisodeCard(parent=self)
        self._next_card.setVisible(False)
        try:
            self._next_card.play_requested.connect(self._on_next_clicked)
            self._next_card.cancel_requested.connect(self._on_next_cancel)
            self._next_card.dismissed.connect(self._on_next_dismissed)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_build_ui fallo ignorado: %r", exc)
        # La tarjeta vive en una fila propia justo encima de los
        # controles (se añade al layout tras la barra de progreso).

        # Botón de siguiente episodio (solo visible al terminar). Texto
        # simple sin emojis; conserva atributo y comportamiento.
        self.btn_next = self._btn("Reproducir siguiente episodio")
        self.btn_next.setToolTip("Reproduce el siguiente episodio identificado en la biblioteca")
        self.btn_next.setStyleSheet(_action_style())
        self.btn_next.setVisible(False)
        self.btn_next.clicked.connect(self._on_next_clicked)
        outer.addWidget(self.btn_next)

        # La fila de progreso (seek + tiempos) la construye la barra
        # compartida ControlOverlay (ver bloque de controles abajo):
        # una sola construcción para ventana normal y fullscreen.

        # Tarjeta del siguiente capítulo: fila propia abajo a la derecha.
        # Panel real (nada sobre QVideoWidget: en X11 el vídeo nativo
        # taparía cualquier hija); el hueco izquierdo es el fondo del
        # reproductor, sin bloques extra.
        outer.addWidget(self._next_card, 0, Qt.AlignmentFlag.AlignRight)

        # Pistas de audio y subtítulos: menú contextual con clic derecho
        # sobre el vídeo (se conserva) + botón dedicado en la barra.
        # ``_show_track_menu``: solo pistas reales del backend.
        self._install_track_menu(self.video_container)
        if HAS_MULTIMEDIA and getattr(self, "_video", None) is not None:
            try:
                self._install_track_menu(self._video)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_widget.py:_build_ui fallo ignorado: %r", exc)
        # Clic central embebido (play/pausa estilo Netflix): mismo
        # eventFilter que en fullscreen, instalado una sola vez.
        try:
            self._install_fs_tracking(self.video_container)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_build_ui fallo ignorado: %r", exc)
        if getattr(self, "_video", None) is not None:
            try:
                self._install_fs_tracking(self._video)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_widget.py:_build_ui fallo ignorado: %r", exc)

        # Barra inferior ÚNICA compartida con fullscreen: se crea más
        # abajo, dentro de la OSD embebida (ControlOverlay embebido).
        # (Salida de audio, tiempos, pistas, carpeta y fullscreen viven
        # en la barra compartida; ver instanciación justo debajo.)
        # Controles embebidos como OSD sobre el vídeo: la MISMA barra
        # que en fullscreen (ControlOverlay en modo embebido), flotando
        # abajo del vídeo en vez de ocupar filas del layout (así el
        # vídeo crece ~110px). Top-level porque en X11 el vídeo nativo
        # tapa a cualquier hijo/hermano.
        try:
            self._ensure_emb_overlay()
            from ui.player_overlay import ControlOverlay as _ControlOverlay

            _emb_bar = _ControlOverlay(self._emb_overlay, top_level=False, embedded=True)
            _emb_layout = self._emb_overlay.layout()
            if _emb_layout is not None:
                _emb_layout.addWidget(_emb_bar)
            self._emb_bar = _emb_bar
            # Alias históricos: el resto del widget (y los tests) siguen
            # usando self.btn_play / self.volume_slider / etc. como si
            # la barra fuera propia; todo apunta a la barra compartida.
            self.seek_slider = _emb_bar.seek_slider
            self.volume_slider = _emb_bar.volume_slider
            self.btn_play = _emb_bar.btn_play
            self.btn_back20 = _emb_bar.btn_back20
            self.btn_fwd20 = _emb_bar.btn_fwd20
            self.btn_next_inline = _emb_bar.btn_next
            self.btn_mute = _emb_bar.btn_mute
            self.btn_output = _emb_bar.btn_output
            self.btn_tracks = _emb_bar.btn_tracks
            self.btn_folder = _emb_bar.btn_folder
            self.btn_folder.setEnabled(False)
            self.btn_move_library = _emb_bar.btn_move_library
            self.btn_fullscreen = _emb_bar.btn_fullscreen
            self.time_current = _emb_bar.time_current
            self.time_total = _emb_bar.time_total
            self.time_remaining = _emb_bar.time_remaining
            self.status_label = _emb_bar.status_label
            self._connect_controls_bar(_emb_bar, embedded=True)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_build_ui fallo ignorado: %r", exc)
            # Sin barra embebida la ventana queda con vídeo + tarjeta;
            # PlayerWidget sigue siendo usable (sin controles OSD).
            self._emb_bar = None
        try:
            self._sync_emb_overlay()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_build_ui fallo ignorado: %r", exc)

        self.setStyleSheet(f"background-color: {BG};")
        # Sin QShortcut de Esc: el anterior era ApplicationShortcut y
        # secuestraba Esc en toda la app (PlayerWidget vive siempre
        # tras la primera reproducción; su handler era un no-op fuera
        # de FS pero consumía la tecla: diálogos y fichas modales
        # perdían "Esc para cerrar"). Salir de FS con Esc lo cubre la
        # propia ventana FS (FullscreenWindow.keyPressEvent →
        # exit_requested). El atributo se conserva a None por compat.
        self._esc_shortcut = None
        # Fase 1: atajos de reproducción también en modo embebido (antes
        # solo existían en la ventana FS y los tooltips prometían
        # Espacio/←/→/↑↓/M en vano). Se instalan como eventFilter de la
        # aplicación (ver eventFilter): solo se CONSUME la tecla si
        # _handle_player_key actúa de verdad (reproductor visible, sin
        # FS, sin escribir en un campo). Un QShortcut de aplicación, en
        # cambio, consume la tecla aunque el handler decline, lo que
        # rompía la navegación por teclado de otros widgets (←/→ en
        # los chips de Ocio).
        try:
            from PySide6.QtWidgets import QApplication

            _app_inst = QApplication.instance()
            if _app_inst is not None:
                _app_inst.installEventFilter(self)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_build_ui fallo ignorado: %r", exc)

    def _handle_player_key(self, action: str) -> bool:
        """Atajos embebidos del reproductor. Devuelve si actuó."""
        try:
            if self._item is None or bool(getattr(self, "_is_fullscreen", False)):
                return False
            # Teclas multimedia del sistema: solo música, sin exigir
            # visibilidad (con la música minimizada manda la mini-barra
            # global, pero el teclado del equipo debe seguir sonando).
            if action in ("media_toggle", "media_play", "media_pause", "next_track", "prev_track"):
                _mitem = self._item or {}
                if str(_mitem.get("kind") or "") != "music":
                    return False
                if action == "prev_track":
                    self._on_prev_clicked()
                    return True
                if action == "next_track":
                    # Sin siguiente precomputado también se delega: la
                    # cola viva (repeat-all, encolados) puede tener uno.
                    self._on_next_clicked()
                    return True
                try:
                    from PySide6.QtMultimedia import QMediaPlayer as _P

                    _playing = (
                        self._player is not None
                        and self._player.playbackState() == _P.PlaybackState.PlayingState
                    )
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_widget.py:_handle_player_key fallo ignorado: %r", exc)
                    _playing = False
                if action == "media_play" and _playing:
                    return True
                if action == "media_pause" and not _playing:
                    return True
                self.toggle_play()
                return True
            # Detener (tecla multimedia Stop): vale para vídeo y música
            # y sin exigir visibilidad, como el resto de multimedia.
            if action == "stop":
                self.stop()
                return True
            try:
                if not self.isVisible():
                    return False
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_widget.py:_handle_player_key fallo ignorado: %r", exc)
                return False
            try:
                from PySide6.QtWidgets import QApplication

                from ui.shortcuts import is_text_edit_focused

                if is_text_edit_focused(QApplication.focusWidget()):
                    return False
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_widget.py:_handle_player_key fallo ignorado: %r", exc)
            if action == "play_toggle":
                self.toggle_play()
            elif action == "seek_back":
                self.seek_by(-int(getattr(self, "_skip_ms", SKIP_MS)))
            elif action == "seek_fwd":
                self.seek_by(int(getattr(self, "_skip_ms", SKIP_MS)))
            elif action == "vol_up":
                self.volume_slider.setValue(max(0, min(200, int(self.volume_slider.value()) + 5)))
            elif action == "vol_down":
                self.volume_slider.setValue(max(0, min(200, int(self.volume_slider.value()) - 5)))
            elif action == "mute":
                self.toggle_mute()
            elif action == "rate_down":
                self._cycle_playback_rate(-1)
            elif action == "rate_up":
                self._cycle_playback_rate(1)
            elif action == "help":
                try:
                    from ui.shortcuts_help_dialog import show_shortcuts_help

                    show_shortcuts_help(self.window())
                except Exception as exc:  # noqa: BLE001 - nunca lanza: sin ayuda
                    logger.debug(
                        "ui/player_widget.py:_handle_player_key help fallo ignorado: %r", exc
                    )
            elif action == "fullscreen":
                self.toggle_fullscreen()
            else:
                return False
            return True
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_handle_player_key fallo ignorado: %r", exc)
            return False

    def _build_player(self) -> None:
        """Crea QMediaPlayer + QAudioOutput con conexiones únicas."""
        if not HAS_MULTIMEDIA or QMediaPlayer is None:
            return
        self._player = QMediaPlayer(self)
        self._audio = QAudioOutput(self)
        try:
            _vol = getattr(self, "_volume_percent", 70)
            self._audio.setVolume(max(0.0, min(1.0, int(_vol) / 100.0)))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_build_player fallo ignorado: %r", exc)
        try:
            self._player.setAudioOutput(self._audio)
            self._player.setVideoOutput(self._video)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_build_player fallo ignorado: %r", exc)
        # Conexiones únicas (no se reconectan por item).
        try:
            self._player.positionChanged.connect(self._on_position_changed)
            self._player.durationChanged.connect(self._on_duration_changed)
            self._player.playbackStateChanged.connect(self._on_state_changed)
            self._player.mediaStatusChanged.connect(self._on_media_status)
            self._player.errorOccurred.connect(self._on_player_error)
            # Pistas disponibles (Fase 3): el backend avisa al cargar.
            tracks_changed = getattr(self._player, "tracksChanged", None)
            if tracks_changed is not None:
                tracks_changed.connect(self._on_tracks_changed)
        except Exception:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.warning("player: no se pudieron conectar las señales del backend", exc_info=True)
        # Segundo reproductor para gapless musical: precarga el
        # siguiente tema (pausado) mientras suena el actual; en el EOF
        # se intercambian los pares activo/gemelo. Sin VideoOutput: el
        # gemelo solo se usa en modo audio. Si su creación falla, el
        # comportamiento es el histórico (un solo player).
        try:
            self._player_twin = QMediaPlayer(self)
            self._audio_twin = QAudioOutput(self)
            _vol_twin = getattr(self, "_volume_percent", 70)
            self._audio_twin.setVolume(max(0.0, min(1.0, int(_vol_twin) / 100.0)))
            self._player_twin.setAudioOutput(self._audio_twin)
            self._player_twin.positionChanged.connect(self._on_position_changed)
            self._player_twin.durationChanged.connect(self._on_duration_changed)
            self._player_twin.playbackStateChanged.connect(self._on_state_changed)
            self._player_twin.mediaStatusChanged.connect(self._on_media_status)
            self._player_twin.errorOccurred.connect(self._on_player_error)
            _tracks_twin = getattr(self._player_twin, "tracksChanged", None)
            if _tracks_twin is not None:
                _tracks_twin.connect(self._on_tracks_changed)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: sin gemelo, sin gapless
            logger.debug("ui/player_widget.py:_build_player gemelo fallo ignorado: %r", exc)
            self._player_twin = None
            self._audio_twin = None
        # Cambios de dispositivos (enchufar/desconectar auriculares):
        # seguir al sistema en modo "default" o re-elegir si el
        # dispositivo desaparece. Sin recrear nada: la reproducción sigue.
        try:
            from PySide6.QtMultimedia import QMediaDevices

            self._media_devices = QMediaDevices(self)
            self._media_devices.audioOutputsChanged.connect(self._on_audio_outputs_changed)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_build_player fallo ignorado: %r", exc)
            self._media_devices = None
        try:
            self._apply_audio_output_pref()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_build_player fallo ignorado: %r", exc)

    def _show_unavailable(self) -> None:
        self.fallback_label.setText(
            "Reproductor integrado no disponible en este paquete.\n"
            "DevHub seguirá abriendo los vídeos con tu reproductor externo habitual."
        )
        self.fallback_label.setVisible(True)
        self.btn_play.setEnabled(False)
        self.btn_back20.setEnabled(False)
        self.btn_fwd20.setEnabled(False)
        self.btn_next_inline.setEnabled(False)
        self.btn_fullscreen.setEnabled(False)
        self.btn_tracks.setEnabled(False)
        self.btn_output.setEnabled(False)
        self.seek_slider.setEnabled(False)

    def resizeEvent(self, event) -> None:  # noqa: N802 (firma Qt)
        try:
            super().resizeEvent(event)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:resizeEvent fallo ignorado: %r", exc)
        # Fase 4: ventanas pequeñas -> tarjeta compacta. Aislado.
        try:
            self._fit_next_card()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:resizeEvent fallo ignorado: %r", exc)
        # La OSD embebida es top-level: sigue la geometría del vídeo.
        try:
            self._sync_emb_overlay()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:resizeEvent fallo ignorado: %r", exc)
        try:
            self._refresh_cover_pixmap()
            self._refresh_audio_meta()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:resizeEvent fallo ignorado: %r", exc)

    def showEvent(self, event) -> None:  # noqa: N802 (firma Qt)
        try:
            super().showEvent(event)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:showEvent fallo ignorado: %r", exc)
        try:
            self._sync_emb_overlay()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:showEvent fallo ignorado: %r", exc)

    def hideEvent(self, event) -> None:  # noqa: N802 (firma Qt)
        try:
            super().hideEvent(event)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:hideEvent fallo ignorado: %r", exc)
        # Al ocultar la página (volver a biblioteca) la OSD no debe
        # quedar flotando sobre otras vistas.
        try:
            ov = getattr(self, "_emb_overlay", None)
            if ov is not None:
                ov.setVisible(False)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:hideEvent fallo ignorado: %r", exc)
        try:
            if getattr(self, "_emb_follow_timer", None) is not None:
                self._emb_follow_timer.stop()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:hideEvent fallo ignorado: %r", exc)

    def moveEvent(self, event) -> None:  # noqa: N802 (firma Qt)
        try:
            super().moveEvent(event)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:moveEvent fallo ignorado: %r", exc)
        try:
            self._sync_emb_overlay()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:moveEvent fallo ignorado: %r", exc)

    # ------------------------------------------------------------------
    # Arrastrar y soltar: soltar una película la reproduce de inmediato.
    # ------------------------------------------------------------------
    def dragEnterEvent(self, event) -> None:  # noqa: N802 (firma Qt)
        try:
            if extract_dropped_video_path(event.mimeData()) is not None:
                event.acceptProposedAction()
                return
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:dragEnterEvent fallo ignorado: %r", exc)
        try:
            super().dragEnterEvent(event)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:dragEnterEvent fallo ignorado: %r", exc)
            try:
                event.ignore()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_widget.py:dragEnterEvent fallo ignorado: %r", exc)

    def dragMoveEvent(self, event) -> None:  # noqa: N802 (firma Qt)
        try:
            if extract_dropped_video_path(event.mimeData()) is not None:
                event.acceptProposedAction()
                return
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:dragMoveEvent fallo ignorado: %r", exc)
        try:
            super().dragMoveEvent(event)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:dragMoveEvent fallo ignorado: %r", exc)
            try:
                event.ignore()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_widget.py:dragMoveEvent fallo ignorado: %r", exc)

    def dropEvent(self, event) -> None:  # noqa: N802 (firma Qt)
        path: str | None = None
        try:
            path = extract_dropped_video_path(event.mimeData())
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:dropEvent fallo ignorado: %r", exc)
            path = None
        if not path:
            try:
                event.ignore()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_widget.py:dropEvent fallo ignorado: %r", exc)
            return
        try:
            event.acceptProposedAction()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:dropEvent fallo ignorado: %r", exc)
        # Se emite siempre: OcioTab reproduce (historial, resume y cambio
        # de vista). Si el widget vive fuera de Ocio (sin antecesor con
        # ``play_external_file``), él mismo abre el archivo para que
        # empiece a sonar ya.
        try:
            self.file_dropped.emit(path)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:dropEvent fallo ignorado: %r", exc)
        try:
            ancestor = self.parentWidget()
            handled = False
            while ancestor is not None:
                if hasattr(ancestor, "play_external_file") or hasattr(
                    ancestor, "_on_external_file_dropped"
                ):
                    handled = True
                    break
                try:
                    ancestor = ancestor.parentWidget()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_widget.py:dropEvent fallo ignorado: %r", exc)
                    break
            if not handled:
                self.open_item(build_dropped_item(path))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:dropEvent fallo ignorado: %r", exc)

    # ------------------------------------------------------------------
    # Apertura / cierre
    # ------------------------------------------------------------------
    def open_item(
        self,
        item: dict[str, Any],
        resume_ms: int | None = None,
        next_item: dict[str, Any] | None = None,
        known_duration_ms: int | None = None,
        next_source: str = "",
    ) -> bool:
        """Abre ``item`` en el reproductor integrado.

        Devuelve ``False`` (sin lanzar excepciones) cuando no se puede
        reproducir dentro de DevHub: sin Multimedia, sin ruta o archivo
        inexistente. En esos casos ``OcioTab`` decide si aplica el fallback
        externo (solo sin Multimedia) o muestra el error ya emitido.

        H1: el guardado inicial usa ``resume_ms`` como posición y
        ``known_duration_ms`` (duración válida anterior) mientras el backend
        aún no informa; nunca sobrescribe el progreso previo con ceros.
        """
        # Validación ANTES de tocar nada: si no hay backend o el archivo
        # no existe, el item actual, su sesión y los títulos quedan
        # intactos (antes se cerraba la sesión anterior, se abría una
        # para un item que nunca sonaba y _feed_session acreditaba el
        # visionado del item anterior a la sesión del nuevo).
        try:
            path = str(item.get("path") or "")
        except Exception:  # noqa: BLE001 - nunca lanza: sin ruta = fallo limpio
            path = ""
        if not HAS_MULTIMEDIA or self._player is None:
            self.error_message.emit("Reproductor integrado no disponible en este paquete.")
            return False
        if not path or not Path(path).is_file():
            self.error_message.emit("El archivo ya no existe o fue eliminado de la biblioteca.")
            return False
        # Seguridad: abrir un item nuevo siempre parte de vista normal.
        # Fase A: cerrar la sesión anterior (cambio de item). Aislado:
        # idempotente, nunca altera la apertura ni lanza.
        try:
            self._close_session()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:<módulo> fallo ignorado: %r", exc)
        # Fase 4: episodio nuevo: la cuenta cancelada no reabre segmento
        # y la tarjeta descartada se olvida (aislado, al inicio).
        try:
            self._reset_next_episode()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:<módulo> fallo ignorado: %r", exc)
        try:
            self.exit_fullscreen()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:<módulo> fallo ignorado: %r", exc)
        self._ended = False
        self._stopping = False
        # Toda restauración anterior queda cancelada: el nuevo item trae
        # su propio resume (o ninguno).
        self._seeking_resume = False
        self._resume_target_ms = None
        self._seek_issued = False
        self._media_loaded = False
        self._pending_manual_seek_ms = None
        self._abandoned_resume_ms = None
        self._stop_resume_timer()
        self.btn_next.setVisible(False)
        self._next_item = dict(next_item) if next_item else None
        # Fuente del «siguiente» declarada por el proveedor de OcioTab
        # ("series" | "music" | ""): manda sobre la deducción por kind.
        self._next_source = str(next_source or "")
        self._item = dict(item)
        # Fase 4: rellenar la tarjeta con el nuevo siguiente (una vez).
        try:
            self._fill_next_cards()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:<módulo> fallo ignorado: %r", exc)
        # Fase A: nueva sesión de visionado (pura, sin tocar el guardado).
        try:
            self._start_session(dict(item))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:<módulo> fallo ignorado: %r", exc)
        self._refresh_series_buttons()
        self._apply_audio_mode()
        self._refresh_file_buttons()
        self._refresh_titles_for_item()
        # Tras fijar los títulos (que pueden re-mostrar la cabecera),
        # reaplicar el modo: en música la cabecera va oculta.
        self._apply_audio_mode()
        self._set_status_message("")
        self._duration_ms = 0
        self._position_ms = 0
        self._last_save_wall_ms = None
        self._last_ui_update_ms = 0.0
        self._last_ui_position_ms = 0
        self._next_cards_hidden = True
        self._pending_resume_ms = None
        self._known_duration_ms = None
        self._hide_resume_notice()
        try:
            self._refresh_move_library_button()
        except Exception as exc:  # noqa: BLE001 - cosmético
            logger.debug("ui/player_widget.py:open_item botón mover fallo ignorado: %r", exc)
        # Nuevo contenido: se descarta cualquier caché de pistas; el menú
        # contextualleerá las pistas reales cuando el backend las informe.
        try:
            self._reset_track_combos()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:<módulo> fallo ignorado: %r", exc)
        if known_duration_ms is not None:
            try:
                known = int(known_duration_ms)
                self._known_duration_ms = known if known > 0 else None
            except (TypeError, ValueError):
                self._known_duration_ms = None
        if resume_ms is not None:
            try:
                resume = int(resume_ms)
                self._pending_resume_ms = resume if resume > 0 else None
            except (TypeError, ValueError):
                self._pending_resume_ms = None
        # H1: partir de la posición de reanudación para que el guardado
        # inicial conserve el progreso previo en lugar de ponerlo a cero.
        if self._pending_resume_ms:
            self._position_ms = self._pending_resume_ms
            # Restauración sincronizada: cargar sin reproducir desde cero.
            # El ``play()`` se difiere hasta que el backend confirma el
            # seek (ver ``_try_apply_resume``); mientras tanto los ecos
            # transitorios se ignoran y nada se persiste.
            self._resume_target_ms = self._pending_resume_ms
            self._seeking_resume = True
            self._advance_playback_state("resume_pending")
            self.time_current.setText(format_time_ms(self._position_ms))
            self._set_status_message(f"Reanudando desde {format_time_ms(self._position_ms)}…")
            # Red de seguridad: si el backend nunca informa duración /
            # medio cargado, no quedarse clavado (ver _on_resume_timeout).
            try:
                self._stop_resume_timer()
                self._resume_timer.start()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_widget.py:<módulo> fallo ignorado: %r", exc)
        try:
            new_source = QUrl.fromLocalFile(path)
            try:
                same_source = self._player.source() == new_source
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_widget.py:<módulo> fallo ignorado: %r", exc)
                same_source = False
            if same_source:
                # Qt omite la recarga cuando la URL no cambia: sin este
                # paso no habría durationChanged ni medio cargado y la
                # restauración quedaría bloqueada (ni seek, ni play).
                try:
                    self._player.setSource(QUrl())
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_widget.py:<módulo> fallo ignorado: %r", exc)
            self._player.setSource(new_source)
            # Suprime el flash del autoplay inicial (embebido y FS).
            try:
                import time as _st

                self._fs_flash_suppress_until = _st.monotonic() + FS_FLASH_SUPPRESS_S
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_widget.py:<módulo> fallo ignorado: %r", exc)
            if self._seeking_resume:
                # El backend aún no es seekeable: intentarlo ya sería
                # prematuro; ``durationChanged`` / medio cargado lo
                # dispararán. No reproducir desde cero.
                self._try_apply_resume()
            else:
                self._advance_playback_state("load_started")
                self._player.play()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:<módulo> fallo ignorado: %r", exc)
            self.error_message.emit(f"No se pudo iniciar la reproducción: {exc}")
            return False
        # Registro de inicio (abierta, nunca vista por abrir): lo pide OcioTab.
        self._emit_save(force=True)
        self._emit_playback_state()
        # La velocidad elegida se reaplica por fuente (el backend la
        # reinicia al cambiar el medio).
        self._apply_playback_rate()
        # Ganancia >100 %: el stream puede no existir aun; el timer
        # de debounce la reaplica y LoadedMedia la reprograma.
        self._schedule_stream_gain()
        # Capítulos en segundo plano (nunca bloquean la apertura).
        try:
            self._start_chapters_load(path)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: sin capítulos
            logger.debug("ui/player_widget.py:open_item capítulos fallo ignorado: %r", exc)
        # Gapless: precargar el siguiente tema en el player libre
        # (solo avance musical inmediato por cola).
        if (
            str(next_source or "") == "music"
            and self._next_item
            and bool(getattr(self, "_is_audio_mode", False))
        ):
            self._preload_gapless(dict(self._next_item))
        return True

    # ------------------------------------------------------------------
    # Estilos y botones contextuales
    # ------------------------------------------------------------------
    def _refresh_play_button(self, playing: bool) -> None:
        """Alterna solo el icono play/pausa (el color siempre es el acento)."""
        try:
            from ui.icons import set_play_pause_icon

            set_play_pause_icon(
                self.btn_play,
                bool(playing),
                size_px=28,
                tooltip_playing="Pausar (Espacio)",
                tooltip_paused="Reproducir (Espacio)",
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_refresh_play_button fallo ignorado: %r", exc)
        # Espejo en la miniatura PiP (si existe): mismo icono de estado.
        try:
            _pip = getattr(self, "_pip_window", None)
            if _pip is not None:
                _pip.set_playing(bool(playing))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_refresh_play_button PiP fallo ignorado: %r", exc)

    def playback_snapshot(self) -> dict:
        """Foto ligera del estado actual (mini-barra global). Nunca lanza."""
        try:
            item = dict(self._item) if isinstance(self._item, dict) else {}
            playing = False
            paused = False
            if self._player is not None:
                try:
                    from PySide6.QtMultimedia import QMediaPlayer as _P

                    _st = self._player.playbackState()
                    playing = _st == _P.PlaybackState.PlayingState
                    paused = _st == _P.PlaybackState.PausedState
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_widget.py:playback_snapshot fallo ignorado: %r", exc)
            muted = False
            try:
                muted = bool(self._audio.isMuted()) if self._audio is not None else False
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_widget.py:playback_snapshot fallo ignorado: %r", exc)
            status_text = ""
            try:
                _lbl = getattr(self, "status_label", None)
                status_text = str(_lbl.text() or "") if _lbl is not None else ""
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_widget.py:playback_snapshot fallo ignorado: %r", exc)
            return {
                "item": item,
                "kind": str(item.get("kind") or ""),
                "title": str(item.get("title") or ""),
                "artist": str(item.get("artist") or item.get("subtitle") or ""),
                "album": str(item.get("album") or ""),
                "year": item.get("year"),
                "status": status_text,
                "cover": str(item.get("cover") or item.get("poster") or ""),
                "active": bool(item),
                "playing": bool(playing),
                "paused": bool(paused),
                "seeking_resume": bool(getattr(self, "_seeking_resume", False)),
                "position_ms": int(self._position_ms or 0),
                "duration_ms": int(self._duration_ms or 0),
                "ended": bool(getattr(self, "_ended", False)),
                "volume": int(getattr(self, "_volume_percent", 70) or 0),
                "muted": bool(muted),
                "has_next": bool(getattr(self, "_next_item", None)),
            }
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:playback_snapshot fallo ignorado: %r", exc)
            return {}

    def _emit_playback_state(self) -> None:
        """Publica `playback_state_changed` (mini-barra). Nunca lanza."""
        try:
            self.playback_state_changed.emit(self.playback_snapshot())
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_emit_playback_state fallo ignorado: %r", exc)

    def _refresh_audio_meta(self) -> None:
        """Metadatos Now Playing (título/artista/álbum·año). Nunca lanza."""
        try:
            if not bool(getattr(self, "_is_audio_mode", False)):
                return
            item = self._item or {}
            title = str(item.get("title") or "Sin título")
            artist = str(item.get("artist") or item.get("subtitle") or "").strip()
            album_bits = [
                str(item.get("album") or "").strip(),
                str(item.get("year") or "").strip(),
            ]
            album = " · ".join(bit for bit in album_bits if bit)
            for attr, full in (
                ("audio_title_label", title),
                ("audio_artist_label", artist),
                ("audio_album_label", album),
            ):
                lbl = getattr(self, attr, None)
                if lbl is None:
                    continue
                text = full
                try:
                    # Base de elisión: el ancho de la caja, no el del
                    # label (recién creado mide su sizeHint y elidiría
                    # a «Te…» en el primer frame).
                    _box = getattr(self, "audio_box", None)
                    width = int(_box.width() or 0) if _box is not None else 0
                    if width <= 0:
                        width = int(lbl.width() or 0)
                    if width > 48 and full:
                        text = lbl.fontMetrics().elidedText(
                            full, Qt.TextElideMode.ElideRight, width - 24
                        )
                except Exception as exc:  # noqa: BLE001 - sin elidir si falla
                    logger.debug("ui/player_widget.py:_refresh_audio_meta fallo ignorado: %r", exc)
                    text = full
                lbl.setText(text)
                lbl.setToolTip(full)
                lbl.setVisible(bool(full))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: sin metadatos
            logger.debug("ui/player_widget.py:_refresh_audio_meta fallo ignorado: %r", exc)

    def _set_cover_crossfade(self, label: Any, pix: Any) -> None:
        """Sustituye la carátula con fade breve (90+180 ms, discreto)."""
        try:
            if label is None or pix is None:
                return
            current = label.pixmap()
            has_current = current is not None and not current.isNull()
            if not has_current:
                label.setPixmap(pix)
                label.setText("")
                return
            from PySide6.QtCore import QEasingCurve, QPropertyAnimation
            from PySide6.QtWidgets import QGraphicsOpacityEffect

            effect = label.graphicsEffect()
            if not isinstance(effect, QGraphicsOpacityEffect):
                effect = QGraphicsOpacityEffect(label)
                label.setGraphicsEffect(effect)
            effect.setOpacity(1.0)
            anim_out = QPropertyAnimation(effect, b"opacity", self)
            anim_out.setDuration(90)
            anim_out.setStartValue(1.0)
            anim_out.setEndValue(0.15)
            anim_out.setEasingCurve(QEasingCurve.Type.OutCubic)
            anim_in = QPropertyAnimation(effect, b"opacity", self)
            anim_in.setDuration(180)
            anim_in.setStartValue(0.15)
            anim_in.setEndValue(1.0)
            anim_in.setEasingCurve(QEasingCurve.Type.OutCubic)

            def _swap() -> None:
                try:
                    label.setPixmap(pix)
                    label.setText("")
                except Exception as exc:  # noqa: BLE001 - el fade nunca rompe
                    logger.debug(
                        "ui/player_widget.py:_set_cover_crossfade swap fallo ignorado: %r", exc
                    )
                try:
                    anim_in.start()
                except Exception as exc:  # noqa: BLE001 - sin fade-in si falla
                    logger.debug(
                        "ui/player_widget.py:_set_cover_crossfade fade fallo ignorado: %r", exc
                    )

            anim_out.finished.connect(_swap)
            previous = getattr(self, "_cover_fade_anim", None)
            if previous is not None:
                try:
                    previous.stop()
                except Exception as exc:  # noqa: BLE001 - animación muerta: se ignora
                    logger.debug("ui/player_widget.py: fallo ignorado %r", exc)
            self._cover_fade_anim = anim_out
            self._cover_fade_anim_in = anim_in
            anim_out.start()
        except Exception as exc:  # noqa: BLE001 - corte directo si falla
            logger.debug("ui/player_widget.py:_set_cover_crossfade fallo ignorado: %r", exc)
            try:
                label.setPixmap(pix)
                label.setText("")
            except Exception as exc:  # noqa: BLE001 - último recurso
                logger.debug("ui/player_widget.py:_set_cover_crossfade fallo ignorado: %r", exc)

    def set_music_ambient(self, enabled: bool) -> None:
        """Activa/desactiva el tinte ambiental (Ajustes, en caliente)."""
        try:
            self._music_ambient = bool(enabled)
            item = self._item or {}
            path = str(item.get("cover") or item.get("poster") or "")
            self._apply_ambient_tint(path)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: sin tinte si falla
            logger.debug("ui/player_widget.py:set_music_ambient fallo ignorado: %r", exc)

    def _apply_ambient_tint(self, path: str) -> None:
        """Gradiente sutil del color dominante tras la carátula."""
        try:
            box = getattr(self, "audio_box", None)
            if box is None:
                return
            if not bool(getattr(self, "_music_ambient", True)) or not path:
                box.setStyleSheet("")
                return
            from ui.music_covers import dominant_color

            color = dominant_color(path)
            if color is None:
                box.setStyleSheet("")
                return
            r, g, b = color.red(), color.green(), color.blue()
            box.setStyleSheet(
                "QWidget#musicAudioBox { background: qlineargradient("
                "x1:0, y1:0, x2:0, y2:1,"
                f" stop:0 rgba({r},{g},{b},52),"
                f" stop:0.55 rgba({r},{g},{b},18),"
                f" stop:1 rgba({r},{g},{b},0)); border: none; }}"
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: sin tinte si falla
            logger.debug("ui/player_widget.py:_apply_ambient_tint fallo ignorado: %r", exc)

    def _refresh_cover_pixmap(self) -> None:
        """Carga/escala la carátula del tema actual (modo audio)."""
        try:
            if not bool(getattr(self, "_is_audio_mode", False)):
                return
            label = getattr(self, "cover_label", None)
            if label is None:
                return
            item = self._item or {}
            path = str(item.get("cover") or item.get("poster") or "")
            dims: list[int] = []
            for _dim in (label.width(), label.height()):
                try:
                    _val = int(_dim or 0)
                except Exception as exc:  # noqa: BLE001 - dimensión a 0 si falla
                    logger.debug(
                        "ui/player_widget.py:_refresh_cover_pixmap fallo ignorado: %r", exc
                    )
                    _val = 0
                if _val > 0:
                    dims.append(_val)
            base = min(dims) if dims else 0
            # Carátula contenida (no a pantalla completa): centrada
            # sobre el fondo negro del contenedor.
            size = min(max(base, 240), 360) if base > 0 else 320
            dpr = 1.0
            try:
                dpr = float(label.devicePixelRatioF()) or 1.0
            except Exception:  # noqa: BLE001 - DPR por defecto
                dpr = 1.0
            key = (path, size, round(dpr, 2))
            if key == getattr(self, "_cover_cache_key", None):
                return
            self._cover_cache_key = key
            pix = None
            try:
                from ui.music_covers import placeholder_pixmap, rounded_cover_pixmap

                if path:
                    pix = rounded_cover_pixmap(path, size, 12, dpr)
                if pix is None:
                    current = label.pixmap()
                    if current is not None and not current.isNull():
                        # Sin cover nueva: se conserva la anterior en vez
                        # de parpadear a ♪ (carga de la siguiente pista).
                        return
                    pix = placeholder_pixmap(str(item.get("title") or ""), size, dpr)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_widget.py:_refresh_cover_pixmap fallo ignorado: %r", exc)
                pix = None
            if pix is not None and not pix.isNull():
                self._set_cover_crossfade(label, pix)
                self._apply_ambient_tint(path)
            else:
                label.setPixmap(QPixmap())
                label.setText("♪")
                self._apply_ambient_tint("")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_refresh_cover_pixmap fallo ignorado: %r", exc)

    def _apply_audio_mode(self) -> None:
        """Ajusta la vista según si el item es música o vídeo. Nunca lanza."""
        try:
            item = self._item or {}
            audio = str(item.get("kind") or "") == "music"
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_apply_audio_mode fallo ignorado: %r", exc)
            audio = False
        self._is_audio_mode = bool(audio)
        self._cover_cache_key = None
        # Cabecera propia (Volver + título en dos niveles): en música
        # duplica los datos y el Detener del transporte de Ocio, que es
        # el único control visible en Now Playing. Se oculta entera.
        try:
            for _hdr in (
                getattr(self, "btn_back", None),
                getattr(self, "title_series", None),
                getattr(self, "title_label", None),
            ):
                if _hdr is not None:
                    _hdr.setVisible(not audio)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_apply_audio_mode fallo ignorado: %r", exc)
        try:
            _video_widget = getattr(self, "_video", None)
            if _video_widget is not None:
                _video_widget.setVisible(not audio)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_apply_audio_mode fallo ignorado: %r", exc)
        try:
            cover = getattr(self, "cover_label", None)
            if cover is not None:
                cover.setVisible(bool(audio))
            _audio_box = getattr(self, "audio_box", None)
            if _audio_box is not None:
                _audio_box.setVisible(bool(audio))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_apply_audio_mode fallo ignorado: %r", exc)
        try:
            bar = getattr(self, "_emb_bar", None)
            setter = getattr(bar, "set_audio_mode", None)
            if callable(setter):
                setter(bool(audio))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_apply_audio_mode fallo ignorado: %r", exc)
        if audio:
            self._refresh_audio_meta()
            self._refresh_cover_pixmap()
        try:
            self._sync_emb_overlay()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_apply_audio_mode fallo ignorado: %r", exc)

    def _refresh_titles_for_item(self) -> None:
        """Actualiza la cabecera de título según ``self._item``. Nunca lanza."""
        raw_item = getattr(self, "_item", None)
        item: dict[str, Any] = raw_item if isinstance(raw_item, dict) else {}
        title = str(item.get("title") or "Sin título")
        subtitle = str(item.get("episode_label") or item.get("subtitle") or "").strip()
        # Título en dos niveles: serie en pequeño, episodio en grande.
        # Música: artista en pequeño, canción en grande.
        try:
            kind = str(item.get("kind") or "")
            is_series = kind == "series" and bool(subtitle)
            is_music = kind == "music" and bool(subtitle)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_refresh_titles_for_item fallo ignorado: %r", exc)
            is_series = False
            is_music = False
        try:
            if is_music:
                self.title_series.setText(subtitle)
                self.title_series.setVisible(True)
                self.title_label.setText(title or "Sin título")
            else:
                self.title_series.setText(title if is_series else "")
                self.title_series.setVisible(bool(is_series))
                self.title_label.setText(subtitle if is_series else (title or "Sin título"))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_refresh_titles_for_item fallo ignorado: %r", exc)
            try:
                self.title_label.setText(f"{title} · {subtitle}" if subtitle else title)
            except Exception as exc2:  # noqa: BLE001 - cosmético
                logger.debug("ui/player_widget.py:_refresh_titles_for_item fallback: %r", exc2)
        try:
            self._sync_fs_title()
        except Exception as exc:  # noqa: BLE001 - cosmético
            logger.debug("ui/player_widget.py:_refresh_titles_for_item fs fallo ignorado: %r", exc)

    def _refresh_series_buttons(self) -> None:
        """Botón 'Siguiente' visible con siguiente conocido (series/música)."""
        try:
            item = self._item or {}
            # Fuente del proveedor si está declarada; si no, por kind.
            _src = str(getattr(self, "_next_source", "") or "")
            _kind = _src or str(item.get("kind") or "")
            show = bool(self._next_item) and _kind in ("series", "music")
            # Texto del botón grande según tipo (episodio/canción).
            try:
                if _kind == "music":
                    self.btn_next.setText("Reproducir siguiente canción")
                    self.btn_next.setToolTip("Reproduce la siguiente canción de la cola")
                else:
                    self.btn_next.setText("Reproducir siguiente episodio")
                    self.btn_next.setToolTip(
                        "Reproduce el siguiente episodio identificado en la biblioteca"
                    )
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_widget.py:_refresh_series_buttons fallo ignorado: %r", exc)
            self.btn_next_inline.setVisible(show)
            if self._fs_overlay is not None:
                try:
                    self._fs_overlay.set_series_next_visible(show)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug(
                        "ui/player_widget.py:_refresh_series_buttons fallo ignorado: %r", exc
                    )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_refresh_series_buttons fallo ignorado: %r", exc)

    def _refresh_file_buttons(self) -> None:
        """Habilita el botón de carpeta cuando hay un archivo en reproducción."""
        try:
            item = self._item or {}
            path = str(item.get("path") or "")
            self.btn_folder.setEnabled(bool(path))
            if path:
                self.btn_folder.setToolTip(f"Abrir la carpeta de:\n{path}")
            else:
                self.btn_folder.setToolTip("Abrir la carpeta del archivo en el explorador")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_refresh_file_buttons fallo ignorado: %r", exc)

    def _open_item_folder(self) -> None:
        """Abre la carpeta que contiene el archivo en el explorador del SO."""
        item = self._item or {}
        path = str(item.get("path") or "")
        if not path:
            return
        folder = str(Path(path).parent) if Path(path).parent else ""
        if not folder:
            return
        opened = False
        try:
            from PySide6.QtCore import QUrl
            from PySide6.QtGui import QDesktopServices

            opened = bool(QDesktopServices.openUrl(QUrl.fromLocalFile(folder)))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_open_item_folder fallo ignorado: %r", exc)
            opened = False
        if not opened:
            try:
                import os as _os

                from core.platform_utils import is_windows, launch_detached

                if is_windows():
                    _os.startfile(folder)  # noqa: S606  # type: ignore[attr-defined]
                else:
                    launch_detached(["xdg-open", folder])
                opened = True
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_widget.py:_open_item_folder fallo ignorado: %r", exc)
                opened = False
        if not opened:
            try:
                self._set_status_message("No se pudo abrir la carpeta del archivo.")
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_widget.py:_open_item_folder fallo ignorado: %r", exc)

    def _emit_save(self, force: bool = False, *, restart: bool = False) -> None:
        """Emite ``save_progress`` con throttling salvo ``force=True``.

        H3: nunca emite para archivos inexistentes (evita registros
        espurios cuando el archivo se elimina durante la reproducción).
        H1: mientras el backend no informa duración, se usa la duración
        válida anterior en lugar de destruirla con ``None``.
        ``restart=True`` (solo Detener expreso): el payload lleva la
        marca ``restart`` para que Ocio la persista en el historial y
        la siguiente apertura empiece de cero incluso tras reiniciar
        la app (antes solo vivía en memoria en ``_restart_paths``).
        """
        if self._item is None:
            return
        path = str(self._item.get("path") or "")
        if not path:
            return
        # Caché de existencia: evita un stat() por cada positionChanged
        # (decenas por segundo). Revalida cada 30 s o al cambiar de archivo.
        # Los guardados forzados (pausa/seek/fin/error) siempre revalidan:
        # si el archivo se borró a mitad de reproducción, el forzado debe
        # dejar de emitir aunque la caché aún diga que existe.
        try:
            now_check = time.monotonic() * 1000.0
            if (
                force
                or path != self._item_path_cache
                or (now_check - float(self._item_exists_check_ms or 0.0)) > ITEM_EXISTS_CACHE_MS
            ):
                self._item_path_cache = path
                self._item_exists_cache = Path(path).is_file()
                self._item_exists_check_ms = now_check
            if not self._item_exists_cache:
                return
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_emit_save fallo ignorado: %r", exc)
            if not Path(path).is_file():
                return
        now_wall = time.monotonic() * 1000.0
        if not force and not should_throttled_save(now_wall, self._last_save_wall_ms):
            return
        self._last_save_wall_ms = now_wall
        if self._duration_ms > 0:
            duration: int | None = self._duration_ms
        elif (self._known_duration_ms or 0) > 0:
            duration = self._known_duration_ms
        else:
            duration = None
        # Protección de resume abandonado: mientras el usuario no haya
        # hecho un seek manual, no degradar el progreso previo.
        _progress = int(self._position_ms or 0)
        try:
            _protected = int(self._abandoned_resume_ms or 0)
        except (TypeError, ValueError):
            _protected = 0
        if _protected > 0 and _progress < _protected:
            _progress = _protected
        payload = {
            "path": str(self._item.get("path") or ""),
            "title": str(self._item.get("title") or ""),
            "kind": str(self._item.get("kind") or "movie"),
            "progress_ms": _progress,
            "duration_ms": int(duration) if duration else None,
            "year": self._item.get("year"),
            "subtitle": self._item.get("episode_label") or self._item.get("subtitle"),
        }
        if restart:
            payload["restart"] = True
        try:
            self.save_progress.emit(dict(payload))
        except Exception:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.warning("player: no se pudo emitir save_progress", exc_info=True)

    def _set_status_message(self, text: str) -> None:
        """Estado textual en embebido Y en fullscreen (Fase 1).

        Antes los mensajes (buffering, timeout de resume, fin, error)
        solo se escribían en la etiqueta embebida, invisible en FS:
        un buffering en pantalla completa era un frame congelado sin
        explicación. Nunca lanza.
        """
        try:
            self.status_label.setText(str(text or ""))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_set_status_message fallo ignorado: %r", exc)
        try:
            overlay = getattr(self, "_fs_overlay", None)
            if overlay is not None:
                overlay.set_status(str(text or ""))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_set_status_message fallo ignorado: %r", exc)

    def save_progress_now(self) -> None:
        """Guardado pasivo del progreso (Fase 3: pestaña/minimizar).

        Persiste la posición actual sin detener la reproducción, sin
        destruir la sesión (``_item``) ni el ``VideoOutput``. Nunca
        lanza. Distinto de :meth:`stop`/:meth:`stop_and_save`, que sí
        detienen el backend.
        """
        try:
            if self._item is None:
                return
            self._emit_save(force=True)
            # Fase 1: checkpoint de sesión también aquí (cambio de
            # pestaña/minimizar): sin esto, lo visto desde el último
            # checkpoint en pausa se perdía si la app caía después.
            try:
                self._flush_session_checkpoint()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_widget.py:save_progress_now fallo ignorado: %r", exc)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:save_progress_now fallo ignorado: %r", exc)

    # ------------------------------------------------------------------
    # Autoplay del siguiente episodio (Fase 4): preferencia, sin lógica.
    # ------------------------------------------------------------------

    # ------------------------------------------------------------------
    # Tarjeta del siguiente + autoplay (Fase 4). Solo escucha al final
    # de los slots; nunca toca _emit_save, resume, clamp ni señales.
    # ------------------------------------------------------------------
    #: Ventana (ms) para mostrar la sugerencia antes del final.
    NEXT_SUGGEST_MS = 30000

    # ------------------------------------------------------------------
    # Sesiones de visionado (Fase A): solo escucha, nunca altera el flujo.
    # ------------------------------------------------------------------

    # ------------------------------------------------------------------
    # Pistas de audio y subtítulos: menú contextual (clic derecho)
    # ------------------------------------------------------------------

    # ------------------------------------------------------------------
    # Salida de audio (auriculares / monitor / sistema). Sin recrear el
    # player: QAudioOutput.setDevice() conmuta en caliente y la
    # reproducción continúa (sin corte de posición ni de volumen/mute).
    # ------------------------------------------------------------------

    def set_volume_percent(self, value: Any) -> None:
        """Aplica el volumen persistido sin emitir ni persistir.

        OcioTab lo llama al abrir con el valor de ``media.volume``; el
        guardado solo ocurre ante cambio explícito del usuario (ver
        ``_on_volume_changed`` → señal ``volume_changed``). No toca el
        estado de silencio (mute transitorio). Nunca lanza.
        """
        try:
            from core.config import sanitize_player_volume

            percent = sanitize_player_volume(value)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:set_volume_percent fallo ignorado: %r", exc)
            try:
                percent = max(0, min(200, int(value)))  # type: ignore[arg-type]
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_widget.py:set_volume_percent fallo ignorado: %r", exc)
                percent = 70
        self._volume_percent = percent
        self._muted_before = percent / 100.0
        slider = getattr(self, "volume_slider", None)
        if slider is not None:
            try:
                blocked = slider.blockSignals(True)
                try:
                    slider.setValue(percent)
                finally:
                    slider.blockSignals(blocked)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_widget.py:set_volume_percent fallo ignorado: %r", exc)
        if getattr(self, "_fs_overlay", None) is not None:
            try:
                muted = bool(self._audio.isMuted()) if self._audio else False
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_widget.py:set_volume_percent fallo ignorado: %r", exc)
                muted = False
            try:
                self._fs_overlay.set_volume(percent, muted)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_widget.py:set_volume_percent fallo ignorado: %r", exc)
        # La barra embebida refleja el porcentaje restaurado en su
        # tooltip/nombre accesible (la FS ya lo hace vía set_volume).
        try:
            _emb_bar = getattr(self, "_emb_bar", None)
            _sync_tip = getattr(_emb_bar, "_sync_volume_tooltip", None)
            if callable(_sync_tip):
                _sync_tip(percent)
        except Exception as exc:  # noqa: BLE001 - cosmético
            logger.debug(
                "ui/player_widget.py:set_volume_percent tooltip embebido fallo ignorado: %r", exc
            )
        if self._audio is not None:
            try:
                # Qt recorta a 1.0: por encima de 100 manda la
                # ganancia de stream (Linux/PipeWire), programada abajo.
                self._audio.setVolume(min(percent, 100) / 100.0)
                self._refresh_mute_icon()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_widget.py:set_volume_percent fallo ignorado: %r", exc)
        try:
            _sched = getattr(self, "_schedule_stream_gain", None)
            if callable(_sched):
                _sched()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:set_volume_percent ganancia fallo ignorado: %r", exc)

    def _schedule_stream_gain(self) -> None:
        """Programa la ganancia de stream >100 % (debounce 300 ms).

        Qt no puede pasar de 1.0; en Linux/PipeWire se aplica el
        exceso sobre el stream de este proceso (core.stream_gain).
        Sin servidor/herramienta es no-op. Nunca lanza.
        """
        try:
            percent = int(getattr(self, "_volume_percent", 70) or 0)
            timer = getattr(self, "_stream_gain_timer", None)
            if percent <= 100:
                if timer is None:
                    return
                if timer.isActive():
                    timer.stop()
                # Avisa al worker: si había una ganancia >100 en vuelo,
                # la revierte al valor actual en vez de dejarla pisando
                # el volumen que Qt acaba de fijar (<=100).
                self._apply_stream_gain_now()
                return
            if timer is None:
                timer = QTimer(self)
                timer.setSingleShot(True)
                timer.setInterval(300)
                timer.timeout.connect(self._apply_stream_gain_now)
                self._stream_gain_timer = timer
            timer.start()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_schedule_stream_gain fallo ignorado: %r", exc)

    def _apply_stream_gain_now(self) -> None:
        try:
            from core.stream_gain import apply_stream_gain_async

            # En segundo plano: pactl puede tardar (hasta 5 s por llamada)
            # y no debe congelar el hilo de UI al mover el volumen.
            apply_stream_gain_async(int(getattr(self, "_volume_percent", 70) or 0))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_apply_stream_gain_now fallo ignorado: %r", exc)

    def _advance_playback_state(self, event: str) -> None:
        """Avanza la máquina de estados (consultiva: nunca bloquea).

        Una transición no contemplada se aplica igualmente y se registra
        como warning: los flujos imprevistos quedan visibles en vez de
        depender solo de flags sueltos. Al (re)cargar se limpia el error.
        """
        try:
            if event in ("load_started", "resume_pending"):
                self._last_error_text = ""
                self._last_error_category = ""
            current = getattr(self, "_playback_state", PlaybackState.IDLE)
            new_state, contemplated = forced_transition(current, event)
            self._playback_state = new_state
            if not contemplated:
                logger.warning(
                    "player: transición no contemplada %r --%s--> %r", current, event, new_state
                )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_advance_playback_state fallo ignorado: %r", exc)

    def playback_diagnostics_text(self) -> str:
        """Bloque de diagnóstico para informes (sin rutas personales)."""
        try:
            from core.playback_diagnostics import build_playback_diagnostics

            try:
                from PySide6.QtCore import qVersion

                qt_version = str(qVersion())
            except Exception:  # noqa: BLE001 - sin versión si no hay QtCore
                qt_version = ""
            platform = ""
            screens = 0
            try:
                from PySide6.QtGui import QGuiApplication

                platform = str(QGuiApplication.platformName() or "")
                screens = len(QGuiApplication.screens() or [])
            except Exception:  # noqa: BLE001 - sin pantallas si no hay GUI
                platform, screens = "", 0
            muted = False
            try:
                muted = bool(self._audio.isMuted()) if self._audio is not None else False
            except Exception:  # noqa: BLE001 - mute ilegible = no silenciado
                muted = False
            raw_item = getattr(self, "_item", None)
            item = raw_item if isinstance(raw_item, dict) else {}
            try:
                audio_label = self.current_audio_output_label()
            except Exception:  # noqa: BLE001 - sin etiqueta si el mixin falla
                audio_label = ""
            state = getattr(self, "_playback_state", PlaybackState.IDLE)
            return build_playback_diagnostics(
                qt_version=qt_version,
                platform=platform,
                backend="QtMultimedia" if HAS_MULTIMEDIA else "sin QtMultimedia",
                screens=screens,
                state=getattr(state, "value", str(state)),
                audio_output=audio_label,
                volume_percent=int(getattr(self, "_volume_percent", 70) or 0),
                muted=muted,
                last_error=str(getattr(self, "_last_error_text", "") or ""),
                item_kind=str(item.get("kind") or ""),
                duration_ms=int(getattr(self, "_duration_ms", 0) or 0),
                position_ms=int(getattr(self, "_position_ms", 0) or 0),
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: texto mínimo
            logger.debug("ui/player_widget.py:playback_diagnostics_text fallo ignorado: %r", exc)
            return "Diagnóstico del reproductor no disponible."

    def chapters(self) -> list[tuple[int, str]]:
        """Capítulos actuales como ``(inicio_ms, título)``. Nunca lanza."""
        try:
            out: list[tuple[int, str]] = []
            for chapter in getattr(self, "_chapters", []) or []:
                try:
                    out.append((int(chapter.start_ms), str(chapter.title)))
                except Exception as exc:  # noqa: BLE001 - capítulo ilegible: se salta
                    logger.debug("ui/player_widget.py:chapters capítulo ignorado: %r", exc)
                    continue
            return out
        except Exception as exc:  # noqa: BLE001 - nunca lanza: sin capítulos
            logger.debug("ui/player_widget.py:chapters fallo ignorado: %r", exc)
            return []

    def _kill_chapters_process(self) -> None:
        """Detiene y libera el ffprobe vigente (nunca lanza)."""
        try:
            timer = getattr(self, "_chapters_timer", None)
            if timer is not None:
                timer.stop()
        except RuntimeError:
            pass
        proc = getattr(self, "_chapters_process", None)
        self._chapters_process = None
        if proc is None:
            return
        try:
            proc.finished.disconnect()
        except (RuntimeError, TypeError):
            pass
        try:
            if proc.state() != QProcess.ProcessState.NotRunning:
                proc.kill()
                proc.waitForFinished(300)
        except Exception as exc:  # noqa: BLE001 - proceso viejo ilegible
            logger.debug("ui/player_widget.py:_kill_chapters_process kill ignorado: %r", exc)
        try:
            proc.deleteLater()
        except Exception as exc:  # noqa: BLE001 - cosmético
            logger.debug("ui/player_widget.py:_kill_chapters_process deleteLater ignorado: %r", exc)

    def _on_chapters_timeout(self) -> None:
        """ffprobe tardó demasiado: se descarta sin bloquear la apertura."""
        try:
            if getattr(self, "_chapters_process", None) is None:
                return
            self._chapters = []
            self._kill_chapters_process()
            self._sync_chapters_to_bars()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: sin capítulos
            logger.debug("ui/player_widget.py:_on_chapters_timeout fallo ignorado: %r", exc)

    def _on_chapters_process_error(self, proc=None) -> None:
        """Fallo de arranque/ejecución de ffprobe: limpieza silenciosa."""
        try:
            current = getattr(self, "_chapters_process", None)
            if proc is not None and proc is not current:
                try:
                    proc.deleteLater()
                except Exception as exc:  # noqa: BLE001 - cosmético
                    logger.debug(
                        "ui/player_widget.py:_on_chapters_process_error stale ignorado: %r", exc
                    )
                return
            self._chapters = []
            self._kill_chapters_process()
            self._sync_chapters_to_bars()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: sin capítulos
            logger.debug("ui/player_widget.py:_on_chapters_process_error fallo ignorado: %r", exc)

    def _start_chapters_load(self, path: object) -> None:
        """Lanza ffprobe en segundo plano para los capítulos de ``path``."""
        try:
            from core.media_chapters import ffprobe_chapters_command
        except Exception as exc:  # noqa: BLE001 - sin capítulos si core falla
            logger.debug("ui/player_widget.py:_start_chapters_load import fallo ignorado: %r", exc)
            return
        try:
            import shutil

            ffprobe = shutil.which("ffprobe")
            target = str(path or "")
            self._chapters = []
            self._chapters_for_path = target
            self._kill_chapters_process()
            self._sync_chapters_to_bars()
            if not ffprobe or not target:
                return
            proc = QProcess(self)
            cmd = ffprobe_chapters_command(str(ffprobe), target)
            proc.setProgram(str(cmd[0]))
            proc.setArguments([str(a) for a in cmd[1:]])
            try:
                proc.finished.connect(
                    lambda rc=0, st=None, p=proc: self._on_chapters_finished(rc, st, p)
                )
                proc.errorOccurred.connect(
                    lambda _err=0, p=proc: self._on_chapters_process_error(p)
                )
            except Exception as exc:  # noqa: BLE001 - sin capítulos si no conecta
                logger.debug(
                    "ui/player_widget.py:_start_chapters_load connect fallo ignorado: %r", exc
                )
                try:
                    proc.deleteLater()
                except RuntimeError:
                    pass
                return
            self._chapters_process = proc
            try:
                self._chapters_timer.start()
            except RuntimeError:
                pass
            proc.start()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: sin capítulos
            logger.debug("ui/player_widget.py:_start_chapters_load fallo ignorado: %r", exc)

    def _on_chapters_finished(self, returncode: int = 0, _status: object = None, proc=None) -> None:
        """Parsea la salida de ffprobe y pinta las marcas en las barras.

        Si el proceso terminado ya no es el vigente (apertura rápida de
        otro archivo), se desecha en silencio: nunca pisa los capítulos
        del archivo actual ni pierde la referencia al proceso vivo.
        """
        try:
            from core.media_chapters import parse_ffprobe_chapters

            current = getattr(self, "_chapters_process", None)
            if proc is None:
                proc = current
            if proc is not current:
                try:
                    proc.deleteLater()
                except Exception as exc:  # noqa: BLE001 - cosmético
                    logger.debug(
                        "ui/player_widget.py:_on_chapters_finished stale ignorado: %r", exc
                    )
                return
            self._chapters_process = None
            try:
                timer = getattr(self, "_chapters_timer", None)
                if timer is not None:
                    timer.stop()
            except RuntimeError:
                pass
            if proc is None:
                return
            try:
                if int(returncode) == 0:
                    raw = bytes(proc.readAllStandardOutput()).decode("utf-8", "replace")
                    self._chapters = parse_ffprobe_chapters(raw)
                else:
                    self._chapters = []
            except Exception as exc:  # noqa: BLE001 - sin capítulos si no parsea
                logger.debug(
                    "ui/player_widget.py:_on_chapters_finished parse fallo ignorado: %r", exc
                )
                self._chapters = []
            try:
                proc.deleteLater()
            except Exception as exc:  # noqa: BLE001 - cosmético
                logger.debug(
                    "ui/player_widget.py:_on_chapters_finished deleteLater ignorado: %r", exc
                )
            self._sync_chapters_to_bars()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: sin capítulos
            logger.debug("ui/player_widget.py:_on_chapters_finished fallo ignorado: %r", exc)

    def _sync_chapters_to_bars(self) -> None:
        """Replica los capítulos a la barra embebida y a la de FS."""
        try:
            marks = self.chapters()
            for bar in (getattr(self, "_emb_bar", None), getattr(self, "_fs_overlay", None)):
                if bar is None:
                    continue
                try:
                    setter = getattr(bar, "set_chapters", None)
                    if callable(setter):
                        setter(marks)
                except Exception as exc:  # noqa: BLE001 - cosmético
                    logger.debug(
                        "ui/player_widget.py:_sync_chapters_to_bars fallo ignorado: %r", exc
                    )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: sin marcas
            logger.debug("ui/player_widget.py:_sync_chapters_to_bars fallo ignorado: %r", exc)

    def _resume_tolerance_ms(self) -> int:
        """Margen para dar por confirmado el seek de reanudación (core)."""
        try:
            target = int(self._resume_target_ms or 0)
        except (TypeError, ValueError):
            target = 0
        return _core_resume_tolerance_ms(
            target,
            base_ms=RESUME_CONFIRM_TOLERANCE_MS,
            ratio=RESUME_CONFIRM_RATIO,
        )

    def _try_apply_resume(self) -> bool:
        """Envía el ``setPosition()`` pendiente una sola vez.

        Solo cuando el backend es seekeable (duración válida conocida Y
        medio cargado): ``durationChanged`` por sí solo no garantiza que
        el seek surta efecto. Devuelve ``True`` si el seek se envió; la
        confirmación llega por eco de posición (ver
        :meth:`_on_position_changed`). Sin temporizadores ni reintentos:
        un solo envío controlado por ``_seek_issued``.
        """
        if not self._seeking_resume or self._seek_issued:
            return False
        if self._pending_resume_ms is None or self._player is None:
            return False
        if self._duration_ms <= 0 or not self._media_loaded:
            return False
        target = clamp_resume_target(self._pending_resume_ms, self._duration_ms)
        if target is None or target <= 0:
            self._abandon_resume(start_playback=False)
            return False
        try:
            self._player.setPosition(target)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_try_apply_resume fallo ignorado: %r", exc)
            # El backend rechaza el seek: no destruir el progreso
            # guardado; reproducir desde el inicio como medio nuevo.
            self._abandon_resume(start_playback=True)
            return False
        self._seek_issued = True
        return True

    def _abandon_resume(self, *, start_playback: bool) -> None:
        """Cancela la restauración sin tocar el historial.

        Se usa cuando el resume no es aplicable (duración desconocida
        con medio ya cargado, seek rechazado, error): el progreso previo
        queda intacto en disco porque aquí nunca se emite guardado, y
        además el objetivo queda protegido (``_abandoned_resume_ms``)
        para que los guardados siguientes al reproducir desde 0 no lo
        sobrescriban con ~0 hasta que el usuario haga un seek manual.
        """
        try:
            _target = int(
                getattr(self, "_resume_target_ms", None)
                or getattr(self, "_pending_resume_ms", None)
                or 0
            )
        except (TypeError, ValueError):
            _target = 0
        if _target > 0:
            self._abandoned_resume_ms = _target
        self._seeking_resume = False
        self._seek_issued = False
        self._pending_resume_ms = None
        self._resume_target_ms = None
        self._stop_resume_timer()
        self._set_status_message("")
        self._advance_playback_state(
            "resume_abandoned_play" if start_playback else "resume_abandoned"
        )
        if start_playback and self._player is not None:
            self._position_ms = 0
            self.time_current.setText(format_time_ms(0))
            try:
                self._player.play()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_widget.py:_abandon_resume fallo ignorado: %r", exc)

    def _confirm_resume(self, position: int) -> None:
        """El eco de posición coincide con el objetivo: reanudar.

        Limpia el estado de restauración, arranca la reproducción desde
        la posición recuperada y persiste la posición confirmada (nunca
        un transitorio).
        """
        self._abandoned_resume_ms = None
        self._seeking_resume = False
        self._seek_issued = False
        self._pending_resume_ms = None
        self._resume_target_ms = None
        self._stop_resume_timer()
        self._advance_playback_state("resume_confirmed")
        self._position_ms = max(0, int(position))
        self._set_status_message("")
        if not self.seek_slider.isSliderDown() and self._duration_ms > 0:
            self.seek_slider.setValue(self._position_ms)
            try:
                _emb_bar2 = getattr(self, "_emb_bar", None)
                _sync_seek = getattr(_emb_bar2, "_sync_seek_accessible_text", None)
                if callable(_sync_seek):
                    _sync_seek(int(self._position_ms))
            except Exception as exc:  # noqa: BLE001 - cosmético
                logger.debug(
                    "ui/player_widget.py:_confirm_resume accesible fallo ignorado: %r", exc
                )
        self.time_current.setText(format_time_ms(self._position_ms))
        if self._fs_overlay is not None and self._is_fullscreen:
            try:
                self._fs_overlay.set_position(self._position_ms, int(self._duration_ms or 0))
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_widget.py:_confirm_resume fallo ignorado: %r", exc)
        if self._player is not None:
            try:
                self._player.play()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_widget.py:_confirm_resume fallo ignorado: %r", exc)
        self._emit_save(force=True)
        # Aviso de reanudación con salida a «empezar desde el principio».
        try:
            if int(self._position_ms) > 0:
                self._set_resume_notice(f"Reanudado en {format_time_ms(self._position_ms)}")
        except Exception as exc:  # noqa: BLE001 - cosmético
            logger.debug("ui/player_widget.py:_confirm_resume aviso fallo ignorado: %r", exc)

    def _set_resume_notice(self, text: str | None) -> None:
        """Replica el aviso de resume a embebida y FS. Nunca lanza."""
        try:
            for bar in (getattr(self, "_emb_bar", None), getattr(self, "_fs_overlay", None)):
                if bar is None:
                    continue
                try:
                    setter = getattr(bar, "set_resume_notice", None)
                    if callable(setter):
                        setter(text)
                except Exception as exc:  # noqa: BLE001 - cosmético
                    logger.debug("ui/player_widget.py:_set_resume_notice fallo ignorado: %r", exc)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: cosmético
            logger.debug("ui/player_widget.py:_set_resume_notice fallo ignorado: %r", exc)

    def _hide_resume_notice(self) -> None:
        """Oculta el aviso de resume en ambas barras. Nunca lanza."""
        self._set_resume_notice(None)

    def start_from_beginning(self) -> None:
        """Descarta la reanudación: seek a 0 como decisión del usuario."""
        try:
            self._abandoned_resume_ms = None
            self._hide_resume_notice()
            self.request_seek(0, origin="discard")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: sin seek si falla
            logger.debug("ui/player_widget.py:start_from_beginning fallo ignorado: %r", exc)

    def stop_and_save(self) -> dict | None:
        """Detiene la reproducción guardando el progreso. Idempotente.

        H2: guarda la última posición válida ANTES de detener y activa
        ``_stopping`` para que las señales tardías del backend (posición
        reseteada a 0, estado Stopped) no la sobrescriban. No emite
        ``stopped``: Volver/cerrar conservan la reanudación (H6).
        Si hay una restauración en curso, lo guardado es el objetivo
        protegido (``_position_ms`` conserva el resume mientras dura el
        seek), nunca un eco transitorio.
        """
        if self._item is None:
            return None
        self._emit_save(force=True)
        self._seeking_resume = False
        self._seek_issued = False
        self._pending_resume_ms = None
        self._resume_target_ms = None
        self._pending_manual_seek_ms = None
        self._stop_resume_timer()
        if self._player is not None:
            self._advance_playback_state("stop")
            self._stopping = True
            try:
                self._player.stop()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_widget.py:stop_and_save fallo ignorado: %r", exc)
                self._stopping = False
        self.exit_fullscreen()
        # Espejo de stop(): sin salir de la PiP, cualquier llamador de
        # stop_and_save dejaba la miniatura flotando con el vídeo
        # desacoplado (solo _hide_player lo compensaba llamando antes
        # a exit_pip).
        try:
            self.exit_pip_video()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:stop_and_save salir de PiP fallo ignorado: %r", exc)
        # Parado y fuera de FS: la inhibición cae tras la gracia (cubre
        # un replay inmediato sin huecos que despierten al salvapantallas).
        try:
            self._sync_idle_inhibit()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:stop_and_save fallo ignorado: %r", exc)
        try:
            self._sync_mouse_led()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:stop_and_save fallo ignorado: %r", exc)
        payload = {
            "path": str(self._item.get("path") or ""),
            "progress_ms": int(self._position_ms or 0),
            "duration_ms": int(self._duration_ms) if self._duration_ms > 0 else None,
        }
        return payload

    def shutdown(self) -> None:
        """Guardado final + liberación (llamado al cerrar DevHub)."""
        try:
            self.stop_and_save()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:shutdown fallo ignorado: %r", exc)
        try:
            self._kill_chapters_process()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: sin capítulos
            logger.debug("ui/player_widget.py:shutdown capítulos fallo ignorado: %r", exc)
        # Fase A: cierre final de sesión (idempotente, nunca lanza).
        try:
            self._close_session()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:shutdown fallo ignorado: %r", exc)
        # Fase 4: apagar cuentas y tarjetas (aislado).
        try:
            self._cancel_next_timers()
            for card in self._next_cards():
                try:
                    card.hide_card()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_widget.py:shutdown fallo ignorado: %r", exc)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:shutdown fallo ignorado: %r", exc)
        # Nunca dejar ventanas huérfanas ni filtros colgando al cerrar.
        try:
            self._cleanup_pip()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:shutdown fallo ignorado: %r", exc)
        try:
            self._cleanup_fs()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:shutdown fallo ignorado: %r", exc)
        # La OSD embebida también es top-level: ocultarla y pararla.
        try:
            ov = getattr(self, "_emb_overlay", None)
            if ov is not None:
                try:
                    ov.setVisible(False)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_widget.py:shutdown fallo ignorado: %r", exc)
                try:
                    ov.deleteLater()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_widget.py:shutdown fallo ignorado: %r", exc)
            if getattr(self, "_emb_follow_timer", None) is not None:
                self._emb_follow_timer.stop()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:shutdown fallo ignorado: %r", exc)
        try:
            win = getattr(self, "_emb_win_tracked", None)
            if win is not None:
                try:
                    win.removeEventFilter(self)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_widget.py:shutdown fallo ignorado: %r", exc)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:shutdown fallo ignorado: %r", exc)
        # Cierre de app: liberar inhibición al instante (sin gracia:
        # el proceso muere y no debe quedar el equipo sin bloqueo).
        try:
            self._sync_idle_inhibit(immediate=True)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:shutdown fallo ignorado: %r", exc)
        # Cierre de app: restaurar el LED al instante (ver core/mouse_led.py).
        try:
            self._sync_mouse_led()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:shutdown fallo ignorado: %r", exc)
        try:
            if self._player is not None:
                self._player.setSource(QUrl())
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:shutdown fallo ignorado: %r", exc)
        # Gapless: parar también el gemelo (precarga) si existe.
        try:
            _twin = getattr(self, "_player_twin", None)
            if _twin is not None:
                _twin.stop()
                _twin.setSource(QUrl())
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:shutdown gemelo fallo ignorado: %r", exc)
        self._item = None
        self._next_item = None
        try:
            self.btn_next_inline.setVisible(False)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:shutdown fallo ignorado: %r", exc)
        try:
            self.btn_folder.setEnabled(False)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:shutdown fallo ignorado: %r", exc)

    # ------------------------------------------------------------------
    # Controles
    # ------------------------------------------------------------------
    def toggle_play(self) -> None:
        if self._player is None:
            return
        try:
            from PySide6.QtMultimedia import QMediaPlayer as _P

            if self._player.playbackState() == _P.PlaybackState.PlayingState:
                self._player.pause()
                self._emit_save(force=True)
            else:
                if self._seeking_resume:
                    # Intentar honrar el resume ahora, pero NO reproducir
                    # desde 0 mientras siga sin confirmar: _confirm_resume
                    # (eco) o el timeout de 8 s arrancarán la reproducción.
                    self._try_apply_resume()
                    if self._seeking_resume:
                        return
                # Reproducir tras Fin/Detener (sesión ya cerrada): nueva
                # sesión para que Estadísticas no pierda este visionado,
                # y _ended deja de estar pegado.
                try:
                    self._ended = False
                    # Al volver a sonar tras el final, el botón grande de
                    # siguiente (visible en EndOfMedia) deja de aplicar.
                    btn_next = getattr(self, "btn_next", None)
                    if btn_next is not None:
                        btn_next.setVisible(False)
                    if self._item is not None and not bool(getattr(self, "_session_open", False)):
                        self._start_session(dict(self._item))
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_widget.py:toggle_play fallo ignorado: %r", exc)
                self._player.play()
        except Exception:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.warning("player: toggle_play falló", exc_info=True)

    def stop(self) -> None:
        """Detener expreso: guarda el progreso anterior y reinicia (H6).

        A diferencia de pausar/volver/cerrar (que conservan la posición),
        tras Detener la siguiente reproducción de ese contenido empieza
        desde cero: se emite ``stopped`` para que Ocio lo recuerde.
        H2: ``_stopping`` evita que las señales tardías guarden el cero.
        """
        if self._player is None:
            return
        # Seek manual del usuario durante una restauración: manda el
        # usuario; se abandona la maquinaria de resume y se persiste su
        # decisión como hasta ahora.
        if self._seeking_resume:
            self._seeking_resume = False
            self._seek_issued = False
            self._pending_resume_ms = None
            self._resume_target_ms = None
            self._stop_resume_timer()
            self._set_status_message("")
        # Detener expreso = reiniciar la próxima vez, también tras
        # reiniciar la app: segundo guardado con marca restart (el
        # primero conserva la posición actual en el historial, H2).
        self._abandoned_resume_ms = None
        self._emit_save(force=True)
        self._emit_save(force=True, restart=True)
        self._advance_playback_state("stop")
        self._stopping = True
        try:
            self._player.stop()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:stop fallo ignorado: %r", exc)
            self._stopping = False
            return
        # Detener expreso: la miniatura PiP no debe quedar flotando.
        try:
            self.exit_pip_video()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:stop fallo ignorado: %r", exc)
        if self._item is not None:
            try:
                self.stopped.emit(dict(self._item))
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_widget.py:stop fallo ignorado: %r", exc)
        # Fase A: Detener expreso cierra la sesión (aislado, idempotente).
        try:
            self._close_session()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:stop fallo ignorado: %r", exc)
        # Fase 4: Detener cierra la tarjeta (episodio terminado).
        try:
            self._cancel_next_timers()
            btn_next = getattr(self, "btn_next", None)
            if btn_next is not None:
                btn_next.setVisible(False)
            for card in self._next_cards():
                try:
                    card.hide_card()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_widget.py:stop fallo ignorado: %r", exc)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:stop fallo ignorado: %r", exc)
        # Detenido: la inhibición cae tras la gracia (replay sin huecos).
        try:
            self._sync_idle_inhibit()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:stop fallo ignorado: %r", exc)
        try:
            self._sync_mouse_led()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:stop fallo ignorado: %r", exc)

    # -- Velocidad de reproducción -------------------------------------
    # Escala cerrada (core.config.PLAYBACK_RATES), persistida en
    # ``media.playback_rate`` de core.config via la senal
    # ``playback_rate_changed`` (el bridge persiste, como el volumen).
    # El boton de la barra cicla y [ / ] bajan/suben. Se reaplica en
    # cada open_item (el backend reinicia la tasa al cambiar la fuente).

    def _loaded_playback_rate(self) -> float:
        rate = getattr(self, "_playback_rate", None)
        if rate is None:
            _legacy = False
            try:
                from core.config import read_persisted_media_value, sanitize_playback_rate

                # Sin fusionar defaults: None = nunca escrita.
                raw = read_persisted_media_value("playback_rate")
                if raw is None:
                    # Migracion: la tasa vivia en QSettings
                    # (media/playback_rate) antes de pasar a config.
                    from PySide6.QtCore import QSettings

                    raw = QSettings("DevHub", "DevHub").value("media/playback_rate")
                    _legacy = raw is not None
                rate = sanitize_playback_rate(raw)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_widget.py:_loaded_playback_rate fallo ignorado: %r", exc)
                rate = 1.0
            self._playback_rate = rate
            if _legacy:
                # Una sola migracion: el bridge persiste la tasa en
                # config al recibir la senal (y realinea memoria).
                try:
                    self.playback_rate_changed.emit(float(rate))
                except Exception as exc:  # noqa: BLE001 - sin migrar si falla
                    logger.debug(
                        "ui/player_widget.py:_loaded_playback_rate migracion fallo ignorado: %r",
                        exc,
                    )
        return float(rate)

    def set_playback_rate(self, rate: float) -> None:
        """Fija la tasa sin persistir (la reaplica el bridge al abrir)."""
        try:
            from core.config import sanitize_playback_rate

            rate = sanitize_playback_rate(rate)
        except Exception:  # noqa: BLE001 - nunca lanza: normal por defecto
            rate = 1.0
        self._playback_rate = rate
        self._apply_playback_rate()
        self._sync_rate_buttons()

    def _set_playback_rate(self, rate: float) -> None:
        try:
            from core.config import sanitize_playback_rate

            rate = sanitize_playback_rate(rate)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_set_playback_rate fallo ignorado: %r", exc)
            rate = 1.0
        self._playback_rate = rate
        self._apply_playback_rate()
        self._sync_rate_buttons()
        try:
            self.playback_rate_changed.emit(float(rate))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: sin persistir si falla
            logger.debug("ui/player_widget.py:_set_playback_rate fallo ignorado: %r", exc)

    def _apply_playback_rate(self) -> None:
        # Activo y gemelo: el precargado debe sonar a la tasa elegida
        # cuando el intercambio lo convierta en activo.
        for player in (
            getattr(self, "_player", None),
            getattr(self, "_player_twin", None),
        ):
            try:
                if player is not None:
                    player.setPlaybackRate(self._loaded_playback_rate())
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_widget.py:_apply_playback_rate fallo ignorado: %r", exc)

    def _cycle_playback_rate(self, direction: int = 1) -> None:
        try:
            from core.config import PLAYBACK_RATES, sanitize_playback_rate

            rates = list(PLAYBACK_RATES)
            current = sanitize_playback_rate(self._loaded_playback_rate())
            try:
                idx = rates.index(current)
            except ValueError:
                idx = rates.index(1.0)
            step = 1 if direction >= 0 else -1
            self._set_playback_rate(rates[(idx + step) % len(rates)])
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_cycle_playback_rate fallo ignorado: %r", exc)

    def _sync_rate_buttons(self) -> None:
        rate = self._loaded_playback_rate()
        for attr in ("_emb_bar", "_fs_overlay"):
            try:
                bar = getattr(self, attr, None)
                setter = getattr(bar, "set_playback_rate", None) if bar is not None else None
                if callable(setter):
                    setter(rate)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_widget.py:_sync_rate_buttons fallo ignorado: %r", exc)

    # -- Gapless musical (doble player) --------------------------------
    # El gemelo precarga el siguiente tema (pausado); en el EOF
    # musical se intercambian los pares activo/gemelo y el nuevo
    # activo suena ya cargado. El puente (OcioTab) sincroniza la cola
    # al recibir track_finished vía ``_gapless_swapped_path`` y
    # provee el siguiente mediante ``_gapless_next_provider``.

    def _sync_twin_audio_from_active(self) -> None:
        """Copia volumen/mute/dispositivo del activo al gemelo."""
        try:
            src = getattr(self, "_audio_active", None)
            dst = getattr(self, "_audio_twin", None)
            if src is None or dst is None:
                return
            try:
                dst.setVolume(src.volume())
            except Exception as exc:  # noqa: BLE001 - el swap reintenta al sonar
                logger.debug("ui/player_widget.py: fallo ignorado %r", exc)
            try:
                dst.setMuted(src.isMuted())
            except Exception as exc:  # noqa: BLE001 - idem
                logger.debug("ui/player_widget.py: fallo ignorado %r", exc)
            try:
                dst.setDevice(src.device())
            except Exception as exc:  # noqa: BLE001 - idem
                logger.debug("ui/player_widget.py: fallo ignorado %r", exc)
            try:
                # La tasa tambien viaja al gemelo: al intercambiarse
                # pasa a activo sin reapertura que la reaplique.
                _twin_player = getattr(self, "_player_twin", None)
                if _twin_player is not None:
                    _twin_player.setPlaybackRate(self._loaded_playback_rate())
            except Exception as exc:  # noqa: BLE001 - el swap reintenta al sonar
                logger.debug("ui/player_widget.py: fallo ignorado %r", exc)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_sync_twin_audio fallo ignorado: %r", exc)

    def _preload_gapless(self, item: dict[str, Any]) -> None:
        """Carga ``item`` (pausado) en el player libre para el EOF."""
        try:
            twin = getattr(self, "_player_twin", None)
            path = str(item.get("path") or "") if isinstance(item, dict) else ""
            if twin is None or not path:
                self._gapless_preloaded_item = None
                self._gapless_preloaded_path = ""
                return
            from PySide6.QtCore import QUrl

            self._sync_twin_audio_from_active()
            try:
                twin.setPlaybackRate(self._loaded_playback_rate())
            except Exception as exc:  # noqa: BLE001 - la tasa se reaplica al sonar
                logger.debug("ui/player_widget.py: fallo ignorado %r", exc)
            twin.setSource(QUrl.fromLocalFile(path))
            try:
                twin.pause()
            except Exception as exc:  # noqa: BLE001 - setSource ya deja el medio parado
                logger.debug("ui/player_widget.py: fallo ignorado %r", exc)
            self._gapless_preloaded_item = dict(item)
            self._gapless_preloaded_path = path
        except Exception as exc:  # noqa: BLE001 - nunca lanza: sin precarga = flujo EOF normal
            logger.debug("ui/player_widget.py:_preload_gapless fallo ignorado: %r", exc)
            self._gapless_preloaded_item = None
            self._gapless_preloaded_path = ""

    def _gapless_try_swap(self) -> bool:
        """Intenta el intercambio EOF con el tema precargado.

        True si el gemelo pasó a activo y suena el siguiente tema. El
        llamante (EOF) ya guardó el progreso del tema terminado; aquí
        solo se conmuta la maquinaria y se precarga el posterior.
        """
        try:
            if str(getattr(self, "_next_source", "") or "") != "music":
                return False
            if not bool(getattr(self, "_is_audio_mode", False)):
                return False
            twin = getattr(self, "_player_twin", None)
            preloaded = getattr(self, "_gapless_preloaded_item", None)
            pre_path = str(getattr(self, "_gapless_preloaded_path", "") or "")
            if twin is None or not isinstance(preloaded, dict) or not pre_path:
                return False
            if str(preloaded.get("path") or "") != pre_path:
                return False
            active = getattr(self, "_player_active", None)
            if active is None or active is twin:
                return False
            self._sync_twin_audio_from_active()
            # Intercambio de pares (player + salida de audio).
            self._player_active, self._player_twin = twin, active
            self._audio_active, self._audio_twin = (
                getattr(self, "_audio_twin", None),
                getattr(self, "_audio_active", None),
            )
            self._gapless_swapped_path = pre_path
            self._gapless_preloaded_item = None
            self._gapless_preloaded_path = ""
            self._item = dict(preloaded)
            # El siguiente quedó como «siguiente» conocido; el puente
            # lo refrescará al sincronizar la cola.
            self._next_item = None
            self._ended = False
            self._position_ms = 0
            # Medio precargado y listo: las pistas del tema nuevo ya
            # existen, aunque su LoadedMedia se emitió como libre.
            self._media_loaded = True
            try:
                self._reset_track_combos()
                self._refresh_track_combos()
            except Exception as exc:  # noqa: BLE001 - sin pistas si falla
                logger.debug("ui/player_widget.py:_gapless_try_swap pistas fallo ignorado: %r", exc)
            # Cabecera Now Playing (titulo/artista/album y caratula):
            # sin reapertura, nadie la refresca salvo este intercambio.
            try:
                self._apply_audio_mode()
            except Exception as exc:  # noqa: BLE001 - cosmetico si falla
                logger.debug(
                    "ui/player_widget.py:_gapless_try_swap cabecera fallo ignorado: %r", exc
                )
            try:
                self._duration_ms = int(twin.duration() or 0)
            except Exception:  # noqa: BLE001 - durationChanged lo pondrá
                self._duration_ms = 0
            try:
                self.time_current.setText(format_time_ms(0))
                self.seek_slider.setRange(0, max(0, int(self._duration_ms or 0)))
                self.seek_slider.setValue(0)
                self.time_total.setText(
                    format_time_ms(self._duration_ms) if self._duration_ms > 0 else "—"
                )
            except Exception as exc:  # noqa: BLE001 - la UI se realinea al tick
                logger.debug("ui/player_widget.py: fallo ignorado %r", exc)
            twin.play()
            # Precargar el posterior del tema que ahora suena.
            provider = getattr(self, "_gapless_next_provider", None)
            if callable(provider):
                try:
                    following = provider(dict(preloaded))
                except Exception:  # noqa: BLE001 - sin proveedor, sin precarga
                    following = None
                if isinstance(following, dict) and following.get("path"):
                    self._next_item = dict(following)
                    self._preload_gapless(following)
            try:
                self._refresh_series_buttons()
            except Exception as exc:  # noqa: BLE001 - cosmetico si falla
                logger.debug(
                    "ui/player_widget.py:_gapless_try_swap botones fallo ignorado: %r", exc
                )
            return True
        except Exception as exc:  # noqa: BLE001 - nunca lanza: flujo EOF normal
            logger.debug("ui/player_widget.py:_gapless_try_swap fallo ignorado: %r", exc)
            return False

    def _gapless_cancel_swap(self) -> None:
        """Deshace un swap recién hecho (la precargada ya no vale)."""
        try:
            from PySide6.QtCore import QUrl

            twin = getattr(self, "_player_twin", None)
            active = getattr(self, "_player_active", None)
            if active is not None:
                try:
                    active.stop()
                except Exception as exc:  # noqa: BLE001 - el puente reabre enseguida
                    logger.debug("ui/player_widget.py: fallo ignorado %r", exc)
            if twin is not None:
                try:
                    twin.setSource(QUrl())
                except Exception as exc:  # noqa: BLE001 - sin limpiar: se sobrescribe
                    logger.debug("ui/player_widget.py: fallo ignorado %r", exc)
            self._gapless_preloaded_item = None
            self._gapless_preloaded_path = ""
            self._gapless_swapped_path = ""
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_gapless_cancel_swap fallo ignorado: %r", exc)

    def set_skip_interval_seconds(self, seconds: int) -> None:
        """Fija el salto rápido ± (media.skip_interval_seconds).

        Propaga a la barra embebida, al overlay FS y a la ventana FS
        (teclas ←/→). OcioTab lo sincroniza al abrir; Ajustes lo aplica
        en caliente. Nunca lanza.
        """
        try:
            from core.config import sanitize_skip_interval

            secs = sanitize_skip_interval(seconds)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback + log
            logger.debug("ui/player_widget.py:set_skip_interval_seconds fallo ignorado: %r", exc)
            secs = 20
        self._skip_ms = secs * 1000
        for target in (
            getattr(self, "_emb_bar", None),
            getattr(self, "_fs_overlay", None),
            getattr(self, "_fs_window", None),
        ):
            setter = getattr(target, "set_skip_interval_ms", None)
            if callable(setter):
                try:
                    setter(self._skip_ms)
                except Exception as exc:  # noqa: BLE001 - nunca lanza
                    logger.debug(
                        "ui/player_widget.py:set_skip_interval_seconds propagación ignorada: %r",
                        exc,
                    )

    def seek_by(self, delta_ms: int) -> None:
        """Desplaza la posición en ``delta_ms`` (p. ej. ±salto rápido).

        Reutiliza la vía única de búsqueda (``request_seek``):
        un solo ``setPosition()``, sincronización normal/fullscreen y
        guardado forzado. No altera reproducción ni volumen.

        Protecciones: sin player no hace nada; durante la
        restauración (``_seeking_resume``) o la parada (``_stopping``)
        la pulsación se ignora para no interferir con la confirmación
        del resume ni persistir valores prematuros.
        """
        if self._player is None:
            return
        if self._seeking_resume or self._stopping:
            return
        try:
            delta = int(delta_ms)
        except (TypeError, ValueError):
            return
        if not delta:
            return
        try:
            base = int(self._position_ms or 0)
        except (TypeError, ValueError):
            return
        try:
            if self._duration_ms > 0:
                target = max(0, min(int(self._duration_ms), base + delta))
            else:
                target = max(0, base + delta)
        except (TypeError, ValueError):
            return
        self.request_seek(target, origin="button")

    def toggle_mute(self) -> None:
        if self._audio is None:
            return
        try:
            muted = bool(self._audio.isMuted())
            if not muted:
                try:
                    self._muted_before = float(self._audio.volume())
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_widget.py:toggle_mute fallo ignorado: %r", exc)
            self._audio.setMuted(not muted)
            self._refresh_mute_icon()
            if self._fs_overlay is not None:
                try:
                    self._fs_overlay.set_muted(not muted)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_widget.py:toggle_mute fallo ignorado: %r", exc)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:toggle_mute fallo ignorado: %r", exc)
        self._emit_playback_state()

    # -- Inhibición de bloqueo/suspensión (solo FS + play) ------------

    # -- pantalla completa dedicada (opción A) ------------------------

    # -- overlay embebido (controles sobre el vídeo) -------------------

    def eventFilter(self, watched, event) -> bool:  # noqa: N802 (firma Qt)
        try:
            if self._ef_key_press(watched, event):
                return True
            self._ef_child_added(watched, event)
            self._ef_fs_geometry(watched, event)
            if self._ef_fs_mouse(watched, event):
                return True
            self._ef_embedded_geometry(watched, event)
            self._ef_window_state(watched, event)
            if self._ef_embedded_click(watched, event):
                return True
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:eventFilter fallo ignorado: %r", exc)
        try:
            return super().eventFilter(watched, event)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:eventFilter fallo ignorado: %r", exc)
            return False

    def _ef_key_press(self, watched, event) -> bool:
        from PySide6.QtCore import QEvent

        # Atajos embebidos (Fase 1): interceptar KeyPress de toda la
        # app, pero consumir SOLO si el reproductor actúa (visible,
        # con item, sin FS, sin text-edit focuseado, sin Ctrl/Alt).
        # Si _handle_player_key declina, el evento sigue su curso.
        if event is not None and event.type() == QEvent.Type.KeyPress:
            try:
                _mods = event.modifiers()
                _blocked = (
                    Qt.KeyboardModifier.ControlModifier
                    | Qt.KeyboardModifier.AltModifier
                    | Qt.KeyboardModifier.MetaModifier
                )
                # Flags PySide6: int() no vale, & directo sí.
                if not (_mods & _blocked):
                    _action = _PLAYER_KEY_ACTIONS.get(event.key())
                    if _action is not None and self._handle_player_key(_action):
                        return True
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_widget.py:_ef_key_press fallo ignorado: %r", exc)
        return False

    def _ef_child_added(self, watched, event) -> bool:
        from PySide6.QtCore import QEvent

        if event is not None and event.type() == QEvent.Type.ChildAdded:
            # Hijo tardío (p. ej. el contenedor interno de Qt6 al
            # empezar a reproducir): rastrearlo al instante.
            try:
                _flash = getattr(self, "_fs_flash", None)
                if self._fs_window is not None and watched in (
                    self._fs_window,
                    self._fs_window.video_widget,
                    self._fs_overlay,
                    self._fs_title,
                    _flash,
                ):
                    self._install_fs_tracking(event.child())
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_widget.py:_ef_child_added fallo ignorado: %r", exc)
            # Embebido: el hijo interno de QVideoWidget también
            # necesita tracking para el clic central.
            try:
                _emb_video = getattr(self, "_video", None)
                _emb_container = getattr(self, "video_container", None)
                if watched in (_emb_video, _emb_container) and watched is not None:
                    self._install_fs_tracking(event.child())
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_widget.py:_ef_child_added fallo ignorado: %r", exc)
        return False

    def _ef_fs_geometry(self, watched, event) -> bool:
        from PySide6.QtCore import QEvent

        if (
            event is not None
            and bool(getattr(self, "_is_fullscreen", False))
            and self._fs_window is not None
            and watched is self._fs_window
            and event.type() in (QEvent.Type.Resize, QEvent.Type.Move, QEvent.Type.Show)
        ):
            # Las OSDs son top-level: siguen la geometría de la ventana.
            try:
                if self._fs_overlay is not None and self._fs_overlay.isVisible():
                    self._fs_window.place_overlay(self._fs_overlay)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_widget.py:_ef_fs_geometry fallo ignorado: %r", exc)
            try:
                if self._fs_title is not None and self._fs_title.isVisible():
                    self._fs_window.place_title(self._fs_title)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_widget.py:_ef_fs_geometry fallo ignorado: %r", exc)
            try:
                _flash = getattr(self, "_fs_flash", None)
                if _flash is not None and _flash.isVisible():
                    self._fs_window.place_flash(_flash)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_widget.py:_ef_fs_geometry fallo ignorado: %r", exc)
            # Fase 4: la tarjeta sigue la geometría igual que las demás.
            try:
                self._place_fs_card()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_widget.py:_ef_fs_geometry fallo ignorado: %r", exc)
        return False

    def _ef_fs_mouse(self, watched, event) -> bool:
        from PySide6.QtCore import QEvent

        if (
            self._is_fullscreen
            and self._fs_window is not None
            and event is not None
            and event.type()
            in (
                QEvent.Type.MouseMove,
                QEvent.Type.HoverMove,
                QEvent.Type.MouseButtonPress,
                QEvent.Type.Wheel,
            )
        ):
            # Clic izquierdo sobre el vídeo = play/pausa (estilo
            # Netflix/VLC). Doble clic sigue saliendo (señal propia
            # de FullscreenWindow): el doble toggle previo se anula.
            try:
                if event.type() == QEvent.Type.MouseButtonPress:
                    from PySide6.QtCore import Qt as _Qt

                    try:
                        button = event.button()
                    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                        logger.debug("ui/player_widget.py:_ef_fs_mouse fallo ignorado: %r", exc)
                        button = None
                    is_left = button == _Qt.MouseButton.LeftButton
                    if is_left:
                        try:
                            video = self._fs_window.video_widget
                        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                            logger.debug("ui/player_widget.py:_ef_fs_mouse fallo ignorado: %r", exc)
                            video = None
                        video_kids: tuple = ()
                        try:
                            if video is not None:
                                video_kids = tuple(video.findChildren(QWidget))
                        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                            logger.debug("ui/player_widget.py:_ef_fs_mouse fallo ignorado: %r", exc)
                            video_kids = ()
                        if (
                            watched is self._fs_window
                            or watched is video
                            or (video_kids and watched in video_kids)
                        ):
                            # No interferir con el menú contextual
                            # (clic derecho) ni con la OSD.
                            # Consumir el evento: este filtro vive en
                            # la app, el hijo interno, el vídeo y la
                            # ventana. Sin consumir, la propagación
                            # re-dispara toggle_play() en cada nivel
                            # (4 veces por clic: pausa+play, neto
                            # nulo) y el clic parecía no hacer nada.
                            self.toggle_play()
                            self._on_fs_activity()
                            return True
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_widget.py:_ef_fs_mouse fallo ignorado: %r", exc)
            self._on_fs_activity()
        return False

    def _ef_embedded_geometry(self, watched, event) -> bool:
        from PySide6.QtCore import QEvent

        if (
            not bool(getattr(self, "_is_fullscreen", False))
            and event is not None
            and event.type() in (QEvent.Type.Resize, QEvent.Type.Move, QEvent.Type.Show)
        ):
            # El flash embebido es top-level: sigue al vídeo.
            try:
                _flash = getattr(self, "_fs_flash", None)
                _container = getattr(self, "video_container", None)
                _video = getattr(self, "_video", None)
                if (
                    _flash is not None
                    and _flash.isVisible()
                    and watched in (_container, _video)
                    and watched is not None
                ):
                    self._place_embedded_flash(_flash)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_widget.py:_ef_embedded_geometry fallo ignorado: %r", exc)
            # La OSD embebida también es top-level: sigue al vídeo
            # y a la ventana principal (mover la ventana cambia el
            # mapToGlobal sin emitir Resize/Move en los hijos).
            try:
                _container = getattr(self, "video_container", None)
                _tracked = getattr(self, "_emb_win_tracked", None)
                if watched in (_container, getattr(self, "_video", None), _tracked):
                    self._sync_emb_overlay()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_widget.py:_ef_embedded_geometry fallo ignorado: %r", exc)
        return False

    def _ef_window_state(self, watched, event) -> bool:
        from PySide6.QtCore import QEvent

        if event is not None and event.type() in (
            QEvent.Type.WindowStateChange,
            QEvent.Type.Hide,
        ):
            # Minimizar/ocultar la ventana: re-sincronizar la OSD.
            try:
                _tracked = getattr(self, "_emb_win_tracked", None)
                if watched is _tracked:
                    self._sync_emb_overlay()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_widget.py:_ef_window_state fallo ignorado: %r", exc)
        return False

    def _ef_embedded_click(self, watched, event) -> bool:
        from PySide6.QtCore import QEvent

        if (
            not bool(getattr(self, "_is_fullscreen", False))
            and event is not None
            and event.type() == QEvent.Type.MouseButtonPress
        ):
            # Clic izquierdo central en embebido = play/pausa.
            # El clic derecho se reserva al menú de pistas.
            try:
                from PySide6.QtCore import Qt as _Qt

                try:
                    button = event.button()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_widget.py:_ef_embedded_click fallo ignorado: %r", exc)
                    button = None
                if button == _Qt.MouseButton.LeftButton:
                    _container = getattr(self, "video_container", None)
                    _video = getattr(self, "_video", None)
                    _kids: tuple = ()
                    try:
                        if _video is not None:
                            _kids = tuple(_video.findChildren(QWidget))
                    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                        logger.debug(
                            "ui/player_widget.py:_ef_embedded_click fallo ignorado: %r", exc
                        )
                        _kids = ()
                    _kids2: tuple = ()
                    try:
                        if _container is not None:
                            _kids2 = tuple(_container.findChildren(QWidget))
                    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                        logger.debug(
                            "ui/player_widget.py:_ef_embedded_click fallo ignorado: %r", exc
                        )
                        _kids2 = ()
                    candidates = {_container, _video} | set(_kids) | set(_kids2)
                    candidates.discard(None)
                    if watched in candidates:
                        # Consumir: mismo filtro que en fullscreen,
                        # instalado en app/contenedor/vídeo/hijo
                        # interno. Sin consumir, cada nivel de la
                        # propagación volvía a alternar play/pausa
                        # (4 toggles por clic, efecto neto nulo).
                        self.toggle_play()
                        return True
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_widget.py:_ef_embedded_click fallo ignorado: %r", exc)
        return False

    # -- slots de la barra compartida (embebida y FS) ------------------
    def _connect_controls_bar(self, bar, *, embedded: bool) -> None:
        """Conecta las señales de una barra (ControlOverlay) una vez.

        Embebida: fullscreen_requested entra en pantalla completa.
        FS: exit_requested sale (semántica histórica del overlay).
        """
        try:
            bar.play_toggled.connect(self.toggle_play)
            bar.seek_requested.connect(lambda v, _bar=bar: self._on_bar_seek(v, _bar))
            bar.skip_requested.connect(lambda d, _bar=bar: self._on_bar_skip(d, _bar))
            bar.volume_changed.connect(lambda v, _bar=bar: self._on_bar_volume(v, _bar))
            bar.mute_toggled.connect(self.toggle_mute)
            bar.next_requested.connect(self._on_next_clicked)
            bar.stop_requested.connect(self.stop)
            bar.rate_cycle_requested.connect(lambda: self._cycle_playback_rate(1))
            self._sync_rate_buttons()
            bar.folder_requested.connect(self._open_item_folder)
            try:
                bar.move_library_requested.connect(lambda: self.move_to_library_requested.emit())
            except Exception as exc:  # noqa: BLE001 - barra sin señal: sin botón
                logger.debug(
                    "ui/player_widget.py:_connect_controls_bar mover fallo ignorado: %r", exc
                )
            try:
                bar.resume_restart_requested.connect(self.start_from_beginning)
            except Exception as exc:  # noqa: BLE001 - barra sin señal: sin botón
                logger.debug(
                    "ui/player_widget.py:_connect_controls_bar resume fallo ignorado: %r", exc
                )
            bar.output_requested.connect(
                lambda _bar=bar: self._show_audio_settings_menu_from_button(_bar.btn_output)
            )
            bar.tracks_requested.connect(
                lambda _bar=bar: self._show_track_menu_from_button(_bar.btn_tracks)
            )
            if embedded:
                bar.fullscreen_requested.connect(self.toggle_fullscreen)
            else:
                bar.exit_requested.connect(self.exit_fullscreen)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_connect_controls_bar fallo ignorado: %r", exc)

    def _on_bar_seek(self, value: int, bar=None) -> None:
        # La barra emite seek_requested tanto al arrastrar (slider
        # pisado) como al soltar. Solo el soltado fuerza el envío final.
        try:
            slider = getattr(bar, "seek_slider", None)
            down = bool(slider.isSliderDown()) if slider is not None else True
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_on_bar_seek fallo ignorado: %r", exc)
            down = True
        is_fs_bar = bool(bar is not None and not getattr(bar, "_embedded", True))
        try:
            if down:
                origin = "fs_slider" if is_fs_bar else "slider"
            else:
                origin = "release"
            self.request_seek(value, origin=origin)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_on_bar_seek fallo ignorado: %r", exc)
        if is_fs_bar:
            self._on_fs_activity()

    def _on_bar_skip(self, delta: int, bar=None) -> None:
        self.seek_by(delta)
        if bar is not None and not getattr(bar, "_embedded", True):
            self._on_fs_activity()

    def _on_bar_volume(self, value: int, bar=None) -> None:
        try:
            blocked = self.volume_slider.blockSignals(True)
            try:
                self.volume_slider.setValue(max(0, min(200, int(value))))
            finally:
                self.volume_slider.blockSignals(blocked)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_on_bar_volume fallo ignorado: %r", exc)
        self._on_volume_changed(value)
        if bar is not None and not getattr(bar, "_embedded", True):
            self._on_fs_activity()

    # Compat: nombres históricos de los slots FS.

    # ------------------------------------------------------------------
    # Slots internos
    # ------------------------------------------------------------------
    def _on_back(self) -> None:
        self.stop_and_save()
        # Fase A: Volver cierra la sesión (aislado, idempotente).
        try:
            self._close_session()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_on_back fallo ignorado: %r", exc)
        # Fase 4: Volver cierra la tarjeta (aislado).
        try:
            self._cancel_next_timers()
            for card in self._next_cards():
                try:
                    card.hide_card()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_widget.py:_on_back fallo ignorado: %r", exc)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_on_back fallo ignorado: %r", exc)
        self.back_requested.emit()

    def _on_prev_clicked(self) -> None:
        """«Anterior» (música): decide OcioTab (reiniciar tema o previa)."""
        try:
            self.prev_requested.emit()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_on_prev_clicked fallo ignorado: %r", exc)

    def _on_next_clicked(self) -> None:
        nxt = dict(self._next_item) if self._next_item else {}
        # Música: manda la cola de OcioTab (orden vivo: shuffle/repeat/
        # borradas); el precomputado al abrir solo orienta la UI. Sin
        # precomputado se emite {} y el puente avanza la cola igualmente
        # (p. ej. repeat-all en el último tema o cola crecida tras abrir
        # el tema). En vídeo sin siguiente no hay nada que pedir.
        _cur_kind = str((self._item or {}).get("kind") or "")
        _is_music = _cur_kind == "music" or str(nxt.get("kind") or "") == "music"
        if not nxt and not _is_music:
            return
        # Política A (solo vídeo): con la ventana principal oculta/
        # minimizada y sin PiP activa, la cuenta atrás no autoavanza
        # (sería sonido sin imagen ni cancelación posible). Se cancela
        # sin rearmar; al restaurar, la tarjeta queda en su estado
        # manual. En música NO aplica: avanzar minimizado es justo lo
        # que se pide con las teclas multimedia y la mini-barra.
        if not _is_music:
            try:
                _win = self.window()
                _oculta = _win is not self and (_win.isMinimized() or not _win.isVisible())
                if _oculta and not bool(getattr(self, "_is_pip", False)):
                    self._on_next_cancel()
                    return
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_widget.py:_on_next_clicked oculto fallo ignorado: %r", exc)
        # Fase 4: parar cuentas antes de emitir (un solo next_requested).
        try:
            self._cancel_next_timers()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_on_next_clicked fallo ignorado: %r", exc)
        self.stop_and_save()
        # Fase A: cambio de episodio cierra la sesión (aislado).
        try:
            self._close_session()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_on_next_clicked fallo ignorado: %r", exc)
        self.next_requested.emit(nxt)

    def request_seek(self, target_ms: int, *, origin: str = "slider") -> bool:
        """Vía única de seeks manuales. Nunca lanza; devuelve si se envió.

        Orígenes:
        - ``"slider"`` / ``"fs_slider"``: arrastre (agarre de la barra).
          Abandona un resume en curso (manda el usuario) y limita los
          ``setPosition`` reales a 1 cada ``MANUAL_SEEK_THROTTLE_MS``; el
          resto solo actualiza la UI y queda pendiente para el soltado.
        - ``"release"``: soltado de la barra. Envía siempre el pendiente.
        - ``"button"`` / ``"keyboard"``: saltos discretos (±20 s, teclas).
          Se ignoran durante resume/parada (no interferir con la
          confirmación del resume ni persistir transitorios).

        Siempre: clamp a ``[0, duration]``, UI optimista en ambas vistas,
        guardado forzado y aviso a la tarjeta del siguiente.
        """
        if self._player is None:
            return False
        try:
            target = max(0, int(target_ms))
        except (TypeError, ValueError):
            return False
        # Cualquier seek pedido por el usuario (o por un salto de
        # capítulo) retira el aviso de reanudación: ya no describe dónde
        # estamos. El resume interno no pasa por aquí (setPosition directo).
        self._hide_resume_notice()
        _was_seeking_resume = bool(getattr(self, "_seeking_resume", False))
        if origin in ("slider", "fs_slider", "release"):
            # Seek manual = decisión explícita del usuario: deja de
            # proteger el objetivo de un resume abandonado (Fase 1).
            self._abandoned_resume_ms = None
            # El usuario toma el control durante una restauración.
            if self._seeking_resume:
                try:
                    self._abandon_resume(start_playback=False)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_widget.py:request_seek fallo ignorado: %r", exc)
                    self._seeking_resume = False
                    self._seek_issued = False
                    self._pending_resume_ms = None
                    self._resume_target_ms = None
                    try:
                        self._set_status_message("")
                    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                        logger.debug("ui/player_widget.py:request_seek fallo ignorado: %r", exc)
        else:
            # Saltos discretos: basta el backend; el guardado y la tarjeta
            # ya toleran item ausente (no-op). Solo resume/parada vetan.
            if self._seeking_resume or self._stopping:
                return False
            # Salto discreto aceptado: decisión explícita (ver arriba).
            self._abandoned_resume_ms = None
        try:
            if self._duration_ms > 0:
                target = max(0, min(int(self._duration_ms), target))
        except (TypeError, ValueError):
            pass
        if (
            origin == "release"
            and not _was_seeking_resume
            and getattr(self, "_pending_manual_seek_ms", None) is None
            and target == getattr(self, "_last_sent_seek_ms", None)
        ):
            # Clic sin arrastre: el press ya envió este mismo destino
            # (con el fix de ClickSeekSlider). Soltar no debe repetir
            # setPosition ni guardado para el mismo valor.
            return True
        if origin in ("slider", "fs_slider"):
            # Anti-tormenta: el soltado ("release") siempre envía.
            try:
                now_seek = time.monotonic() * 1000.0
                last_seek = float(getattr(self, "_last_manual_seek_ms", 0.0) or 0.0)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_widget.py:request_seek fallo ignorado: %r", exc)
                now_seek, last_seek = 0.0, 0.0
            if now_seek - last_seek < MANUAL_SEEK_THROTTLE_MS:
                self._pending_manual_seek_ms = target
                try:
                    self._position_ms = target
                    self.time_current.setText(format_time_ms(self._position_ms))
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_widget.py:request_seek fallo ignorado: %r", exc)
                return True
            try:
                self._last_manual_seek_ms = now_seek
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_widget.py:request_seek fallo ignorado: %r", exc)
        sent = False
        try:
            self._player.setPosition(target)
            sent = True
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:request_seek fallo ignorado: %r", exc)
            sent = False
        if sent:
            self._last_sent_seek_ms = target
            if self._pending_manual_seek_ms == target:
                self._pending_manual_seek_ms = None
            self._position_ms = target
            try:
                self.time_current.setText(format_time_ms(self._position_ms))
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_widget.py:request_seek fallo ignorado: %r", exc)
            if self._fs_overlay is not None and self._is_fullscreen:
                try:
                    self._fs_overlay.set_position(self._position_ms, int(self._duration_ms or 0))
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_widget.py:request_seek fallo ignorado: %r", exc)
            # Fase 1: buscar atrás desde el final deja de ser "terminado"
            # (antes _ended quedaba pegado y la tarjeta no se ocultaba).
            # El botón grande "Reproducir siguiente" tampoco debe quedar
            # visible: solo se muestra al terminar (EndOfMedia).
            try:
                if bool(getattr(self, "_ended", False)) and (
                    int(self._duration_ms or 0) <= 0 or target < int(self._duration_ms or 0)
                ):
                    self._ended = False
                    btn_next = getattr(self, "btn_next", None)
                    if btn_next is not None:
                        btn_next.setVisible(False)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_widget.py:request_seek fallo ignorado: %r", exc)
            self._emit_save(force=True)
            # Seek atrás durante la cuenta la cancela (aislado).
            try:
                self._note_manual_seek(target)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_widget.py:request_seek fallo ignorado: %r", exc)
            return True
        # Backend rechazó el seek: la UI ya muestra el destino; el
        # siguiente positionChanged la realinea. Se guarda igualmente.
        try:
            self._emit_save(force=True)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:request_seek fallo ignorado: %r", exc)
        return False

    def _on_slider_released(self) -> None:
        """Soltado de la barra: envía el seek pendiente si lo hay."""
        try:
            pending = getattr(self, "_pending_manual_seek_ms", None)
            if pending is None:
                return
            if pending == getattr(self, "_last_sent_seek_ms", None):
                self._pending_manual_seek_ms = None
                return
            self.request_seek(int(pending), origin="release")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_on_slider_released fallo ignorado: %r", exc)

    def _stop_resume_timer(self) -> None:
        try:
            timer = getattr(self, "_resume_timer", None)
            if timer is not None:
                timer.stop()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_stop_resume_timer fallo ignorado: %r", exc)

    def _on_resume_timeout(self) -> None:
        """El backend no honró el resume a tiempo: reproducir sin clavar.

        No destruye el progreso en disco (abandon nunca guarda); informa
        en la barra de estado en vez de dejar «Reanudando…» eternamente.
        """
        try:
            if not bool(getattr(self, "_seeking_resume", False)):
                return
            try:
                self._set_status_message("Reanudación lenta: empezando desde el inicio…")
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_widget.py:_on_resume_timeout fallo ignorado: %r", exc)
            self._abandon_resume(start_playback=True)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_on_resume_timeout fallo ignorado: %r", exc)

    def _on_volume_changed(self, value: int) -> None:
        try:
            percent = max(0, min(200, int(value)))
        except (TypeError, ValueError):
            return
        self._volume_percent = percent
        # Aviso a OcioTab para persistir media.volume. Se emite también
        # sin backend de audio (tests/sin Multimedia): es la intención
        # del usuario, no el estado del dispositivo.
        try:
            self.volume_changed.emit(percent)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_on_volume_changed fallo ignorado: %r", exc)
        if self._audio is None:
            return
        try:
            self._audio.setVolume(min(percent, 100) / 100.0)
            if percent == 0:
                # Volumen a cero = silenciado también en el icono/estado.
                self._audio.setMuted(True)
            elif bool(self._audio.isMuted()):
                self._audio.setMuted(False)
            self._refresh_mute_icon()
            if self._fs_overlay is not None:
                try:
                    muted = bool(self._audio.isMuted())
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_widget.py:_on_volume_changed fallo ignorado: %r", exc)
                    muted = False
                try:
                    # show_value: si el cambio vino del usuario (p. ej.
                    # atajo ↑/↓ en FS sobre la barra embebida), la barra
                    # FS muestra también su indicador «NN %».
                    self._fs_overlay.set_volume(int(value), muted, show_value=True)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_widget.py:_on_volume_changed fallo ignorado: %r", exc)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_on_volume_changed fallo ignorado: %r", exc)
        try:
            _sched = getattr(self, "_schedule_stream_gain", None)
            if callable(_sched):
                _sched()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_on_volume_changed ganancia fallo ignorado: %r", exc)
        self._emit_playback_state()

    def _sync_emb_remaining(self, position_ms: int, duration_ms: int) -> None:
        """Tiempo restante en la barra embebida (la FS ya lo lleva)."""
        try:
            bar = getattr(self, "_emb_bar", None)
            if bar is not None:
                bar._update_remaining(int(position_ms or 0), int(duration_ms or 0))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_sync_emb_remaining fallo ignorado: %r", exc)

    def _on_position_changed(self, position: int) -> None:
        # Gapless: eventos del player libre (precarga) no tocan nada.
        if not self._sender_is_active_player():
            return
        # H2: durante la parada propia se ignora todo (el cero reseteado
        # por stop() no debe tocar ni la posición ni el historial).
        if self._stopping:
            return
        # Restauración en curso: los ecos previos a la confirmación del
        # seek son transitorios (0, primeros ms). Se ignoran para no
        # machacar el objetivo protegido ni persistirlo.
        if self._seeking_resume and self._resume_target_ms is not None:
            try:
                target = int(self._resume_target_ms)
                echo = int(position)
            except (TypeError, ValueError):
                return
            if position_confirms_resume(
                echo,
                target,
                base_ms=RESUME_CONFIRM_TOLERANCE_MS,
                ratio=RESUME_CONFIRM_RATIO,
            ):
                self._confirm_resume(echo)
                return
            # Aún no confirmado: mostrar el objetivo (el contador nace
            # cerca de la posición recuperada) sin guardar nada; el save
            # inicial de open_item ya persiste el resume.
            self.time_current.setText(format_time_ms(target))
            self._sync_emb_remaining(target, int(self._duration_ms or 0))
            if not self.seek_slider.isSliderDown() and self._duration_ms > 0:
                try:
                    self.seek_slider.setValue(min(target, int(self._duration_ms)))
                except (TypeError, ValueError):
                    pass
            if self._fs_overlay is not None and self._is_fullscreen:
                try:
                    self._fs_overlay.set_position(target, int(self._duration_ms or 0))
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_widget.py:_on_position_changed fallo ignorado: %r", exc)
            return
        try:
            self._position_ms = max(0, int(position))
        except (TypeError, ValueError):
            return
        # Throttle de UI (~4 Hz): el backend emite positionChanged a
        # alta frecuencia y cada setValue/setText fuerza layout+repaint
        # en el hilo UI, compitiendo con el decodificador FFmpeg por
        # software. En pantalla completa se percibía como vídeo
        # "ralentizado" con audio perfecto. El estado interno y el
        # guardado siguen actualizándose; solo se limita el repintado.
        try:
            now_ui = time.monotonic() * 1000.0
            last_ui = float(getattr(self, "_last_ui_update_ms", 0.0) or 0.0)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_on_position_changed fallo ignorado: %r", exc)
            now_ui, last_ui = 0.0, 0.0
        # Refrescar si pasaron 250 ms (100 ms en audio: sin decode de
        # vídeo el seek del transport se veía a saltos) o salto >= 2 s.
        try:
            jump = abs(
                int(self._position_ms) - int(getattr(self, "_last_ui_position_ms", -(10**12)))
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_on_position_changed fallo ignorado: %r", exc)
            jump = 10**12
        _ui_interval = (
            POSITION_UI_THROTTLE_AUDIO_MS
            if bool(getattr(self, "_is_audio_mode", False))
            else POSITION_UI_THROTTLE_MS
        )
        if now_ui - last_ui >= _ui_interval or jump >= POSITION_JUMP_MS or last_ui == 0.0:
            self._last_ui_update_ms = now_ui
            self._last_ui_position_ms = int(self._position_ms)
            if not self.seek_slider.isSliderDown():
                # Bloquear señales: ClickSeekSlider reemite sliderMoved
                # desde setValue y no queremos seeks fantasma.
                _blocked = self.seek_slider.blockSignals(True)
                try:
                    if self.seek_slider.value() != self._position_ms:
                        self.seek_slider.setValue(self._position_ms)
                finally:
                    try:
                        self.seek_slider.blockSignals(_blocked)
                    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                        logger.debug(
                            "ui/player_widget.py:_on_position_changed fallo ignorado: %r", exc
                        )
            self.time_current.setText(format_time_ms(self._position_ms))
            self._sync_emb_remaining(int(self._position_ms), int(self._duration_ms or 0))
            if self._fs_overlay is not None and self._is_fullscreen:
                try:
                    self._fs_overlay.set_position(self._position_ms, int(self._duration_ms or 0))
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_widget.py:_on_position_changed fallo ignorado: %r", exc)
            self._emit_playback_state()
        self._emit_save(force=False)
        # Fase A: alimentar el tracker AL FINAL del slot (solo escucha).
        try:
            self._feed_session()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_on_position_changed fallo ignorado: %r", exc)
        # Fase 4: decidir tarjeta AL FINAL del slot (solo escucha).
        # Optimización: lejos del final (>35 s) y sin fin, basta con
        # asegurar oculto UNA vez; evaluar a 30 Hz solo generaba
        # hide_card()/setVisible() repetidos en el hilo UI.
        try:
            _dur = int(self._duration_ms or 0)
            _pos = int(self._position_ms or 0)
            _near_end = bool(self._ended) or (
                _dur > 0 and (_dur - _pos) <= (self.NEXT_SUGGEST_MS + NEXT_SUGGEST_GRACE_MS)
            )
            if _near_end or not bool(getattr(self, "_next_cards_hidden", True)):
                self._update_next_state()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_on_position_changed fallo ignorado: %r", exc)

    def _on_duration_changed(self, duration: int) -> None:
        # Gapless: la duración del tema precargado no es la actual.
        if not self._sender_is_active_player():
            return
        # H2: ignorar duraciones tardías de una parada propia en curso.
        if self._stopping:
            return
        try:
            self._duration_ms = max(0, int(duration))
        except (TypeError, ValueError):
            self._duration_ms = 0
        if self._duration_ms > 0:
            self.seek_slider.setRange(0, self._duration_ms)
            self.time_total.setText(format_time_ms(self._duration_ms))
        else:
            self.seek_slider.setRange(0, 0)
            self.time_total.setText("—")
        self._sync_emb_remaining(
            int(getattr(self, "_position_ms", 0) or 0), int(self._duration_ms or 0)
        )
        if self._fs_overlay is not None and self._is_fullscreen:
            try:
                self._fs_overlay.set_duration(self._duration_ms)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_widget.py:_on_duration_changed fallo ignorado: %r", exc)
        # Aplicar reanudación pendiente cuando el backend ya es seekeable
        # (duración válida + medio cargado). El save inicial de open_item
        # ya persiste el resume: aquí NO se guarda nada hasta que el eco
        # de posición confirme el seek (ver _on_position_changed). Así un
        # ``durationChanged`` nunca persiste valores transitorios.
        if self._seeking_resume:
            self._try_apply_resume()
            return
        self._emit_save(force=True)
        # Fase 4: decidir tarjeta AL FINAL del slot (solo escucha).
        try:
            self._update_next_state()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_on_duration_changed fallo ignorado: %r", exc)
        self._emit_playback_state()

    def _on_state_changed(self, _state: object) -> None:
        if not self._sender_is_active_player():
            return
        if self._player is None:
            return
        try:
            from PySide6.QtMultimedia import QMediaPlayer as _P

            playing = self._player.playbackState() == _P.PlaybackState.PlayingState
            paused = self._player.playbackState() == _P.PlaybackState.PausedState
            stopped_state = self._player.playbackState() == _P.PlaybackState.StoppedState
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_on_state_changed fallo ignorado: %r", exc)
            playing = False
            paused = False
            stopped_state = False
        if playing:
            # Nueva reproducción en marcha: volver a aceptar guardados.
            self._stopping = False
            self._advance_playback_state("playing")
            # El hijo interno de Qt6 puede crearse al empezar a
            # reproducir: re-escanear (fullscreen + embebido).
            if self._is_fullscreen:
                self._track_fs_video_children()
            else:
                try:
                    _emb_v = getattr(self, "_video", None)
                    if _emb_v is not None:
                        self._install_fs_tracking(_emb_v)
                        try:
                            for _ch in _emb_v.findChildren(QWidget):
                                self._install_fs_tracking(_ch)
                        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                            logger.debug(
                                "ui/player_widget.py:_on_state_changed fallo ignorado: %r", exc
                            )
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_widget.py:_on_state_changed fallo ignorado: %r", exc)
        if paused:
            self._advance_playback_state("paused")
        elif stopped_state:
            self._advance_playback_state("stopped")
        self._refresh_play_button(bool(playing))
        if self._fs_overlay is not None:
            try:
                self._fs_overlay.set_playing(bool(playing))
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_widget.py:_on_state_changed fallo ignorado: %r", exc)
        # Flash central (ambos modos; no el autoplay inicial tras
        # open_item/_enter_fullscreen).
        try:
            import time as _time

            suppress_until = float(getattr(self, "_fs_flash_suppress_until", 0.0) or 0.0)
            # En audio el flash tapaba la carátula: lo sustituye el
            # crossfade de portada + el cambio de icono del transport.
            if _time.monotonic() >= suppress_until and not bool(
                getattr(self, "_is_audio_mode", False)
            ):
                self._flash_center(bool(playing))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_on_state_changed fallo ignorado: %r", exc)
        if paused:
            # Pausa conserva la posición: guardar una vez.
            self._emit_save(force=True)
        elif stopped_state and self._stopping:
            # H2: parada propia ya guardada antes de stop(): consumir el
            # flag sin persistir el cero reseteado.
            self._stopping = False
        # Nota: en Stopped ajeno (p. ej. tras EndOfMedia) no se guarda:
        # ese camino ya persistió su posición y así nunca se escribe un 0.
        # Fase A: re-baselinar en cambios de estado + checkpoint en pausa
        # (al final del slot, sin tocar lo anterior).
        try:
            self._feed_session()
            if paused:
                self._flush_session_pause()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_on_state_changed fallo ignorado: %r", exc)
        # FS + Playing/Paused mantiene la inhibición; el resto de
        # estados cae con gracia (ver _sync_idle_inhibit).
        try:
            self._sync_idle_inhibit()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_on_state_changed fallo ignorado: %r", exc)
        # Mismo criterio para el LED (restauración inmediata al salir).
        try:
            self._sync_mouse_led()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_on_state_changed fallo ignorado: %r", exc)
        self._emit_playback_state()

    def _on_media_status(self, status: object) -> None:
        # Gapless: LoadedMedia/duración del libre no deben tocar el
        # estado del tema en curso (solo el swap lee su fuente).
        if not self._sender_is_active_player():
            return
        try:
            from PySide6.QtMultimedia import QMediaPlayer as _P

            if status in (_P.MediaStatus.LoadedMedia, _P.MediaStatus.BufferedMedia):
                # Medio cargado: el backend ya es seekeable. Si hay un
                # resume pendiente, este es el momento fiable (más que
                # durationChanged solo) para enviar el setPosition una vez.
                self._media_loaded = True
                self._schedule_stream_gain()
                # Salir de un posible aviso de buffering previo.
                try:
                    if str(self.status_label.text() or "") in ("Cargando…", "Buffer insuficiente…"):
                        self._set_status_message("")
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_widget.py:_on_media_status fallo ignorado: %r", exc)
                # Pistas reales disponibles a partir de aquí (Fase 3).
                try:
                    self._refresh_track_combos()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_widget.py:_on_media_status fallo ignorado: %r", exc)
                if self._seeking_resume:
                    if self._duration_ms > 0:
                        self._try_apply_resume()
                    else:
                        # Cargado pero sin duración: no se puede honrar el
                        # resume; reproducir desde cero como medio nuevo,
                        # sin destruir el progreso guardado.
                        self._abandon_resume(start_playback=True)
                return
            if status == _P.MediaStatus.BufferingMedia:
                self._advance_playback_state("buffering")
            if status == _P.MediaStatus.EndOfMedia:
                self._advance_playback_state("ended")
                _finished_item = dict(self._item) if isinstance(self._item, dict) else {}
                self._ended = True
                # R4: llegar al final es verlo hasta el final aunque la
                # última señal de posición llegara algo corta (p. ej. 93%
                # por redondeo del backend): fijar la duración completa
                # garantiza el estado «vista» (>=95%) y que la siguiente
                # apertura reinicie desde 0 en lugar de reanudar al 93%.
                try:
                    if self._duration_ms > 0:
                        self._position_ms = max(int(self._position_ms or 0), int(self._duration_ms))
                except (TypeError, ValueError):
                    pass
                # Un fin durante la restauración la cancela: ya terminó.
                self._seeking_resume = False
                self._seek_issued = False
                self._pending_resume_ms = None
                self._resume_target_ms = None
                self._set_status_message("")
                self._emit_save(force=True)
                if self._next_item is not None:
                    # En música manda el autoplay (track_finished); el
                    # botón grande de vídeo no parpadea encima.
                    if not bool(getattr(self, "_is_audio_mode", False)):
                        self.btn_next.setVisible(True)
                    if str((self._item or {}).get("kind") or "") == "music":
                        self._set_status_message("Canción terminada.")
                    else:
                        self._set_status_message(
                            "Episodio terminado: puedes reproducir el siguiente."
                        )
                else:
                    self._set_status_message("Reproducción terminada.")
                # Fase A: fin de medio cierra la sesión (una sola escritura).
                try:
                    self._close_session()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_widget.py:_on_media_status fallo ignorado: %r", exc)
                # Gapless: con el tema ya guardado/cerrado, si el
                # siguiente está precargado se cambia y suena sin
                # recargar; el puente sincroniza la cola al recibir
                # track_finished (con _gapless_swapped_path marcado).
                try:
                    self._gapless_try_swap()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: flujo EOF normal
                    logger.debug(
                        "ui/player_widget.py:_on_media_status gapless fallo ignorado: %r", exc
                    )
                # Fase 4: tarjeta + cuenta atrás AL FINAL (solo escucha).
                try:
                    self._update_next_state()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_widget.py:_on_media_status fallo ignorado: %r", exc)
                # Política A (PiP): al terminar un vídeo la miniatura se
                # cierra y la cuenta atrás NO autoavanza en oculto (sin
                # imagen ni forma de cancelarla). Al restaurar queda la
                # tarjeta de fin con su botón manual de siguiente. En
                # música manda la cola (track_finished, más abajo).
                try:
                    if bool(getattr(self, "_is_pip", False)) and not bool(
                        getattr(self, "_is_audio_mode", False)
                    ):
                        self.exit_pip_video()
                        self._on_next_cancel()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_widget.py:_on_media_status PiP fallo ignorado: %r", exc)
                # Fin de medio: ya no hay imagen en movimiento → liberar
                # la inhibición aunque se siga en FS con la tarjeta.
                try:
                    self._sync_idle_inhibit()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_widget.py:_on_media_status fallo ignorado: %r", exc)
                # Fin de medio: restaurar el LED aunque se siga en FS.
                try:
                    self._sync_mouse_led()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_widget.py:_on_media_status fallo ignorado: %r", exc)
                # Autoplay musical: OcioTab decide repeat/siguiente/parar
                # (la cola y los modos viven allí). Se emite AL FINAL,
                # con sesión ya cerrada y progreso guardado.
                try:
                    self.track_finished.emit(dict(_finished_item))
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_widget.py:_on_media_status fallo ignorado: %r", exc)
                self._emit_playback_state()
                return
            if status in (_P.MediaStatus.BufferingMedia, _P.MediaStatus.StalledMedia):
                # Antes se ignoraba: el vídeo parecía "ralentizado" o
                # congelado sin explicación (típico en archivos pesados,
                # USB/HDD lentos o red). Avisar sin tocar guardado/sesión.
                try:
                    if not bool(self._seeking_resume):
                        self._set_status_message(
                            "Cargando…"
                            if status == _P.MediaStatus.BufferingMedia
                            else "Buffer insuficiente…"
                        )
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_widget.py:_on_media_status fallo ignorado: %r", exc)
                return
            if status == _P.MediaStatus.LoadingMedia:
                return
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_on_media_status fallo ignorado: %r", exc)

    def _on_player_error(self, error: object, error_string: str = "") -> None:
        if not self._sender_is_active_player():
            return
        message = str(error_string or "Formato no compatible o archivo dañado.")
        try:
            self._last_error_text = message
            self._last_error_category = str(error)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: el error sigue su curso
            logger.debug("ui/player_widget.py:_on_player_error registro fallo ignorado: %r", exc)
        self._advance_playback_state("error")
        # Un error cancela cualquier restauración: no insistir con seeks.
        self._seeking_resume = False
        self._seek_issued = False
        self._pending_resume_ms = None
        self._resume_target_ms = None
        # Volver a vista normal para que el error sea visible (el overlay
        # fullscreen no tiene etiqueta de estado).
        try:
            self.exit_fullscreen()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_on_player_error fallo ignorado: %r", exc)
        # Error: nada en movimiento → liberar inhibición (exit ya lo hace,
        # esto cubre el caso sin FS).
        try:
            self._sync_idle_inhibit()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_on_player_error fallo ignorado: %r", exc)
        # Error: restaurar el LED (exit ya lo hace, esto cubre sin FS).
        try:
            self._sync_mouse_led()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_on_player_error fallo ignorado: %r", exc)
        self._set_status_message(f"Error: {message}")
        # Guardar lo avanzado antes de informar (nunca corrompe historial:
        # OcioTab hace mark_watched dentro de try/except).
        self._emit_save(force=True)
        # Fase 1: el error cierra la sesión de visionado (antes quedaba
        # huérfana hasta la siguiente apertura o el apagado).
        try:
            self._close_session()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_widget.py:_on_player_error fallo ignorado: %r", exc)
        self.error_message.emit(f"No se puede reproducir este archivo dentro de DevHub. {message}")
