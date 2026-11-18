"""Application paths and persisted user configuration.

Keeping paths and defaults in one place makes it easy to add new settings
without scattering hard-coded values across the UI or the services.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from core import platform_utils as _platform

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

# Backups automáticos de la bóveda (Oleada 1): núcleo en vault_backup.py.
# Directorio fijo DATA_DIR/vault_backups/, sin ruta configurable.
BACKUP_DEFAULT_ENABLED = True
BACKUP_DEFAULT_COUNT = 5
BACKUP_MIN_COUNT = 1
BACKUP_MAX_COUNT = 20

DEFAULT_CONFIG: dict[str, Any] = {
    "vault_backup": {
        "enabled": BACKUP_DEFAULT_ENABLED,
        "count": BACKUP_DEFAULT_COUNT,
    },
    "monitor_interval_ms": 1500,
    "task_poll_interval_ms": 1000,
    "task_history_limit": 500,
    "close_to_tray": True,
    "tray_hint_shown": False,
    "start_on_boot": False,
    "notifications": {
        "enabled": True,
        "expire_ms": 8000,
    },
    "media": {
        "movies_folder": "",
        "series_folder": "",
        "scan_on_startup": True,
        "history_limit": 200,
        "tmdb_api_key": "",
        "download_posters": True,
    },
    "window": {
        "width": 950,
        "height": 680,
        "min_width": 850,
        "min_height": 600,
    },
}


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Return a new dict with ``override`` applied on top of ``base``."""
    result = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def ensure_directories() -> None:
    """Create dirs (private perms best-effort) + safe legacy migration.

    La migración solo actúa cuando las rutas legacy difieren de las
    actuales (Windows con restos de rutas antiguas). En Linux es no-op.
    Nunca mueve, sobrescribe ni elimina: ver core/migration.py.
    """
    try:
        from core.migration import run_legacy_migration_if_needed

        run_legacy_migration_if_needed(
            new_data_dir=get_data_dir(), new_config_dir=get_config_dir()
        )
    except Exception:
        pass
    for directory in (get_data_dir(), get_config_dir()):
        _platform.ensure_private_dir(directory)


def load_config() -> dict[str, Any]:
    """Load ``config.json`` merged over the built-in defaults.

    A missing, unreadable or malformed file never prevents the app from
    starting: the defaults are used instead.
    """
    config = copy.deepcopy(DEFAULT_CONFIG)
    try:
        raw = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return config
    except (OSError, json.JSONDecodeError):
        return config

    if isinstance(raw, dict):
        config = _deep_merge(config, raw)
    return config


def save_config(config: dict[str, Any]) -> None:
    """Best-effort persistence of the user configuration."""
    ensure_directories()
    try:
        CONFIG_FILE.write_text(
            json.dumps(config, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
    except OSError:
        pass


def sanitize_vault_backup_settings(raw: Any) -> tuple[bool, int]:
    """Sanea la sección ``vault_backup`` con valores seguros.

    Ausente o inválida → defaults (enabled=True, count=5). ``count`` se
    limita al rango 1–20; cero copias nunca es una configuración efectiva.
    No toca disco: solo valida el dict dado.
    """
    enabled = BACKUP_DEFAULT_ENABLED
    count = BACKUP_DEFAULT_COUNT
    if isinstance(raw, dict):
        raw_enabled = raw.get("enabled", enabled)
        if isinstance(raw_enabled, bool):
            enabled = raw_enabled
        raw_count = raw.get("count", count)
        # bool es subclase de int: excluirlo explícitamente.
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
