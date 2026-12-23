"""Local cache of OpenCode session metadata (Fase 1).

Stores a versioned snapshot in an independent file inside DevHub's data
directory (never inside ``tasks.json`` and never touching the vault).
Supports incremental sync keyed by the original session id, atomic
writes under ``file_lock`` with 0600 permissions, and safe recovery
from corrupt cache files (backup + start empty, previous data is only
replaced after a successful write).

Only metadata/aggregates are cached: no transcripts, prompts, secrets
or credentials.
"""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from core.config import DATA_DIR
from core.filelock import fdopen_owning, file_lock
from core.platform_utils import is_windows

CACHE_VERSION = 1
CACHE_FILENAME = "opencode_sessions.json"
# Tope de lectura de la caché (sesiones agregadas: generoso pero finito).
MAX_CACHE_BYTES = 64 * 1024 * 1024

_LOCAL_LOCKS: dict[str, threading.Lock] = {}
_LOCAL_LOCKS_GUARD = threading.Lock()


def _local_lock(path: Path) -> threading.Lock:
    key = str(path.resolve())
    with _LOCAL_LOCKS_GUARD:
        lock = _LOCAL_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _LOCAL_LOCKS[key] = lock
        return lock


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class OpencodeCacheError(Exception):
    """Base class for cache errors."""


class OpencodeCache:
    """Versioned local cache of OpenCode session metadata."""

    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(path) if path is not None else Path(DATA_DIR) / \
            CACHE_FILENAME
        self.lock_path = self.path.with_name(self.path.stem + ".lock")
        self._thread_lock = _local_lock(self.path)

    # ------------------------------------------------------------------
    # Locking and low level IO
    # ------------------------------------------------------------------
    @contextlib.contextmanager
    def _locked(self):  # type: ignore[no-untyped-def]
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if not is_windows():
            try:
                self.path.parent.chmod(0o700)
            except OSError:
                pass
        with self._thread_lock:
            with file_lock(self.lock_path):
                yield

    @staticmethod
    def _empty_document() -> dict[str, Any]:
        return {"version": CACHE_VERSION, "synced_at": None,
                "sessions": {}}

    def _backup_corrupt_unlocked(self) -> Path:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        backup = self.path.with_name(f"{self.path.name}.corrupt-{stamp}")
        try:
            os.replace(self.path, backup)
            if not is_windows():
                try:
                    backup.chmod(0o600)
                except OSError:
                    pass
            return backup
        except OSError as exc:
            raise OpencodeCacheError(
                f"No se pudo respaldar la caché: {exc}") from exc

    def _read_unlocked(self, repair: bool = False) -> dict[str, Any]:
        if not self.path.exists():
            return self._empty_document()
        try:
            with self.path.open("rb") as handle:
                raw_bytes = handle.read(MAX_CACHE_BYTES + 1)
        except OSError as exc:
            raise OpencodeCacheError(
                f"No se pudo leer la caché: {exc}") from exc
        if len(raw_bytes) > MAX_CACHE_BYTES:
            if repair:
                self._backup_corrupt_unlocked()
                return self._empty_document()
            raise OpencodeCacheError("La caché supera el tamaño máximo esperado.")
        try:
            raw = raw_bytes.decode("utf-8")
        except UnicodeDecodeError as exc:
            if repair:
                self._backup_corrupt_unlocked()
                return self._empty_document()
            raise OpencodeCacheError(
                f"Caché no es UTF-8 válido: {exc}") from exc
        if not raw.strip():
            return self._empty_document()
        try:
            document = json.loads(raw)
        except json.JSONDecodeError as exc:
            if repair:
                self._backup_corrupt_unlocked()
                return self._empty_document()
            raise OpencodeCacheError(
                f"Caché OpenCode no es JSON válido: {exc}") from exc
        if not isinstance(document, dict) or not isinstance(
                document.get("sessions"), dict):
            if repair:
                self._backup_corrupt_unlocked()
                return self._empty_document()
            raise OpencodeCacheError(
                "Caché OpenCode sin el formato esperado.")
        sessions: dict[str, dict[str, Any]] = {}
        for key, item in document["sessions"].items():
            if isinstance(item, dict) and item.get("id"):
                sessions[str(item["id"])] = dict(item)
            elif isinstance(item, dict) and key:
                record = dict(item)
                record.setdefault("id", str(key))
                sessions[str(key)] = record
        return {
            "version": CACHE_VERSION,
            "synced_at": document.get("synced_at"),
            "sessions": sessions,
        }

    def _write_unlocked(self, sessions: dict[str, dict[str, Any]],
                        synced_at: str | None) -> None:
        payload = json.dumps(
            {"version": CACHE_VERSION,
             "synced_at": synced_at or _now_iso(),
             "sessions": sessions},
            indent=2,
            ensure_ascii=False,
        ) + "\n"
        descriptor, temporary = tempfile.mkstemp(
            prefix=f".{self.path.name}.",
            suffix=".tmp",
            dir=str(self.path.parent),
        )
        try:
            with fdopen_owning(descriptor, "w", encoding="utf-8") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            if not is_windows():
                try:
                    os.chmod(temporary, 0o600)
                except OSError:
                    pass
            os.replace(temporary, self.path)
            if not is_windows():
                try:
                    self.path.chmod(0o600)
                except OSError:
                    pass
        finally:
            try:
                if os.path.exists(temporary):
                    os.unlink(temporary)
            except OSError:
                pass

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def load(self) -> dict[str, dict[str, Any]]:
        """Load cached sessions (raises on corrupt data, no repair)."""
        if not self.path.exists():
            return {}
        with self._locked():
            return self._read_unlocked(repair=False)["sessions"]

    def load_safe(self) -> tuple[dict[str, dict[str, Any]], str | None]:
        """Load cached sessions; repairs corrupt files, error as text.

        Missing cache is not an error and creates no files or locks.
        """
        if not self.path.exists():
            return {}, None
        try:
            with self._locked():
                document = self._read_unlocked(repair=True)
                return dict(document["sessions"]), None
        except OpencodeCacheError as exc:
            return {}, str(exc)

    def synced_at(self) -> str | None:
        """Return the last successful sync timestamp, if any."""
        if not self.path.exists():
            return None
        try:
            with self._locked():
                document = self._read_unlocked(repair=False)
                value = document.get("synced_at")
                return str(value) if value else None
        except OpencodeCacheError:
            return None

    def replace(self, sessions: list[dict[str, Any]]) -> tuple[int, str]:
        """Replace the whole cache with ``sessions`` (dedup by id)."""
        merged: dict[str, dict[str, Any]] = {}
        for item in sessions:
            if isinstance(item, dict) and item.get("id"):
                merged[str(item["id"])] = dict(item)
        synced = _now_iso()
        with self._locked():
            self._write_unlocked(merged, synced)
        return len(merged), synced

    def merge(self, sessions: list[dict[str, Any]]) -> tuple[int, int, str]:
        """Incrementally merge ``sessions`` into the cache.

        Returns ``(added, updated, synced_at)``. An entry counts as
        updated when its ``updated_at`` differs from the cached one
        (or when the cached entry lacks it). Corrupt cache files are
        backed up and treated as empty, never propagating the error.
        """
        incoming: dict[str, dict[str, Any]] = {}
        for item in sessions:
            if isinstance(item, dict) and item.get("id"):
                incoming[str(item["id"])] = dict(item)
        with self._locked():
            document = self._read_unlocked(repair=True)
            cached = document["sessions"]
            added = 0
            updated = 0
            for key, record in incoming.items():
                previous = cached.get(key)
                if previous is None:
                    cached[key] = record
                    added += 1
                    continue
                if record.get("updated_at") != previous.get("updated_at") \
                        or record != previous:
                    cached[key] = record
                    updated += 1
            synced = _now_iso()
            self._write_unlocked(cached, synced)
            return added, updated, synced

    def sync_from_source(self, sessions: list[dict[str, Any]],
                           prune_missing: bool = False) -> dict[str, Any]:
        """Merge fresh ``sessions`` and report the sync outcome.

        With ``prune_missing=False`` (default) cached records never
        disappear: only additions/updates are applied. With
        ``prune_missing=True`` — which callers must only pass when the
        source proved a complete inventory — cached ids absent from
        ``sessions`` are removed as deleted upstream. An empty
        ``sessions`` list is therefore only destructive together with a
        proven-complete (valid empty) inventory; otherwise everything is
        kept. Atomic write, permissions and corrupt-cache recovery are
        preserved in both paths.
        """
        incoming: dict[str, dict[str, Any]] = {}
        for item in sessions:
            if isinstance(item, dict) and item.get("id"):
                incoming[str(item["id"])] = dict(item)
        with self._locked():
            document = self._read_unlocked(repair=True)
            cached = document["sessions"]
            added = 0
            updated = 0
            removed = 0
            if prune_missing:
                for key in list(cached):
                    if key not in incoming:
                        del cached[key]
                        removed += 1
            for key, record in incoming.items():
                previous = cached.get(key)
                if previous is None:
                    cached[key] = record
                    added += 1
                    continue
                if record.get("updated_at") != previous.get("updated_at") \
                        or record != previous:
                    cached[key] = record
                    updated += 1
            synced = _now_iso()
            self._write_unlocked(cached, synced)
            return {"added": added, "updated": updated, "removed": removed,
                    "total": len(cached), "synced_at": synced}

    def clear(self) -> int:
        """Remove every cached session. Returns the removed count."""
        with self._locked():
            document = self._read_unlocked(repair=True)
            removed = len(document["sessions"])
            self._write_unlocked({}, _now_iso())
            return removed
