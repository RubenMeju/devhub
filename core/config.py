"""Application paths and persisted user configuration.

Keeping paths and defaults in one place makes it easy to add new settings
without scattering hard-coded values across the UI or the services.
"""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from typing import Any

APP_NAME = "devhub"

_HOME = Path.home()
DATA_DIR = Path(os.environ.get("XDG_DATA_HOME", _HOME / ".local" / "share")) / APP_NAME
CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME", _HOME / ".config")) / APP_NAME
CONFIG_FILE = CONFIG_DIR / "config.json"
VAULT_FILE = DATA_DIR / "vault.enc"
TASKS_FILE = DATA_DIR / "tasks.json"
MEDIA_HISTORY_FILE = DATA_DIR / "media_history.json"
MEDIA_POSTERS_DIR = DATA_DIR / "media_posters"
MEDIA_TMDB_CACHE_FILE = DATA_DIR / "media_tmdb_cache.json"

DEFAULT_CONFIG: dict[str, Any] = {
    "monitor_interval_ms": 1500,
    "task_poll_interval_ms": 1000,
    "task_history_limit": 500,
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
    """Create the application data/config directories with private permissions."""
    for directory in (DATA_DIR, CONFIG_DIR):
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            directory.chmod(0o700)
        except OSError:
            pass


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
