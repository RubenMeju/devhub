"""Storage inspection and safe maintenance helpers (Fase 4).

Pure Python: no Qt, no network, no threads. All paths are explicit
parameters so tests run on synthetic directories and never touch the
real user data.

Safety rules (hard requirements):

- ``*.corrupt-*`` files are *recovery* files: they can be listed and
  reported, but no cleaning helper here ever deletes them.
- The vault (``vault.enc``), history, tasks and other persistent data
  are never deleted by any helper in this module.
- Regenerable caches (TMDB cache file) and orphan posters are only
  removed through the explicit ``clean_*`` helpers, which delete
  *solely* the listed files, strictly inside their own directory, and
  refuse anything else.
"""

from __future__ import annotations

import logging

import json
import os
from pathlib import Path
from typing import Any, Iterable

#: (key, label, base, filename). ``base`` selects config vs data dir.
STORAGE_FILES: tuple[tuple[str, str, str, str], ...] = (
    ("config", "Configuración", "config", "config.json"),
    ("tasks", "Tareas", "data", "tasks.json"),
    ("history", "Historial multimedia", "data", "media_history.json"),
    ("tmdb_cache", "Caché TMDB", "data", "media_tmdb_cache.json"),
)

logger = logging.getLogger(__name__)
POSTERS_DIRNAME = "media_posters"
BACKUPS_DIRNAME = "vault_backups"
CORRUPT_GLOB = "*.corrupt-*"
POSTER_GLOB = "*.jpg"
MAX_WALK_FILES = 100_000


def format_bytes(num: int | None) -> str:
    """Human-readable size (``—`` when unknown)."""
    if num is None:
        return "—"
    try:
        size = int(num)
    except (TypeError, ValueError):
        return "—"
    if size < 0:
        return "—"
    units = ("B", "KB", "MB", "GB", "TB")
    value = float(size)
    for unit in units:
        if value < 1024 or unit == units[-1]:
            if unit == "B":
                return f"{int(value)} B"
            return f"{value:.1f} {unit}"
        value /= 1024.0
    return f"{int(value)} B"  # pragma: no cover - unreachable


def _dir_size(path: Path) -> tuple[int, bool]:
    """Return ``(bytes, truncated)`` for a directory (best-effort)."""
    total = 0
    seen = 0
    truncated = False
    visited: set[tuple[int, int]] = set()
    try:
        stack = [path]
        while stack:
            current = stack.pop()
            try:
                st = current.stat(follow_symlinks=False)
            except OSError:
                continue
            key = (st.st_dev, st.st_ino)
            if key in visited:
                continue
            visited.add(key)
            try:
                with os.scandir(current) as entries:
                    for entry in entries:
                        try:
                            if entry.is_symlink():
                                continue
                            if entry.is_dir(follow_symlinks=False):
                                stack.append(Path(entry.path))
                            else:
                                total += entry.stat(follow_symlinks=False).st_size
                                seen += 1
                                if seen >= MAX_WALK_FILES:
                                    return total, True
                        except OSError:
                            continue
            except OSError:
                continue
    except OSError:
        pass
    return total, truncated


def collect_storage_info(
    config_dir: Path | str | None = None,
    data_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Describe the storage used by DevHub (read-only).

    Returns ``{"entries": [...], "total_bytes": int|None,
    "corrupt_files": [...], "truncated": bool}``. Missing files are
    reported with ``exists=False`` (never invented). ``corrupt_files``
    are informational only — nothing here deletes them.
    """
    from core import config as _config

    if config_dir is None:
        try:
            config_dir = _config.get_config_dir()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/storage_info.py:<módulo> fallo ignorado: %r", exc)
            config_dir = None
    if data_dir is None:
        try:
            data_dir = _config.get_data_dir()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/storage_info.py:<módulo> fallo ignorado: %r", exc)
            data_dir = None
    entries: list[dict[str, Any]] = []
    total = 0
    total_known = True
    truncated = False
    for key, label, base, filename in STORAGE_FILES:
        root = config_dir if base == "config" else data_dir
        path = Path(root) / filename if root is not None else None
        size: int | None = None
        exists = False
        if path is not None:
            try:
                exists = path.is_file() and not path.is_symlink()
            except OSError:
                exists = False
            if exists:
                try:
                    size = path.stat().st_size
                except OSError:
                    size = None
                    exists = True
        entries.append(
            {
                "key": key,
                "label": label,
                "path": str(path) if path is not None else "",
                "bytes": size,
                "exists": exists,
                "is_dir": False,
            }
        )
        if size is None:
            total_known = False
        else:
            total += size
    for dirname, label, key in (
        (POSTERS_DIRNAME, "Pósters", "posters"),
        (BACKUPS_DIRNAME, "Copias de la bóveda", "backups"),
    ):
        path = Path(data_dir) / dirname if data_dir is not None else None
        size = None
        exists = False
        if path is not None:
            try:
                exists = path.is_dir() and not path.is_symlink()
            except OSError:
                exists = False
            if exists:
                size, walk_truncated = _dir_size(path)
                truncated = truncated or walk_truncated
        entries.append(
            {
                "key": key,
                "label": label,
                "path": str(path) if path is not None else "",
                "bytes": size,
                "exists": exists,
                "is_dir": True,
            }
        )
        if size is None:
            total_known = False
        else:
            total += size
    corrupt = list_corrupt_files(data_dir) if data_dir is not None else []
    return {
        "entries": entries,
        "total_bytes": total if total_known else None,
        "corrupt_files": corrupt,
        "truncated": truncated,
    }


def list_corrupt_files(data_dir: Path | str | None) -> list[str]:
    """Names of ``*.corrupt-*`` recovery files (informational only)."""
    if data_dir is None:
        return []
    try:
        root = Path(data_dir)
        if not root.is_dir():
            return []
        return sorted(
            p.name for p in root.glob(CORRUPT_GLOB)
            if p.is_file() and not p.is_symlink()
        )
    except OSError:
        return []


def read_tmdb_cache_keys(
    cache_file: Path | str | None = None,
) -> dict[str, Any]:
    """Return the TMDB cache mapping (``{}`` when missing/unreadable)."""
    if cache_file is None:
        try:
            from core.config import MEDIA_TMDB_CACHE_FILE

            cache_file = MEDIA_TMDB_CACHE_FILE
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/storage_info.py:<módulo> fallo ignorado: %r", exc)
            return {}
    try:
        data = json.loads(Path(cache_file).read_bytes().decode("utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def referenced_poster_names(
    history_records: Iterable[dict[str, Any]] | None = None,
    library_paths: Iterable[str] | None = None,
    tmdb_cache: dict[str, Any] | None = None,
) -> set[str]:
    """Poster file names that must be kept (never delete these).

    Combines: TMDB cache keys (item ids and ``show:`` keys resolved to
    their deterministic file names), stable ids of history paths and
    of current library paths. Anything unknown to the caller simply
    stays out of the referenced set (conservative: callers list those
    files for explicit confirmation instead of deleting blindly).
    """
    referenced: set[str] = set()
    cache = tmdb_cache if isinstance(tmdb_cache, dict) else {}
    for key in cache:
        if not isinstance(key, str) or not key:
            continue
        if key.startswith("show:"):
            try:
                from core.media_manager import show_poster_path

                referenced.add(show_poster_path(key[5:]).name)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("core/storage_info.py:<módulo> fallo ignorado: %r", exc)
                continue
        else:
            referenced.add(f"{key}.jpg")
    paths: list[str] = []
    for record in history_records or []:
        if isinstance(record, dict):
            path = record.get("path")
            if isinstance(path, str) and path:
                paths.append(path)
    for path in library_paths or []:
        if isinstance(path, str) and path:
            paths.append(path)
    if paths:
        try:
            from core.media_manager import _stable_id

            for raw in paths:
                try:
                    referenced.add(f"{_stable_id(Path(raw))}.jpg")
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("core/storage_info.py:<módulo> fallo ignorado: %r", exc)
                    continue
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/storage_info.py:<módulo> fallo ignorado: %r", exc)
    return referenced


def find_orphan_posters(
    poster_dir: Path | str | None = None,
    referenced: set[str] | None = None,
) -> list[Path]:
    """Poster files with no known reference (listed, never deleted here).

    Only ``*.jpg`` regular files directly inside ``poster_dir`` are
    considered. ``*.corrupt-*`` files are never reported as orphans
    (they are recovery files, excluded by requirement).
    """
    if poster_dir is None:
        try:
            from core.config import MEDIA_POSTERS_DIR

            poster_dir = MEDIA_POSTERS_DIR
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/storage_info.py:<módulo> fallo ignorado: %r", exc)
            return []
    keep = set(referenced or set())
    try:
        root = Path(poster_dir)
        if not root.is_dir():
            return []
        orphans = []
        for candidate in sorted(root.glob(POSTER_GLOB)):
            try:
                if not candidate.is_file() or candidate.is_symlink():
                    continue
            except OSError:
                continue
            if candidate.name in keep:
                continue
            orphans.append(candidate)
        return orphans
    except OSError:
        return []


def clean_tmdb_cache(
    cache_file: Path | str | None = None,
) -> dict[str, Any]:
    """Delete only the TMDB cache file (regenerable via poster fetch).

    Returns ``{"deleted": bool, "freed_bytes": int}``. Never touches
    anything else; missing file counts as ``deleted=False``.
    """
    if cache_file is None:
        try:
            from core.config import MEDIA_TMDB_CACHE_FILE

            cache_file = MEDIA_TMDB_CACHE_FILE
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/storage_info.py:<módulo> fallo ignorado: %r", exc)
            return {"deleted": False, "freed_bytes": 0}
    path = Path(cache_file)
    try:
        if not path.is_file() or path.is_symlink():
            return {"deleted": False, "freed_bytes": 0}
    except OSError:
        return {"deleted": False, "freed_bytes": 0}
    try:
        freed = path.stat().st_size
    except OSError:
        freed = 0
    try:
        path.unlink()
    except OSError:
        return {"deleted": False, "freed_bytes": 0}
    return {"deleted": True, "freed_bytes": freed}


def clean_poster_files(
    files: Iterable[Path | str],
    poster_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Delete exactly the listed poster files (explicit confirmation upstream).

    Every candidate must be a ``*.jpg`` regular file strictly inside
    ``poster_dir``; anything else (including ``*.corrupt-*``, the vault,
    history files or paths outside the posters dir) is refused and
    reported in ``refused``. Returns ``{"deleted": [...names],
    "freed_bytes": int, "refused": [...names]}``.
    """
    if poster_dir is None:
        try:
            from core.config import MEDIA_POSTERS_DIR

            poster_dir = MEDIA_POSTERS_DIR
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/storage_info.py:<módulo> fallo ignorado: %r", exc)
            return {"deleted": [], "freed_bytes": 0,
                    "refused": [str(f) for f in files]}
    try:
        root = Path(poster_dir).resolve()
    except OSError:
        return {"deleted": [], "freed_bytes": 0,
                "refused": [str(f) for f in files]}
    deleted: list[str] = []
    refused: list[str] = []
    freed = 0
    for raw in files:
        candidate = Path(raw)
        try:
            if not candidate.is_absolute():
                candidate = root / candidate.name
            resolved = candidate.resolve()
        except OSError:
            refused.append(str(raw))
            continue
        try:
            resolved.relative_to(root)
        except ValueError:
            refused.append(str(raw))
            continue
        if resolved.suffix.lower() != ".jpg":
            refused.append(resolved.name)
            continue
        if "*.corrupt-*" in resolved.name or ".corrupt-" in resolved.name:
            refused.append(resolved.name)
            continue
        try:
            if not resolved.is_file() or resolved.is_symlink():
                refused.append(resolved.name)
                continue
            freed += resolved.stat().st_size
            resolved.unlink()
            deleted.append(resolved.name)
        except OSError:
            refused.append(resolved.name)
    return {"deleted": deleted, "freed_bytes": freed, "refused": refused}
