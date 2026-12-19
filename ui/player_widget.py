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

from PySide6.QtCore import Qt, QTimer, Signal, QUrl
from PySide6.QtGui import QAction, QActionGroup
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from ui.player_overlay import HIDE_DELAY_MS, POLL_INTERVAL_MS, TRACKED_PROP
from ui.theme import (
    ACCENT,
    ACCENT_HOVER,
    BG,
    BORDER,
    SURFACE,
    SURFACE_ALT,
    TEXT,
    TEXT_MUTED,
    player_icon_button_qss,
    player_play_button_qss,
    player_slider_qss,
    player_solid_button_qss,
    player_volume_slider_qss,
)

logger = logging.getLogger(__name__)

try:  # Import opcional: las distribuciones oficiales no incluyen Multimedia.
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
    from PySide6.QtMultimediaWidgets import QVideoWidget

    HAS_MULTIMEDIA = True
except ImportError:  # pragma: no cover - depende del entorno
    QAudioOutput = None  # type: ignore[assignment,misc]
    QMediaPlayer = None  # type: ignore[assignment,misc]
    QVideoWidget = None  # type: ignore[assignment,misc]
    HAS_MULTIMEDIA = False


# Intervalo mínimo entre escrituras periódicas de progreso (ms de reloj).
SAVE_INTERVAL_MS = 7000

# Heartbeat de sesiones de visionado (ms): checkpoint periódico del
# segmento reproducido para Estadísticas (Fase 1). Sin esto, un crash
# perdía todo lo visto desde el último checkpoint en pausa.
SESSION_HEARTBEAT_MS = 30000

# Desplazamiento de los botones de salto rápido (ms).
SKIP_MS = 20000

# Atajos embebidos del reproductor (Qt.Key -> acción), sin modificadores.
_PLAYER_KEY_ACTIONS = {
    Qt.Key.Key_Space: "play_toggle",
    Qt.Key.Key_Left: "seek_back",
    Qt.Key.Key_Right: "seek_fwd",
    Qt.Key.Key_Up: "vol_up",
    Qt.Key.Key_Down: "vol_down",
    Qt.Key.Key_M: "mute",
    Qt.Key.Key_F: "fullscreen",
}

# Estilos del reproductor: un único acento (theme.py). Las firmas con
# ``base``/``hover`` se conservan como envoltorios por compatibilidad:
# el color ya no depende del botón, siempre ACCENT.
def _action_style(base: str = "", hover: str = "", *, text: str = "#ffffff") -> str:
    """QSS sólido del reproductor (compat: ignora base/hover, usa acento)."""
    _ = (base, hover, text)
    return player_solid_button_qss()


def _ghost_style() -> str:
    """QSS para botones secundarios con borde (lee tokens de theme.py)."""
    return player_icon_button_qss(size_px=40, radius_px=8)


def player_button_qss() -> str:
    """Alias público del estilo icono del reproductor."""
    return player_icon_button_qss()

# Tolerancia para confirmar que el seek de reanudación surtió efecto:
# un eco de posición dentro de este margen del objetivo cuenta como
# confirmación. Suficiente para granularidad del backend, estricta para
# no confundir un eco transitorio (0…) con la posición recuperada.
RESUME_CONFIRM_TOLERANCE_MS = 500
RESUME_CONFIRM_RATIO = 0.02

# Tiempo máximo esperando al backend para honrar un resume (ms de reloj).
# Sin esto, un backend lento o un VBR sin duración dejaba el reproductor
# clavado en «Reanudando…» sin imagen ni forma de salir salvo intervención
# manual. Al expirar se abandona y se reproduce (el progreso en disco
# queda intacto).
RESUME_TIMEOUT_MS = 8000

# Anti-tormenta de seeks por arrastre (ms): cada setPosition reinicia el
# decodificador; arrastrar emite decenas de señales por segundo.
MANUAL_SEEK_THROTTLE_MS = 150

# Gracia antes de soltar la inhibición de bloqueo/suspensión (ms).
# Cubre transiciones sin imagen en movimiento pero con intención de
# seguir viendo: fin de episodio + cuenta atrás de autoplay (8 s),
# cambio de fuente, stop manual seguido de replay. Sin esta gracia,
# un hueco de milisegundos con la sesión ya idle dispara el
# salvapantallas/petición de contraseña en plena reproducción.
INHIBIT_RELEASE_GRACE_MS = 30000

# Backoff de los watchdogs de FS (inhibidor de bloqueo y LED del ratón):
# si un mecanismo no está disponible (sin systemd-inhibit funcional,
# sin G203, sin regla udev…), reintentarlo en cada poll de 200 ms
# bloqueaba el hilo GUI con spawns (`dbus-send`, `ratbagctl`, escaneos
# de hidraw) y el vídeo tropezaba en fullscreen con el audio perfecto.
# Tras un fallo se espera este tiempo antes del siguiente intento; el
# poll de cursor (200 ms) sigue intacto porque es barato.
FS_WATCHDOG_RETRY_MS = 30000


def format_time_ms(value_ms: int | None) -> str:
    """Formatea milisegundos como ``m:ss`` o ``h:mm:ss`` (``—`` sin datos)."""
    if value_ms is None:
        return "—"
    try:
        total_s = max(0, int(value_ms) // 1000)
    except (TypeError, ValueError):
        return "—"
    hours, rest = divmod(total_s, 3600)
    minutes, seconds = divmod(rest, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{seconds:02d}"
    return f"{minutes}:{seconds:02d}"


def format_fs_title(item: dict[str, Any] | None) -> str:
    """Título para la OSD superior de pantalla completa.

    Misma presentación que la vista embebida (``open_item``):
    película → ``Título``; serie → ``Título · episode_label``
    (o ``subtitle`` si no hay ``episode_label``). Sin título → 
    ``Sin título``. Nunca inventa temporadas ni episodios.
    """
    if not isinstance(item, dict):
        return "Sin título"
    try:
        title = str(item.get("title") or "").strip() or "Sin título"
    except Exception:
        title = "Sin título"
    try:
        subtitle = str(item.get("episode_label") or item.get("subtitle") or "").strip()
    except Exception:
        subtitle = ""
    return f"{title} · {subtitle}" if subtitle else title


def should_throttled_save(now_ms: float, last_save_ms: float | None) -> bool:
    """Indica si toca un guardado periódico (evita escrituras por frame)."""
    if last_save_ms is None:
        return True
    try:
        return (float(now_ms) - float(last_save_ms)) >= SAVE_INTERVAL_MS
    except (TypeError, ValueError):
        return True


def has_multimedia() -> bool:
    """Disponibilidad de Qt Multimedia en este entorno."""
    return bool(HAS_MULTIMEDIA)


def is_supported_video_path(path: str) -> bool:
    """Indica si ``path`` es un vídeo reproducible por extensión."""
    try:
        from core.media_manager import VIDEO_EXTENSIONS

        return Path(path).suffix.lower() in VIDEO_EXTENSIONS
    except Exception:
        return Path(path).suffix.lower() in {".mp4", ".mkv", ".avi", ".webm"}


def is_supported_audio_path(path: str) -> bool:
    """Indica si ``path`` es un audio reproducible por extensión."""
    try:
        from core.music_manager import AUDIO_EXTENSIONS

        return Path(path).suffix.lower() in AUDIO_EXTENSIONS
    except Exception:
        return Path(path).suffix.lower() in {
            ".mp3", ".flac", ".ogg", ".m4a", ".wav", ".opus",
        }


def is_supported_media_path(path: str) -> bool:
    """Vídeo o audio reproducible (para drops y validación)."""
    try:
        return bool(is_supported_video_path(path) or is_supported_audio_path(path))
    except Exception:
        return False


def extract_dropped_video_path(mime_data) -> str | None:
    """Extrae la primera ruta de vídeo/audio válida de un ``QMimeData``.

    Acepta ``file://`` URLs (arrastrar desde el explorador). Devuelve la
    ruta local del primer archivo multimedia existente, o ``None`` si no
    hay ninguno. Nunca lanza. Se conserva el nombre por compatibilidad.
    """
    try:
        if mime_data is None or not mime_data.hasUrls():
            return None
        for url in mime_data.urls():
            try:
                local = url.toLocalFile() if hasattr(url, "toLocalFile") else ""
            except Exception:
                continue
            if not local:
                continue
            try:
                candidate = Path(local)
            except Exception:
                continue
            if not candidate.is_file():
                continue
            if is_supported_media_path(str(candidate)):
                return str(candidate)
    except Exception:
        return None
    return None


def extract_dropped_media_path(mime_data) -> str | None:
    """Alias de :func:`extract_dropped_video_path` (vídeo o audio)."""
    return extract_dropped_video_path(mime_data)


def build_dropped_item(path: str) -> dict[str, Any]:
    """Construye el item mínimo para reproducir un archivo arrastrado."""
    try:
        name = Path(path).name
    except Exception:
        name = str(path)
    # Audio: kind="music" con artista/título separados.
    try:
        if is_supported_audio_path(path):
            from core.music_manager import parse_music_filename

            try:
                artist, title, year = parse_music_filename(path)
            except Exception:
                artist, title, year = "", Path(name).stem, None
            item: dict[str, Any] = {
                "path": str(path),
                "title": str(title or Path(name).stem),
                "kind": "music",
            }
            if artist:
                item["artist"] = str(artist)
                item["subtitle"] = str(artist)
            if year is not None:
                item["year"] = year
            return item
    except Exception:
        pass
    title = name
    year = None
    try:
        from core.media_manager import clean_title, extract_year

        title = clean_title(name) or Path(name).stem
        year = extract_year(name)
    except Exception:
        try:
            title = Path(name).stem or name
        except Exception:
            pass
    item: dict[str, Any] = {"path": str(path), "title": str(title), "kind": "movie"}
    if year is not None:
        item["year"] = year
    # Si parece un episodio, marcarlo como serie para que el historial
    # y el "siguiente" funcionen igual que con la biblioteca.
    try:
        from core.media_manager import is_episode, parse_episode

        if is_episode(name):
            try:
                info = parse_episode(path)
            except Exception:
                info = {}
            season = info.get("season") if isinstance(info, dict) else None
            episode = info.get("episode") if isinstance(info, dict) else None
            item["kind"] = "series"
            if season is not None and episode is not None:
                try:
                    item["episode_label"] = f"S{int(season):02d}E{int(episode):02d}"
                except (TypeError, ValueError):
                    pass
    except Exception:
        pass
    return item


#: Preferencia que sigue la salida predeterminada del sistema.
AUDIO_OUTPUT_DEFAULT = "default"


def audio_device_id_str(device) -> str:
    """Id estable de un ``QAudioDevice`` como texto (``""`` si no hay).

    Lógica pura testeable sin backend: acepta cualquier objeto con
    ``id()`` (QByteArray, bytes o str). Nunca lanza.
    """
    try:
        if device is None:
            return ""
        raw = device.id() if callable(getattr(device, "id", None)) else device
        if raw is None:
            return ""
        if isinstance(raw, str):
            return raw
        if isinstance(raw, (bytes, bytearray)):
            try:
                return bytes(raw).decode("utf-8", "ignore")
            except Exception:
                return ""
        # QByteArray (PySide6) no es bytes/bytearray: su data() sí lo es.
        data_fn = getattr(raw, "data", None)
        if callable(data_fn):
            try:
                data = data_fn()
                if isinstance(data, (bytes, bytearray)) and bytes(data):
                    return bytes(data).decode("utf-8", "ignore")
            except Exception:
                pass
        to_string = getattr(raw, "toString", None)
        if callable(to_string):
            try:
                return audio_device_id_str(to_string())
            except Exception:
                return ""
        to_latin = getattr(raw, "toLatin1", None)
        if callable(to_latin):
            try:
                return audio_device_id_str(bytes(to_latin()))
            except Exception:
                return ""
        return str(raw)
    except Exception:
        return ""


def audio_device_label(device) -> str:
    """Etiqueta legible de un ``QAudioDevice`` (``""`` si no hay).

    Prefiere ``description()``; cae al id cuando está vacía. Nunca lanza.
    """
    try:
        if device is None:
            return ""
        desc = device.description() if callable(getattr(device, "description", None)) else ""
        if isinstance(desc, str) and desc.strip():
            return desc.strip()
    except Exception:
        pass
    try:
        return audio_device_id_str(device)
    except Exception:
        return ""


class PlayerWidget(QWidget):
    """Vista de reproducción integrada (zona de vídeo + controles).

    Señales:
    - ``back_requested``: el usuario pulsa «Volver».
    - ``save_progress(dict)``: pide a ``OcioTab`` persistir
      ``{path,title,kind,progress_ms,duration_ms,year,subtitle}``.
    - ``error_message(str)``: error comprensible para mostrar en Ocio.
    - ``next_requested(dict)``: el usuario pulsa «Reproducir siguiente».
    - ``audio_output_changed(str)``: el usuario eligió otra salida de
      audio (``"default"`` = sistema, o id de ``QAudioDevice``).
    - ``volume_changed(int)``: el usuario cambió el volumen (0-100)
      desde los controles; OcioTab lo persiste en ``media.volume``.
    """

    back_requested = Signal()
    save_progress = Signal(dict)
    error_message = Signal(str)
    next_requested = Signal(dict)
    stopped = Signal(dict)  # Detener expreso: guarda y la próxima vez reinicia
    file_dropped = Signal(str)  # Archivo de vídeo arrastrado al reproductor
    audio_output_changed = Signal(str)  # Nueva salida de audio elegida
    volume_changed = Signal(int)  # Volumen elegido por el usuario (0-100)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        # Arrastrar una película al reproductor la reproduce de inmediato
        # (ver ``dragEnterEvent``/``dropEvent`` + señal ``file_dropped``).
        try:
            self.setAcceptDrops(True)
        except Exception:
            pass
        self._item: dict[str, Any] | None = None
        self._next_item: dict[str, Any] | None = None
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
        # QMediaDevices vivo (para audioOutputsChanged): se crea en
        # _build_player; None sin Multimedia.
        self._media_devices = None
        # Caché ligera de pistas para tests/regresión (el menú lee el
        # backend en cada apertura; esto solo refleja el último
        # ``tracksChanged`` sin tocar reproducción ni historial).
        self._cached_audio_entries: list[tuple[int, str]] = []
        self._cached_subs_entries: list[tuple[int, str]] = []
        self._cached_active_audio: int | None = None
        self._cached_active_subs: int | None = None
        # Ventana dedicada de pantalla completa (opción A): se crea de
        # forma perezosa al primer uso y se reutiliza. El QMediaPlayer
        # sigue siendo único; solo conmuta su VideoOutput.
        self._fs_window = None
        self._fs_overlay = None
        self._fs_title = None
        self._fs_flash = None
        self._fs_flash_suppress_until = 0.0
        self._fs_connected = False
        self._fs_key_value = -1
        # Inhibición de bloqueo/suspensión (FS + Playing/Paused).
        # Se crea de forma perezosa para no tocar el arranque si el
        # módulo fallara; todos los usos van con try/except.
        self._idle_inhibitor = None
        # LED del ratón G203 (FS + Playing/Paused): mismo ciclo de
        # vida que la inhibición (ver core/mouse_led.py). Perezoso,
        # idempotente y silencioso; sin hardware soportado es no-op.
        self._mouse_led = None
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
        except Exception:
            pass
        self._inhibit_grace_timer.timeout.connect(self._release_idle_inhibit_now)
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.setInterval(HIDE_DELAY_MS)
        try:
            self._hide_timer.setTimerType(Qt.TimerType.CoarseTimer)
        except Exception:
            pass
        self._hide_timer.timeout.connect(self._on_hide_timeout)
        # Sondeo de respaldo (B): periódico, solo muestra.
        # Activo exclusivamente en fullscreen; nunca oculta controles.
        # CoarseTimer: basta precisión de cientos de ms y despierta menos
        # al hilo UI mientras se decodifica vídeo.
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(POLL_INTERVAL_MS)
        try:
            self._poll_timer.setTimerType(Qt.TimerType.CoarseTimer)
        except Exception:
            pass
        self._poll_timer.timeout.connect(self._on_fs_poll)
        self._fs_last_cursor_pos = None
        # Overlay embebido: los mismos botones (mismo tamaño/estilo) pero
        # como ventana OSD top-level sobre el vídeo, para que el vídeo
        # aproveche todo el alto. Sin esto, seek+controles en el layout
        # restaban ~110px al vídeo en ventana normal.
        self._emb_overlay = None
        self._emb_bar = None
        self._emb_win_tracked = None
        self._emb_follow_timer = QTimer(self)
        self._emb_follow_timer.setInterval(500)
        try:
            self._emb_follow_timer.setTimerType(Qt.TimerType.CoarseTimer)
        except Exception:
            pass
        try:
            self._emb_follow_timer.timeout.connect(self._on_emb_follow)
        except Exception:
            pass
        # Vía única de seeks manuales (Fase 3): arrastre embebido/FS,
        # botones ±20 s, teclado en FS y flush al soltar convergen en
        # request_seek(). Estado anti-tormenta + timeout de resume.
        self._pending_manual_seek_ms: int | None = None
        self._last_sent_seek_ms: int | None = None
        self._resume_timer = QTimer(self)
        self._resume_timer.setSingleShot(True)
        self._resume_timer.setInterval(RESUME_TIMEOUT_MS)
        try:
            self._resume_timer.setTimerType(Qt.TimerType.CoarseTimer)
        except Exception:
            pass
        try:
            self._resume_timer.timeout.connect(self._on_resume_timeout)
        except Exception:
            pass
        # Sin filtros colgando: al morir el widget se retiran filtros,
        # se paran timers y se destruyen las ventanas fs/OSD.
        try:
            self.destroyed.connect(self._cleanup_fs)
        except Exception:
            pass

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
        except Exception:
            btn.setText(fallback_text or icon_name)
        return btn

    def _refresh_mute_icon(self) -> None:
        """Sincroniza el icono de mute con el estado real (solo visual)."""
        from ui.icons import set_button_icon

        try:
            muted = bool(self._audio is not None and self._audio.isMuted())
        except Exception:
            muted = False
        try:
            if not set_button_icon(
                self.btn_mute, "volume_muted" if muted else "volume", size_px=26
            ):
                self.btn_mute.setText("Silenciar" if muted else "Sonido")
            else:
                self.btn_mute.setText("")
            self.btn_mute.setToolTip(
                "Activar sonido (M)" if muted else "Silenciar (M)"
            )
        except Exception:
            pass

    def _show_track_menu_from_button(self, button=None) -> None:
        """Abre el menú de pistas ya existente anclado al botón (sin lógica nueva)."""
        try:
            menu = self._build_track_menu()
        except Exception:
            return
        try:
            anchor = button if button is not None else self.btn_tracks
            pos = anchor.mapToGlobal(anchor.rect().bottomLeft())
            menu.exec(pos)
        except Exception:
            pass
        finally:
            # Fase 1: sin esto cada apertura dejaba un QMenu hijo vivo.
            try:
                menu.deleteLater()
            except Exception:
                pass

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
            except Exception:
                pass
            video_layout.addWidget(self._video)
        try:
            # El contenedor es fondo negro opaco: no necesita repintar
            # el fondo bajo el vídeo nativo en cada frame (X11).
            self.video_container.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
        except Exception:
            pass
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
        except Exception:
            pass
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
            except Exception:
                pass
        # Clic central embebido (play/pausa estilo Netflix): mismo
        # eventFilter que en fullscreen, instalado una sola vez.
        try:
            self._install_fs_tracking(self.video_container)
        except Exception:
            pass
        if getattr(self, "_video", None) is not None:
            try:
                self._install_fs_tracking(self._video)
            except Exception:
                pass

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

            _emb_bar = _ControlOverlay(
                self._emb_overlay, top_level=False, embedded=True
            )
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
            self.btn_fullscreen = _emb_bar.btn_fullscreen
            self.time_current = _emb_bar.time_current
            self.time_total = _emb_bar.time_total
            self.time_remaining = _emb_bar.time_remaining
            self.status_label = _emb_bar.status_label
            self._connect_controls_bar(_emb_bar, embedded=True)
        except Exception:
            # Sin barra embebida la ventana queda con vídeo + tarjeta;
            # PlayerWidget sigue siendo usable (sin controles OSD).
            self._emb_bar = None
        try:
            self._sync_emb_overlay()
        except Exception:
            pass

        self.setStyleSheet(f"background-color: {BG};")
        # Atajo Esc para salir de pantalla completa.
        try:
            from PySide6.QtGui import QShortcut

            self._esc_shortcut = QShortcut(Qt.Key.Key_Escape, self)
            self._esc_shortcut.setContext(Qt.ShortcutContext.ApplicationShortcut)
            self._esc_shortcut.activated.connect(self.exit_fullscreen)
        except Exception:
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
        self._player_shortcuts: list = []  # compat: ya no se usan QShortcuts
        try:
            from PySide6.QtWidgets import QApplication

            _app_inst = QApplication.instance()
            if _app_inst is not None:
                _app_inst.installEventFilter(self)
        except Exception:
            pass

    def _handle_player_key(self, action: str) -> bool:
        """Atajos embebidos del reproductor. Devuelve si actuó."""
        try:
            if self._item is None or bool(getattr(self, "_is_fullscreen", False)):
                return False
            try:
                if not self.isVisible():
                    return False
            except Exception:
                return False
            try:
                from PySide6.QtWidgets import QApplication

                from ui.shortcuts import is_text_edit_focused

                if is_text_edit_focused(QApplication.focusWidget()):
                    return False
            except Exception:
                pass
            if action == "play_toggle":
                self.toggle_play()
            elif action == "seek_back":
                self.seek_by(-SKIP_MS)
            elif action == "seek_fwd":
                self.seek_by(SKIP_MS)
            elif action == "vol_up":
                self.volume_slider.setValue(
                    max(0, min(100, int(self.volume_slider.value()) + 5))
                )
            elif action == "vol_down":
                self.volume_slider.setValue(
                    max(0, min(100, int(self.volume_slider.value()) - 5))
                )
            elif action == "mute":
                self.toggle_mute()
            elif action == "fullscreen":
                self.toggle_fullscreen()
            else:
                return False
            return True
        except Exception:
            return False

    def _build_player(self) -> None:
        """Crea QMediaPlayer + QAudioOutput con conexiones únicas."""
        assert HAS_MULTIMEDIA and QMediaPlayer is not None
        self._player = QMediaPlayer(self)
        self._audio = QAudioOutput(self)
        try:
            _vol = getattr(self, "_volume_percent", 70)
            self._audio.setVolume(max(0.0, min(1.0, int(_vol) / 100.0)))
        except Exception:
            pass
        try:
            self._player.setAudioOutput(self._audio)
            self._player.setVideoOutput(self._video)
        except Exception:
            pass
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
        except Exception:
            logger.warning("player: no se pudieron conectar las señales del backend", exc_info=True)
        # Cambios de dispositivos (enchufar/desconectar auriculares):
        # seguir al sistema en modo "default" o re-elegir si el
        # dispositivo desaparece. Sin recrear nada: la reproducción sigue.
        try:
            from PySide6.QtMultimedia import QMediaDevices

            self._media_devices = QMediaDevices(self)
            self._media_devices.audioOutputsChanged.connect(
                self._on_audio_outputs_changed
            )
        except Exception:
            self._media_devices = None
        try:
            self._apply_audio_output_pref()
        except Exception:
            pass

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
        except Exception:
            pass
        # Fase 4: ventanas pequeñas -> tarjeta compacta. Aislado.
        try:
            self._fit_next_card()
        except Exception:
            pass
        # La OSD embebida es top-level: sigue la geometría del vídeo.
        try:
            self._sync_emb_overlay()
        except Exception:
            pass

    def showEvent(self, event) -> None:  # noqa: N802 (firma Qt)
        try:
            super().showEvent(event)
        except Exception:
            pass
        try:
            self._sync_emb_overlay()
        except Exception:
            pass

    def hideEvent(self, event) -> None:  # noqa: N802 (firma Qt)
        try:
            super().hideEvent(event)
        except Exception:
            pass
        # Al ocultar la página (volver a biblioteca) la OSD no debe
        # quedar flotando sobre otras vistas.
        try:
            ov = getattr(self, "_emb_overlay", None)
            if ov is not None:
                ov.setVisible(False)
        except Exception:
            pass
        try:
            if getattr(self, "_emb_follow_timer", None) is not None:
                self._emb_follow_timer.stop()
        except Exception:
            pass

    def moveEvent(self, event) -> None:  # noqa: N802 (firma Qt)
        try:
            super().moveEvent(event)
        except Exception:
            pass
        try:
            self._sync_emb_overlay()
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Arrastrar y soltar: soltar una película la reproduce de inmediato.
    # ------------------------------------------------------------------
    def dragEnterEvent(self, event) -> None:  # noqa: N802 (firma Qt)
        try:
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

    def dragMoveEvent(self, event) -> None:  # noqa: N802 (firma Qt)
        try:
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

    def dropEvent(self, event) -> None:  # noqa: N802 (firma Qt)
        path: str | None = None
        try:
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
        # Se emite siempre: OcioTab reproduce (historial, resume y cambio
        # de vista). Si el widget vive fuera de Ocio (sin antecesor con
        # ``play_external_file``), él mismo abre el archivo para que
        # empiece a sonar ya.
        try:
            self.file_dropped.emit(path)
        except Exception:
            pass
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
                except Exception:
                    break
            if not handled:
                self.open_item(build_dropped_item(path))
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Apertura / cierre
    # ------------------------------------------------------------------
    def open_item(
        self,
        item: dict[str, Any],
        resume_ms: int | None = None,
        next_item: dict[str, Any] | None = None,
        known_duration_ms: int | None = None,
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
        # Seguridad: abrir un item nuevo siempre parte de vista normal.
        # Fase A: cerrar la sesión anterior (cambio de item). Aislado:
        # idempotente, nunca altera la apertura ni lanza.
        try:
            self._close_session()
        except Exception:
            pass
        # Fase 4: episodio nuevo: la cuenta cancelada no reabre segmento
        # y la tarjeta descartada se olvida (aislado, al inicio).
        try:
            self._reset_next_episode()
        except Exception:
            pass
        try:
            self.exit_fullscreen()
        except Exception:
            pass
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
        self._item = dict(item)
        # Fase 4: rellenar la tarjeta con el nuevo siguiente (una vez).
        try:
            self._fill_next_cards()
        except Exception:
            pass
        # Fase A: nueva sesión de visionado (pura, sin tocar el guardado).
        try:
            self._start_session(dict(item))
        except Exception:
            pass
        self._refresh_series_buttons()
        self._refresh_file_buttons()
        path = str(item.get("path") or "")
        title = str(item.get("title") or "Sin título")
        subtitle = str(item.get("episode_label") or item.get("subtitle") or "").strip()
        # Título en dos niveles: serie en pequeño, episodio en grande.
        # Misma fuente de datos que antes (title + episode_label/subtitle).
        # Música: artista en pequeño, canción en grande.
        try:
            kind = str(item.get("kind") or "")
            is_series = kind == "series" and bool(subtitle)
            is_music = kind == "music" and bool(subtitle)
        except Exception:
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
        except Exception:
            self.title_label.setText(f"{title} · {subtitle}" if subtitle else title)
        self._sync_fs_title()
        self._set_status_message("")
        if not HAS_MULTIMEDIA or self._player is None:
            self.error_message.emit("Reproductor integrado no disponible en este paquete.")
            return False
        if not path or not Path(path).is_file():
            self.error_message.emit("El archivo ya no existe o fue eliminado de la biblioteca.")
            return False
        self._duration_ms = 0
        self._position_ms = 0
        self._last_save_wall_ms = None
        self._last_ui_update_ms = 0.0
        self._last_ui_position_ms = 0
        self._next_cards_hidden = True
        self._pending_resume_ms = None
        self._known_duration_ms = None
        # Nuevo contenido: se descarta cualquier caché de pistas; el menú
        # contextualleerá las pistas reales cuando el backend las informe.
        try:
            self._reset_track_combos()
        except Exception:
            pass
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
            self.time_current.setText(format_time_ms(self._position_ms))
            self._set_status_message(
                f"Reanudando desde {format_time_ms(self._position_ms)}…"
            )
            # Red de seguridad: si el backend nunca informa duración /
            # medio cargado, no quedarse clavado (ver _on_resume_timeout).
            try:
                self._stop_resume_timer()
                self._resume_timer.start()
            except Exception:
                pass
        try:
            new_source = QUrl.fromLocalFile(path)
            try:
                same_source = self._player.source() == new_source
            except Exception:
                same_source = False
            if same_source:
                # Qt omite la recarga cuando la URL no cambia: sin este
                # paso no habría durationChanged ni medio cargado y la
                # restauración quedaría bloqueada (ni seek, ni play).
                try:
                    self._player.setSource(QUrl())
                except Exception:
                    pass
            self._player.setSource(new_source)
            # Suprime el flash del autoplay inicial (embebido y FS).
            try:
                import time as _st

                self._fs_flash_suppress_until = _st.monotonic() + 1.0
            except Exception:
                pass
            if self._seeking_resume:
                # El backend aún no es seekeable: intentarlo ya sería
                # prematuro; ``durationChanged`` / medio cargado lo
                # dispararán. No reproducir desde cero.
                self._try_apply_resume()
            else:
                self._player.play()
        except Exception as exc:
            self.error_message.emit(f"No se pudo iniciar la reproducción: {exc}")
            return False
        # Registro de inicio (abierta, nunca vista por abrir): lo pide OcioTab.
        self._emit_save(force=True)
        return True

    # ------------------------------------------------------------------
    # Estilos y botones contextuales
    # ------------------------------------------------------------------
    def _refresh_play_button(self, playing: bool) -> None:
        """Alterna solo el icono play/pausa (el color siempre es el acento)."""
        from ui.icons import set_button_icon

        try:
            name = "pause" if playing else "play"
            try:
                if not set_button_icon(self.btn_play, name, size_px=28):
                    self.btn_play.setText("Pausar" if playing else "Reproducir")
                else:
                    self.btn_play.setText("")
            except Exception:
                self.btn_play.setText("Pausar" if playing else "Reproducir")
            self.btn_play.setToolTip(
                "Pausar (Espacio)" if playing else "Reproducir (Espacio)"
            )
        except Exception:
            pass

    def _refresh_series_buttons(self) -> None:
        """Botón 'Siguiente' visible solo para series con siguiente conocido."""
        try:
            item = self._item or {}
            show = bool(self._next_item) and str(item.get("kind") or "") == "series"
            self.btn_next_inline.setVisible(show)
            if self._fs_overlay is not None:
                try:
                    self._fs_overlay.set_series_next_visible(show)
                except Exception:
                    pass
        except Exception:
            pass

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
        except Exception:
            pass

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
        except Exception:
            opened = False
        if not opened:
            try:
                import os as _os

                from core.platform_utils import is_windows, launch_detached

                if is_windows():
                    _os.startfile(folder)  # noqa: S606
                else:
                    launch_detached(["xdg-open", folder])
                opened = True
            except Exception:
                opened = False
        if not opened:
            try:
                self._set_status_message("No se pudo abrir la carpeta del archivo.")
            except Exception:
                pass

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
                or (now_check - float(self._item_exists_check_ms or 0.0)) > 30000
            ):
                self._item_path_cache = path
                self._item_exists_cache = Path(path).is_file()
                self._item_exists_check_ms = now_check
            if not self._item_exists_cache:
                return
        except Exception:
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
        except Exception:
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
        except Exception:
            pass
        try:
            overlay = getattr(self, "_fs_overlay", None)
            if overlay is not None:
                overlay.set_status(str(text or ""))
        except Exception:
            pass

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
            except Exception:
                pass
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Autoplay del siguiente episodio (Fase 4): preferencia, sin lógica.
    # ------------------------------------------------------------------
    def set_autoplay_enabled(self, enabled: bool) -> None:
        """Activa/desactiva la cuenta atrás de autoplay. Nunca lanza."""
        try:
            self._autoplay_enabled = bool(enabled)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Tarjeta del siguiente + autoplay (Fase 4). Solo escucha al final
    # de los slots; nunca toca _emit_save, resume, clamp ni señales.
    # ------------------------------------------------------------------
    #: Ventana (ms) para mostrar la sugerencia antes del final.
    NEXT_SUGGEST_MS = 30000

    def _next_cards(self) -> list:
        """Tarjetas existentes (embebida + FS). Nunca lanza."""
        try:
            return [c for c in (self._next_card, self._next_card_fs)
                    if c is not None]
        except Exception:
            return []

    def _next_active_card(self):
        """Tarjeta del modo actual (o la embebida si no hay FS)."""
        try:
            if bool(self._is_fullscreen) and self._next_card_fs is not None:
                return self._next_card_fs
        except Exception:
            pass
        return self._next_card

    def _next_eligible(self) -> bool:
        """Misma condición que btn_next_inline + no descartada."""
        try:
            if bool(self._next_dismissed):
                return False
            if self._next_item is None:
                return False
            item = self._item or {}
            return str(item.get("kind") or "") == "series"
        except Exception:
            return False

    def _fill_next_cards(self) -> None:
        """Rellena contenido (una vez por episodio). Nunca lanza."""
        try:
            nxt = self._next_item or {}
            item = self._item or {}
            show = str(nxt.get("show") or item.get("title") or "")
            season = nxt.get("season")
            episode = nxt.get("episode")
            ep_title = str(nxt.get("episode_title") or "")
            poster = nxt.get("poster")
            for card in self._next_cards():
                try:
                    card.set_next(show, season, episode, ep_title, poster)
                except Exception:
                    pass
        except Exception:
            pass

    def _sync_next_visibility(self) -> None:
        """Solo la tarjeta del modo actual puede estar visible."""
        try:
            active = self._next_active_card()
            any_visible = False
            for card in self._next_cards():
                try:
                    if card is active:
                        if card.state() != card.HIDDEN:
                            card.setVisible(True)
                            any_visible = True
                    else:
                        card.setVisible(False)
                except Exception:
                    pass
            self._next_cards_hidden = not any_visible
        except Exception:
            pass

    def _hide_next_cards(self) -> None:
        """Oculta ambas (para timers). No toca flags. Nunca lanza."""
        try:
            for card in self._next_cards():
                try:
                    if card.is_counting():
                        return  # cuenta en curso: no interferir
                except Exception:
                    pass
            for card in self._next_cards():
                try:
                    card.hide_card()
                except Exception:
                    pass
            self._next_cards_hidden = True
        except Exception:
            pass

    def _cancel_next_timers(self) -> None:
        """Para las cuentas sin cambiar estados ni flags. Nunca lanza."""
        try:
            for card in self._next_cards():
                try:
                    card.cancel_countdown()
                except Exception:
                    pass
        except Exception:
            pass

    def _reset_next_episode(self) -> None:
        """Episodio nuevo: oculta y limpia flags. Nunca lanza.

        El contenido se rellena aparte (``_fill_next_cards``) cuando el
        nuevo ``_next_item`` ya está asignado.
        """
        try:
            self._cancel_next_timers()
            for card in self._next_cards():
                try:
                    card.hide_card()
                except Exception:
                    pass
            self._next_dismissed = False
            self._next_no_rearm = False
            self._next_cards_hidden = True
        except Exception:
            pass

    def _start_next_countdown(self) -> None:
        """Cuenta atrás solo en la tarjeta activa. Nunca lanza."""
        try:
            if not bool(self._autoplay_enabled):
                return
            if bool(self._next_no_rearm):
                return
            active = self._next_active_card()
            if active is None:
                return
            try:
                if active.is_counting():
                    return
            except Exception:
                pass
            from ui.next_episode_card import COUNTDOWN_SECONDS

            active.start_countdown(COUNTDOWN_SECONDS)
            self._sync_next_visibility()
        except Exception:
            pass

    def _update_next_state(self) -> None:
        """Decide el estado de la tarjeta. Idempotente. Nunca lanza.

        Llamar SOLO al final de los slots existentes (nunca antes de la
        lógica actual ni dentro de ``_emit_save``).
        """
        try:
            if not self._next_eligible():
                self._hide_next_cards()
                return
            if bool(self._ended):
                # Al terminar: tarjeta + cuenta (solo autoplay ON).
                active = self._next_active_card()
                try:
                    counting = bool(active is not None and active.is_counting())
                except Exception:
                    counting = False
                if counting:
                    self._sync_next_visibility()
                    return
                for card in self._next_cards():
                    try:
                        card.show_finished()
                    except Exception:
                        pass
                if bool(self._autoplay_enabled) and not bool(self._next_no_rearm):
                    self._start_next_countdown()
                else:
                    self._sync_next_visibility()
                return
            # Sugerencia en los últimos 30 s (con duración conocida).
            try:
                if bool(self._stopping) or bool(self._seeking_resume):
                    return
                duration = int(self._duration_ms or 0)
                position = int(self._position_ms or 0)
            except (TypeError, ValueError):
                return
            if duration <= 0:
                return
            try:
                if any(c.is_counting() for c in self._next_cards()):
                    self._sync_next_visibility()
                    return
            except Exception:
                pass
            if 0 <= duration - position <= self.NEXT_SUGGEST_MS:
                active = self._next_active_card()
                try:
                    if (active is not None
                            and active.state() == active.SUGGESTION):
                        self._sync_next_visibility()
                        return
                except Exception:
                    pass
                for card in self._next_cards():
                    try:
                        card.show_suggestion()
                    except Exception:
                        pass
                self._sync_next_visibility()
                return
            self._hide_next_cards()
        except Exception:
            pass

    def _relocate_next_card(self) -> None:
        """Cambio de modo: traslada el restante sin reiniciar. Nunca lanza."""
        try:
            cards = self._next_cards()
            if not cards:
                return
            remaining = 0
            prior = None
            for card in cards:
                try:
                    if card.state() != card.HIDDEN and prior is None:
                        prior = card.state()
                except Exception:
                    pass
                try:
                    remaining = max(remaining, int(card.countdown_remaining()))
                except Exception:
                    pass
            for card in cards:
                try:
                    card.hide_card()
                except Exception:
                    pass
            if prior is None:
                return
            active = self._next_active_card()
            if active is None:
                return
            if prior == active.COUNTDOWN and remaining > 0:
                active.start_countdown(remaining)
            elif prior == active.SUGGESTION:
                active.show_suggestion()
            else:
                active.show_finished()
            self._sync_next_visibility()
        except Exception:
            pass

    def _fit_next_card(self) -> None:
        """Ventanas pequeñas: tarjeta compacta sin póster. Nunca lanza."""
        try:
            card = self._next_card
            if card is None or not card.isVisible():
                return
            try:
                card.set_compact(int(self.width() or 0) < 640)
            except Exception:
                pass
        except Exception:
            pass

    def _note_manual_seek(self, target_ms: int) -> None:
        """Seek atrás durante la cuenta: cancela y no rearma. Nunca lanza."""
        try:
            counting = any(c.is_counting() for c in self._next_cards())
            if not counting:
                return
            try:
                position = int(self._position_ms or 0)
                target = int(target_ms)
            except (TypeError, ValueError):
                return
            if target < position - 2000:
                self._next_no_rearm = True
                self._cancel_next_timers()
                for card in self._next_cards():
                    try:
                        card.show_finished()
                    except Exception:
                        pass
                self._sync_next_visibility()
        except Exception:
            pass

    def _on_next_cancel(self) -> None:
        """Botón Cancelar: para la cuenta, queda ▶ manual. Nunca lanza."""
        try:
            self._next_no_rearm = True
            self._cancel_next_timers()
            for card in self._next_cards():
                try:
                    card.show_finished()
                except Exception:
                    pass
            self._sync_next_visibility()
        except Exception:
            pass

    def _on_next_dismissed(self) -> None:
        """X: no reaparece en este episodio. Nunca lanza."""
        try:
            self._next_dismissed = True
            self._cancel_next_timers()
            for card in self._next_cards():
                try:
                    card.hide_card()
                except Exception:
                    pass
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Sesiones de visionado (Fase A): solo escucha, nunca altera el flujo.
    # ------------------------------------------------------------------
    def _start_session(self, item: dict[str, Any]) -> None:
        """Crea el tracker y su meta (started_at/date locales). No hace I/O."""
        try:
            from datetime import datetime as _dt

            from core import watch_sessions as _ws

            now = _dt.now().astimezone()
            self._session_meta = _ws.build_session_meta(
                dict(item), now.isoformat(), now.date().isoformat()
            )
            self._session_tracker = _ws.SessionTracker()
            self._session_open = True
        except Exception:
            self._session_tracker = None
            self._session_meta = None
            self._session_open = False
        # Heartbeat (Fase 1): checkpoint cada SESSION_HEARTBEAT_MS
        # mientras la sesión siga abierta. Se crea una sola vez.
        try:
            timer = getattr(self, "_session_heartbeat_timer", None)
            if timer is None:
                timer = QTimer(self)
                timer.setInterval(SESSION_HEARTBEAT_MS)
                try:
                    timer.setTimerType(Qt.TimerType.CoarseTimer)
                except Exception:
                    pass
                timer.timeout.connect(self._on_session_heartbeat)
                self._session_heartbeat_timer = timer
            if self._session_open and not timer.isActive():
                timer.start()
        except Exception:
            pass

    def _on_session_heartbeat(self) -> None:
        """Checkpoint periódico de la sesión (nunca lanza)."""
        try:
            if self._session_open:
                self._flush_session_checkpoint()
        except Exception:
            pass

    def _stop_session_heartbeat(self) -> None:
        try:
            timer = getattr(self, "_session_heartbeat_timer", None)
            if timer is not None:
                timer.stop()
        except Exception:
            pass

    def _feed_session(self) -> None:
        """Alimenta el tracker con la posición/estado actuales. Nunca lanza."""
        try:
            tracker = self._session_tracker
            if tracker is None or not self._session_open:
                return
            if self._player is None:
                return
            try:
                from PySide6.QtMultimedia import QMediaPlayer as _P

                playing = (
                    self._player.playbackState() == _P.PlaybackState.PlayingState
                )
            except Exception:
                return
            tracker.feed(self._position_ms, playing, time.monotonic())
        except Exception:
            pass

    def _flush_session_pause(self) -> None:
        """Checkpoint en pausa (compat): delega en el checkpoint común."""
        self._flush_session_checkpoint()

    def _flush_session_checkpoint(self) -> None:
        """Checkpoint de sesión: si hay >= 10 s, escribe el segmento.

        Evita duplicar dividiendo la sesión en segmentos: tras un append
        con éxito se renueva ``started_at``/``date`` y se reinicia el
        acumulado; el cierre final solo escribe el resto pendiente.
        Usado en pausa, en el heartbeat periódico y en guardados pasivos.
        """
        try:
            tracker = self._session_tracker
            if tracker is None or not self._session_open:
                return
            if tracker.seconds() < 10.0:
                return
            from datetime import datetime as _dt

            from core import watch_sessions as _ws

            record = tracker.finalize(self._session_meta or {})
            if record is None:
                return
            if not _ws.append_session(record, path=self._session_file):
                logger.warning(
                    "player: checkpoint de sesión no escrito para %s",
                    record.get("path"),
                )
                return
            now = _dt.now().astimezone()
            meta = dict(self._session_meta or {})
            meta["started_at"] = now.isoformat()
            meta["date"] = now.date().isoformat()
            self._session_meta = meta
            tracker.reset()
        except Exception:
            logger.warning(
                "player: checkpoint de sesión perdido por excepción",
                exc_info=True,
            )

    def _close_session(self) -> None:
        """Cierra y escribe la sesión si dura >= 10 s. Idempotente."""
        try:
            tracker = self._session_tracker
            meta = self._session_meta
            if tracker is None or not self._session_open:
                return
            self._session_open = False
            self._stop_session_heartbeat()
            # El tracker/meta se anulan DESPUÉS de intentar escribir el
            # registro finalizado: si finalize/append lanzan, el
            # registro no se pierde en silencio (queda logueado abajo
            # y el estado sigue siendo consistente para el cierre).
            record = tracker.finalize(meta or {})
            self._session_tracker = None
            self._session_meta = None
            if record is None:
                return
            from core import watch_sessions as _ws

            if not _ws.append_session(record, path=self._session_file):
                logger.warning(
                    "player: cierre de sesión no escrito para %s (se conserva el resto)",
                    record.get("path"),
                )
        except Exception:
            logger.warning(
                "player: cierre de sesión perdido por excepción",
                exc_info=True,
            )

    # ------------------------------------------------------------------
    # Pistas de audio y subtítulos: menú contextual (clic derecho)
    # ------------------------------------------------------------------
    NO_TRACKS_TEXT = "No disponible"
    OFF_TEXT = "Desactivados"
    _TRACK_MENU_PROP = "devhubTrackMenu"

    @staticmethod
    def _track_label(track: object, index: int, kind: str) -> str:
        """Etiqueta honesta para una pista del backend (sin inventar).

        Prueba ``label``/idioma/``id`` de forma defensiva; si la pista
        no expone nada útil, cae a ``"Pista N"`` numerada. ``kind`` es
        ``"audio"`` o ``"subs"`` para el fallback.
        """
        prefix = "Audio" if kind == "audio" else "Subtítulo"
        try:
            for attr in ("label", "description", "name", "title"):
                value = getattr(track, attr, None)
                if callable(value):
                    try:
                        value = value()
                    except Exception:
                        continue
                if isinstance(value, str) and value.strip():
                    return value.strip()
        except Exception:
            pass
        try:
            lang = getattr(track, "language", None)
            if callable(lang):
                try:
                    lang = lang()
                except Exception:
                    lang = None
            if lang is not None:
                text = str(lang).strip()
                if text:
                    return f"{prefix} {index + 1} ({text})"
        except Exception:
            pass
        try:
            track_id = getattr(track, "id", None)
            if callable(track_id):
                try:
                    track_id = track_id()
                except Exception:
                    track_id = None
            if isinstance(track_id, int) and track_id >= 0:
                return f"{prefix} {index + 1} (id {track_id})"
        except Exception:
            pass
        return f"{prefix} {index + 1}"

    @staticmethod
    def _unique_track_labels(
        entries: list[tuple[int, str]],
    ) -> list[tuple[int, str]]:
        """Desambigua etiquetas duplicadas solo cuando es necesario.

        Las etiquetas únicas se devuelven intactas. Ante colisión se
        añade un sufijo neutro basado en el índice (``" · N"``), sin
        inventar idiomas ni metadatos.
        """
        try:
            counts: dict[str, int] = {}
            for _, label in entries:
                counts[label] = counts.get(label, 0) + 1
            result: list[tuple[int, str]] = []
            for track_index, label in entries:
                if counts.get(label, 0) <= 1:
                    result.append((int(track_index), str(label)))
                else:
                    result.append(
                        (int(track_index), f"{label} · {int(track_index) + 1}")
                    )
            return result
        except Exception:
            return list(entries)

    def _current_track_data(
        self,
    ) -> tuple[list[tuple[int, str]], list[tuple[int, str]], int | None, int | None]:
        """Lee las pistas reales del backend (sin caché persistente).

        Devuelve ``(audio, subs, active_audio, active_subs)`` donde las
        listas son ``[(track_index, label)]`` ya desambiguadas. Sin
        Multimedia, sin player o sin pistas: listas vacías y activos a
        ``None``. Nunca lanza ni persiste nada.
        """
        if not HAS_MULTIMEDIA or self._player is None:
            return [], [], None, None
        try:
            audio_tracks = list(self._player.audioTracks() or [])
        except Exception:
            audio_tracks = []
        try:
            subs_tracks = list(self._player.subtitleTracks() or [])
        except Exception:
            subs_tracks = []
        try:
            active_audio: int | None = int(self._player.activeAudioTrack())
        except (TypeError, ValueError):
            active_audio = None
        except Exception:
            active_audio = None
        try:
            active_subs: int | None = int(self._player.activeSubtitleTrack())
        except (TypeError, ValueError):
            active_subs = None
        except Exception:
            active_subs = None
        # activeTrack() puede devolver -1/None cuando no hay selección.
        if active_audio is not None and active_audio < 0:
            active_audio = None
        if active_subs is not None and active_subs < 0:
            active_subs = None
        try:
            audio_entries = self._unique_track_labels([
                (i, self._track_label(t, i, "audio"))
                for i, t in enumerate(audio_tracks)
            ])
        except Exception:
            audio_entries = []
        try:
            subs_entries = self._unique_track_labels([
                (i, self._track_label(t, i, "subs"))
                for i, t in enumerate(subs_tracks)
            ])
        except Exception:
            subs_entries = []
        return audio_entries, subs_entries, active_audio, active_subs

    def _reset_track_combos(self) -> None:
        """Limpia la caché de pistas (compat: ya no hay selectores).

        Se conserva el nombre porque ``open_item`` la invoca al cambiar
        de contenido. El menú contextual lee el backend en cada
        apertura, así que basta con olvidar lo anterior.
        """
        try:
            self._cached_audio_entries = []
            self._cached_subs_entries = []
            self._cached_active_audio = None
            self._cached_active_subs = None
        except Exception:
            pass

    def _refresh_track_combos(self) -> None:
        """Actualiza la caché con las pistas reales del backend.

        Se llama al cargar el medio y ante ``tracksChanged``. No toca
        la reproducción, el progreso ni el historial. Nunca lanza.
        """
        try:
            audio, subs, active_audio, active_subs = self._current_track_data()
        except Exception:
            return
        try:
            self._cached_audio_entries = audio
            self._cached_subs_entries = subs
            self._cached_active_audio = active_audio
            self._cached_active_subs = active_subs
        except Exception:
            pass

    def _on_tracks_changed(self) -> None:
        try:
            self._refresh_track_combos()
        except Exception:
            pass

    def _select_audio_track(self, track_index: int) -> None:
        """Activa una pista de audio real sin reiniciar la reproducción."""
        if not HAS_MULTIMEDIA or self._player is None:
            return
        try:
            index = int(track_index)
        except (TypeError, ValueError):
            return
        except Exception:
            return
        if index < 0:
            return
        try:
            self._player.setActiveAudioTrack(index)
        except Exception:
            pass

    def _select_subtitle_track(self, track_index: int) -> None:
        """Activa una pista de subtítulos (``-1`` = Desactivados)."""
        if not HAS_MULTIMEDIA or self._player is None:
            return
        try:
            index = int(track_index)
        except (TypeError, ValueError):
            return
        except Exception:
            return
        try:
            self._player.setActiveSubtitleTrack(index)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Salida de audio (auriculares / monitor / sistema). Sin recrear el
    # player: QAudioOutput.setDevice() conmuta en caliente y la
    # reproducción continúa (sin corte de posición ni de volumen/mute).
    # ------------------------------------------------------------------
    def set_audio_output(self, pref: Any) -> None:
        """Aplica la preferencia de salida sin emitir ni persistir.

        ``"default"`` (o valor vacío/inválido) = predeterminada del
        sistema. OcioTab la llama al abrir con el valor de
        ``media.audio_output``; el guardado solo ocurre ante elección
        explícita del usuario (ver ``_select_audio_output_device``).
        Nunca lanza.
        """
        try:
            from core.config import sanitize_audio_output

            pref = sanitize_audio_output(pref)
        except Exception:
            try:
                pref = str(pref).strip() or AUDIO_OUTPUT_DEFAULT
            except Exception:
                pref = AUDIO_OUTPUT_DEFAULT
        self._audio_output_pref = pref
        try:
            self._apply_audio_output_pref()
        except Exception:
            pass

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
        except Exception:
            try:
                percent = max(0, min(100, int(value)))  # type: ignore[arg-type]
            except Exception:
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
            except Exception:
                pass
        if getattr(self, "_fs_overlay", None) is not None:
            try:
                muted = bool(self._audio.isMuted()) if self._audio else False
            except Exception:
                muted = False
            try:
                self._fs_overlay.set_volume(percent, muted)
            except Exception:
                pass
        if self._audio is not None:
            try:
                self._audio.setVolume(percent / 100.0)
                self._refresh_mute_icon()
            except Exception:
                pass

    def audio_output_devices(self) -> list:
        """Dispositivos de salida no nulos (nunca lanza)."""
        try:
            if not HAS_MULTIMEDIA:
                return []
            from PySide6.QtMultimedia import QMediaDevices

            devs = QMediaDevices.audioOutputs()
        except Exception:
            return []
        try:
            return [d for d in (devs or []) if not d.isNull()]
        except Exception:
            return []

    def current_audio_output_label(self) -> str:
        """Etiqueta de la salida efectiva (para tooltips). Nunca lanza."""
        try:
            if not HAS_MULTIMEDIA or self._audio is None:
                return "No disponible"
            label = audio_device_label(self._audio.device())
            if not label:
                return "No disponible"
            if self._audio_output_pref == AUDIO_OUTPUT_DEFAULT:
                return f"{label} (sistema)"
            return label
        except Exception:
            return "—"

    def _apply_audio_output_pref(self) -> None:
        """Conmuta QAudioOutput a la preferencia (o al sistema).

        Si el dispositivo elegido ya no existe (desconectado), cae a la
        predeterminada del sistema sin tocar la preferencia: al
        reconectarlo, el siguiente ``audioOutputsChanged`` la restaura.
        Conserva volumen y mute. Nunca lanza ni detiene la reproducción.
        """
        if not HAS_MULTIMEDIA or self._audio is None:
            return
        try:
            from PySide6.QtMultimedia import QMediaDevices

            target = None
            if self._audio_output_pref != AUDIO_OUTPUT_DEFAULT:
                for dev in self.audio_output_devices():
                    if audio_device_id_str(dev) == self._audio_output_pref:
                        target = dev
                        break
            if target is None:
                target = QMediaDevices.defaultAudioOutput()
            if target is None or target.isNull():
                return
            try:
                current_id = audio_device_id_str(self._audio.device())
            except Exception:
                current_id = ""
            if current_id != audio_device_id_str(target):
                try:
                    volume = float(self._audio.volume())
                except Exception:
                    volume = 0.7
                try:
                    muted = bool(self._audio.isMuted())
                except Exception:
                    muted = False
                try:
                    self._audio.setDevice(target)
                except Exception:
                    return
                try:
                    self._audio.setVolume(volume)
                    self._audio.setMuted(muted)
                except Exception:
                    pass
        except Exception:
            pass
        finally:
            try:
                self._refresh_output_button()
            except Exception:
                pass

    def _on_audio_outputs_changed(self) -> None:
        """Dispositivos enchufados/desconectados o cambio del sistema.

        En modo ``"default"`` sigue a la nueva predeterminada; con un
        dispositivo fijo, restaura la preferencia si volvió o cae al
        sistema si desapareció. Nunca lanza ni interrumpe la escucha.
        """
        try:
            self._apply_audio_output_pref()
        except Exception:
            pass

    def _select_audio_output_device(self, pref: str) -> None:
        """Elección explícita del usuario: aplica, avisa y persiste (vía Ocio)."""
        try:
            from core.config import sanitize_audio_output

            pref = sanitize_audio_output(pref)
        except Exception:
            try:
                pref = str(pref).strip() or AUDIO_OUTPUT_DEFAULT
            except Exception:
                pref = AUDIO_OUTPUT_DEFAULT
        self._audio_output_pref = pref
        try:
            self._apply_audio_output_pref()
        except Exception:
            pass
        try:
            self.audio_output_changed.emit(pref)
        except Exception:
            pass

    def _refresh_output_button(self) -> None:
        """Tooltip del botón con la salida efectiva. Solo visual."""
        try:
            btn = getattr(self, "btn_output", None)
            if btn is None:
                return
            btn.setToolTip(f"Salida de audio: {self.current_audio_output_label()}")
            if getattr(self, "_fs_overlay", None) is not None:
                try:
                    anchor = getattr(self._fs_overlay, "btn_output", None)
                    if anchor is not None:
                        anchor.setToolTip(
                            f"Salida de audio: {self.current_audio_output_label()}"
                        )
                except Exception:
                    pass
        except Exception:
            pass

    def _fill_output_menu(self, menu: QMenu) -> None:
        """Rellena ``menu`` con predeterminada + dispositivos (exclusivo).

        Usado por el botón dedicado y por el submenú del menú de pistas.
        Nunca inventa dispositivos: solo ``QMediaDevices``. Nunca lanza.
        """
        try:
            from PySide6.QtGui import QAction, QActionGroup
        except Exception:
            return
        try:
            group = QActionGroup(menu)
            group.setExclusive(True)
            try:
                from PySide6.QtMultimedia import QMediaDevices

                system_label = audio_device_label(QMediaDevices.defaultAudioOutput())
            except Exception:
                system_label = ""
            default_text = "Predeterminado del sistema"
            if system_label:
                default_text += f" ({system_label})"
            default_act = QAction(default_text, menu)
            default_act.setCheckable(True)
            try:
                default_act.setChecked(
                    self._audio_output_pref == AUDIO_OUTPUT_DEFAULT
                )
            except Exception:
                pass
            default_act.triggered.connect(
                lambda _checked=False: self._select_audio_output_device(
                    AUDIO_OUTPUT_DEFAULT
                )
            )
            group.addAction(default_act)
            menu.addAction(default_act)
            devices = self.audio_output_devices()
            if devices:
                try:
                    menu.addSeparator()
                except Exception:
                    pass
                for dev in devices:
                    dev_id = audio_device_id_str(dev)
                    label = audio_device_label(dev) or dev_id or "Dispositivo"
                    act = QAction(str(label), menu)
                    act.setCheckable(True)
                    try:
                        act.setChecked(
                            self._audio_output_pref != AUDIO_OUTPUT_DEFAULT
                            and dev_id == self._audio_output_pref
                        )
                    except Exception:
                        act.setChecked(False)
                    act.triggered.connect(
                        lambda _checked=False, i=str(dev_id): (
                            self._select_audio_output_device(i)
                        )
                    )
                    group.addAction(act)
                    menu.addAction(act)
            else:
                empty = QAction("No hay salidas de audio disponibles", menu)
                empty.setEnabled(False)
                menu.addAction(empty)
        except Exception:
            pass

    def _build_output_menu(self) -> QMenu:
        """Menú de salida de audio (fresco en cada apertura). Nunca lanza."""
        menu = QMenu(self)
        try:
            menu.setStyleSheet(self._track_menu_style())
        except Exception:
            pass
        try:
            self._fill_output_menu(menu)
        except Exception:
            pass
        return menu

    def _show_output_menu_from_button(self, button=None) -> None:
        """Abre el menú de salida anclado al botón dedicado (de la barra emisora)."""
        try:
            menu = self._build_output_menu()
        except Exception:
            return
        try:
            anchor = button if button is not None else self.btn_output
            pos = anchor.mapToGlobal(anchor.rect().bottomLeft())
            menu.exec(pos)
        except Exception:
            pass
        finally:
            try:
                menu.deleteLater()
            except Exception:
                pass

    def _show_output_menu_fs(self) -> None:
        """Abre el menú de salida anclado al botón del overlay (FS)."""
        try:
            menu = self._build_output_menu()
        except Exception:
            return
        try:
            anchor = getattr(getattr(self, "_fs_overlay", None), "btn_output", None)
            if anchor is not None:
                pos = anchor.mapToGlobal(anchor.rect().bottomLeft())
            else:
                from PySide6.QtGui import QCursor

                pos = QCursor.pos()
            menu.exec(pos)
        except Exception:
            pass
        finally:
            try:
                menu.deleteLater()
            except Exception:
                pass

    def _install_track_menu(self, widget: QWidget | None) -> None:
        """Activa el menú contextual de pistas UNA sola vez por widget."""
        if widget is None:
            return
        try:
            if bool(widget.property(self._TRACK_MENU_PROP)):
                return
            widget.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            widget.customContextMenuRequested.connect(self._show_track_menu)
            widget.setProperty(self._TRACK_MENU_PROP, True)
        except Exception:
            pass

    def _track_menu_style(self) -> str:
        return (
            "QMenu {"
            f" background-color: {SURFACE}; color: {TEXT};"
            f" border: 1px solid {BORDER}; border-radius: 8px;"
            " padding: 4px; }"
            "QMenu::item { padding: 6px 22px 6px 28px; border-radius: 6px; }"
            "QMenu::item:selected {"
            f" background-color: {SURFACE_ALT}; color: {TEXT}; }}"
            "QMenu::item:disabled {"
            f" color: {TEXT_MUTED}; background: transparent; }}"
            "QMenu::indicator { width: 14px; height: 14px; }"
            "QMenu::separator { height: 1px;"
            f" background: {BORDER}; margin: 4px 8px; }}"
        )

    def _build_track_menu(self) -> QMenu:
        """Construye el menú contextual con las pistas reales actuales.

        Se crea fresco en cada apertura (sin conexiones colgando): el
        llamante lo muestra con ``exec()`` y lo destruye después. Nunca
        inventa pistas: solo ``audioTracks()/subtitleTracks()`` y sus
        activos. Nunca toca reproducción, progreso ni historial.
        """
        menu = QMenu(self)
        try:
            menu.setStyleSheet(self._track_menu_style())
        except Exception:
            pass
        try:
            audio_entries, subs_entries, active_audio, active_subs = (
                self._current_track_data()
            )
        except Exception:
            audio_entries, subs_entries, active_audio, active_subs = [], [], None, None
        # --- Salida de audio: auriculares / monitor / sistema. ---
        try:
            output_menu = menu.addMenu("Salida de audio")
            self._fill_output_menu(output_menu)
        except Exception:
            pass
        # --- Audio: visible siempre; deshabilitado si no hay pistas. ---
        audio_menu = menu.addMenu("Audio")
        try:
            if not audio_entries:
                audio_menu.setEnabled(False)
            else:
                group = QActionGroup(menu)
                group.setExclusive(True)
                for track_index, label in audio_entries:
                    act = QAction(str(label), menu)
                    act.setCheckable(True)
                    try:
                        act.setChecked(
                            active_audio is not None
                            and int(track_index) == int(active_audio)
                        )
                    except Exception:
                        act.setChecked(False)
                    act.triggered.connect(
                        lambda _checked=False, i=int(track_index): (
                            self._select_audio_track(i)
                        )
                    )
                    group.addAction(act)
                    audio_menu.addAction(act)
        except Exception:
            pass
        # --- Subtítulos: siempre al menos «Desactivados». ---
        subs_menu = menu.addMenu("Subtítulos")
        try:
            subs_group = QActionGroup(menu)
            subs_group.setExclusive(True)
            off = QAction(self.OFF_TEXT, menu)
            off.setCheckable(True)
            off.setChecked(active_subs is None)
            off.triggered.connect(
                lambda _checked=False: self._select_subtitle_track(-1)
            )
            subs_group.addAction(off)
            subs_menu.addAction(off)
            if subs_entries:
                try:
                    subs_menu.addSeparator()
                except Exception:
                    pass
                for track_index, label in subs_entries:
                    act = QAction(str(label), menu)
                    act.setCheckable(True)
                    try:
                        act.setChecked(
                            active_subs is not None
                            and int(track_index) == int(active_subs)
                        )
                    except Exception:
                        act.setChecked(False)
                    act.triggered.connect(
                        lambda _checked=False, i=int(track_index): (
                            self._select_subtitle_track(i)
                        )
                    )
                    subs_group.addAction(act)
                    subs_menu.addAction(act)
        except Exception:
            pass
        return menu

    def _show_track_menu(self, pos) -> None:
        """Slot de ``customContextMenuRequested``: abre el menú de pistas."""
        source: QWidget | None = None
        try:
            sender = self.sender()
            if isinstance(sender, QWidget):
                source = sender
        except Exception:
            source = None
        if source is None:
            source = getattr(self, "video_container", None) or self
        try:
            menu = self._build_track_menu()
        except Exception:
            return
        try:
            try:
                global_pos = source.mapToGlobal(pos)
            except Exception:
                try:
                    from PySide6.QtGui import QCursor

                    global_pos = QCursor.pos()
                except Exception:
                    menu.deleteLater()
                    return
            menu.exec(global_pos)
        except Exception:
            pass
        finally:
            try:
                menu.deleteLater()
            except Exception:
                pass

    def _resume_tolerance_ms(self) -> int:
        """Margen para dar por confirmado el seek de reanudación."""
        try:
            target = int(self._resume_target_ms or 0)
        except (TypeError, ValueError):
            return RESUME_CONFIRM_TOLERANCE_MS
        return max(RESUME_CONFIRM_TOLERANCE_MS, int(target * RESUME_CONFIRM_RATIO))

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
        try:
            target = min(int(self._pending_resume_ms), int(self._duration_ms))
        except (TypeError, ValueError):
            self._abandon_resume(start_playback=False)
            return False
        if target <= 0:
            self._abandon_resume(start_playback=False)
            return False
        try:
            self._player.setPosition(target)
        except Exception:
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
        if start_playback and self._player is not None:
            self._position_ms = 0
            self.time_current.setText(format_time_ms(0))
            try:
                self._player.play()
            except Exception:
                pass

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
        self._position_ms = max(0, int(position))
        self._set_status_message("")
        if not self.seek_slider.isSliderDown() and self._duration_ms > 0:
            self.seek_slider.setValue(self._position_ms)
        self.time_current.setText(format_time_ms(self._position_ms))
        if self._fs_overlay is not None and self._is_fullscreen:
            try:
                self._fs_overlay.set_position(
                    self._position_ms, int(self._duration_ms or 0)
                )
            except Exception:
                pass
        if self._player is not None:
            try:
                self._player.play()
            except Exception:
                pass
        self._emit_save(force=True)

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
            self._stopping = True
            try:
                self._player.stop()
            except Exception:
                self._stopping = False
        self.exit_fullscreen()
        # Parado y fuera de FS: la inhibición cae tras la gracia (cubre
        # un replay inmediato sin huecos que despierten al salvapantallas).
        try:
            self._sync_idle_inhibit()
        except Exception:
            pass
        try:
            self._sync_mouse_led()
        except Exception:
            pass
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
        except Exception:
            pass
        # Fase A: cierre final de sesión (idempotente, nunca lanza).
        try:
            self._close_session()
        except Exception:
            pass
        # Fase 4: apagar cuentas y tarjetas (aislado).
        try:
            self._cancel_next_timers()
            for card in self._next_cards():
                try:
                    card.hide_card()
                except Exception:
                    pass
        except Exception:
            pass
        # Nunca dejar ventanas huérfanas ni filtros colgando al cerrar.
        try:
            self._cleanup_fs()
        except Exception:
            pass
        # La OSD embebida también es top-level: ocultarla y pararla.
        try:
            ov = getattr(self, "_emb_overlay", None)
            if ov is not None:
                try:
                    ov.setVisible(False)
                except Exception:
                    pass
                try:
                    ov.deleteLater()
                except Exception:
                    pass
            if getattr(self, "_emb_follow_timer", None) is not None:
                self._emb_follow_timer.stop()
        except Exception:
            pass
        try:
            win = getattr(self, "_emb_win_tracked", None)
            if win is not None:
                try:
                    win.removeEventFilter(self)
                except Exception:
                    pass
        except Exception:
            pass
        # Cierre de app: liberar inhibición al instante (sin gracia:
        # el proceso muere y no debe quedar el equipo sin bloqueo).
        try:
            self._sync_idle_inhibit(immediate=True)
        except Exception:
            pass
        # Cierre de app: restaurar el LED al instante (ver core/mouse_led.py).
        try:
            self._sync_mouse_led()
        except Exception:
            pass
        try:
            if self._player is not None:
                self._player.setSource(QUrl())
        except Exception:
            pass
        self._item = None
        self._next_item = None
        try:
            self.btn_next_inline.setVisible(False)
        except Exception:
            pass
        try:
            self.btn_folder.setEnabled(False)
        except Exception:
            pass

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
                    if (
                        self._item is not None
                        and not bool(getattr(self, "_session_open", False))
                    ):
                        self._start_session(dict(self._item))
                except Exception:
                    pass
                self._player.play()
        except Exception:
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
        self._stopping = True
        try:
            self._player.stop()
        except Exception:
            self._stopping = False
            return
        if self._item is not None:
            try:
                self.stopped.emit(dict(self._item))
            except Exception:
                pass
        # Fase A: Detener expreso cierra la sesión (aislado, idempotente).
        try:
            self._close_session()
        except Exception:
            pass
        # Fase 4: Detener cierra la tarjeta (episodio terminado).
        try:
            self._cancel_next_timers()
            for card in self._next_cards():
                try:
                    card.hide_card()
                except Exception:
                    pass
        except Exception:
            pass
        # Detenido: la inhibición cae tras la gracia (replay sin huecos).
        try:
            self._sync_idle_inhibit()
        except Exception:
            pass
        try:
            self._sync_mouse_led()
        except Exception:
            pass

    def seek_by(self, delta_ms: int) -> None:
        """Desplaza la posición en ``delta_ms`` (p. ej. ±``SKIP_MS``).

        Reutiliza la vía de búsqueda existente (``_on_slider_moved``):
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
                except Exception:
                    pass
            self._audio.setMuted(not muted)
            self._refresh_mute_icon()
            if self._fs_overlay is not None:
                try:
                    self._fs_overlay.set_muted(not muted)
                except Exception:
                    pass
        except Exception:
            pass

    # -- Inhibición de bloqueo/suspensión (solo FS + play) ------------
    def _idle_inhibitor_get(self):  # type: ignore[no-untyped-def]
        """Devuelve el inhibidor, creándolo una vez. Nunca lanza."""
        try:
            if self._idle_inhibitor is None:
                from core.idle_inhibit import IdleInhibitor

                self._idle_inhibitor = IdleInhibitor()
            return self._idle_inhibitor
        except Exception:
            return None

    def _release_idle_inhibit_now(self) -> None:
        """Suelta la inhibición al instante (fin de la gracia o apagado)."""
        try:
            timer = getattr(self, "_inhibit_grace_timer", None)
            if timer is not None:
                try:
                    timer.stop()
                except Exception:
                    pass
        except Exception:
            pass
        try:
            inh = self._idle_inhibitor_get()
            if inh is not None:
                inh.release()
        except Exception:
            pass

    def _sync_idle_inhibit(self, immediate: bool = False) -> None:
        """Mantiene la inhibición en FS + Playing/Paused; si no, gracia.

        Sin condición de hold no se libera al instante (salvo
        ``immediate=True`` en apagado): se inicia/rearma la gracia de
        :data:`INHIBIT_RELEASE_GRACE_MS` y solo al expirar se suelta.
        Un re-hold (p. ej. autoplay del siguiente episodio) cancela la
        gracia pendiente sin huecos. Idempotente y silencioso.
        """
        try:
            state_playing = False
            state_paused = False
            try:
                if HAS_MULTIMEDIA and self._player is not None:
                    from PySide6.QtMultimedia import QMediaPlayer as _P

                    _state = self._player.playbackState()
                    state_playing = _state == _P.PlaybackState.PlayingState
                    state_paused = _state == _P.PlaybackState.PausedState
            except Exception:
                state_playing = False
                state_paused = False
            hold = bool(getattr(self, "_is_fullscreen", False)) and (
                state_playing or state_paused
            )
            if hold:
                try:
                    timer = getattr(self, "_inhibit_grace_timer", None)
                    if timer is not None:
                        timer.stop()
                except Exception:
                    pass
                try:
                    inh = self._idle_inhibitor_get()
                    if inh is not None:
                        # Backoff: tras un fallo no reintentar en cada
                        # poll de 200 ms (spawns dbus-send bloqueantes
                        # en el hilo GUI). Al adquirir, rearme limpio.
                        _now_ms = time.monotonic() * 1000.0
                        _retry_at = float(
                            getattr(self, "_inhibit_retry_at_ms", 0.0) or 0.0
                        )
                        if _now_ms < _retry_at and not bool(inh.is_active):
                            pass  # aún en backoff: no tocar el inhibidor
                        elif bool(inh.acquire()):
                            self._inhibit_retry_at_ms = 0.0
                        else:
                            self._inhibit_retry_at_ms = (
                                _now_ms + FS_WATCHDOG_RETRY_MS
                            )
                except Exception:
                    pass
            elif immediate:
                # Sin hold: el próximo FS reintenta de inmediato.
                self._inhibit_retry_at_ms = 0.0
                try:
                    self._release_idle_inhibit_now()
                except Exception:
                    pass
            else:
                # Sin hold: el próximo FS reintenta de inmediato.
                self._inhibit_retry_at_ms = 0.0
                try:
                    timer = getattr(self, "_inhibit_grace_timer", None)
                    if timer is not None:
                        timer.start()
                except Exception:
                    try:
                        inh = self._idle_inhibitor_get()
                        if inh is not None:
                            inh.release()
                    except Exception:
                        pass
            # Criterio para aliviar el monitor del dashboard: FS + vídeo
            # en marcha o en pausa (no solo Playing, para no subir/bajar
            # la cadencia en cada pausa).
            try:
                self._sync_hd_mode(bool(getattr(self, "_is_fullscreen", False)) and (state_playing or state_paused))
            except Exception:
                pass
        except Exception:
            pass

    def _sync_hd_mode(self, active: bool) -> None:
        """Avisa a la ventana principal (duck-typed) del modo vídeo."""
        try:
            win = self.window()
        except Exception:
            return
        try:
            setter = getattr(win, "set_video_hd_mode", None)
            if callable(setter):
                setter(bool(active))
        except Exception:
            pass

    def _mouse_led_get(self):  # type: ignore[no-untyped-def]
        """Devuelve el governor del LED, creándolo una vez. Nunca lanza."""
        try:
            if self._mouse_led is None:
                from core.mouse_led import MouseLedGovernor

                self._mouse_led = MouseLedGovernor()
            return self._mouse_led
        except Exception:
            return None

    def _sync_mouse_led(self) -> None:
        """Apaga el LED en FS + Playing/Paused; si no, lo restaura.

        Sin gracia a diferencia de ``_sync_idle_inhibit``: al salir de
        FS el LED debe volver al instante a su estado anterior.
        Idempotente y silencioso; sin G203/ratbagctl/OpenRGB es no-op.
        """
        try:
            state_playing = False
            state_paused = False
            try:
                if HAS_MULTIMEDIA and self._player is not None:
                    from PySide6.QtMultimedia import QMediaPlayer as _P

                    _state = self._player.playbackState()
                    state_playing = _state == _P.PlaybackState.PlayingState
                    state_paused = _state == _P.PlaybackState.PausedState
            except Exception:
                state_playing = False
                state_paused = False
            hold = bool(getattr(self, "_is_fullscreen", False)) and (
                state_playing or state_paused
            )
            try:
                gov = self._mouse_led_get()
                if gov is None:
                    return
                if hold:
                    # Backoff: sin G203 usable no reintentar en cada
                    # poll de 200 ms (escaneos hidraw / spawns ratbagctl
                    # en el hilo GUI tumbaban frames). Ver el inhibidor.
                    _now_ms = time.monotonic() * 1000.0
                    _retry_at = float(
                        getattr(self, "_led_retry_at_ms", 0.0) or 0.0
                    )
                    if _now_ms < _retry_at and not bool(gov.is_active):
                        return
                try:
                    from core.mouse_led import dlog as _led_log

                    _led_log(
                        f"sync: fs={bool(getattr(self, '_is_fullscreen', False))} "
                        f"playing={state_playing} paused={state_paused} "
                        f"hold={hold} activo={bool(gov.is_active)}"
                    )
                except Exception:
                    pass
                if hold:
                    if bool(gov.acquire()):
                        self._led_retry_at_ms = 0.0
                        self._led_fail_warned = False
                    else:
                        self._led_retry_at_ms = (
                            time.monotonic() * 1000.0 + FS_WATCHDOG_RETRY_MS
                        )
                        # Un solo aviso por sesión de FS (solo log, sin
                        # diálogos): que el LED no se apague nunca más
                        # sea invisible. El detalle fino va al log de
                        # diagnóstico con DEVHUB_MOUSE_LED_DEBUG=1.
                        if not bool(getattr(self, "_led_fail_warned", False)):
                            self._led_fail_warned = True
                            logger.warning(
                                "player: no se pudo apagar el LED del "
                                "G203 en pantalla completa; se reintenta "
                                "en 30 s. Detalle con "
                                "DEVHUB_MOUSE_LED_DEBUG=1"
                            )
                else:
                    # Sin hold: el próximo FS reintenta de inmediato.
                    self._led_retry_at_ms = 0.0
                    self._led_fail_warned = False
                    gov.release()
            except Exception:
                pass
        except Exception:
            pass

    def toggle_fullscreen(self) -> None:
        """Alterna la ventana dedicada de pantalla completa.

        No usa ``QVideoWidget.setFullScreen(True)`` (dejaba los controles
        en la ventana original): conmuta el VideoOutput del único
        QMediaPlayer a la ventana dedicada, que lleva su propia barra
        superpuesta. La reproducción no se detiene ni se recrea.
        En FS + Playing/Paused se inhibe el bloqueo/suspensión del
        equipo (ver ``core/idle_inhibit.py``); al salir se libera.
        """
        try:
            if self._is_fullscreen:
                self.exit_fullscreen()
            else:
                self._enter_fullscreen()
        except Exception as exc:
            self.error_message.emit(f"No se pudo activar la pantalla completa: {exc}")

    def exit_fullscreen(self) -> None:
        """Sale de pantalla completa restaurando el VideoOutput original."""
        if not self._is_fullscreen:
            return
        try:
            if self._hide_timer is not None:
                try:
                    self._hide_timer.stop()
                except Exception:
                    pass
            if self._poll_timer is not None:
                try:
                    self._poll_timer.stop()
                except Exception:
                    pass
            self._fs_last_cursor_pos = None
            # Restaurar el sumidero original ANTES de ocultar: el backend
            # sigue reproduciendo sin pausa ni pérdida de posición.
            if self._player is not None and self._video is not None:
                try:
                    self._player.setVideoOutput(self._video)
                except Exception:
                    pass
            # Las OSDs son top-level: no se ocultan con la ventana, hacerlo aquí.
            if self._fs_overlay is not None:
                try:
                    self._fs_overlay.setVisible(False)
                except Exception:
                    pass
            if self._fs_title is not None:
                try:
                    self._fs_title.setVisible(False)
                except Exception:
                    pass
            try:
                _flash = getattr(self, "_fs_flash", None)
                if _flash is not None:
                    _flash.setVisible(False)
            except Exception:
                pass
            if self._fs_window is not None:
                try:
                    self._fs_window.hide()
                except Exception:
                    pass
            # Compatibilidad: por si algún estado heredado dejó el
            # QVideoWidget embebido en fullscreen nativo.
            if self._video is not None:
                try:
                    self._video.setFullScreen(False)
                except Exception:
                    pass
            try:
                self.unsetCursor()
            except Exception:
                pass
        finally:
            self._is_fullscreen = False
            self._set_status_message("")
        # Fase 4: trasladar la tarjeta al modo embebido (sin reiniciar).
        try:
            self._relocate_next_card()
        except Exception:
            pass
        # Fuera de FS nunca se inhibe: liberar por si acaso.
        try:
            self._sync_idle_inhibit()
        except Exception:
            pass
        # Fuera de FS el LED vuelve a su estado anterior.
        try:
            self._sync_mouse_led()
        except Exception:
            pass
        # Al salir de FS vuelve la OSD embebida sobre el vídeo.
        try:
            self._sync_emb_overlay()
        except Exception:
            pass

    # -- pantalla completa dedicada (opción A) ------------------------
    def _ensure_fs_window(self) -> bool:
        """Crea (una vez) y conecta la ventana + overlays. False si no hay backend."""
        if (
            self._fs_window is not None
            and self._fs_overlay is not None
            and self._fs_title is not None
        ):
            # El flash puede faltar en ventanas creadas por versiones
            # antiguas: crearlo de forma perezosa sin reconstruir todo.
            try:
                if getattr(self, "_fs_flash", None) is None:
                    from ui.player_overlay import CenterFlashOverlay as _Flash

                    flash = _Flash()
                    self._fs_flash = flash
                    try:
                        self._fs_window.flash_overlay = flash
                    except Exception:
                        pass
                    try:
                        self._install_fs_tracking(flash)
                    except Exception:
                        pass
            except Exception:
                pass
            # Fase 4: tarjeta FS perezosa para ventanas de versiones
            # antiguas (mismo patrón que el flash).
            try:
                if getattr(self, "_next_card_fs", None) is None:
                    from ui.next_episode_card import NextEpisodeCard as _Card

                    card = _Card(None, top_level=True)
                    card.setVisible(False)
                    try:
                        self._fs_window.card_overlay = card
                    except Exception:
                        pass
                    try:
                        card.play_requested.connect(self._on_next_clicked)
                        card.cancel_requested.connect(self._on_next_cancel)
                        card.dismissed.connect(self._on_next_dismissed)
                    except Exception:
                        pass
                    self._next_card_fs = card
                    self._fill_next_cards()
            except Exception:
                pass
            return True
        if not HAS_MULTIMEDIA or self._player is None:
            return False
        try:
            from ui.player_overlay import (
                CenterFlashOverlay,
                ControlOverlay,
                FullscreenWindow,
                TitleOverlay,
            )
        except Exception:
            return False
        try:
            fs_window = FullscreenWindow()
            # OSDs top-level (no hijas): la ventana nativa del vídeo tapa
            # a cualquier hermana en el servidor X.
            overlay = ControlOverlay(None, top_level=True)
            fs_window.overlay = overlay
            title = TitleOverlay(None, top_level=True)
            title.set_title(format_fs_title(self._item))
            fs_window.title_overlay = title
            flash = CenterFlashOverlay()
            fs_window.flash_overlay = flash
            # Fase 4: tarjeta del siguiente como OSD top-level (mismas
            # flags que ControlOverlay). Contenido sincronizado aparte.
            from ui.next_episode_card import NextEpisodeCard as _Card

            card = _Card(None, top_level=True)
            card.setVisible(False)
            fs_window.card_overlay = card
        except Exception:
            return False
        try:
            # Misma conexión que la barra embebida (salvo salir de FS).
            self._connect_controls_bar(overlay, embedded=False)
            try:
                card.play_requested.connect(self._on_next_clicked)
                card.cancel_requested.connect(self._on_next_cancel)
                card.dismissed.connect(self._on_next_dismissed)
            except Exception:
                pass
            fs_window.mouse_moved.connect(self._on_fs_activity)
            fs_window.exit_requested.connect(self.exit_fullscreen)
            fs_window.key_value.connect(self._on_fs_key_value)
            fs_window.key_action.connect(self._on_fs_key_action)
            # El QVideoWidget de Qt6 renderiza en un hijo interno
            # (contenedor de QVideoWindow, detalle de implementación de
            # Qt) que recibe el cursor en lugar del propio QVideoWidget.
            # Sin tracking en ESE hijo no se genera ningún MouseMove.
            # Se rastrea ventana + vídeo (+ sus descendientes) + overlays.
            try:
                fs_window.destroyed.connect(self._on_fs_window_destroyed)
            except Exception:
                pass
            for watched in [fs_window, fs_window.video_widget, overlay, title, flash]:
                self._install_fs_tracking(watched)
            try:
                for child in overlay.findChildren(QWidget):
                    self._install_fs_tracking(child)
            except Exception:
                pass
            try:
                for child in title.findChildren(QWidget):
                    self._install_fs_tracking(child)
            except Exception:
                pass
            self._track_fs_video_children()
        except Exception:
            pass
        self._fs_window = fs_window
        self._fs_overlay = overlay
        self._fs_title = title
        self._fs_flash = flash
        # Fase 4: guardar la tarjeta FS (contenido sync en _fill_next).
        try:
            self._next_card_fs = card
            self._fill_next_cards()
        except Exception:
            pass
        # Suprime el flash automático justo al entrar (autoplay inicial).
        try:
            import time as _time

            self._fs_flash_suppress_until = _time.monotonic() + 1.0
        except Exception:
            self._fs_flash_suppress_until = 0.0
        self._fs_connected = True
        # Mismo menú contextual que en la vista integrada, sobre el
        # vídeo de pantalla completa (instalación única por widget).
        try:
            self._install_track_menu(fs_window.video_widget)
        except Exception:
            pass
        # Tooltip de salida de audio al día en el botón del overlay.
        try:
            self._refresh_output_button()
        except Exception:
            pass
        return True

    def _install_fs_tracking(self, obj) -> None:
        """Activa tracking e instala el filtro UNA sola vez por widget.

        Sin lista de referencias: la marca viaja en el propio widget
        (propiedad dinámica) y Qt retira filtros de objetos destruidos.
        """
        if obj is None:
            return
        try:
            if bool(obj.property(TRACKED_PROP)):
                return
            obj.setMouseTracking(True)
            obj.installEventFilter(self)
            obj.setProperty(TRACKED_PROP, True)
        except Exception:
            pass

    def _track_fs_video_children(self) -> None:
        """Rastrea los descendientes del vídeo (hijo interno de Qt6).

        El hijo interno puede crearse tarde (tras show/play), por eso se
        re-escanea al entrar en fullscreen, al empezar a reproducir y ante
        cada ChildAdded. Idempotente gracias a la marca TRACKED_PROP.
        """
        if self._fs_window is None:
            return
        try:
            video = self._fs_window.video_widget
        except Exception:
            return
        self._install_fs_tracking(video)
        try:
            for child in video.findChildren(QWidget):
                self._install_fs_tracking(child)
        except Exception:
            pass

    def _cleanup_fs(self) -> None:
        """Limpieza total del modo fullscreen (sin filtros ni ventanas colgadas).

        - Retira este eventFilter de la ventana, el vídeo, sus hijos y las OSDs.
        - Para los timers de ocultación y sondeo.
        - Oculta y destruye la ventana fullscreen y las OSDs top-level.
        Se llama desde shutdown(), desde destroyed() y si la ventana muere
        sola: un filtro hacia un PlayerWidget destruido = segfault.
        """
        try:
            if self._hide_timer is not None:
                self._hide_timer.stop()
        except Exception:
            pass
        try:
            if self._poll_timer is not None:
                self._poll_timer.stop()
        except Exception:
            pass
        watched: list = []
        try:
            if self._fs_window is not None:
                watched.append(self._fs_window)
                try:
                    watched.extend(self._fs_window.findChildren(QWidget))
                except Exception:
                    pass
        except Exception:
            pass
        try:
            if self._fs_overlay is not None:
                watched.append(self._fs_overlay)
                try:
                    watched.extend(self._fs_overlay.findChildren(QWidget))
                except Exception:
                    pass
        except Exception:
            pass
        try:
            if self._fs_title is not None:
                watched.append(self._fs_title)
                try:
                    watched.extend(self._fs_title.findChildren(QWidget))
                except Exception:
                    pass
        except Exception:
            pass
        try:
            _flash = getattr(self, "_fs_flash", None)
            if _flash is not None:
                watched.append(_flash)
                try:
                    watched.extend(_flash.findChildren(QWidget))
                except Exception:
                    pass
        except Exception:
            pass
        # Fase 4: la tarjeta FS es top-level (padre None): no sale en los
        # findChildren; retirarla explícitamente.
        try:
            _card = getattr(self, "_next_card_fs", None)
            if _card is not None:
                watched.append(_card)
                try:
                    watched.extend(_card.findChildren(QWidget))
                except Exception:
                    pass
        except Exception:
            pass
        for obj in watched:
            try:
                obj.removeEventFilter(self)
            except Exception:
                pass
        # Devolver el sumidero al vídeo embebido ANTES de destruir la
        # ventana fs: nunca destruir un VideoOutput en uso por el player.
        try:
            if (
                self._is_fullscreen
                and self._player is not None
                and self._video is not None
            ):
                self._player.setVideoOutput(self._video)
        except Exception:
            pass
        try:
            if self._fs_overlay is not None:
                self._fs_overlay.hide()
                self._fs_overlay.deleteLater()
        except Exception:
            pass
        try:
            if self._fs_title is not None:
                self._fs_title.hide()
                self._fs_title.deleteLater()
        except Exception:
            pass
        try:
            _flash = getattr(self, "_fs_flash", None)
            if _flash is not None:
                try:
                    _flash.hide()
                except Exception:
                    pass
                try:
                    _flash.deleteLater()
                except Exception:
                    pass
        except Exception:
            pass
        # Fase 4: destruir la OSD de tarjeta (nunca huérfana).
        try:
            _card = getattr(self, "_next_card_fs", None)
            if _card is not None:
                try:
                    _card.hide()
                except Exception:
                    pass
                try:
                    _card.deleteLater()
                except Exception:
                    pass
        except Exception:
            pass
        try:
            if self._fs_window is not None:
                self._fs_window.hide()
                self._fs_window.deleteLater()
        except Exception:
            pass
        self._fs_last_cursor_pos = None
        self._fs_window = None
        self._fs_overlay = None
        self._fs_title = None
        try:
            self._fs_flash = None
        except Exception:
            pass
        try:
            self._next_card_fs = None
        except Exception:
            pass
        self._is_fullscreen = False
        # La ventana FS murió: nada que inhibir.
        try:
            self._sync_idle_inhibit()
        except Exception:
            pass
        # La ventana FS murió: restaurar el LED.
        try:
            self._sync_mouse_led()
        except Exception:
            pass
        # Re-mostrar la OSD embebida si el widget sigue visible.
        try:
            self._sync_emb_overlay()
        except Exception:
            pass

    def _on_fs_window_destroyed(self, _obj=None) -> None:
        """La ventana murió fuera de exit_fullscreen: limpiar todo."""
        try:
            self._cleanup_fs()
        except Exception:
            pass

    def _player_screen(self):
        """Pantalla donde está la ventana principal (para fullscreen).

        Prioridad: pantalla en el centro de la ventana (geometrías de
        monitores adyacentes), su ``screen()``, la del propio widget y
        por último la primaria del sistema. Nunca lanza.
        """
        try:
            from PySide6.QtGui import QGuiApplication
        except Exception:
            return None
        try:
            _win = self.window()
        except Exception:
            _win = None
        try:
            if _win is not None:
                _screen = QGuiApplication.screenAt(_win.frameGeometry().center())
                if _screen is not None:
                    return _screen
        except Exception:
            pass
        try:
            if _win is not None:
                _screen = _win.screen()
                if _screen is not None:
                    return _screen
        except Exception:
            pass
        try:
            _screen = self.screen()
            if _screen is not None:
                return _screen
        except Exception:
            pass
        try:
            return QGuiApplication.primaryScreen()
        except Exception:
            return None

    def _enter_fullscreen(self) -> None:
        if self._video is None or self._player is None:
            return
        if not HAS_MULTIMEDIA:
            self.error_message.emit("Reproductor integrado no disponible en este paquete.")
            return
        if not self._ensure_fs_window():
            return
        assert self._fs_window is not None and self._fs_overlay is not None
        # Sincronizar overlay con el estado actual antes de mostrar.
        self._sync_fs_all()
        # Garantiza el menú contextual aunque la ventana existiera de
        # una versión anterior (instalación idempotente por widget).
        try:
            self._install_track_menu(self._fs_window.video_widget)
        except Exception:
            pass
        try:
            self._player.setVideoOutput(self._fs_window.video_widget)
        except Exception as exc:
            self.error_message.emit(f"No se pudo activar la pantalla completa: {exc}")
            return
        self._is_fullscreen = True
        self._set_status_message("Pantalla completa (Esc para salir)")
        # Suprimir el flash del autoplay inicial (~1s).
        try:
            import time as _time

            self._fs_flash_suppress_until = _time.monotonic() + 1.0
        except Exception:
            pass
        # Abrir en el monitor de la ventana principal: la ventana FS es
        # top-level reutilizable y nunca se ha movido; sin fijar pantalla
        # ni geometría, showFullScreen() caía en la primaria aunque la
        # app estuviera en otro monitor. Se recalcula en cada entrada
        # porque la ventana principal puede cambiar de monitor.
        try:
            _screen = self._player_screen()
            if _screen is not None:
                try:
                    _set_screen = getattr(self._fs_window, "setScreen", None)
                    if callable(_set_screen):
                        _set_screen(_screen)
                except Exception:
                    pass
                try:
                    self._fs_window.setGeometry(_screen.geometry())
                except Exception:
                    pass
        except Exception:
            pass
        try:
            self._fs_window.showFullScreen()
        except Exception:
            pass
        # Fase 1: darle el foco a la ventana FS para que su teclado
        # (Espacio/←/→/M/↑↓) funcione nada más entrar.
        try:
            self._fs_window.setFocus(Qt.FocusReason.PopupFocusReason)
            self._fs_window.activateWindow()
        except Exception:
            pass
        self._show_fs_controls()
        # El hijo interno puede aparecer con show/play: re-escanear y
        # arrancar el sondeo de respaldo con la posición actual.
        self._track_fs_video_children()
        try:
            from PySide6.QtGui import QCursor

            self._fs_last_cursor_pos = QCursor.pos()
        except Exception:
            self._fs_last_cursor_pos = None
        try:
            if not self._poll_timer.isActive():
                self._poll_timer.start()
        except Exception:
            pass
        # Fase 4: trasladar la tarjeta al modo FS (sin reiniciar cuenta).
        try:
            self._relocate_next_card()
        except Exception:
            pass
        # FS + reproduciendo: evitar bloqueo/suspensión del equipo.
        try:
            self._sync_idle_inhibit()
        except Exception:
            pass
        # FS + reproduciendo: apagar el LED del ratón (restaura al salir).
        try:
            self._sync_mouse_led()
        except Exception:
            pass
        # En FS manda la OSD de la ventana dedicada: ocultar la embebida.
        try:
            ov = getattr(self, "_emb_overlay", None)
            if ov is not None:
                ov.setVisible(False)
            if getattr(self, "_emb_follow_timer", None) is not None:
                self._emb_follow_timer.stop()
        except Exception:
            pass

    def _show_fs_controls(self) -> None:
        if self._fs_overlay is None or self._fs_window is None:
            return
        # No recolocar ni re-animar si ya están visibles: cada MouseMove
        # llama aquí y el setGeometry + reinicio de fade era el parpadeo.
        try:
            overlay_visible = bool(self._fs_overlay.isVisible())
        except Exception:
            overlay_visible = False
        try:
            title_visible = bool(
                self._fs_title is not None and self._fs_title.isVisible()
            )
        except Exception:
            title_visible = False
        if not overlay_visible:
            try:
                self._fs_window.place_overlay(self._fs_overlay)
            except Exception:
                pass
            # fade_in deja isVisible()==True de inmediato (tests) + anima
            # solo en la transición oculto→visible (no-op si ya visible).
            try:
                fade = getattr(self._fs_overlay, "fade_in", None)
                if callable(fade):
                    fade()
                else:
                    self._fs_overlay.setVisible(True)
            except Exception:
                try:
                    self._fs_overlay.setVisible(True)
                except Exception:
                    pass
        else:
            # Visible: asegurar opacidad completa si un fade-out quedó a
            # medias (p. ej. movimiento justo al ocultar), sin reiniciar.
            try:
                fade = getattr(self._fs_overlay, "fade_in", None)
                if callable(fade):
                    fade()
            except Exception:
                pass
        if self._fs_title is not None and not title_visible:
            try:
                self._fs_window.place_title(self._fs_title)
            except Exception:
                pass
            try:
                fade_t = getattr(self._fs_title, "fade_in", None)
                if callable(fade_t):
                    fade_t()
                else:
                    self._fs_title.setVisible(True)
            except Exception:
                try:
                    self._fs_title.setVisible(True)
                except Exception:
                    pass
        try:
            if self._fs_window.cursor().shape() != Qt.CursorShape.ArrowCursor:
                self._fs_window.setCursor(Qt.CursorShape.ArrowCursor)
        except Exception:
            pass
        try:
            if self._fs_overlay is not None:
                try:
                    cur = self._fs_overlay.cursor().shape()
                except Exception:
                    cur = None
                if cur != Qt.CursorShape.ArrowCursor:
                    self._fs_overlay.setCursor(Qt.CursorShape.ArrowCursor)
        except Exception:
            pass
        self._restart_hide_timer()

    def _place_fs_card(self) -> None:
        """Recoloca la OSD de tarjeta si está visible. Nunca lanza."""
        try:
            if self._fs_window is None or self._next_card_fs is None:
                return
            if self._next_card_fs.isVisible():
                self._fs_window.place_card(self._next_card_fs)
        except Exception:
            pass

    def _hide_fs_controls(self) -> None:
        if self._fs_overlay is None or self._fs_window is None:
            return
        # Cursor oculto de inmediato (tests lo exigen) aunque el fade
        # tarde ~180ms en ocultar la ventana en escritorio real.
        # Fase 4: con tarjeta visible el cursor debe verse (Arrow) para
        # poder pulsar ▶/Cancelar.
        try:
            card_visible = (
                self._next_card_fs is not None
                and self._next_card_fs.isVisible()
            )
        except Exception:
            card_visible = False
        try:
            if card_visible:
                self._fs_window.setCursor(Qt.CursorShape.ArrowCursor)
            else:
                self._fs_window.setCursor(Qt.CursorShape.BlankCursor)
        except Exception:
            pass
        try:
            fade = getattr(self._fs_overlay, "fade_out", None)
            if callable(fade):
                fade()
            else:
                self._fs_overlay.setVisible(False)
        except Exception:
            try:
                self._fs_overlay.setVisible(False)
            except Exception:
                pass
        try:
            if self._fs_title is not None:
                fade_t = getattr(self._fs_title, "fade_out", None)
                if callable(fade_t):
                    fade_t()
                else:
                    self._fs_title.setVisible(False)
        except Exception:
            pass

    def _ensure_center_flash(self):
        """Crea el flash central compartido (embebido + fullscreen)."""
        try:
            flash = getattr(self, "_fs_flash", None)
            if flash is not None:
                return flash
            from ui.player_overlay import CenterFlashOverlay as _Flash

            flash = _Flash()
            try:
                flash.setVisible(False)
            except Exception:
                pass
            self._fs_flash = flash
            try:
                if self._fs_window is not None:
                    self._fs_window.flash_overlay = flash
            except Exception:
                pass
            return flash
        except Exception:
            return None

    # -- overlay embebido (controles sobre el vídeo) -------------------
    def _ensure_emb_overlay(self) -> bool:
        """Crea la OSD embebida (una vez). True si lista.

        Ventana hija de tipo Tool: el gestor la mantiene por encima del
        vídeo nativo (en X11 los hijos pintados por Qt quedarían tapados)
        y la trata como parte de la app (se minimiza/oculta con ella y no
        flota sobre otros programas). Sin StaysOnTop ni bypass del WM, a
        diferencia de la OSD de pantalla completa. Contiene los mismos
        widgets (seek + botones, sin cambiar tamaños/estilos); solo
        cambia el padre del layout, no los objetos.
        """
        try:
            if getattr(self, "_emb_overlay", None) is not None:
                return True
            from PySide6.QtWidgets import QVBoxLayout as _VL

            from ui.theme import player_slider_qss as _ss
            from ui.theme import player_volume_slider_qss as _vs
        except Exception:
            return False
        try:
            ov = QWidget(
                self,
                Qt.WindowType.Tool
                | Qt.WindowType.FramelessWindowHint
                | Qt.WindowType.WindowDoesNotAcceptFocus,
            )
            try:
                ov.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
            except Exception:
                pass
            try:
                ov.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
            except Exception:
                pass
            try:
                ov.setStyleSheet(
                    "QWidget#embOverlay {"
                    " background: qlineargradient(x1:0, y1:0, x2:0, y2:1,"
                    " stop:0 rgba(0, 0, 0, 0),"
                    " stop:0.45 rgba(0, 0, 0, 110),"
                    " stop:1 rgba(0, 0, 0, 190));"
                    " border: none; border-radius: 0px;"
                    "}"
                    "QLabel { color: #dbe2ef; background: transparent; border: none; }"
                    f"{_ss()}"
                    f"{_vs()}"
                )
            except Exception:
                pass
            try:
                ov.setObjectName("embOverlay")
            except Exception:
                pass
            lay = _VL(ov)
            try:
                lay.setContentsMargins(12, 6, 12, 10)
            except Exception:
                pass
            try:
                lay.setSpacing(2)
            except Exception:
                pass
            try:
                ov.setVisible(False)
            except Exception:
                pass
            self._emb_overlay = ov
            return True
        except Exception:
            return False

    def _place_emb_overlay(self) -> bool:
        """Posiciona la OSD al fondo del vídeo. False si no se puede."""
        try:
            ov = getattr(self, "_emb_overlay", None)
            container = getattr(self, "video_container", None)
            if ov is None or container is None:
                return False
            if not bool(container.isVisible()):
                return False
            # Coordenadas globales (la OSD es una ventana: su geometría va
            # en pantalla aunque tenga padre). mapToGlobal funciona en
            # X11 y Wayland para transitorias del mismo grupo.
            try:
                geo = container.geometry()
            except Exception:
                return False
            try:
                from PySide6.QtCore import QPoint as _QP

                top_left = container.mapToGlobal(_QP(0, 0))
                base_x, base_y = int(top_left.x()), int(top_left.y())
            except Exception:
                try:
                    base_x, base_y = int(geo.x()), int(geo.y())
                except Exception:
                    return False
            w = max(200, int(geo.width() or 0))
            try:
                hint_h = int(ov.sizeHint().height() or 0)
            except Exception:
                hint_h = 0
            h_ov = max(90, min(160, hint_h or 110))
            h = max(120, int(geo.height() or 0))
            x = int(base_x)
            y = int(base_y + max(0, h - h_ov))
            try:
                ov.setGeometry(x, y, w, h_ov)
            except Exception:
                return False
            try:
                ov.raise_()
            except Exception:
                pass
            return True
        except Exception:
            return False

    def _sync_emb_overlay(self) -> None:
        """Muestra/oculta y coloca la OSD embebida. Nunca lanza."""
        try:
            ov = getattr(self, "_emb_overlay", None)
            if ov is None:
                return
            show = False
            try:
                show = bool(self.isVisible()) and not bool(
                    getattr(self, "_is_fullscreen", False)
                )
                if show:
                    try:
                        show = bool(
                            getattr(self, "video_container", None) is not None
                            and self.video_container.isVisible()
                        )
                    except Exception:
                        show = True
                # Con un diálogo modal abierto la OSD no debe taparlo.
                if show:
                    try:
                        from PySide6.QtWidgets import QApplication as _QA

                        if _QA.activeModalWidget() is not None:
                            show = False
                    except Exception:
                        pass
                # Minimizada: no mostrar (la OSD es hija y se oculta con
                # el padre de todos modos; esto evita parpadeos).
                if show:
                    try:
                        win = self.window()
                    except Exception:
                        win = None
                    if win is not None and win is not self:
                        try:
                            if bool(win.isMinimized()):
                                show = False
                        except Exception:
                            pass
            except Exception:
                show = False
            if not show:
                try:
                    ov.setVisible(False)
                except Exception:
                    pass
                # Si la página está visible y no estamos en fullscreen, el
                # ocultamiento es transitorio (diálogo modal como la ficha
                # de película, o ventana minimizada): mantener el sondeo
                # activo para re-mostrar la OSD en cuanto se libere.
                # Sin esto, reproducir una película desde su ficha modal
                # dejaba los controles ocultos para siempre (el showEvent
                # ocurre con el modal aún abierto y nada re-sincronizaba
                # al cerrarse; las series no fallaban porque reproducen
                # tras cerrar su diálogo). Solo se para el timer al ocultar
                # la página o entrar en fullscreen.
                try:
                    timer = getattr(self, "_emb_follow_timer", None)
                    if timer is not None:
                        page_visible = bool(self.isVisible()) and not bool(
                            getattr(self, "_is_fullscreen", False)
                        )
                        if page_visible:
                            if not timer.isActive():
                                timer.start()
                        else:
                            timer.stop()
                except Exception:
                    pass
                return
            try:
                self._track_emb_window()
            except Exception:
                pass
            try:
                self._place_emb_overlay()
            except Exception:
                pass
            try:
                if not bool(ov.isVisible()):
                    ov.setVisible(True)
            except Exception:
                pass
            # Re-colocar tras mostrar: el sizeHint ya es real.
            try:
                self._place_emb_overlay()
            except Exception:
                pass
            try:
                if getattr(self, "_emb_follow_timer", None) is not None:
                    if not self._emb_follow_timer.isActive():
                        self._emb_follow_timer.start()
            except Exception:
                pass
        except Exception:
            pass

    def _track_emb_window(self) -> None:
        """Sigue la ventana principal para recolocar al mover/redimensionar."""
        try:
            win = self.window()
        except Exception:
            return
        try:
            prev = getattr(self, "_emb_win_tracked", None)
        except Exception:
            prev = None
        if win is prev:
            return
        try:
            if prev is not None:
                prev.removeEventFilter(self)
        except Exception:
            pass
        try:
            self._emb_win_tracked = win
        except Exception:
            pass
        try:
            if win is not None and win is not self:
                win.installEventFilter(self)
        except Exception:
            pass

    def _on_emb_follow(self) -> None:
        """Sondeo ligero: la OSD sigue al vídeo y no flota sola."""
        try:
            if bool(getattr(self, "_is_fullscreen", False)):
                return
            # Re-sincroniza (coloca + oculta ante modal/minimizar/foco).
            self._sync_emb_overlay()
        except Exception:
            pass

    def _place_embedded_flash(self, flash) -> bool:
        """Posiciona el flash sobre el centro del vídeo embebido."""
        try:
            from PySide6.QtCore import QRect
        except Exception:
            return False
        try:
            container = getattr(self, "video_container", None)
            if container is None:
                return False
            top_left = container.mapToGlobal(container.rect().topLeft())
            w = max(200, int(container.width() or 0))
            h = max(120, int(container.height() or 0))
            try:
                from ui.player_overlay import CenterFlashOverlay as _FO

                size = int(_FO.FLASH_SIZE)
            except Exception:
                size = 104
            x = int(top_left.x() + (w - size) // 2)
            y = int(top_left.y() + (h - size) // 2)
            flash.setGeometry(QRect(x, y, size, size))
            return True
        except Exception:
            return False

    def _flash_center(self, playing: bool) -> None:
        """Flash central play/pausa en fullscreen o embebido."""
        try:
            flash = self._ensure_center_flash()
            if flash is None:
                return
            if bool(getattr(self, "_is_fullscreen", False)):
                if self._fs_window is None:
                    return
                try:
                    self._fs_window.place_flash(flash)
                except Exception:
                    pass
                try:
                    flash.flash(bool(playing))
                except Exception:
                    pass
                try:
                    self._restart_hide_timer()
                except Exception:
                    pass
                return
            # Embebido: solo si hay item en reproducción y vídeo visible.
            try:
                if self._item is None or self._player is None:
                    return
            except Exception:
                return
            if not self._place_embedded_flash(flash):
                return
            try:
                flash.flash(bool(playing))
            except Exception:
                pass
        except Exception:
            pass

    def _flash_fs(self, playing: bool) -> None:
        """Compat: antes solo fullscreen; ahora delega al flash unificado."""
        try:
            self._flash_center(bool(playing))
        except Exception:
            pass

    def _restart_hide_timer(self) -> None:
        try:
            self._hide_timer.stop()
            self._hide_timer.start(HIDE_DELAY_MS)
        except Exception:
            pass

    def _on_fs_activity(self) -> None:
        """Movimiento de ratón en fullscreen: mostrar + rearmar ocultación."""
        if not self._is_fullscreen:
            return
        self._show_fs_controls()

    def _on_hide_timeout(self) -> None:
        if not self._is_fullscreen:
            return
        # No ocultar mientras se arrastra seek/volumen: rearmar y esperar
        # a que termine la interacción (evita parpadeos/desapariciones).
        try:
            if self._fs_overlay is not None and self._fs_overlay.is_interacting():
                self._restart_hide_timer()
                return
        except Exception:
            pass
        # Fase 4: hover/botones de la tarjeta también cuentan.
        try:
            if (self._next_card_fs is not None
                    and self._next_card_fs.is_interacting()):
                self._restart_hide_timer()
                return
        except Exception:
            pass
        self._hide_fs_controls()

    def _on_fs_poll(self) -> None:
        """Sondeo de respaldo (B): si el cursor cambió, mostrar controles.

        Inmune a la entrega de eventos (hijo interno nativo de Qt6):
        compara la posición global con la última conocida. Con el cursor
        quieto no hace NADA: nunca oculta ni reinicia la ocultación.
        Además actúa como vigilante de la inhibición/LED: si seguimos
        en FS + reproduciendo pero alguno murió (p. ej. proceso
        systemd-inhibit caído o cookie D-Bus perdida), lo readquiere —
        con backoff de :data:`FS_WATCHDOG_RETRY_MS` tras cada fallo
        (ver `_sync_idle_inhibit`/`_sync_mouse_led`), para que un
        mecanismo no disponible no dispare spawns en cada poll.
        Best-effort, nunca lanza.
        """
        if not self._is_fullscreen or self._fs_window is None:
            return
        try:
            # Mismo criterio que la condición de hold (FS + Playing/
            # Paused): en pausa el LED también debe estar apagado, y
            # si el primer intento falló hay que reintentarlo igual.
            playing = False
            paused = False
            if HAS_MULTIMEDIA and self._player is not None:
                from PySide6.QtMultimedia import QMediaPlayer as _P

                _state = self._player.playbackState()
                playing = _state == _P.PlaybackState.PlayingState
                paused = _state == _P.PlaybackState.PausedState
            if playing or paused:
                inh = getattr(self, "_idle_inhibitor", None)
                if inh is not None:
                    try:
                        if not bool(inh.is_active):
                            self._sync_idle_inhibit()
                    except Exception:
                        pass
                # Vigilante del LED: si seguimos en FS (playing o
                # paused) pero el governor perdió el estado, readquirir.
                try:
                    led = getattr(self, "_mouse_led", None)
                    if led is not None and not bool(led.is_active):
                        self._sync_mouse_led()
                except Exception:
                    pass
        except Exception:
            pass
        try:
            from PySide6.QtGui import QCursor

            pos = QCursor.pos()
        except Exception:
            return
        if self._fs_last_cursor_pos is None:
            self._fs_last_cursor_pos = pos
            return
        try:
            moved = pos != self._fs_last_cursor_pos
        except Exception:
            return
        if moved:
            self._fs_last_cursor_pos = pos
            # El cursor puede moverse en otro monitor (multi-pantalla):
            # solo cuenta si está sobre la ventana de vídeo. Si la
            # geometría aún no es válida (offscreen/tests), no filtrar.
            try:
                geo = self._fs_window.geometry()
                if (
                    geo.isValid()
                    and not geo.isEmpty()
                    and not geo.contains(pos)
                ):
                    return
            except Exception:
                pass
            self._on_fs_activity()

    def eventFilter(self, watched, event) -> bool:  # noqa: N802 (firma Qt)
        try:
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
                except Exception:
                    pass
            if event is not None and event.type() == QEvent.Type.ChildAdded:
                # Hijo tardío (p. ej. el contenedor interno de Qt6 al
                # empezar a reproducir): rastrearlo al instante.
                try:
                    _flash = getattr(self, "_fs_flash", None)
                    if (
                        self._fs_window is not None
                        and watched
                        in (
                            self._fs_window,
                            self._fs_window.video_widget,
                            self._fs_overlay,
                            self._fs_title,
                            _flash,
                        )
                    ):
                        self._install_fs_tracking(event.child())
                except Exception:
                    pass
                # Embebido: el hijo interno de QVideoWidget también
                # necesita tracking para el clic central.
                try:
                    _emb_video = getattr(self, "_video", None)
                    _emb_container = getattr(self, "video_container", None)
                    if watched in (_emb_video, _emb_container) and watched is not None:
                        self._install_fs_tracking(event.child())
                except Exception:
                    pass
            if (
                event is not None
                and bool(getattr(self, "_is_fullscreen", False))
                and self._fs_window is not None
                and watched is self._fs_window
                and event.type()
                in (QEvent.Type.Resize, QEvent.Type.Move, QEvent.Type.Show)
            ):
                # Las OSDs son top-level: siguen la geometría de la ventana.
                try:
                    if (
                        self._fs_overlay is not None
                        and self._fs_overlay.isVisible()
                    ):
                        self._fs_window.place_overlay(self._fs_overlay)
                except Exception:
                    pass
                try:
                    if (
                        self._fs_title is not None
                        and self._fs_title.isVisible()
                    ):
                        self._fs_window.place_title(self._fs_title)
                except Exception:
                    pass
                try:
                    _flash = getattr(self, "_fs_flash", None)
                    if _flash is not None and _flash.isVisible():
                        self._fs_window.place_flash(_flash)
                except Exception:
                    pass
                # Fase 4: la tarjeta sigue la geometría igual que las demás.
                try:
                    self._place_fs_card()
                except Exception:
                    pass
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
                        except Exception:
                            button = None
                        is_left = button == _Qt.MouseButton.LeftButton
                        if is_left:
                            try:
                                video = self._fs_window.video_widget
                            except Exception:
                                video = None
                            video_kids: tuple = ()
                            try:
                                if video is not None:
                                    video_kids = tuple(video.findChildren(QWidget))
                            except Exception:
                                video_kids = ()
                            if watched is self._fs_window or watched is video or (
                                video_kids and watched in video_kids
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
                except Exception:
                    pass
                self._on_fs_activity()
            if (
                not bool(getattr(self, "_is_fullscreen", False))
                and event is not None
                and event.type()
                in (QEvent.Type.Resize, QEvent.Type.Move, QEvent.Type.Show)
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
                except Exception:
                    pass
                # La OSD embebida también es top-level: sigue al vídeo
                # y a la ventana principal (mover la ventana cambia el
                # mapToGlobal sin emitir Resize/Move en los hijos).
                try:
                    _container = getattr(self, "video_container", None)
                    _tracked = getattr(self, "_emb_win_tracked", None)
                    if watched in (_container, getattr(self, "_video", None), _tracked):
                        self._sync_emb_overlay()
                except Exception:
                    pass
            if event is not None and event.type() in (
                QEvent.Type.WindowStateChange,
                QEvent.Type.Hide,
            ):
                # Minimizar/ocultar la ventana: re-sincronizar la OSD.
                try:
                    _tracked = getattr(self, "_emb_win_tracked", None)
                    if watched is _tracked:
                        self._sync_emb_overlay()
                except Exception:
                    pass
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
                    except Exception:
                        button = None
                    if button == _Qt.MouseButton.LeftButton:
                        _container = getattr(self, "video_container", None)
                        _video = getattr(self, "_video", None)
                        _kids: tuple = ()
                        try:
                            if _video is not None:
                                _kids = tuple(_video.findChildren(QWidget))
                        except Exception:
                            _kids = ()
                        _kids2: tuple = ()
                        try:
                            if _container is not None:
                                _kids2 = tuple(_container.findChildren(QWidget))
                        except Exception:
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
                except Exception:
                    pass
        except Exception:
            pass
        try:
            return super().eventFilter(watched, event)
        except Exception:
            return False

    # -- slots de la barra compartida (embebida y FS) ------------------
    def _connect_controls_bar(self, bar, *, embedded: bool) -> None:
        """Conecta las señales de una barra (ControlOverlay) una vez.

        Embebida: fullscreen_requested entra en pantalla completa.
        FS: exit_requested sale (semántica histórica del overlay).
        """
        try:
            bar.play_toggled.connect(self.toggle_play)
            bar.seek_requested.connect(
                lambda v, _bar=bar: self._on_bar_seek(v, _bar)
            )
            bar.skip_requested.connect(
                lambda d, _bar=bar: self._on_bar_skip(d, _bar)
            )
            bar.volume_changed.connect(
                lambda v, _bar=bar: self._on_bar_volume(v, _bar)
            )
            bar.mute_toggled.connect(self.toggle_mute)
            bar.next_requested.connect(self._on_next_clicked)
            bar.folder_requested.connect(self._open_item_folder)
            bar.output_requested.connect(
                lambda _bar=bar: self._show_output_menu_from_button(
                    _bar.btn_output
                )
            )
            bar.tracks_requested.connect(
                lambda _bar=bar: self._show_track_menu_from_button(
                    _bar.btn_tracks
                )
            )
            if embedded:
                bar.fullscreen_requested.connect(self.toggle_fullscreen)
            else:
                bar.exit_requested.connect(self.exit_fullscreen)
        except Exception:
            pass

    def _on_bar_seek(self, value: int, bar=None) -> None:
        # La barra emite seek_requested tanto al arrastrar (slider
        # pisado) como al soltar. Solo el soltado fuerza el envío final.
        try:
            slider = getattr(bar, "seek_slider", None)
            down = bool(slider.isSliderDown()) if slider is not None else True
        except Exception:
            down = True
        is_fs_bar = bool(bar is not None and not getattr(bar, "_embedded", True))
        try:
            if down:
                origin = "fs_slider" if is_fs_bar else "slider"
            else:
                origin = "release"
            self.request_seek(value, origin=origin)
        except Exception:
            pass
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
                self.volume_slider.setValue(max(0, min(100, int(value))))
            finally:
                self.volume_slider.blockSignals(blocked)
        except Exception:
            pass
        self._on_volume_changed(value)
        if bar is not None and not getattr(bar, "_embedded", True):
            self._on_fs_activity()

    # Compat: nombres históricos de los slots FS.
    def _on_fs_seek(self, value: int) -> None:
        self._on_bar_seek(value, getattr(self, "_fs_overlay", None))

    def _on_fs_skip(self, delta: int) -> None:
        self._on_bar_skip(delta, getattr(self, "_fs_overlay", None))

    def _on_fs_volume(self, value: int) -> None:
        self._on_bar_volume(value, getattr(self, "_fs_overlay", None))

    def _on_fs_key_value(self, value: int) -> None:
        try:
            self._fs_key_value = int(value)
        except (TypeError, ValueError):
            self._fs_key_value = -1

    def _on_fs_key_action(self, action: str) -> None:
        try:
            if action == "play_toggle":
                self.toggle_play()
            elif action == "mute":
                self.toggle_mute()
            elif action == "exit":
                self.exit_fullscreen()
            elif action == "seek_delta":
                # Misma vía y guards que los botones ±20 s: se ignora
                # durante resume/parada en vez de forzar un setPosition.
                try:
                    delta = int(self._fs_key_value)
                except (TypeError, ValueError):
                    delta = 0
                if delta:
                    try:
                        self.seek_by(delta)
                    except Exception:
                        pass
            elif action == "vol_delta":
                delta = self._fs_key_value
                if delta:
                    try:
                        self.volume_slider.setValue(
                            max(0, min(100, int(self.volume_slider.value()) + int(delta)))
                        )
                    except Exception:
                        pass
            self._on_fs_activity()
        except Exception:
            pass

    def _sync_fs_title(self) -> None:
        """Actualiza la OSD superior con el item actual (sin tocar timers)."""
        if self._fs_title is None:
            return
        try:
            self._fs_title.set_title(format_fs_title(self._item))
        except Exception:
            pass

    def _sync_fs_all(self) -> None:
        """Copia el estado actual (título, play, tiempos, volumen) al overlay."""
        if self._fs_overlay is None:
            return
        self._sync_fs_title()
        try:
            from PySide6.QtMultimedia import QMediaPlayer as _P

            playing = (
                self._player is not None
                and self._player.playbackState() == _P.PlaybackState.PlayingState
            )
        except Exception:
            playing = False
        try:
            self._fs_overlay.set_playing(bool(playing))
            item = self._item or {}
            self._fs_overlay.set_series_next_visible(
                bool(self._next_item) and str(item.get("kind") or "") == "series"
            )
            self._fs_overlay.set_duration(int(self._duration_ms or 0))
            self._fs_overlay.set_position(
                int(self._position_ms or 0), int(self._duration_ms or 0)
            )
            muted = False
            if self._audio is not None:
                try:
                    muted = bool(self._audio.isMuted())
                except Exception:
                    muted = False
            self._fs_overlay.set_volume(int(self.volume_slider.value()), muted)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Slots internos
    # ------------------------------------------------------------------
    def _on_back(self) -> None:
        self.stop_and_save()
        # Fase A: Volver cierra la sesión (aislado, idempotente).
        try:
            self._close_session()
        except Exception:
            pass
        # Fase 4: Volver cierra la tarjeta (aislado).
        try:
            self._cancel_next_timers()
            for card in self._next_cards():
                try:
                    card.hide_card()
                except Exception:
                    pass
        except Exception:
            pass
        self.back_requested.emit()

    def _on_next_clicked(self) -> None:
        if self._next_item is None:
            return
        # Fase 4: parar cuentas antes de emitir (un solo next_requested).
        try:
            self._cancel_next_timers()
        except Exception:
            pass
        nxt = dict(self._next_item)
        self.stop_and_save()
        # Fase A: cambio de episodio cierra la sesión (aislado).
        try:
            self._close_session()
        except Exception:
            pass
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
        _was_seeking_resume = bool(getattr(self, "_seeking_resume", False))
        if origin in ("slider", "fs_slider", "release"):
            # Seek manual = decisión explícita del usuario: deja de
            # proteger el objetivo de un resume abandonado (Fase 1).
            self._abandoned_resume_ms = None
            # El usuario toma el control durante una restauración.
            if self._seeking_resume:
                try:
                    self._abandon_resume(start_playback=False)
                except Exception:
                    self._seeking_resume = False
                    self._seek_issued = False
                    self._pending_resume_ms = None
                    self._resume_target_ms = None
                    try:
                        self._set_status_message("")
                    except Exception:
                        pass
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
            except Exception:
                now_seek, last_seek = 0.0, 0.0
            if now_seek - last_seek < MANUAL_SEEK_THROTTLE_MS:
                self._pending_manual_seek_ms = target
                try:
                    self._position_ms = target
                    self.time_current.setText(format_time_ms(self._position_ms))
                except Exception:
                    pass
                return True
            try:
                self._last_manual_seek_ms = now_seek
            except Exception:
                pass
        sent = False
        try:
            self._player.setPosition(target)
            sent = True
        except Exception:
            sent = False
        if sent:
            self._last_sent_seek_ms = target
            if self._pending_manual_seek_ms == target:
                self._pending_manual_seek_ms = None
            self._position_ms = target
            try:
                self.time_current.setText(format_time_ms(self._position_ms))
            except Exception:
                pass
            if self._fs_overlay is not None and self._is_fullscreen:
                try:
                    self._fs_overlay.set_position(
                        self._position_ms, int(self._duration_ms or 0)
                    )
                except Exception:
                    pass
            # Fase 1: buscar atrás desde el final deja de ser "terminado"
            # (antes _ended quedaba pegado y la tarjeta no se ocultaba).
            try:
                if bool(getattr(self, "_ended", False)) and (
                    int(self._duration_ms or 0) <= 0
                    or target < int(self._duration_ms or 0)
                ):
                    self._ended = False
            except Exception:
                pass
            self._emit_save(force=True)
            # Seek atrás durante la cuenta la cancela (aislado).
            try:
                self._note_manual_seek(target)
            except Exception:
                pass
            return True
        # Backend rechazó el seek: la UI ya muestra el destino; el
        # siguiente positionChanged la realinea. Se guarda igualmente.
        try:
            self._emit_save(force=True)
        except Exception:
            pass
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
        except Exception:
            pass

    def _stop_resume_timer(self) -> None:
        try:
            timer = getattr(self, "_resume_timer", None)
            if timer is not None:
                timer.stop()
        except Exception:
            pass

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
            except Exception:
                pass
            self._abandon_resume(start_playback=True)
        except Exception:
            pass

    def _on_slider_moved(self, value: int) -> None:
        self.request_seek(value, origin="slider")

    def _on_volume_changed(self, value: int) -> None:
        try:
            percent = max(0, min(100, int(value)))
        except (TypeError, ValueError):
            return
        self._volume_percent = percent
        # Aviso a OcioTab para persistir media.volume. Se emite también
        # sin backend de audio (tests/sin Multimedia): es la intención
        # del usuario, no el estado del dispositivo.
        try:
            self.volume_changed.emit(percent)
        except Exception:
            pass
        if self._audio is None:
            return
        try:
            self._audio.setVolume(percent / 100.0)
            if percent > 0 and bool(self._audio.isMuted()):
                self._audio.setMuted(False)
            self._refresh_mute_icon()
            if self._fs_overlay is not None:
                try:
                    muted = bool(self._audio.isMuted())
                except Exception:
                    muted = False
                try:
                    self._fs_overlay.set_volume(int(value), muted)
                except Exception:
                    pass
        except Exception:
            pass

    def _sync_emb_remaining(self, position_ms: int, duration_ms: int) -> None:
        """Tiempo restante en la barra embebida (la FS ya lo lleva)."""
        try:
            bar = getattr(self, "_emb_bar", None)
            if bar is not None:
                bar._update_remaining(int(position_ms or 0), int(duration_ms or 0))
        except Exception:
            pass

    def _on_position_changed(self, position: int) -> None:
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
            if abs(echo - target) <= self._resume_tolerance_ms():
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
                except Exception:
                    pass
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
        except Exception:
            now_ui, last_ui = 0.0, 0.0
        # Refrescar si pasaron 250 ms o hubo salto grande (>= 2 s, seek).
        try:
            jump = abs(int(self._position_ms) - int(getattr(self, "_last_ui_position_ms", -10**12)))
        except Exception:
            jump = 10**12
        if now_ui - last_ui >= 250 or jump >= 2000 or last_ui == 0.0:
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
                    except Exception:
                        pass
            self.time_current.setText(format_time_ms(self._position_ms))
            self._sync_emb_remaining(
                int(self._position_ms), int(self._duration_ms or 0)
            )
            if self._fs_overlay is not None and self._is_fullscreen:
                try:
                    self._fs_overlay.set_position(
                        self._position_ms, int(self._duration_ms or 0)
                    )
                except Exception:
                    pass
        self._emit_save(force=False)
        # Fase A: alimentar el tracker AL FINAL del slot (solo escucha).
        try:
            self._feed_session()
        except Exception:
            pass
        # Fase 4: decidir tarjeta AL FINAL del slot (solo escucha).
        # Optimización: lejos del final (>35 s) y sin fin, basta con
        # asegurar oculto UNA vez; evaluar a 30 Hz solo generaba
        # hide_card()/setVisible() repetidos en el hilo UI.
        try:
            _dur = int(self._duration_ms or 0)
            _pos = int(self._position_ms or 0)
            _near_end = bool(self._ended) or (_dur > 0 and (_dur - _pos) <= (self.NEXT_SUGGEST_MS + 5000))
            if _near_end or not bool(getattr(self, "_next_cards_hidden", True)):
                self._update_next_state()
        except Exception:
            pass

    def _on_duration_changed(self, duration: int) -> None:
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
            except Exception:
                pass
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
        except Exception:
            pass

    def _on_state_changed(self, _state: object) -> None:
        if self._player is None:
            return
        try:
            from PySide6.QtMultimedia import QMediaPlayer as _P

            playing = self._player.playbackState() == _P.PlaybackState.PlayingState
            paused = self._player.playbackState() == _P.PlaybackState.PausedState
            stopped_state = self._player.playbackState() == _P.PlaybackState.StoppedState
        except Exception:
            playing = False
            paused = False
            stopped_state = False
        if playing:
            # Nueva reproducción en marcha: volver a aceptar guardados.
            self._stopping = False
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
                        except Exception:
                            pass
                except Exception:
                    pass
        self._refresh_play_button(bool(playing))
        if self._fs_overlay is not None:
            try:
                self._fs_overlay.set_playing(bool(playing))
            except Exception:
                pass
        # Flash central (ambos modos; no el autoplay inicial tras
        # open_item/_enter_fullscreen).
        try:
            import time as _time

            suppress_until = float(getattr(self, "_fs_flash_suppress_until", 0.0) or 0.0)
            if _time.monotonic() >= suppress_until:
                self._flash_center(bool(playing))
        except Exception:
            pass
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
        except Exception:
            pass
        # FS + Playing/Paused mantiene la inhibición; el resto de
        # estados cae con gracia (ver _sync_idle_inhibit).
        try:
            self._sync_idle_inhibit()
        except Exception:
            pass
        # Mismo criterio para el LED (restauración inmediata al salir).
        try:
            self._sync_mouse_led()
        except Exception:
            pass

    def _on_media_status(self, status: object) -> None:
        try:
            from PySide6.QtMultimedia import QMediaPlayer as _P

            if status in (_P.MediaStatus.LoadedMedia, _P.MediaStatus.BufferedMedia):
                # Medio cargado: el backend ya es seekeable. Si hay un
                # resume pendiente, este es el momento fiable (más que
                # durationChanged solo) para enviar el setPosition una vez.
                self._media_loaded = True
                # Salir de un posible aviso de buffering previo.
                try:
                    if str(self.status_label.text() or "") in ("Cargando…", "Buffer insuficiente…"):
                        self._set_status_message("")
                except Exception:
                    pass
                # Pistas reales disponibles a partir de aquí (Fase 3).
                try:
                    self._refresh_track_combos()
                except Exception:
                    pass
                if self._seeking_resume:
                    if self._duration_ms > 0:
                        self._try_apply_resume()
                    else:
                        # Cargado pero sin duración: no se puede honrar el
                        # resume; reproducir desde cero como medio nuevo,
                        # sin destruir el progreso guardado.
                        self._abandon_resume(start_playback=True)
                return
            if status == _P.MediaStatus.EndOfMedia:
                self._ended = True
                # R4: llegar al final es verlo hasta el final aunque la
                # última señal de posición llegara algo corta (p. ej. 93%
                # por redondeo del backend): fijar la duración completa
                # garantiza el estado «vista» (>=95%) y que la siguiente
                # apertura reinicie desde 0 en lugar de reanudar al 93%.
                try:
                    if self._duration_ms > 0:
                        self._position_ms = max(
                            int(self._position_ms or 0), int(self._duration_ms)
                        )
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
                    self.btn_next.setVisible(True)
                    self._set_status_message("Episodio terminado: puedes reproducir el siguiente.")
                else:
                    self._set_status_message("Reproducción terminada.")
                # Fase A: fin de medio cierra la sesión (una sola escritura).
                try:
                    self._close_session()
                except Exception:
                    pass
                # Fase 4: tarjeta + cuenta atrás AL FINAL (solo escucha).
                try:
                    self._update_next_state()
                except Exception:
                    pass
                # Fin de medio: ya no hay imagen en movimiento → liberar
                # la inhibición aunque se siga en FS con la tarjeta.
                try:
                    self._sync_idle_inhibit()
                except Exception:
                    pass
                # Fin de medio: restaurar el LED aunque se siga en FS.
                try:
                    self._sync_mouse_led()
                except Exception:
                    pass
                return
            if status in (_P.MediaStatus.BufferingMedia, _P.MediaStatus.StalledMedia):
                # Antes se ignoraba: el vídeo parecía "ralentizado" o
                # congelado sin explicación (típico en archivos pesados,
                # USB/HDD lentos o red). Avisar sin tocar guardado/sesión.
                try:
                    if not bool(self._seeking_resume):
                        self._set_status_message(
                            "Cargando…" if status == _P.MediaStatus.BufferingMedia
                            else "Buffer insuficiente…"
                        )
                except Exception:
                    pass
                return
            if status == _P.MediaStatus.LoadingMedia:
                return
        except Exception:
            pass

    def _on_player_error(self, error: object, error_string: str = "") -> None:
        message = str(error_string or "Formato no compatible o archivo dañado.")
        # Un error cancela cualquier restauración: no insistir con seeks.
        self._seeking_resume = False
        self._seek_issued = False
        self._pending_resume_ms = None
        self._resume_target_ms = None
        # Volver a vista normal para que el error sea visible (el overlay
        # fullscreen no tiene etiqueta de estado).
        try:
            self.exit_fullscreen()
        except Exception:
            pass
        # Error: nada en movimiento → liberar inhibición (exit ya lo hace,
        # esto cubre el caso sin FS).
        try:
            self._sync_idle_inhibit()
        except Exception:
            pass
        # Error: restaurar el LED (exit ya lo hace, esto cubre sin FS).
        try:
            self._sync_mouse_led()
        except Exception:
            pass
        self._set_status_message(f"Error: {message}")
        # Guardar lo avanzado antes de informar (nunca corrompe historial:
        # OcioTab hace mark_watched dentro de try/except).
        self._emit_save(force=True)
        # Fase 1: el error cierra la sesión de visionado (antes quedaba
        # huérfana hasta la siguiente apertura o el apagado).
        try:
            self._close_session()
        except Exception:
            pass
        self.error_message.emit(f"No se puede reproducir este archivo dentro de DevHub. {message}")
