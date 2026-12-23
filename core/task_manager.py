"""Persistent task registry shared by the GUI and the command line tools.

The registry is a small JSON document stored in the application data
directory.  Multiple processes (the GUI, ``devhub-notify`` and
``devhub-task``) may write to it concurrently, so every read-modify-write
cycle happens under a file lock and the final file is replaced atomically.
"""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
import threading
import time
import uuid

from core.filelock import fdopen_owning, file_lock
from core.platform_utils import is_windows
from collections.abc import Callable, Iterable
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from core.config import TASKS_FILE

STATUS_RUNNING = "running"
STATUS_SUCCESS = "success"
STATUS_ERROR = "error"
STATUS_CANCELLED = "cancelled"
STATUS_INFO = "info"

ALL_STATUSES = frozenset({
    STATUS_RUNNING,
    STATUS_SUCCESS,
    STATUS_ERROR,
    STATUS_CANCELLED,
    STATUS_INFO,
})
COMPLETED_STATUSES = ALL_STATUSES - {STATUS_RUNNING}
TASK_VERSION = 1
# Tope de lectura de tasks.json (mismo criterio que config.json): un
# registro de tareas legítimo ocupa KB; por encima se trata como
# corrupt/inválido en vez de cargarse entero en memoria.
MAX_TASKS_BYTES = 10 * 1024 * 1024


class TaskError(Exception):
    """Base class for task registry errors."""


class TaskFileError(TaskError):
    """Raised when ``tasks.json`` cannot be read or parsed."""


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


def now_iso() -> str:
    """Return the current UTC timestamp in ISO 8601 format."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def parse_timestamp(value: Any) -> datetime | None:
    """Parse an ISO timestamp, returning ``None`` when it is not valid."""
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def format_duration(start_value: Any, end_value: Any = None) -> str:
    """Human readable duration between two ISO timestamps."""
    start = parse_timestamp(start_value)
    if start is None:
        return ""
    end = parse_timestamp(end_value) if end_value else datetime.now(timezone.utc)
    if end is None:
        end = datetime.now(timezone.utc)
    seconds = max(0, int((end - start).total_seconds()))

    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        minutes, remainder = divmod(seconds, 60)
        return f"{minutes}m {remainder}s" if remainder else f"{minutes}m"
    hours, remainder = divmod(seconds, 3600)
    minutes = remainder // 60
    return f"{hours}h {minutes}m" if minutes else f"{hours}h"


def _as_text(value: Any, fallback: str = "") -> str:
    if value is None:
        return fallback
    return str(value)


def _as_optional_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _replace_with_retry(source: Path, destination: Path) -> None:
    """`os.replace` tolerante a bloqueos transitorios de Windows.

    Con lectores/AV con el destino abierto, el replace puede fallar con
    WinError 5 (PermissionError) aunque el llamante serialice escritores;
    se reintenta unas veces con pausa breve antes de propagar.
    """
    for attempt in range(10):
        try:
            os.replace(source, destination)
            return
        except PermissionError:
            if attempt == 9:
                raise
            time.sleep(0.05)


class TaskManager:
    """Read/write access to the shared task registry."""

    def __init__(
        self,
        path: Path | str | None = None,
        history_limit: int = 500,
    ):
        self.path = Path(path) if path is not None else Path(TASKS_FILE)
        self.lock_path = self.path.with_name(self.path.stem + ".lock")
        try:
            self.history_limit = max(1, int(history_limit))
        except (TypeError, ValueError):
            self.history_limit = 500
        self._thread_lock = _local_lock(self.path)

    # ------------------------------------------------------------------
    # Locking and low level IO
    # ------------------------------------------------------------------
    @contextlib.contextmanager
    def _locked(self):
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
        return {"version": TASK_VERSION, "updated_at": now_iso(), "tasks": []}

    def _backup_corrupt_unlocked(self) -> Path:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        backup = self.path.with_name(f"{self.path.name}.corrupt-{stamp}")
        try:
            _replace_with_retry(self.path, backup)
            if not is_windows():
                try:
                    backup.chmod(0o600)
                except OSError:
                    pass
            return backup
        except OSError as exc:
            raise TaskFileError(f"No se pudo respaldar tasks.json: {exc}") from exc

    def _read_unlocked(self, repair: bool = False) -> dict[str, Any]:
        if not self.path.exists():
            return self._empty_document()

        try:
            with self.path.open("rb") as handle:
                raw_bytes = handle.read(MAX_TASKS_BYTES + 1)
        except OSError as exc:
            raise TaskFileError(f"No se pudo leer tasks.json: {exc}") from exc

        if len(raw_bytes) > MAX_TASKS_BYTES:
            if repair:
                self._backup_corrupt_unlocked()
                return self._empty_document()
            raise TaskFileError("tasks.json supera el tamaño máximo esperado.")
        try:
            raw = raw_bytes.decode("utf-8")
        except UnicodeDecodeError as exc:
            if repair:
                self._backup_corrupt_unlocked()
                return self._empty_document()
            raise TaskFileError(f"tasks.json no es UTF-8 válido: {exc}") from exc

        if not raw.strip():
            return self._empty_document()

        try:
            document = json.loads(raw)
        except json.JSONDecodeError as exc:
            if repair:
                self._backup_corrupt_unlocked()
                return self._empty_document()
            raise TaskFileError(f"tasks.json no es un JSON válido: {exc}") from exc

        if not isinstance(document, dict) or not isinstance(document.get("tasks"), list):
            if repair:
                self._backup_corrupt_unlocked()
                return self._empty_document()
            raise TaskFileError("tasks.json no tiene el formato esperado.")

        tasks: list[dict[str, Any]] = []
        for item in document["tasks"]:
            if isinstance(item, dict):
                tasks.append(self._normalize_task(item))

        return {
            "version": _as_optional_int(document.get("version")) or TASK_VERSION,
            "updated_at": document.get("updated_at") or now_iso(),
            "tasks": tasks,
        }

    def _write_unlocked(self, document: dict[str, Any]) -> None:
        tasks = document.get("tasks")
        if not isinstance(tasks, list):
            tasks = []

        running = [task for task in tasks if task.get("status") == STATUS_RUNNING]
        completed = [task for task in tasks if task.get("status") != STATUS_RUNNING]
        completed.sort(
            key=lambda task: parse_timestamp(
                task.get("finished_at") or task.get("started_at")
            ) or datetime.min.replace(tzinfo=timezone.utc),
            reverse=True,
        )
        kept = running + completed[: self.history_limit]

        payload = json.dumps(
            {
                "version": TASK_VERSION,
                "updated_at": now_iso(),
                "tasks": kept,
            },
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
            _replace_with_retry(temporary, self.path)
            if not is_windows():
                try:
                    self.path.chmod(0o600)
                except OSError:
                    pass
            if not is_windows():
                try:
                    directory = os.open(str(self.path.parent), os.O_RDONLY)
                    try:
                        os.fsync(directory)
                    finally:
                        os.close(directory)
                except OSError:
                    pass
        finally:
            try:
                if os.path.exists(temporary):
                    os.unlink(temporary)
            except OSError:
                pass

    def _mutate(self, function: Callable[[list[dict[str, Any]]], Any]) -> Any:
        with self._locked():
            document = self._read_unlocked(repair=True)
            result = function(document["tasks"])
            self._write_unlocked(document)
            return result

    # ------------------------------------------------------------------
    # Normalisation
    # ------------------------------------------------------------------
    def _normalize_task(self, item: dict[str, Any]) -> dict[str, Any]:
        status = _as_text(item.get("status"), STATUS_INFO).strip()
        if status not in ALL_STATUSES:
            status = STATUS_INFO

        started_at = _as_text(item.get("started_at")).strip() or now_iso()
        finished_at = item.get("finished_at")
        if status == STATUS_RUNNING:
            finished_at = None
        elif not _as_text(finished_at).strip():
            finished_at = started_at

        seen = item.get("seen")
        if not isinstance(seen, bool):
            seen = status == STATUS_RUNNING

        return {
            "id": _as_text(item.get("id")).strip() or uuid.uuid4().hex,
            "project": _as_text(item.get("project")).strip()
            or "(sin proyecto)",
            "command": _as_text(item.get("command")),
            "cwd": _as_text(item.get("cwd")),
            "status": status,
            "started_at": started_at,
            "finished_at": _as_text(finished_at) if finished_at else None,
            "exit_code": _as_optional_int(item.get("exit_code")),
            "message": _as_text(item.get("message")) or None,
            "pid": _as_optional_int(item.get("pid")),
            "source": _as_text(item.get("source")).strip() or "external",
            "seen": seen,
            "notified": bool(item.get("notified")),
            "batch_id": _as_text(item.get("batch_id")).strip() or None,
            "session_id": _as_text(item.get("session_id")).strip() or None,
        }

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def file_signature(self) -> tuple[int, int, int] | None:
        """Return a cheap change signature for the registry file."""
        try:
            stat = self.path.stat()
        except OSError:
            return None
        return (stat.st_mtime_ns, stat.st_size, getattr(stat, "st_ino", 0))

    def load(self) -> list[dict[str, Any]]:
        """Load every task, raising :class:`TaskFileError` on bad data."""
        with self._locked():
            document = self._read_unlocked()
            return list(document["tasks"])

    def load_safe(self) -> tuple[list[dict[str, Any]], str | None]:
        """Load tasks without raising; the error is returned as text."""
        try:
            return self.load(), None
        except TaskFileError as exc:
            return [], str(exc)

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        for task in self.load():
            if task["id"] == task_id:
                return task
        return None

    def add_task(
        self,
        project: str,
        command: str = "",
        *,
        status: str = STATUS_RUNNING,
        message: str | None = None,
        cwd: str = "",
        pid: int | None = None,
        exit_code: int | None = None,
        source: str = "external",
        started_at: str | None = None,
        finished_at: str | None = None,
        seen: bool | None = None,
        notified: bool | None = None,
        batch_id: str | None = None,
        session_id: str | None = None,
    ) -> dict[str, Any]:
        """Append a new task and return the normalised record."""
        status = status if status in ALL_STATUSES else STATUS_INFO
        started = started_at or now_iso()
        finished = finished_at
        if status == STATUS_RUNNING:
            finished = None
        elif not finished:
            finished = now_iso()
        if seen is None:
            seen = status == STATUS_RUNNING
        if notified is None:
            notified = False

        record = self._normalize_task({
            "id": uuid.uuid4().hex,
            "project": project,
            "command": command,
            "cwd": cwd,
            "status": status,
            "started_at": started,
            "finished_at": finished,
            "exit_code": exit_code,
            "message": message,
            "pid": pid,
            "source": source,
            "seen": seen,
            "notified": notified,
            "batch_id": batch_id,
            "session_id": session_id,
        })

        def mutation(tasks: list[dict[str, Any]]) -> dict[str, Any]:
            tasks.insert(0, record)
            return dict(record)

        return self._mutate(mutation)

    def add_batch(
        self,
        tasks_data: list[dict[str, Any]],
        *,
        batch_id: str | None = None,
        session_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Create multiple tasks sharing a common ``batch_id``.

        When ``batch_id`` is not supplied a fresh identifier is generated.
        ``session_id`` is optional and lets callers group several batches
        under the same higher-level session.
        """
        if not tasks_data:
            return []

        resolved_batch = batch_id or uuid.uuid4().hex
        created: list[dict[str, Any]] = []

        def mutation(tasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
            created.clear()
            for entry in tasks_data:
                if not isinstance(entry, dict):
                    continue
                record = self._normalize_task({
                    "id": uuid.uuid4().hex,
                    "project": entry.get("project") or "(sin proyecto)",
                    "command": entry.get("command", ""),
                    "cwd": entry.get("cwd", ""),
                    "status": entry.get("status", STATUS_RUNNING),
                    "started_at": entry.get("started_at") or now_iso(),
                    "finished_at": entry.get("finished_at"),
                    "exit_code": entry.get("exit_code"),
                    "message": entry.get("message"),
                    "pid": entry.get("pid"),
                    "source": entry.get("source", "external"),
                    "seen": entry.get("seen", False),
                    "notified": entry.get("notified", False),
                    "batch_id": entry.get("batch_id") or resolved_batch,
                    "session_id": entry.get("session_id") or session_id,
                })
                if record["status"] == STATUS_RUNNING:
                    record["finished_at"] = None
                tasks.insert(0, record)
                created.append(dict(record))
            return created

        self._mutate(mutation)
        return created

    def tasks_by_batch(self, batch_id: str) -> list[dict[str, Any]]:
        """Return every task belonging to ``batch_id``."""
        return [
            task
            for task in self.load()
            if task.get("batch_id") == batch_id
        ]

    def batches(self) -> list[dict[str, Any]]:
        """Return a summary per batch present in the registry."""
        grouped: dict[str, list[dict[str, Any]]] = {}
        for task in self.load():
            key = task.get("batch_id")
            if not key:
                continue
            grouped.setdefault(key, []).append(task)

        summaries: list[dict[str, Any]] = []
        for batch_id, tasks in grouped.items():
            counts = Counter(str(task.get("status")) for task in tasks)
            summaries.append({
                "batch_id": batch_id,
                "session_id": next(
                    (
                        task.get("session_id")
                        for task in tasks
                        if task.get("session_id")
                    ),
                    None,
                ),
                "total": len(tasks),
                "running": counts.get(STATUS_RUNNING, 0),
                "success": counts.get(STATUS_SUCCESS, 0),
                "error": counts.get(STATUS_ERROR, 0),
                "cancelled": counts.get(STATUS_CANCELLED, 0),
                "info": counts.get(STATUS_INFO, 0),
                "project": next(
                    (
                        task.get("project")
                        for task in tasks
                        if task.get("project")
                    ),
                    "(sin proyecto)",
                ),
                "started_at": min(
                    (
                        parse_timestamp(task.get("started_at"))
                        for task in tasks
                        if parse_timestamp(task.get("started_at"))
                    ),
                    default=None,
                ),
                "finished_at": max(
                    (
                        parse_timestamp(task.get("finished_at"))
                        for task in tasks
                        if parse_timestamp(task.get("finished_at"))
                    ),
                    default=None,
                ),
            })
        summaries.sort(
            key=lambda item: item["started_at"] or datetime.min.replace(
                tzinfo=timezone.utc
            ),
            reverse=True,
        )
        return summaries

    def update_task(self, task_id: str, **fields: Any) -> dict[str, Any] | None:
        """Update the allowed fields of an existing task."""
        allowed = {
            "project",
            "command",
            "cwd",
            "status",
            "started_at",
            "finished_at",
            "exit_code",
            "message",
            "pid",
            "source",
            "seen",
            "notified",
            "batch_id",
            "session_id",
        }
        updates = {key: value for key, value in fields.items() if key in allowed}
        if not updates:
            return self.get_task(task_id)

        def mutation(tasks: list[dict[str, Any]]) -> dict[str, Any] | None:
            for task in tasks:
                if task["id"] != task_id:
                    continue
                task.update(updates)
                if task.get("status") == STATUS_RUNNING:
                    task["finished_at"] = None
                normalized = self._normalize_task(task)
                task.clear()
                task.update(normalized)
                return dict(task)
            return None

        return self._mutate(mutation)

    def finish_task(
        self,
        task_id: str,
        status: str,
        *,
        exit_code: int | None = None,
        message: str | None = None,
        finished_at: str | None = None,
        notified: bool | None = None,
        seen: bool | None = None,
    ) -> dict[str, Any] | None:
        """Mark a task as completed and return the updated record."""
        fields: dict[str, Any] = {
            "status": status,
            "finished_at": finished_at or now_iso(),
            "exit_code": exit_code,
            "message": message,
            "seen": False if seen is None else seen,
        }
        if notified is not None:
            fields["notified"] = notified
        return self.update_task(task_id, **fields)

    def mark_seen(self, task_ids: Iterable[str] | None = None) -> int:
        """Mark completed tasks as seen.  ``None`` means all of them."""
        selected = set(task_ids) if task_ids is not None else None

        def mutation(tasks: list[dict[str, Any]]) -> int:
            changed = 0
            for task in tasks:
                if task.get("status") == STATUS_RUNNING or task.get("seen"):
                    continue
                if selected is not None and task["id"] not in selected:
                    continue
                task["seen"] = True
                changed += 1
            return changed

        return self._mutate(mutation)

    def mark_notified(self, task_ids: Iterable[str]) -> int:
        """Mark tasks as already notified."""
        selected = set(task_ids)
        if not selected:
            return 0

        def mutation(tasks: list[dict[str, Any]]) -> int:
            changed = 0
            for task in tasks:
                if task["id"] in selected and not task.get("notified"):
                    task["notified"] = True
                    changed += 1
            return changed

        return self._mutate(mutation)

    def delete_task(self, task_id: str) -> bool:
        def mutation(tasks: list[dict[str, Any]]) -> bool:
            for index, task in enumerate(tasks):
                if task["id"] == task_id:
                    del tasks[index]
                    return True
            return False

        return self._mutate(mutation)

    def clear(self, include_running: bool = False) -> int:
        """Remove completed tasks (or every task when ``include_running``)."""

        def mutation(tasks: list[dict[str, Any]]) -> int:
            kept = (
                []
                if include_running
                else [task for task in tasks if task.get("status") == STATUS_RUNNING]
            )
            removed = len(tasks) - len(kept)
            tasks[:] = kept
            return removed

        return self._mutate(mutation)
