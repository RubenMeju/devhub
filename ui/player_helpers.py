"""Helpers puros del reproductor (constantes, rutas, drops, audio).

Extraídos de ``ui.player_widget`` en la Fase 2 (auditoría 2026-12):
sin estado de widget; ``PlayerWidget`` los importa de vuelta y los
re-exporta (``pw.has_multimedia``, ``pw.SAVE_INTERVAL_MS``… siguen
funcionando para callers/tests). Otros consumidores (ocio_tab,
settings_dialog) importan ya desde aquí.
"""

from __future__ import annotations

import logging
import unicodedata
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt

from ui.theme import player_icon_button_qss, player_solid_button_qss

logger = logging.getLogger(__name__)


# Intervalo mínimo entre escrituras periódicas de progreso (ms de reloj).
SAVE_INTERVAL_MS = 7000

# Heartbeat de sesiones de visionado (ms): checkpoint periódico del
# segmento reproducido para Estadísticas (Fase 1). Sin esto, un crash
# perdía todo lo visto desde el último checkpoint en pausa.
SESSION_HEARTBEAT_MS = 30000

# Desplazamiento de los botones de salto rápido (ms).
SKIP_MS = 20000

# Supresión del flash de autoplay tras abrir en FS (segundos).
FS_FLASH_SUPPRESS_S = 1.0

# Throttle de repintado de la posición durante la reproducción (ms).
POSITION_UI_THROTTLE_MS = 250
POSITION_UI_THROTTLE_AUDIO_MS = 100
# Salto de posición que fuerza repintado inmediato (ms).
POSITION_JUMP_MS = 2000

# TTL de la caché de existencia del item actual en el guardado (ms).
ITEM_EXISTS_CACHE_MS = 30000

# Gracia tras la ventana de sugerencia del siguiente episodio (ms).
NEXT_SUGGEST_GRACE_MS = 5000

# Atajos embebidos del reproductor (Qt.Key -> acción), sin modificadores.
# Las teclas multimedia del sistema solo actúan sobre música (ver
# PlayerWidget._handle_player_key: sin exigir visibilidad en ese caso).
_PLAYER_KEY_ACTIONS = {
    Qt.Key.Key_Space: "play_toggle",
    Qt.Key.Key_Left: "seek_back",
    Qt.Key.Key_Right: "seek_fwd",
    Qt.Key.Key_Up: "vol_up",
    Qt.Key.Key_Down: "vol_down",
    Qt.Key.Key_M: "mute",
    Qt.Key.Key_F: "fullscreen",
    Qt.Key.Key_MediaTogglePlayPause: "media_toggle",
    Qt.Key.Key_MediaPlay: "media_play",
    Qt.Key.Key_MediaPause: "media_pause",
    Qt.Key.Key_MediaNext: "next_track",
    Qt.Key.Key_MediaPrevious: "prev_track",
    Qt.Key.Key_MediaStop: "stop",
    Qt.Key.Key_BracketLeft: "rate_down",
    Qt.Key.Key_BracketRight: "rate_up",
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
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("ui/player_helpers.py:format_fs_title fallo ignorado: %r", exc)
        title = "Sin título"
    try:
        subtitle = str(item.get("episode_label") or item.get("subtitle") or "").strip()
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("ui/player_helpers.py:format_fs_title fallo ignorado: %r", exc)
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


_HAS_MULTIMEDIA: bool | None = None


def has_multimedia() -> bool:
    """Disponibilidad de Qt Multimedia (sonda cacheada a nivel módulo).

    Como el antiguo ``HAS_MULTIMEDIA`` de ``player_widget``: se sondea
    una vez (en la primera llamada) y el resultado se cachea, en vez de
    reimportar en cada llamada.
    """
    global _HAS_MULTIMEDIA
    if _HAS_MULTIMEDIA is None:
        try:
            import PySide6.QtMultimedia  # noqa: F401
            import PySide6.QtMultimediaWidgets  # noqa: F401

            _HAS_MULTIMEDIA = True
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_helpers.py:has_multimedia fallo ignorado: %r", exc)
            _HAS_MULTIMEDIA = False
    return _HAS_MULTIMEDIA


def is_supported_video_path(path: str) -> bool:
    """Indica si ``path`` es un vídeo reproducible por extensión."""
    try:
        from core.media_manager import VIDEO_EXTENSIONS

        return Path(path).suffix.lower() in VIDEO_EXTENSIONS
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("ui/player_helpers.py:is_supported_video_path fallo ignorado: %r", exc)
        return Path(path).suffix.lower() in {
            ".mp4", ".mkv", ".avi", ".webm",
            ".mov", ".m4v", ".wmv", ".mpg", ".mpeg",
            ".ts", ".m2ts", ".ogv", ".3gp", ".flv", ".f4v",
        }


def is_supported_audio_path(path: str) -> bool:
    """Indica si ``path`` es un audio reproducible por extensión."""
    try:
        # Única fuente de verdad (music_consts): sin copia manual.
        from core.music_consts import AUDIO_EXTENSIONS

        return Path(path).suffix.lower() in AUDIO_EXTENSIONS
    except Exception as exc:  # noqa: BLE001 - nunca lanza: sin extensión
        logger.debug("ui/player_helpers.py:is_supported_audio_path fallo ignorado: %r", exc)
        return False


def is_supported_media_path(path: str) -> bool:
    """Vídeo o audio reproducible (para drops y validación)."""
    try:
        return bool(is_supported_video_path(path) or is_supported_audio_path(path))
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("ui/player_helpers.py:is_supported_media_path fallo ignorado: %r", exc)
        return False


SUBTITLE_SIDECAR_EXTENSIONS = (".srt", ".ass", ".ssa", ".vtt", ".sub")


def find_sidecar_subtitle(media_path: str) -> str | None:
    """Subtítulo lateral junto a ``media_path`` (mismo stem), o ``None``.

    Acepta ``pelicula.srt`` y variantes con idioma (``pelicula.es.srt``),
    insensible a mayúsculas. El reproductor no carga aún subtítulos
    externos (Qt Multimedia no lo expone): se detectan para poder
    avisar de su existencia en el menú de pistas. Nunca lanza.
    """
    try:
        media = Path(str(media_path or ""))
        stem = media.stem.lower()
        if not stem or not media.parent.is_dir():
            return None
        prefix = stem + "."
        candidates: list[str] = []
        for child in media.parent.iterdir():
            try:
                if not child.is_file():
                    continue
                low = child.name.lower()
                if low.startswith(prefix) and child.suffix.lower() in SUBTITLE_SIDECAR_EXTENSIONS:
                    candidates.append(child.name)
            except OSError:
                continue
        if not candidates:
            return None
        base = stem + SUBTITLE_SIDECAR_EXTENSIONS[0]
        candidates.sort(key=lambda n: (n.lower() != base, n.lower()))
        return str(media.parent / candidates[0])
    except Exception as exc:  # noqa: BLE001 - nunca lanza: sin lateral si falla
        logger.debug("ui/player_helpers.py:find_sidecar_subtitle fallo ignorado: %r", exc)
        return None


def local_paths_from_mime(mime_data) -> list[str]:
    """Rutas locales de un ``QMimeData`` con URLs (todas, en orden).

    Única extracción de drops: la comparten el reproductor (primera
    ruta válida) y la ventana compacta musical (todas). Nunca lanza.
    """
    paths: list[str] = []
    try:
        if mime_data is None or not mime_data.hasUrls():
            return []
        for url in mime_data.urls():
            try:
                local = url.toLocalFile() if hasattr(url, "toLocalFile") else ""
            except Exception as exc:  # noqa: BLE001 - nunca lanza: siguiente URL
                logger.debug("ui/player_helpers.py:local_paths_from_mime fallo ignorado: %r", exc)
                continue
            if local:
                paths.append(str(local))
    except Exception as exc:  # noqa: BLE001 - nunca lanza: sin rutas si falla
        logger.debug("ui/player_helpers.py:local_paths_from_mime fallo ignorado: %r", exc)
        return []
    return paths


def extract_dropped_video_path(mime_data) -> str | None:
    """Extrae la primera ruta de vídeo/audio válida de un ``QMimeData``.

    Acepta ``file://`` URLs (arrastrar desde el explorador). Devuelve la
    ruta local del primer archivo multimedia existente, o ``None`` si no
    hay ninguno. Nunca lanza. Se conserva el nombre por compatibilidad.
    """
    try:
        for local in local_paths_from_mime(mime_data):
            try:
                candidate = Path(local)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: siguiente ruta
                logger.debug("ui/player_helpers.py:extract_dropped_video_path fallo ignorado: %r", exc)
                continue
            if not candidate.is_file():
                continue
            if is_supported_media_path(str(candidate)):
                return str(candidate)
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("ui/player_helpers.py:extract_dropped_video_path fallo ignorado: %r", exc)
        return None
    return None


def extract_dropped_media_path(mime_data) -> str | None:
    """Alias de :func:`extract_dropped_video_path` (vídeo o audio)."""
    return extract_dropped_video_path(mime_data)


def build_dropped_item(path: str) -> dict[str, Any]:
    """Construye el item mínimo para reproducir un archivo arrastrado."""
    try:
        name = Path(path).name
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("ui/player_helpers.py:build_dropped_item fallo ignorado: %r", exc)
        name = str(path)
    # Audio: kind de pista con artista/título separados.
    try:
        if is_supported_audio_path(path):
            from core.music_consts import KIND_TRACK
            from core.music_manager import parse_music_filename

            try:
                artist, title, year = parse_music_filename(path)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_helpers.py:build_dropped_item fallo ignorado: %r", exc)
                artist, title, year = "", Path(name).stem, None
            item: dict[str, Any] = {
                "path": str(path),
                "title": str(title or Path(name).stem),
                "kind": KIND_TRACK,
            }
            if artist:
                item["artist"] = str(artist)
                item["subtitle"] = str(artist)
            if year is not None:
                item["year"] = year
            return item
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("ui/player_helpers.py:build_dropped_item fallo ignorado: %r", exc)
    title = name
    year = None
    try:
        from core.media_manager import clean_title, extract_year

        title = clean_title(name) or Path(name).stem
        year = extract_year(name)
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("ui/player_helpers.py:build_dropped_item fallo ignorado: %r", exc)
        try:
            title = Path(name).stem or name
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_helpers.py:build_dropped_item fallo ignorado: %r", exc)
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
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_helpers.py:build_dropped_item fallo ignorado: %r", exc)
                info = {}
            season = info.get("season") if isinstance(info, dict) else None
            episode = info.get("episode") if isinstance(info, dict) else None
            item["kind"] = "series"
            if season is not None and episode is not None:
                try:
                    item["episode_label"] = f"S{int(season):02d}E{int(episode):02d}"
                except (TypeError, ValueError):
                    pass
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("ui/player_helpers.py:build_dropped_item fallo ignorado: %r", exc)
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
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_helpers.py:audio_device_id_str fallo ignorado: %r", exc)
                return ""
        # QByteArray (PySide6) no es bytes/bytearray: su data() sí lo es.
        data_fn = getattr(raw, "data", None)
        if callable(data_fn):
            try:
                data = data_fn()
                if isinstance(data, (bytes, bytearray)) and bytes(data):
                    return bytes(data).decode("utf-8", "ignore")
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_helpers.py:audio_device_id_str fallo ignorado: %r", exc)
        to_string = getattr(raw, "toString", None)
        if callable(to_string):
            try:
                return audio_device_id_str(to_string())
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_helpers.py:audio_device_id_str fallo ignorado: %r", exc)
                return ""
        to_latin = getattr(raw, "toLatin1", None)
        if callable(to_latin):
            try:
                return audio_device_id_str(bytes(to_latin()))
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_helpers.py:audio_device_id_str fallo ignorado: %r", exc)
                return ""
        return str(raw)
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("ui/player_helpers.py:audio_device_id_str fallo ignorado: %r", exc)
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
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("ui/player_helpers.py:audio_device_label fallo ignorado: %r", exc)
    try:
        return audio_device_id_str(device)
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("ui/player_helpers.py:audio_device_label fallo ignorado: %r", exc)
        return ""


#: Alias por código de idioma para casar pistas del backend (FFmpeg/Qt
#: exponen formatos dispares: «es», «spa», «Spanish», «Español»…). Se
#: comparan ya normalizados (minúsculas, sin diacríticos ni puntuación).
_TRACK_LANGUAGE_ALIASES: dict[str, tuple[str, ...]] = {
    "es": ("es", "spa", "spanish", "espanol", "castellano"),
    "en": ("en", "eng", "english", "ingles"),
    "fr": ("fr", "fra", "fre", "french", "frances"),
    "de": ("de", "deu", "ger", "german", "aleman", "deutsch"),
    "it": ("it", "ita", "italian", "italiano"),
    "pt": ("pt", "por", "portuguese", "portugues"),
}


def normalize_track_language_text(text) -> str:
    """Normaliza un texto de idioma: minúsculas, sin diacríticos/puntuación."""
    try:
        raw = str(text or "")
        decomposed = unicodedata.normalize("NFD", raw)
        plain = "".join(c for c in decomposed if not unicodedata.combining(c))
        cleaned = "".join(
            c if (c.isalnum() or c.isspace()) else " " for c in plain.lower()
        )
        return " ".join(cleaned.split())
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback + log
        logger.debug(
            "ui/player_helpers.py:normalize_track_language_text ignorado: %r", exc)
        return ""


def track_language_matches(text, code) -> bool:
    """True si ``text`` nombra el idioma ``code`` (o un alias suyo)."""
    try:
        wanted = str(code or "").strip().lower()
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback + log
        logger.debug(
            "ui/player_helpers.py:track_language_matches ignorado: %r", exc)
        return False
    aliases = _TRACK_LANGUAGE_ALIASES.get(wanted)
    if not aliases:
        return False
    normalized = normalize_track_language_text(text)
    if not normalized:
        return False
    if normalized in aliases:
        return True
    return any(token in aliases for token in normalized.split())


def pick_track_by_language(texts, code) -> int | None:
    """Índice de la primera pista cuyo idioma casa con ``code``; None si no hay."""
    try:
        entries = list(texts or [])
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback + log
        logger.debug("ui/player_helpers.py:pick_track_by_language ignorado: %r", exc)
        return None
    for index, text in enumerate(entries):
        if track_language_matches(text, code):
            return index
    return None
