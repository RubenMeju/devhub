"""Application paths and persisted user configuration.

Fase 2E.3.3–2E.3.4: escritura atómica + lock compartido + sanitización L1
+ API update_config L5. L1 es la barrera contra la resurrección de
``media.tmdb_api_key``: ningún escritor normal puede reintroducirla.
"""

from __future__ import annotations

import copy
import json
import logging
import os
import stat
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Literal

from core import platform_utils as _platform
from core.config_lock import (
    ConfigError,
    ConfigLockTimeout,
    ConfigMalformedError,
    ConfigReadError,
    ConfigUncertainError,
    ConfigWriteError,
    SymlinkRefusedError,
    acquire_config_lock,
    canonical_key,
)

__all__ = [
    "APP_NAME",
    "BACKUP_DEFAULT_COUNT",
    "BACKUP_DEFAULT_ENABLED",
    "BACKUP_MAX_COUNT",
    "BACKUP_MIN_COUNT",
    "CONFIG_FILE",
    "CONFIG_DIR",
    "DATA_DIR",
    "DEFAULT_CONFIG",
    "MEDIA_HISTORY_FILE",
    "MEDIA_POSTERS_DIR",
    "MEDIA_TMDB_CACHE_FILE",
    "TASKS_FILE",
    "VAULT_FILE",
    "ConfigError",
    "ConfigLockTimeout",
    "ConfigMalformedError",
    "ConfigReadError",
    "ConfigUncertainError",
    "ConfigWriteError",
    "SymlinkRefusedError",
    "WriteResult",
    "WriteState",
    "acquire_config_lock",
    "canonical_key",
    "ensure_directories",
    "load_config",
    "load_config_ex",
    "ConfigLoadResult",
    "ConfigLoadStatus",
    "purge_legacy_key_from_memory",
    "sanitize_download_folders",
    "sanitize_mouse_led_off_in_fullscreen",
    "sanitize_video_resume",
    "sanitize_autoplay_countdown",
    "sanitize_skip_interval",
    "sanitize_finished_threshold",
    "sanitize_idle_inhibit_mode",
    "sanitize_track_language",
    "sanitize_subtitle_preference",
    "TRACK_LANGUAGE_CODES",
    "sanitize_task_history_limit",
    "sanitize_network_settings",
    "sanitize_headset_low_setting",
    "sanitize_notifications_settings",
    "sanitize_ui_settings",
    "sanitize_update_check_settings",
    "sanitize_vault_autolock_settings",
    "sanitize_vault_backup_settings",
    "sanitize_weather_settings",
    "save_config",
    "update_config",
    "update_media_preferences",
]

APP_NAME = "devhub"


def get_data_dir() -> Path:
    """Directorio de datos según SO (Windows: %LOCALAPPDATA%\\DevHub)."""
    return _platform.data_dir()


def get_config_dir() -> Path:
    """Directorio de configuración según SO (Windows: %APPDATA%\\DevHub)."""
    return _platform.config_dir()


DATA_DIR = _platform.data_dir()
CONFIG_DIR = _platform.config_dir()
CONFIG_FILE = CONFIG_DIR / "config.json"
VAULT_FILE = DATA_DIR / "vault.enc"
TASKS_FILE = DATA_DIR / "tasks.json"
MEDIA_HISTORY_FILE = DATA_DIR / "media_history.json"
MEDIA_POSTERS_DIR = DATA_DIR / "media_posters"
MEDIA_TMDB_CACHE_FILE = DATA_DIR / "media_tmdb_cache.json"
# Índice musical persistido: la biblioteca de música se carga desde aquí
# al abrir; el escaneo de la carpeta es solo manual (core/music_cache.py).
MUSIC_LIBRARY_FILE = DATA_DIR / "music_library.json"
# Sesiones de visionado (Fase A): un JSON por línea, solo append.
WATCH_SESSIONS_FILE = DATA_DIR / "watch_sessions.jsonl"

# Backups automáticos de la bóveda (Oleada 1): núcleo en vault_backup.py.
# Directorio fijo DATA_DIR/vault_backups/, sin ruta configurable.
BACKUP_DEFAULT_ENABLED = True
BACKUP_DEFAULT_COUNT = 5
BACKUP_MIN_COUNT = 1
BACKUP_MAX_COUNT = 20

# Bloqueo automático de la bóveda por inactividad (Fase 1, F3).
# Activado por defecto (default seguro para un gestor de contraseñas):
# el usuario puede desactivarlo en Ajustes → Bóveda.
# Intervalo configurable entre AUTOLOCK_MIN_MINUTES y AUTOLOCK_MAX_MINUTES.
AUTOLOCK_DEFAULT_ENABLED = True
AUTOLOCK_DEFAULT_MINUTES = 10
AUTOLOCK_MIN_MINUTES = 1
AUTOLOCK_MAX_MINUTES = 120

# Apariencia (Fase 4): solo tema oscuro (+ alto contraste) y densidad.
# Sin tema claro en esta intervención.
UI_DEFAULT_THEME = "dark"
UI_DEFAULT_DENSITY = "comfortable"
UI_THEMES = ("dark", "dark-high-contrast")
UI_DENSITIES = ("comfortable", "compact")

# Notificaciones: activas por defecto; duración del aviso entre 1 y 60 s.
NOTIF_DEFAULT_ENABLED = True
NOTIF_DEFAULT_EXPIRE_MS = 8000
#: Interruptor propio del aviso de batería baja de auriculares
#: (independiente del toggle global ``enabled``).
NOTIF_HEADSET_LOW_DEFAULT_ENABLED = True
NOTIF_MIN_EXPIRE_MS = 1000
NOTIF_MAX_EXPIRE_MS = 60000

# Actualizaciones: comprobación automática cada 1-168 h (24 h por defecto).
UPDATE_CHECK_DEFAULT_AUTO_ENABLED = True
UPDATE_CHECK_DEFAULT_INTERVAL_HOURS = 24
UPDATE_CHECK_MIN_INTERVAL_HOURS = 1
UPDATE_CHECK_MAX_INTERVAL_HOURS = 168

# Opciones avanzadas: intervalo del monitor (en caliente) y límite de
# historial de tareas (lo consumen bin/devhub-task y bin/devhub-notify
# vía sanitize_task_history_limit al crear su TaskManager).
MONITOR_INTERVAL_MIN_MS = 250
MONITOR_INTERVAL_MAX_MS = 10000
TASK_HISTORY_LIMIT_MIN = 50
TASK_HISTORY_LIMIT_MAX = 5000
TASK_HISTORY_LIMIT_DEFAULT = 500

# Red (Fase C): velocidades siempre visibles (psutil, local);
# latencia TCP opt-in, desactivada por defecto (sin host no hay red).
NETWORK_PING_DEFAULT_ENABLED = False
NETWORK_PING_DEFAULT_HOST = ""
NETWORK_PING_DEFAULT_PORT = 443
NETWORK_PING_MIN_PORT = 1
NETWORK_PING_MAX_PORT = 65535
NETWORK_PING_MAX_HOST_LEN = 253

# Meteorología (Open-Meteo, sin API key): desactivada por defecto
# (opt-in: sin ubicación no hay consultas de red). Intervalo en minutos,
# coherente con el TTL de WeatherCache (refresh_minutes * 60).
# La tarjeta es siempre visible; estos flags solo controlan consultas
# (enabled/update_on_open) y presentación (show_*).
WEATHER_DEFAULT_ENABLED = False
WEATHER_DEFAULT_MINUTES = 30
WEATHER_MIN_MINUTES = 10
WEATHER_MAX_MINUTES = 180
WEATHER_DEFAULT_UPDATE_ON_OPEN = True
WEATHER_DEFAULT_SHOW_PRECIP = True
WEATHER_DEFAULT_SHOW_HUMIDITY = True
WEATHER_DEFAULT_SHOW_WIND = True

DEFAULT_CONFIG: dict[str, Any] = {
    "vault_backup": {
        "enabled": BACKUP_DEFAULT_ENABLED,
        "count": BACKUP_DEFAULT_COUNT,
    },
    "vault_autolock": {
        "enabled": AUTOLOCK_DEFAULT_ENABLED,
        "minutes": AUTOLOCK_DEFAULT_MINUTES,
    },
    "monitor_interval_ms": 1500,
    "task_history_limit": TASK_HISTORY_LIMIT_DEFAULT,
    "close_to_tray": True,
    "tray_hint_shown": False,
    "start_on_boot": False,
    "notifications": {
        "enabled": NOTIF_DEFAULT_ENABLED,
        "expire_ms": NOTIF_DEFAULT_EXPIRE_MS,
        "headset_low_enabled": NOTIF_HEADSET_LOW_DEFAULT_ENABLED,
    },
    "media": {
        "movies_folder": "",
        "series_folder": "",
        "music_folder": "",
        # Carpetas de descargas (eMule/Descargas/…): el usuario elige qué
        # directorios aparecen en la fila «Descargadas» de Ocio. Vacío = oculto.
        "download_folders": [],
        "scan_on_startup": True,
        # Autoplay del siguiente episodio (Fase 4): activado por defecto;
        # los config antiguos (sin clave) migran a True por fusión.
        "autoplay_next": True,
        # Apagar el LED del ratón G203 en pantalla completa (FS +
        # Playing/Paused). ON por defecto (comportamiento histórico);
        # DEVHUB_NO_MOUSE_LED=1 sigue teniendo precedencia como kill-switch.
        "mouse_led_off_in_fullscreen": True,
        # Miniatura flotante (PiP) al minimizar/ocultar la ventana con
        # algo en reproducción (vídeo o música). ON por defecto; los
        # config antiguos (sin clave) migran a True por saneado.
        "player_pip": True,
        # Salida de audio del reproductor: "default" sigue la salida
        # predeterminada del sistema; cualquier otro valor es el id de
        # un QAudioDevice concreto (p. ej. auriculares o monitor).
        "audio_output": "default",
        # Volumen del reproductor integrado (0-100). Se persiste al
        # cambiarlo desde los controles del reproductor; el silencio
        # (mute) es transitorio y no se guarda.
        "volume": 70,
        # Velocidad del reproductor (escala PLAYBACK_RATES). Antes
        # vivia en QSettings; el bridge la persiste via senal igual
        # que el volumen y la reaplica al abrir.
        "playback_rate": 1.0,
        # Cola musical (Ocio): modo repeat ("off"|"all"|"one"), shuffle
        # y si las canciones reanudan a mitad (False = siempre desde 0,
        # comportamiento habitual en reproductores de música).
        "music_repeat": "off",
        "music_shuffle": False,
        "music_resume": False,
        # Mini-reproductor global (barra inferior en toda la app).
        "music_mini_player": True,
        # Tinte ambiental del reproductor musical según la carátula.
        "music_ambient": True,
        # Reanudar vídeos donde se dejaron (películas/series). ON por
        # defecto (comportamiento histórico); espejo de music_resume.
        "video_resume": True,
        # Cuenta atrás antes del siguiente episodio (s, 0 = inmediato).
        # 8 es el valor histórico de la tarjeta de siguiente episodio.
        "autoplay_countdown_seconds": 8,
        # Salto rápido de los botones ± y las teclas ←/→ (s): 5/10/20/30/60.
        # 20 es el valor histórico (SKIP_MS del reproductor).
        "skip_interval_seconds": 20,
        # Inhibición de bloqueo/suspensión durante la reproducción:
        # "fullscreen" (histórico: solo FS), "playing" (también embebido)
        # o "never" (nunca inhibir).
        "idle_inhibit_mode": "fullscreen",
        # Idioma preferido de la pista de audio: "" = automático (backend)
        # o un código es/en/fr/de/it/pt. Los subtítulos usan un combo único:
        # "auto" (backend), "off" (nunca) o un código de idioma.
        "audio_language": "",
        "subtitle_preference": "auto",
        # % de reproducción para considerar algo «terminado» al reabrir
        # (a partir de ahí se reinicia desde el principio). 95 histórico.
        "finished_threshold_percent": 95,
        # Legado: las bóvedas antiguas guardaban la key aquí en claro.
        # Siempre se purga al leer/escribir (L1); solo existe para que la
        # migración la detecte y la traslade a la bóveda. No documentar
        # como ubicación válida: la fuente única es app_data.tmdb.
        "tmdb_api_key": "",
    },
    "window": {
        "width": 950,
        "height": 680,
        "min_width": 850,
        "min_height": 600,
    },
    "update_check": {
        "auto_check_enabled": UPDATE_CHECK_DEFAULT_AUTO_ENABLED,
        "check_interval_hours": UPDATE_CHECK_DEFAULT_INTERVAL_HOURS,
        "last_check_iso": "",
        "skipped_version": "",
    },
    "ui": {
        "theme": UI_DEFAULT_THEME,
        "density": UI_DEFAULT_DENSITY,
    },
    "weather": {
        "enabled": WEATHER_DEFAULT_ENABLED,
        "place_name": "",
        "latitude": None,
        "longitude": None,
        "refresh_minutes": WEATHER_DEFAULT_MINUTES,
        "update_on_open": WEATHER_DEFAULT_UPDATE_ON_OPEN,
        "show_precip": WEATHER_DEFAULT_SHOW_PRECIP,
        "show_humidity": WEATHER_DEFAULT_SHOW_HUMIDITY,
        "show_wind": WEATHER_DEFAULT_SHOW_WIND,
    },
    "network": {
        "ping_enabled": NETWORK_PING_DEFAULT_ENABLED,
        "ping_host": NETWORK_PING_DEFAULT_HOST,
        "ping_port": NETWORK_PING_DEFAULT_PORT,
    },
}

WriteState = Literal[
    "NOT_WRITTEN", "REPLACED_VERIFIED", "REPLACED_UNCONFIRMED", "UNCERTAIN"
]


@dataclass(frozen=True)
class WriteResult:
    """Contrato explícito de escritura (2E.3.2.3).

    * REPLACED_VERIFIED: éxito normal (retorno).
    * REPLACED_UNCONFIRMED: éxito verificado en lectura pero durabilidad
      del directorio no confirmada (retorno con warning, no excepción).
    * NOT_WRITTEN: lanza ConfigWriteError, original intacto.
    * UNCERTAIN: lanza ConfigUncertainError, no afirmar nada definitivo.
    """

    state: WriteState
    verified: bool
    durability_confirmed: bool
    needs_verify: bool
    warning: str | None = None


MAX_CONFIG_BYTES = 10 * 1024 * 1024
_MAX_MERGE_DEPTH = 64


def _deep_merge(
    base: dict[str, Any],
    override: dict[str, Any],
    *,
    _depth: int = 0,
) -> dict[str, Any]:
    """Return a new dict with ``override`` applied on top of ``base``.

    Con tope de profundidad: un JSON patológicamente anidado debe dar
    un error claro, no un ``RecursionError`` crudo al arrancar.
    """
    if _depth > _MAX_MERGE_DEPTH:
        raise ValueError("configuración demasiado anidada")
    result = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value, _depth=_depth + 1)
        else:
            result[key] = value
    return result


def ensure_directories() -> None:
    """Create dirs (private perms best-effort) + safe legacy migration."""
    try:
        from core.migration import run_legacy_migration_if_needed

        run_legacy_migration_if_needed(
            new_data_dir=get_data_dir(), new_config_dir=get_config_dir()
        )
    except Exception:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        # Antes: pass en silencio (la migración podía fallar sin rastro).
        # Ahora queda aviso en el log; los directorios se crean igual
        # debajo y la migración se reintenta en el próximo arranque.
        _logger.warning(
            "La migración legacy de datos falló; se reintentará en el "
            "próximo arranque.",
            exc_info=True,
        )
    for directory in (get_data_dir(), get_config_dir()):
        _platform.ensure_private_dir(directory)


ConfigLoadStatus = Literal[
    "MISSING", "OK", "UNKNOWN_VERSION",
]

_logger = logging.getLogger(__name__)

#: Claves que indican versionado de esquema. DEFAULT_CONFIG no versiona;
#: cualquier presencia se trata como versión desconocida (se preserva).
_VERSION_KEYS = ("version", "config_version", "schema_version")


@dataclass(frozen=True)
class ConfigLoadResult:
    """Resultado estructurado de lectura de configuración (P3).

    * MISSING: archivo inexistente, ``config`` son los defaults.
    * OK: JSON válido (incluye campos ausentes fusionados y tipos
      conservados por compatibilidad).
    * UNKNOWN_VERSION: JSON válido con clave de versión desconocida;
      ``config`` fusiona y preserva las claves extra sin migrar.

    Los errores (JSON corrupto, codificación inválida, E/S) no se
    representan con estado: lanzan ``ConfigMalformedError`` o
    ``ConfigReadError`` para no confundir corrupción con inexistencia.
    Esta función nunca escribe, renombra ni mueve el original.
    """

    config: dict[str, Any]
    status: ConfigLoadStatus
    message: str | None = None


def load_config_ex(path: Path | str | None = None) -> ConfigLoadResult:
    """Lee ``config.json`` distinguiendo inexistente/válido problemático.

    Lanza ``ConfigMalformedError`` ante JSON corrupto/vacío/raíz no-objeto
    o codificación no UTF-8, y ``ConfigReadError`` ante errores de E/S o
    permisos. Nunca modifica el archivo original.
    """
    cfg_path = Path(path) if path is not None else CONFIG_FILE
    try:
        # Tope real de lectura (MAX+1), sin depender de un stat previo
        # (stat-then-read dejaba pasar ficheros que crecían entre ambos).
        with Path(cfg_path).open("rb") as handle:
            raw_bytes = handle.read(MAX_CONFIG_BYTES + 1)
        if len(raw_bytes) > MAX_CONFIG_BYTES:
            raise ConfigMalformedError(
                "La configuración supera el tamaño máximo (10 MiB)."
            )
    except FileNotFoundError:
        return ConfigLoadResult(
            config=copy.deepcopy(DEFAULT_CONFIG),
            status="MISSING",
            message="Archivo de configuración inexistente; se usan valores por defecto.",
        )
    except OSError as exc:
        raise ConfigReadError(
            "No se pudo leer la configuración."
        ) from exc
    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ConfigMalformedError(
            "La configuración no tiene una codificación válida (se esperaba UTF-8)."
        ) from exc
    if not text.strip():
        raise ConfigMalformedError(
            "La configuración está vacía o no contiene datos."
        )
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, RecursionError) as exc:
        raise ConfigMalformedError(
            "La configuración no es un JSON válido."
        ) from exc
    if not isinstance(data, dict):
        raise ConfigMalformedError(
            "La configuración raíz no es un objeto."
        )
    try:
        merged = _deep_merge(copy.deepcopy(DEFAULT_CONFIG), data)
    except (ValueError, RecursionError) as exc:
        raise ConfigMalformedError(
            "La configuración es demasiado profunda."
        ) from exc
    for key in _VERSION_KEYS:
        if key in data:
            _logger.warning(
                "configuración con clave de versión desconocida %r; "
                "se conserva sin migrar",
                key,
            )
            return ConfigLoadResult(
                config=merged,
                status="UNKNOWN_VERSION",
                message=(
                    f"Versión de configuración desconocida (clave {key!r}); "
                    "se conserva sin migrar."
                ),
            )
    return ConfigLoadResult(config=merged, status="OK", message=None)


def load_config(path: Path | str | None = None) -> dict[str, Any]:
    """Load ``config.json`` merged over the built-in defaults.

    Compatible: inexistente → defaults; válido → merge. A diferencia de
    la versión anterior, el JSON corrupto/vacío/raíz no-objeto, la
    codificación inválida y los errores de E/S/permisos lanzan
    ``ConfigMalformedError`` / ``ConfigReadError`` en lugar de devolverse
    como defaults silenciosos. Nunca escribe ni altera el original.

    Lectura optimista sin locks (tolerante al arranque). Nunca se usa
    dentro de ``_persist_gate`` con locks de escritura.
    """
    return load_config_ex(path).config


def read_persisted_media_value(key: str, path: Path | str | None = None) -> Any:
    """``media[key]`` tal cual está en disco, SIN fusionar defaults.

    ``None`` si la clave (o el fichero) no existe o no se puede leer.
    Pensado para defaults conscientes: saber si la clave fue escrita
    alguna vez, no qué valor daría la fusión con ``DEFAULT_CONFIG``.
    Nunca lanza ni escribe.
    """
    cfg_path = Path(path) if path is not None else CONFIG_FILE
    try:
        with cfg_path.open("rb") as handle:
            raw = handle.read(MAX_CONFIG_BYTES + 1)
        data = json.loads(raw.decode("utf-8"))
    except Exception as exc:  # noqa: BLE001 - sin valor si no se puede leer
        _logger.debug("core/config.py:read_persisted_media_value fallo ignorado: %r", exc)
        return None
    if not isinstance(data, dict):
        return None
    media = data.get("media")
    if not isinstance(media, dict):
        return None
    return media.get(key)


# ----------------------------------------------------------------------
# L1: sanitización + L2: purga + L3: escritura atómica
# ----------------------------------------------------------------------
def _strip_legacy_secret(cfg: dict[str, Any]) -> bool:
    """Elimina ``media.tmdb_api_key`` (cualquier valor). Retorna si purgó."""
    media = cfg.get("media")
    if isinstance(media, dict) and "tmdb_api_key" in media:
        media.pop("tmdb_api_key", None)
        return True
    return False


def purge_legacy_key_from_memory(*configs: Any) -> bool:
    """Purga L2 variádica (best-effort, nunca lanza).

    Recorre las referencias reales (MainWindow/Ocio/Tasks) con dedup por
    identidad y elimina la clave antigua de cada dict válido.
    """
    seen: set[int] = set()
    purged = False
    for cfg in configs:
        if not isinstance(cfg, dict) or id(cfg) in seen:
            continue
        seen.add(id(cfg))
        try:
            media = cfg.get("media")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            _logger.debug("core/config.py:purge_legacy_key_from_memory fallo ignorado: %r", exc)
            continue
        if isinstance(media, dict) and "tmdb_api_key" in media:
            try:
                media.pop("tmdb_api_key", None)
                purged = True
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                _logger.debug("core/config.py:purge_legacy_key_from_memory fallo ignorado: %r", exc)
                continue
    return purged


def _config_allowed_root(path: Path | str) -> Path | None:
    """Directorio permitido para ``path`` o ``None`` si no aplica.

    Cuando ``path`` está bajo el directorio de configuración global, el
    destino real debe permanecer dentro de él (rechaza escapes). Para
    rutas parcheadas en tests u otras ubicaciones no se impone contención
    global: rigen final-no-symlink + estabilidad pre/post del padre.
    """
    try:
        root = os.path.realpath(os.path.abspath(str(get_config_dir())))
        ap = os.path.normcase(os.path.abspath(str(path)))
        rq = os.path.normcase(root)
        if ap == rq or ap.startswith(rq + os.sep):
            return Path(root)
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        _logger.debug("core/config.py:_config_allowed_root fallo ignorado: %r", exc)
    return None


def _refuse_symlinks(path: Path | str) -> None:
    """Rechaza el symlink final (incluido roto); permite padres estables.

    Política coherente con migración (H-1): el destino real de un padre
    enlazado debe estar dentro del directorio de configuración permitido;
    los cambios de destino se detectan comparando el padre pre/post en
    ``_atomic_write_config``.

    Nota TOCTOU: la doble verificación pre/post mitiga pero no elimina la
    ventana entre la última comprobación y ``os.replace`` (sin
    ``openat2``/``RESOLVE_*`` en POSIX no puede hacerse atómica). Un
    reemplazo desviado nunca se declara éxito: la verificación de
    contenido posterior lo convierte en ``ConfigUncertainError``.
    """
    from core.config_lock import resolve_config_path as _resolve

    allowed = _config_allowed_root(path)
    _resolve(path, allowed_dir=allowed)


def _write_all(fd: int, payload: bytes) -> None:
    """Escribe todo el buffer; nunca asume escritura total de os.write."""
    view = memoryview(payload)
    total = len(view)
    done = 0
    attempts = 0
    while done < total:
        attempts += 1
        if attempts > 1_000_000:
            raise ConfigWriteError("Escritura incompleta del archivo.")
        try:
            n = os.write(fd, view[done:])
        except BlockingIOError:
            continue
        except OSError as exc:
            raise ConfigWriteError(
                "No se pudo escribir el archivo de configuración."
            ) from exc
        if n is None:  # pragma: no cover - defensa
            continue
        if n == 0:
            raise ConfigWriteError(
                "Escritura incompleta del archivo de configuración."
            )
        done += n


def _fsync_directory(directory: Path) -> None:
    """Sincroniza el directorio; en Windows se omite (limitación documentada)."""
    if _platform.is_windows():
        return
    try:
        fd = os.open(str(directory), os.O_RDONLY)
    except OSError as exc:
        raise ConfigWriteError(
            "No se pudo sincronizar el directorio."
        ) from exc
    try:
        try:
            os.fsync(fd)
        except OSError as exc:
            raise ConfigWriteError(
                "No se pudo sincronizar el directorio."
            ) from exc
    finally:
        try:
            os.close(fd)
        except OSError:
            pass


def _protect_file(path: Path) -> tuple[bool, str | None]:
    """Aplica 0600 (POSIX verificado) o ACL Windows; retorna (ok, aviso)."""
    try:
        if not _platform.is_windows():
            try:
                path.chmod(0o600)
            except OSError:
                return False, "No se pudo restringir el acceso al archivo."
            try:
                mode = stat.S_IMODE(os.stat(str(path)).st_mode)
            except OSError:
                return False, "No se pudo verificar la protección del archivo."
            if mode & 0o077:
                return False, "El archivo no conserva permisos privados (0600)."
            return True, None
        try:
            ok, message = _platform.secure_vault_file(path)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            _logger.debug("core/config.py:_protect_file fallo ignorado: %r", exc)
            return False, "No se pudo aplicar la protección del archivo."
        if not ok:
            return False, message or "No se pudo aplicar la protección."
        return True, None
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        _logger.debug("core/config.py:_protect_file fallo ignorado: %r", exc)
        return False, "No se pudo proteger el archivo."


def _verify_content(path: Path, expected: dict[str, Any]) -> bool:
    """Relee y verifica: JSON dict, sin clave antigua, igual a lo esperado."""
    try:
        raw = path.read_bytes()
    except OSError:
        return False
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return False
    if not isinstance(data, dict):
        return False
    try:
        media = data.get("media")
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        _logger.debug("core/config.py:_verify_content fallo ignorado: %r", exc)
        return False
    if isinstance(media, dict) and "tmdb_api_key" in media:
        return False
    return data == expected


def _atomic_write_config(path: Path, data: dict[str, Any]) -> WriteResult:
    """Escritura atómica L3 con 4 estados (2E.3.2.3). Solo bajo config_lock.

    Nota TOCTOU: el re-chequeo de symlink + padre estable justo antes de
    ``os.replace`` mitiga pero no elimina la ventana entre la última
    comprobación y el reemplazo. La verificación de contenido posterior
    garantiza que un desvío nunca se declare éxito (va a
    ``ConfigUncertainError``).
    """
    from core.config_lock import resolve_config_path as _resolve

    allowed = _config_allowed_root(path)
    try:
        _real_file, parent_before = _resolve(path, allowed_dir=allowed)
    except SymlinkRefusedError:
        raise
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        _logger.debug("core/config.py:_atomic_write_config fallo ignorado: %r", exc)
        raise SymlinkRefusedError(
            "La ruta de configuración no es válida."
        ) from exc
    try:
        payload = (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    except (TypeError, ValueError, RecursionError) as exc:
        raise ConfigWriteError(
            "La configuración no se puede serializar."
        ) from exc
    directory = Path(path).parent
    try:
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    except OSError as exc:
        raise ConfigWriteError(
            "No se pudo crear el directorio de configuración."
        ) from exc
    try:
        os.chmod(directory, 0o700)
    except OSError:
        pass
    tmp_name = f"{Path(path).name}.tmp-{os.getpid()}-{threading.get_ident()}"
    tmp_path = directory / tmp_name
    try:
        try:
            tmp_path.unlink()
        except OSError:
            pass
        flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
        # O_BINARY: sin él Windows escribiría \r\n (traducción de texto).
        flags |= getattr(os, "O_BINARY", 0)
        nofollow = getattr(os, "O_NOFOLLOW", 0)
        if nofollow:
            flags |= nofollow
        try:
            fd = os.open(str(tmp_path), flags, 0o600)
        except OSError as exc:
            # O_NOFOLLOW ante symlink final -> rechazo coherente.
            if "symlink" in str(exc).lower():
                raise SymlinkRefusedError(
                    "La ruta de configuración es un enlace simbólico."
                ) from exc
            raise ConfigWriteError(
                "No se pudo crear el archivo temporal."
            ) from exc
        try:
            try:
                _write_all(fd, payload)
                try:
                    os.fsync(fd)
                except OSError as exc:
                    raise ConfigWriteError(
                        "No se pudo sincronizar el archivo."
                    ) from exc
            finally:
                try:
                    os.close(fd)
                except OSError:
                    pass
        except (ConfigWriteError, SymlinkRefusedError):
            try:
                tmp_path.unlink()
            except OSError:
                pass
            raise
        protected, _warn = _protect_file(tmp_path)
        if not protected:
            try:
                tmp_path.unlink()
            except OSError:
                pass
            raise ConfigWriteError(
                "No se pudo proteger el archivo de configuración."
                + (f" {_warn}" if _warn else "")
            )
        # Re-check symlink + padre estable justo antes de reemplazar.
        try:
            _refuse_symlinks(path)
        except SymlinkRefusedError:
            try:
                tmp_path.unlink()
            except OSError:
                pass
            raise
        try:
            parent_after = os.path.realpath(
                os.path.abspath(str(Path(path).parent))
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            _logger.debug("core/config.py:_atomic_write_config fallo ignorado: %r", exc)
            parent_after = ""
        if parent_before and parent_after and parent_before != parent_after:
            try:
                tmp_path.unlink()
            except OSError:
                pass
            raise SymlinkRefusedError(
                "La ruta de configuración cambió durante la escritura."
            )
        try:
            os.replace(str(tmp_path), str(path))
        except OSError as exc:
            # No asumir original intacto: clasificar por relectura.
            try:
                tmp_path.unlink()
            except OSError:
                pass
            try:
                cur_raw = Path(path).read_bytes()
            except OSError:
                raise ConfigUncertainError(
                    "Resultado indeterminado al reemplazar la configuración."
                ) from exc
            try:
                cur_data = json.loads(cur_raw.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                raise ConfigUncertainError(
                    "Resultado indeterminado al reemplazar la configuración."
                ) from exc
            if isinstance(cur_data, dict) and cur_data == data:
                # El reemplazo sí se instaló pese a la excepción.
                pass
            else:
                raise ConfigUncertainError(
                    "Resultado indeterminado al reemplazar la configuración."
                ) from exc
        try:
            _fsync_directory(directory)
            durability_ok = True
        except ConfigWriteError:
            durability_ok = False
        if _verify_content(path, data):
            if durability_ok:
                return WriteResult(
                    state="REPLACED_VERIFIED",
                    verified=True,
                    durability_confirmed=True,
                    needs_verify=False,
                    warning=None,
                )
            return WriteResult(
                state="REPLACED_UNCONFIRMED",
                verified=True,
                durability_confirmed=False,
                needs_verify=True,
                warning=(
                    "Configuración verificada en lectura, pero la "
                    "durabilidad del directorio no está confirmada. "
                    "Verifica tras reiniciar."
                ),
            )
        # Verificación falló tras replace -> indeterminado.
        raise ConfigUncertainError(
            "No se pudo verificar la configuración escrita."
        )
    except (ConfigWriteError, SymlinkRefusedError):
        raise
    except OSError as exc:
        try:
            tmp_path.unlink()
        except OSError:
            pass
        raise ConfigWriteError(
            "No se pudo escribir la configuración."
        ) from exc


def save_config(config: dict[str, Any]) -> WriteResult:
    """Persistencia central con L1+L3+L4.

    Compatibilidad: los llamantes que ignoran el retorno siguen funcionando;
    el contrato de errores cambia (antes ``except OSError: pass``): ahora
    propaga ``ConfigWriteError`` / ``ConfigUncertainError`` /
    ``ConfigLockTimeout`` / ``SymlinkRefusedError``.

    B-2: ``ensure_directories()`` corre fuera del lock a propósito (no
    adquiere ni necesita ``config_lock``; orden de locks inalterado). La
    carrera entre dos creadores concurrentes del directorio es benigna:
    ``mkdir(parents=True, exist_ok=True)`` + ``chmod`` best-effort; la
    exclusión real empieza en ``acquire_config_lock``.
    """
    if not isinstance(config, dict):
        raise ConfigWriteError("La configuración no es válida.")
    if getattr(_update_guard, "active", False):
        raise ConfigWriteError(
            "save_config() no puede invocarse desde un mutador "
            "de update_config()."
        )
    ensure_directories()
    snapshot = copy.deepcopy(config)
    _strip_legacy_secret(snapshot)
    with acquire_config_lock(CONFIG_FILE, blocking=True, timeout_s=5.0):
        return _atomic_write_config(CONFIG_FILE, snapshot)


# Guarda anti-reentrancia de mutadores (hilo-local).
_update_guard = threading.local()


def update_config(
    mutator: Callable[[dict[str, Any]], None],
) -> tuple[dict[str, Any], WriteResult]:
    """Read-modify-write bajo lock. ``config, res = update_config(mut)``.

    Mutador estrictamente local: recibe solo el dict recién leído, lo muta
    en memoria, sin E/S, sin vault/store/red/Qt/locks/workers, sin retener
    referencias, sin recursión. Si lanza, no se escribe.

    B-2: como en ``save_config``, ``ensure_directories()`` no aplica aquí
    (la creación del directorio vive en ``_atomic_write_config`` bajo lock
    con ``exist_ok=True``; la carrera entre creadores es benigna).
    """
    if getattr(_update_guard, "active", False):
        raise ConfigWriteError(
            "Actualización de configuración reentrante no permitida."
        )
    with acquire_config_lock(CONFIG_FILE, blocking=True, timeout_s=5.0):
        try:
            with CONFIG_FILE.open("rb") as handle:
                raw = handle.read(MAX_CONFIG_BYTES + 1)
            if len(raw) > MAX_CONFIG_BYTES:
                raise ConfigMalformedError(
                    "La configuración supera el tamaño máximo (10 MiB)."
                )
        except FileNotFoundError:
            current = copy.deepcopy(DEFAULT_CONFIG)
        except ConfigMalformedError:
            raise
        except OSError as exc:
            raise ConfigReadError(
                "No se pudo leer la configuración."
            ) from exc
        else:
            try:
                data = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
                raise ConfigMalformedError(
                    "La configuración no es un JSON válido."
                ) from exc
            if not isinstance(data, dict):
                raise ConfigMalformedError(
                    "La configuración raíz no es un objeto."
                )
            try:
                current = _deep_merge(DEFAULT_CONFIG, data)
            except (ValueError, RecursionError) as exc:
                raise ConfigMalformedError(
                    "La configuración es demasiado profunda."
                ) from exc
        _update_guard.active = True
        try:
            mutator(current)
        except ConfigError:
            raise
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            _logger.debug("core/config.py:<módulo> fallo ignorado: %r", exc)
            raise ConfigWriteError(
                "La actualización de configuración falló."
            ) from exc
        finally:
            _update_guard.active = False
        _strip_legacy_secret(current)
        result = _atomic_write_config(CONFIG_FILE, current)
        return copy.deepcopy(current), result


_KEEP: Any = object()


def update_media_preferences(
    movies_folder: Any = _KEEP,
    series_folder: Any = _KEEP,
    music_folder: Any = _KEEP,
    download_folders: Any = _KEEP,
    scan_on_startup: Any = _KEEP,
    autoplay_next: Any = _KEEP,
    mouse_led_off_in_fullscreen: Any = _KEEP,
    player_pip: Any = _KEEP,
    audio_output: Any = _KEEP,
    volume: Any = _KEEP,
    playback_rate: Any = _KEEP,
    music_repeat: Any = _KEEP,
    music_shuffle: Any = _KEEP,
    music_resume: Any = _KEEP,
    music_mini_player: Any = _KEEP,
    music_ambient: Any = _KEEP,
    video_resume: Any = _KEEP,
    autoplay_countdown_seconds: Any = _KEEP,
    skip_interval_seconds: Any = _KEEP,
    idle_inhibit_mode: Any = _KEEP,
    audio_language: Any = _KEEP,
    subtitle_preference: Any = _KEEP,
    finished_threshold_percent: Any = _KEEP,
) -> tuple[dict[str, Any], WriteResult]:
    """Conveniencia sobre update_config para Ocio (W4)."""

    def _mut(c: dict[str, Any]) -> None:
        media = c.get("media")
        if not isinstance(media, dict):
            media = {}
            c["media"] = media
        if movies_folder is not _KEEP:
            if not isinstance(movies_folder, str):
                raise ConfigWriteError("Carpeta de películas no válida.")
            media["movies_folder"] = movies_folder
        if series_folder is not _KEEP:
            if not isinstance(series_folder, str):
                raise ConfigWriteError("Carpeta de series no válida.")
            media["series_folder"] = series_folder
        if music_folder is not _KEEP:
            if not isinstance(music_folder, str):
                raise ConfigWriteError("Carpeta de música no válida.")
            media["music_folder"] = music_folder
        if download_folders is not _KEEP:
            media["download_folders"] = sanitize_download_folders(download_folders)
        if scan_on_startup is not _KEEP:
            if not isinstance(scan_on_startup, bool):
                raise ConfigWriteError("Opción scan_on_startup no válida.")
            media["scan_on_startup"] = scan_on_startup
        if autoplay_next is not _KEEP:
            if not isinstance(autoplay_next, bool):
                raise ConfigWriteError("Opción autoplay_next no válida.")
            media["autoplay_next"] = autoplay_next
        if mouse_led_off_in_fullscreen is not _KEEP:
            if not isinstance(mouse_led_off_in_fullscreen, bool):
                raise ConfigWriteError(
                    "Opción mouse_led_off_in_fullscreen no válida."
                )
            media["mouse_led_off_in_fullscreen"] = mouse_led_off_in_fullscreen
        if player_pip is not _KEEP:
            if not isinstance(player_pip, bool):
                raise ConfigWriteError("Opción player_pip no válida.")
            media["player_pip"] = player_pip
        if audio_output is not _KEEP:
            media["audio_output"] = sanitize_audio_output(audio_output)
        if volume is not _KEEP:
            if isinstance(volume, bool):
                raise ConfigWriteError("Volumen no válido.")
            try:
                vol = int(volume)
            except (TypeError, ValueError, OverflowError):
                raise ConfigWriteError("Volumen no válido.")
            media["volume"] = max(0, min(200, vol))
        if playback_rate is not _KEEP:
            media["playback_rate"] = sanitize_playback_rate(playback_rate)
        if music_repeat is not _KEEP:
            media["music_repeat"] = sanitize_music_repeat(music_repeat)
        if music_shuffle is not _KEEP:
            if not isinstance(music_shuffle, bool):
                raise ConfigWriteError("Opción music_shuffle no válida.")
            media["music_shuffle"] = music_shuffle
        if music_resume is not _KEEP:
            if not isinstance(music_resume, bool):
                raise ConfigWriteError("Opción music_resume no válida.")
            media["music_resume"] = music_resume
        if music_mini_player is not _KEEP:
            if not isinstance(music_mini_player, bool):
                raise ConfigWriteError("Opción music_mini_player no válida.")
            media["music_mini_player"] = music_mini_player
        if music_ambient is not _KEEP:
            if not isinstance(music_ambient, bool):
                raise ConfigWriteError("Opción music_ambient no válida.")
            media["music_ambient"] = music_ambient
        if video_resume is not _KEEP:
            if not isinstance(video_resume, bool):
                raise ConfigWriteError("Opción video_resume no válida.")
            media["video_resume"] = video_resume
        if autoplay_countdown_seconds is not _KEEP:
            media["autoplay_countdown_seconds"] = sanitize_autoplay_countdown(
                autoplay_countdown_seconds)
        if skip_interval_seconds is not _KEEP:
            media["skip_interval_seconds"] = sanitize_skip_interval(
                skip_interval_seconds)
        if idle_inhibit_mode is not _KEEP:
            media["idle_inhibit_mode"] = sanitize_idle_inhibit_mode(
                idle_inhibit_mode)
        if audio_language is not _KEEP:
            media["audio_language"] = sanitize_track_language(audio_language)
        if subtitle_preference is not _KEEP:
            media["subtitle_preference"] = sanitize_subtitle_preference(
                subtitle_preference)
        if finished_threshold_percent is not _KEEP:
            media["finished_threshold_percent"] = sanitize_finished_threshold(
                finished_threshold_percent)

    return update_config(_mut)


def sanitize_music_repeat(raw: Any) -> str:
    """Sanea ``media.music_repeat`` (cola musical de Ocio).

    Solo ``"off"``/``"all"``/``"one"``; cualquier otro valor (incluido
    ausente) -> ``"off"``. Nunca lanza.
    """
    try:
        value = str(raw or "off").strip().lower()
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        _logger.debug("core/config.py:sanitize_music_repeat fallo ignorado: %r", exc)
        return "off"
    return value if value in ("off", "all", "one") else "off"


def sanitize_music_shuffle(raw: Any) -> bool:
    """Sanea ``media.music_shuffle``. Ausente/no booleano -> ``False``."""
    try:
        if isinstance(raw, bool):
            return raw
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        _logger.debug("core/config.py:sanitize_music_shuffle fallo ignorado: %r", exc)
    return False


# Escala de velocidad de reproducción del reproductor integrado.
PLAYBACK_RATES = (0.5, 0.75, 1.0, 1.25, 1.5, 2.0)


def sanitize_playback_rate(raw: Any) -> float:
    """Sanea ``media/playback_rate``: valor más cercano de la escala.

    Ausente/no numérico -> ``1.0``. Nunca lanza.
    """
    try:
        value = float(raw)  # type: ignore[arg-type]
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        _logger.debug("core/config.py:sanitize_playback_rate fallo ignorado: %r", exc)
        return 1.0
    return min(PLAYBACK_RATES, key=lambda r: abs(r - value))


def sanitize_music_resume(raw: Any) -> bool:
    """Sanea ``media.music_resume``.

    Por defecto ``False``: las canciones empiezan desde 0:00 (como en
    los reproductores de música habituales). Ausente/no booleano ->
    ``False``. Nunca lanza.
    """
    try:
        if isinstance(raw, bool):
            return raw
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        _logger.debug("core/config.py:sanitize_music_resume fallo ignorado: %r", exc)
    return False


def sanitize_music_mini_player(raw: Any) -> bool:
    """Sanea ``media.music_mini_player`` (mini-barra global).

    Ausente/no booleano -> ``True`` (visible por defecto). Nunca lanza.
    """
    try:
        if isinstance(raw, bool):
            return raw
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        _logger.debug("core/config.py:sanitize_music_mini_player fallo ignorado: %r", exc)
    return True


def sanitize_music_ambient(raw: Any) -> bool:
    """Sanea ``media.music_ambient`` (tinte ambiental musical).

    Ausente/no booleano -> ``True`` (activado por defecto). Nunca lanza.
    """
    try:
        if isinstance(raw, bool):
            return raw
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        _logger.debug("core/config.py:sanitize_music_ambient fallo ignorado: %r", exc)
    return True


def sanitize_autoplay_next(raw: Any) -> bool:
    """Sanea ``media.autoplay_next`` (Fase 4).

    Ausente o no booleano -> ``True`` (ON por defecto, migración de
    configs antiguos). Nunca lanza.
    """
    try:
        if isinstance(raw, bool):
            return raw
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        _logger.debug("core/config.py:sanitize_autoplay_next fallo ignorado: %r", exc)
    return True


def sanitize_player_pip(raw: Any) -> bool:
    """Sanea ``media.player_pip`` (miniatura al minimizar/ocultar).

    Ausente o no booleano -> ``True`` (ON por defecto, migración de
    configs antiguos). Nunca lanza.
    """
    try:
        if isinstance(raw, bool):
            return raw
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        _logger.debug("core/config.py:sanitize_player_pip fallo ignorado: %r", exc)
    return True


def sanitize_mouse_led_off_in_fullscreen(raw: Any) -> bool:
    """Sanea ``media.mouse_led_off_in_fullscreen``.

    Ausente o no booleano -> ``True`` (apagar el LED en FS, comportamiento
    histórico; migración de configs antiguos). Nunca lanza.
    """
    try:
        if isinstance(raw, bool):
            return raw
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        _logger.debug(
            "core/config.py:sanitize_mouse_led_off_in_fullscreen fallo ignorado: %r",
            exc,
        )
    return True


def sanitize_task_history_limit(raw: Any) -> int:
    """Sanea ``task_history_limit`` (podas de ``TaskManager``).

    Booleano/ausente/no numérico -> 500 (default histórico). Numérico
    fuera de rango se limita a [50, 5000] (mismos límites que el spin
    de Ajustes). Nunca lanza: lo consumen los CLI de bin/ sin Qt.
    """
    if isinstance(raw, bool):
        return TASK_HISTORY_LIMIT_DEFAULT
    try:
        value = int(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError, OverflowError):
        return TASK_HISTORY_LIMIT_DEFAULT
    return max(TASK_HISTORY_LIMIT_MIN, min(TASK_HISTORY_LIMIT_MAX, value))


#: Valor que sigue la salida predeterminada del sistema.
AUDIO_OUTPUT_DEFAULT = "default"


def sanitize_audio_output(raw: Any) -> str:
    """Sanea ``media.audio_output`` (salida de audio del reproductor).

    ``""``/ausente/no texto -> ``"default"`` (sigue al sistema).
    Cualquier otro texto se conserva como id de dispositivo. Nunca lanza.
    """
    try:
        if isinstance(raw, str) and raw.strip():
            return raw.strip()
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        _logger.debug("core/config.py:sanitize_audio_output fallo ignorado: %r", exc)
    return AUDIO_OUTPUT_DEFAULT


def sanitize_player_volume(raw: Any) -> int:
    """Sanea ``media.volume`` (volumen del reproductor, 0-200).

    Ausente/no numérico/booleano -> 70 (valor histórico del slider).
    Fuera de rango se limita a [0, 200]: por encima de 100 es
    amplificación por stream (solo Linux/PipeWire, ver
    ``core.stream_gain``); Qt recorta siempre su volumen a 1.0.
    Nunca lanza.
    """
    if isinstance(raw, bool):
        return 70
    try:
        value = int(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError, OverflowError):
        return 70
    return max(0, min(200, value))


def sanitize_video_resume(raw: Any) -> bool:
    """Sanea ``media.video_resume``. Ausente/no booleano -> ``True``."""
    try:
        if isinstance(raw, bool):
            return raw
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        _logger.debug("core/config.py:sanitize_video_resume fallo ignorado: %r", exc)
    return True


def sanitize_autoplay_countdown(raw: Any) -> int:
    """Sanea ``media.autoplay_countdown_seconds`` (0-30; 0 = inmediato).

    Ausente/no numérico/booleano -> 8 (histórico). Nunca lanza.
    """
    if isinstance(raw, bool):
        return 8
    try:
        value = int(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError, OverflowError):
        return 8
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        _logger.debug(
            "core/config.py:sanitize_autoplay_countdown fallo ignorado: %r", exc)
        return 8
    return max(0, min(30, value))


def sanitize_skip_interval(raw: Any) -> int:
    """Sanea ``media.skip_interval_seconds``: solo 5/10/20/30/60 (s).

    Cualquier otro valor (incluido ausente/no numérico) -> 20 (histórico).
    Nunca lanza.
    """
    if isinstance(raw, bool):
        return 20
    try:
        value = int(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError, OverflowError):
        return 20
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        _logger.debug("core/config.py:sanitize_skip_interval fallo ignorado: %r", exc)
        return 20
    return value if value in (5, 10, 20, 30, 60) else 20


def sanitize_finished_threshold(raw: Any) -> int:
    """Sanea ``media.finished_threshold_percent`` (80-100).

    Ausente/no numérico/booleano -> 95 (histórico). Nunca lanza.
    """
    if isinstance(raw, bool):
        return 95
    try:
        value = int(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError, OverflowError):
        return 95
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback + log
        _logger.debug(
            "core/config.py:sanitize_finished_threshold fallo ignorado: %r", exc)
        return 95
    return max(80, min(100, value))


def sanitize_idle_inhibit_mode(raw: Any) -> str:
    """Sanea ``media.idle_inhibit_mode``.

    Solo ``"fullscreen"``/``"playing"``/``"never"``; cualquier otro valor
    (incluido ausente) -> ``"fullscreen"`` (histórico). Nunca lanza.
    """
    try:
        value = str(raw or "fullscreen").strip().lower()
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        _logger.debug(
            "core/config.py:sanitize_idle_inhibit_mode fallo ignorado: %r", exc)
        return "fullscreen"
    return value if value in ("fullscreen", "playing", "never") else "fullscreen"


#: Códigos de idioma admitidos para las pistas preferidas del reproductor.
TRACK_LANGUAGE_CODES = ("es", "en", "fr", "de", "it", "pt")


def sanitize_track_language(raw: Any) -> str:
    """Sanea ``media.audio_language``: ``""`` (auto) o un código válido.

    Acepta también ``"auto"`` como sinónimo de ``""``. Cualquier otro
    valor -> ``""``. Nunca lanza.
    """
    try:
        value = str(raw or "").strip().lower()
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        _logger.debug(
            "core/config.py:sanitize_track_language fallo ignorado: %r", exc)
        return ""
    if value in ("", "auto"):
        return ""
    return value if value in TRACK_LANGUAGE_CODES else ""


def sanitize_subtitle_preference(raw: Any) -> str:
    """Sanea ``media.subtitle_preference``: ``auto``/``off``/código idioma.

    Cualquier otro valor (incluido ausente) -> ``"auto"``. Nunca lanza.
    """
    try:
        value = str(raw or "auto").strip().lower()
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback + log
        _logger.debug(
            "core/config.py:sanitize_subtitle_preference fallo ignorado: %r", exc)
        return "auto"
    if value in ("auto", "off") or value in TRACK_LANGUAGE_CODES:
        return value
    return "auto"


def sanitize_download_folders(raw: Any) -> list[str]:
    """Sanea ``media.download_folders`` (fila Descargadas de Ocio).

    Acepta lista/tupla de rutas; descarta no-str y vacíos, expande ``~``,
    elimina duplicados conservando el orden. Nunca lanza: ante tipo
    inválido retorna ``[]``; un elemento inválido se omite.
    """
    if raw is None:
        return []
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, (list, tuple)):
        return []
    cleaned: list[str] = []
    seen: set[str] = set()
    for entry in raw:
        try:
            if not isinstance(entry, str):
                continue
            text = entry.strip()
            if not text:
                continue
            try:
                text = os.path.expanduser(text)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                _logger.debug("core/config.py:sanitize_download_folders fallo ignorado: %r", exc)
            if text in seen:
                continue
            seen.add(text)
            cleaned.append(text)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            _logger.debug("core/config.py:sanitize_download_folders fallo ignorado: %r", exc)
            continue
    return cleaned


def sanitize_vault_backup_settings(raw: Any) -> tuple[bool, int]:
    """Sanea la sección ``vault_backup`` con valores seguros."""
    enabled = BACKUP_DEFAULT_ENABLED
    count = BACKUP_DEFAULT_COUNT
    if isinstance(raw, dict):
        raw_enabled = raw.get("enabled", enabled)
        if isinstance(raw_enabled, bool):
            enabled = raw_enabled
        raw_count = raw.get("count", count)
        if isinstance(raw_count, bool):
            pass
        else:
            try:
                count = int(raw_count)
            except (TypeError, ValueError, OverflowError):
                count = BACKUP_DEFAULT_COUNT
    if count < BACKUP_MIN_COUNT or count > BACKUP_MAX_COUNT:
        count = BACKUP_DEFAULT_COUNT
    return enabled, count


def sanitize_vault_autolock_settings(raw: Any) -> tuple[bool, int]:
    """Sanea la sección ``vault_autolock`` con valores seguros (Fase 1, F3).

    Activado por defecto (10 min si falta la sección); el intervalo se
    limita a ``[AUTOLOCK_MIN_MINUTES, AUTOLOCK_MAX_MINUTES]``. Cualquier
    valor ausente o inválido cae al valor por defecto seguro.
    """
    enabled = AUTOLOCK_DEFAULT_ENABLED
    minutes = AUTOLOCK_DEFAULT_MINUTES
    if isinstance(raw, dict):
        raw_enabled = raw.get("enabled", enabled)
        if isinstance(raw_enabled, bool):
            enabled = raw_enabled
        raw_minutes = raw.get("minutes", minutes)
        if isinstance(raw_minutes, bool):
            pass
        else:
            try:
                minutes = int(raw_minutes)
            except (TypeError, ValueError, OverflowError):
                minutes = AUTOLOCK_DEFAULT_MINUTES
    if minutes < AUTOLOCK_MIN_MINUTES or minutes > AUTOLOCK_MAX_MINUTES:
        minutes = AUTOLOCK_DEFAULT_MINUTES
    return enabled, minutes


def sanitize_notifications_settings(raw: Any) -> tuple[bool, int]:
    """Sanea la sección ``notifications`` (``enabled``, ``expire_ms``).

    ``expire_ms`` se limita a ``[NOTIF_MIN_EXPIRE_MS, NOTIF_MAX_EXPIRE_MS]``.
    Ausentes o inválidos caen a los valores seguros por defecto.
    """
    enabled = NOTIF_DEFAULT_ENABLED
    expire_ms = NOTIF_DEFAULT_EXPIRE_MS
    if isinstance(raw, dict):
        raw_enabled = raw.get("enabled", enabled)
        if isinstance(raw_enabled, bool):
            enabled = raw_enabled
        raw_expire = raw.get("expire_ms", expire_ms)
        if not isinstance(raw_expire, bool):
            try:
                expire_ms = int(raw_expire)
            except (TypeError, ValueError, OverflowError):
                expire_ms = NOTIF_DEFAULT_EXPIRE_MS
    if expire_ms < NOTIF_MIN_EXPIRE_MS or expire_ms > NOTIF_MAX_EXPIRE_MS:
        expire_ms = NOTIF_DEFAULT_EXPIRE_MS
    return enabled, expire_ms


def sanitize_headset_low_setting(raw: Any) -> bool:
    """Sanea el interruptor propio de batería baja (`headset_low_enabled`).

    Ausente o no booleano -> ``True`` (activo por defecto, migración de
    configs antiguos). Nunca lanza.
    """
    if isinstance(raw, dict):
        value = raw.get("headset_low_enabled", NOTIF_HEADSET_LOW_DEFAULT_ENABLED)
        if isinstance(value, bool):
            return value
    return NOTIF_HEADSET_LOW_DEFAULT_ENABLED


def sanitize_update_check_settings(raw: Any) -> tuple[bool, int]:
    """Sanea la sección ``update_check`` (``auto_check_enabled``, horas).

    El intervalo se limita a
    ``[UPDATE_CHECK_MIN_INTERVAL_HOURS, UPDATE_CHECK_MAX_INTERVAL_HOURS]``.
    """
    auto = UPDATE_CHECK_DEFAULT_AUTO_ENABLED
    hours = UPDATE_CHECK_DEFAULT_INTERVAL_HOURS
    if isinstance(raw, dict):
        raw_auto = raw.get("auto_check_enabled", auto)
        if isinstance(raw_auto, bool):
            auto = raw_auto
        raw_hours = raw.get("check_interval_hours", hours)
        if not isinstance(raw_hours, bool):
            try:
                hours = int(raw_hours)
            except (TypeError, ValueError, OverflowError):
                hours = UPDATE_CHECK_DEFAULT_INTERVAL_HOURS
    if (
        hours < UPDATE_CHECK_MIN_INTERVAL_HOURS
        or hours > UPDATE_CHECK_MAX_INTERVAL_HOURS
    ):
        hours = UPDATE_CHECK_DEFAULT_INTERVAL_HOURS
    return auto, hours


def sanitize_ui_settings(raw: Any) -> tuple[str, str]:
    """Sanea la sección ``ui`` (Fase 4: tema + densidad).

    Solo ``dark`` / ``dark-high-contrast`` y ``comfortable`` /
    ``compact``. Cualquier valor ausente o inválido cae al valor por
    defecto seguro. No existe tema claro en esta intervención.
    """
    theme = UI_DEFAULT_THEME
    density = UI_DEFAULT_DENSITY
    if isinstance(raw, dict):
        raw_theme = raw.get("theme", theme)
        if isinstance(raw_theme, str) and raw_theme in UI_THEMES:
            theme = raw_theme
        raw_density = raw.get("density", density)
        if isinstance(raw_density, str) and raw_density in UI_DENSITIES:
            density = raw_density
    return theme, density


def sanitize_weather_settings(
    raw: Any,
) -> tuple[bool, str, float | None, float | None, int, bool, bool, bool, bool]:
    """Sanea la sección ``weather`` (Meteorología Open-Meteo, sin API key).

    Retorna ``(enabled, place_name, latitude, longitude, minutes,
    update_on_open, show_precip, show_humidity, show_wind)``.
    ``enabled`` exige coordenadas válidas (si no, cae a ``False``: sin
    ubicación no hay consultas de red). El intervalo se limita a
    ``[WEATHER_MIN_MINUTES, WEATHER_MAX_MINUTES]`` y es coherente con el
    TTL de ``WeatherCache`` (``minutes * 60``). Los flags ``update_on_open``
    y ``show_*`` son booleanos independientes (la tarjeta siempre está
    visible; solo controlan consultas y presentación). Nunca lanza.
    """
    enabled = WEATHER_DEFAULT_ENABLED
    place = ""
    latitude: float | None = None
    longitude: float | None = None
    minutes = WEATHER_DEFAULT_MINUTES
    update_on_open = WEATHER_DEFAULT_UPDATE_ON_OPEN
    show_precip = WEATHER_DEFAULT_SHOW_PRECIP
    show_humidity = WEATHER_DEFAULT_SHOW_HUMIDITY
    show_wind = WEATHER_DEFAULT_SHOW_WIND
    if isinstance(raw, dict):
        raw_enabled = raw.get("enabled", enabled)
        if isinstance(raw_enabled, bool):
            enabled = raw_enabled
        for key, default in (
            ("update_on_open", update_on_open),
            ("show_precip", show_precip),
            ("show_humidity", show_humidity),
            ("show_wind", show_wind),
        ):
            value = raw.get(key, default)
            if isinstance(value, bool):
                if key == "update_on_open":
                    update_on_open = value
                elif key == "show_precip":
                    show_precip = value
                elif key == "show_humidity":
                    show_humidity = value
                else:
                    show_wind = value
        raw_place = raw.get("place_name", place)
        if isinstance(raw_place, str):
            place = raw_place.strip()[:120]
        try:
            # bool explícito no es coordenada (float(True) == 1.0).
            raw_latitude = raw.get("latitude")
            raw_longitude = raw.get("longitude")
            latitude = (
                float(raw_latitude)
                if isinstance(raw_latitude, (int, float))
                and not isinstance(raw_latitude, bool)
                else None
            )
            longitude = (
                float(raw_longitude)
                if isinstance(raw_longitude, (int, float))
                and not isinstance(raw_longitude, bool)
                else None
            )
        except (TypeError, ValueError):
            latitude, longitude = None, None
        raw_minutes = raw.get("refresh_minutes", minutes)
        if not isinstance(raw_minutes, bool):
            try:
                minutes = int(raw_minutes)
            except (TypeError, ValueError, OverflowError):
                minutes = WEATHER_DEFAULT_MINUTES
    try:
        import math as _math

        valid_coords = (
            latitude is not None
            and longitude is not None
            and not _math.isnan(latitude)
            and not _math.isnan(longitude)
            and not _math.isinf(latitude)
            and not _math.isinf(longitude)
            and -90.0 <= latitude <= 90.0
            and -180.0 <= longitude <= 180.0
        )
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        _logger.debug("core/config.py:<módulo> fallo ignorado: %r", exc)
        valid_coords = False
    if not valid_coords:
        latitude, longitude = None, None
        enabled = False
    if minutes < WEATHER_MIN_MINUTES or minutes > WEATHER_MAX_MINUTES:
        minutes = WEATHER_DEFAULT_MINUTES
    return (
        enabled,
        place,
        latitude,
        longitude,
        minutes,
        update_on_open,
        show_precip,
        show_humidity,
        show_wind,
    )


def sanitize_network_settings(raw: Any) -> tuple[bool, str, int]:
    """Sanea la sección ``network`` (Fase C: latencia TCP opt-in).

    Retorna ``(ping_enabled, ping_host, ping_port)``. Desactivado por
    defecto y sin host por defecto: valores ausentes o inválidos caen
    a desactivado (migración segura: los config viejos no consultan
    nada). Host con espacios/caracteres de control o > 253 chars se
    descarta (y desactiva); puerto fuera de 1-65535 cae al 443. Nunca
    lanza.
    """
    enabled = NETWORK_PING_DEFAULT_ENABLED
    host = NETWORK_PING_DEFAULT_HOST
    port = NETWORK_PING_DEFAULT_PORT
    if isinstance(raw, dict):
        raw_enabled = raw.get("ping_enabled", enabled)
        if isinstance(raw_enabled, bool):
            enabled = raw_enabled
        raw_host = raw.get("ping_host", host)
        if isinstance(raw_host, str):
            cleaned = raw_host.strip()
            if (
                cleaned
                and len(cleaned) <= NETWORK_PING_MAX_HOST_LEN
                and all(ord(ch) >= 32 and not ch.isspace() for ch in cleaned)
            ):
                host = cleaned
        raw_port = raw.get("ping_port", port)
        if not isinstance(raw_port, bool):
            try:
                number = int(raw_port)
            except (TypeError, ValueError, OverflowError):
                number = NETWORK_PING_DEFAULT_PORT
            if NETWORK_PING_MIN_PORT <= number <= NETWORK_PING_MAX_PORT:
                port = number
    if not host:
        enabled = False
    return enabled, host, port
