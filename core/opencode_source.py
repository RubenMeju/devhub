"""OpenCode activity source (Fase 1): read-only access to local activity.

Reads metadata (never transcripts, prompts or credentials) from:

1. The official CLI: ``opencode session list --format json``
   (same metadata shape in V2). Provides id, title, projectId,
   directory and timestamps, but no token/cost/model details.
2. The local SQLite database in strictly read-only mode, to complete
   the token breakdown (input/output/reasoning/cache_read/cache_write),
   estimated cost, model/provider and agent per session. Since
   OpenCode 2.x the live session table is ``session_v2`` (same columns
   as V1 ``session``); the V1 table is a frozen legacy copy left behind
   by the V1->V2 migration, so ``session_v2`` is read when present and
   ``session`` is only a fallback for pre-V2 databases. V2 tool parts
   live in ``session_part`` (tool names under ``$.name`` instead of
   ``$.tool``); legacy ``part`` rows are still counted when present.

Deliberately NOT used in this phase: ``opencode stats`` tabular output
(no ``--json`` in the installed version), network endpoints, quota APIs,
``auth.json`` (never read) and any transcript content.

Completeness limitation: pruning cached sessions that disappeared
requires a proven-complete inventory (``collect()`` sets
``complete_inventory`` only when row counts prove nothing was
truncated). Totals beyond ``_MAX_SESSIONS_INVENTORY`` rows, CLI windows
filled exactly to the limit, or any query failure conservatively
disable pruning and old records are kept.
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SOURCE_ID = "opencode"

COST_LABEL = "Coste estimado — no equivale a facturación real."

#: Columns we may read from the ``session`` table. The query is built
#: only with columns that actually exist (schema-tolerant).
_SESSION_OPTIONAL_COLUMNS = (
    "project_id",
    "parent_id",
    "directory",
    "title",
    "agent",
    "model",
    "cost",
    "tokens_input",
    "tokens_output",
    "tokens_reasoning",
    "tokens_cache_read",
    "tokens_cache_write",
    "time_created",
    "time_updated",
)

#: Closed allowlists for identifiers interpolated into SQL. Values are
#: always bound parameters ("?"); only these literal table/column/order
#: names may ever be interpolated. Enforced by ``_is_safe_select`` and
#: the table guard in ``_sqlite_column_names`` — never build SQL from
#: schema-derived strings without passing through these sets.
_SESSION_SELECTABLE_COLUMNS = frozenset({"id", *_SESSION_OPTIONAL_COLUMNS})
_SESSION_ORDER_COLUMNS = frozenset({"id", "time_updated"})
_SQLITE_TABLES = frozenset(
    {"session", "session_v2", "project", "part", "session_part", "todo"})

#: Session tables in preference order: V2 live table first, V1 legacy
#: fallback second. Both share the column names in
#: :data:`_SESSION_OPTIONAL_COLUMNS`.
_SESSION_TABLES = ("session_v2", "session")

#: Hard bounds so the (potentially huge) database is never scanned fully.
_MAX_SESSIONS_CLI = 500
_MAX_SESSIONS_SQLITE = 2000
_MAX_PROJECTS = 5000
#: Bound for the full-inventory read used to prove completeness before
#: pruning. Session rows are small metadata (id, title, token counters),
#: so this comfortably covers real-world usage while staying bounded.
#: Beyond this total, pruning is disabled (conservative: keep old data).
_MAX_SESSIONS_INVENTORY = 10000


class OpencodeError(Exception):
    """Base class for OpenCode source errors."""


class OpencodeNotFound(OpencodeError):
    """Raised when the ``opencode`` executable is not installed."""


class OpencodeSchemaError(OpencodeError):
    """Raised when the SQLite schema is not usable (missing table/columns)."""


#: Conventional CLI locations checked after ``PATH`` and ``OPENCODE_BIN``.
#: Documented for reuse in tests. ``~`` entries are expanded against the
#: current home at call time (never cached), so isolated test homes work.
CONVENTIONAL_CLI_PATHS: tuple[str, ...] = (
    "~/.opencode/bin/opencode",
    "~/.local/bin/opencode",
    "/usr/local/bin/opencode",
)

_CLI_DEGRADED_WARNING = (
    "CLI «opencode» no encontrado en el PATH de DevHub; "
    "mostrando sesiones de la base local."
)


def _is_valid_executable(candidate: Path) -> bool:
    """True when ``candidate`` is an existing executable file.

    Valid symlinks (whose target exists and is executable) are accepted;
    broken links and non-executable targets are rejected. Never raises.
    """
    try:
        if candidate.is_symlink():
            try:
                resolved = candidate.resolve(strict=True)
            except OSError:
                return False
            try:
                return resolved.is_file() and os.access(resolved, os.X_OK)
            except OSError:
                return False
        return candidate.is_file() and os.access(candidate, os.X_OK)
    except OSError:
        return False


def find_executable() -> Path | None:
    """Return the ``opencode`` executable path, or ``None`` if missing.

    Lookup order (strict): ``shutil.which("opencode")`` first, then the
    ``OPENCODE_BIN`` environment variable, then :data:`CONVENTIONAL_CLI_PATHS`.
    An invalid ``OPENCODE_BIN`` is silently ignored. Only regular files
    (or valid symlinks to one) with the executable bit are accepted.
    """
    found = shutil.which("opencode")
    if found:
        candidate = Path(found)
        if _is_valid_executable(candidate):
            return candidate
    env_override = os.environ.get("OPENCODE_BIN")
    if env_override and env_override.strip():
        env_candidate: Path | None = None
        try:
            env_candidate = Path(env_override.strip()).expanduser()
        except (TypeError, ValueError, RuntimeError):
            env_candidate = None
        if env_candidate is not None and _is_valid_executable(env_candidate):
            return env_candidate
    for raw in CONVENTIONAL_CLI_PATHS:
        try:
            candidate = Path(raw).expanduser()
        except (TypeError, ValueError, RuntimeError):
            continue
        if _is_valid_executable(candidate):
            return candidate
    return None


def is_available(executable: Path | str | None = None) -> bool:
    """Return True when OpenCode can be queried via its CLI."""
    if executable is None:
        return find_executable() is not None
    return Path(executable).exists()


def get_version(executable: Path | str | None = None,
                timeout: int = 15) -> str | None:
    """Return the OpenCode version string, or ``None`` when unknown."""
    exe = Path(executable) if executable else find_executable()
    if exe is None:
        return None
    try:
        completed = subprocess.run(  # noqa: S603 - exe resuelto por find_executable, argv fijo
            [str(exe), "--version"],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if completed.returncode != 0:
        return None
    return completed.stdout.strip() or None


def default_db_path() -> Path:
    """Return the conventional OpenCode database location (may not exist)."""
    base = os.environ.get("XDG_DATA_HOME") or str(
        Path.home() / ".local" / "share"
    )
    return Path(base) / "opencode" / "opencode.db"


def _cli_stdout(exe: Path, args: list[str], timeout: int) -> str | None:
    """Read-only CLI invocation returning stdout, or ``None`` on any
    failure (missing exe, non-zero exit, timeout). Never raises."""
    try:
        completed = subprocess.run(  # noqa: S603 - exe resuelto por find_executable, argv fijo
            [str(exe), *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if completed.returncode != 0:
        return None
    return completed.stdout or None


def resolve_db_path(executable: Path | str | None = None,
                    timeout: int = 15) -> Path | None:
    """Resolve the database path via the CLI (read-only queries).

    OpenCode V2 removed ``opencode db path``; ``opencode debug paths``
    prints ``db  /path/to/opencode.db`` lines instead. The V1 command is
    still tried as a fallback for older installs. Falls back to
    :func:`default_db_path`. Returns ``None`` when neither yields an
    existing file. Never creates files.
    """
    exe = Path(executable) if executable else find_executable()
    if exe is not None:
        out = _cli_stdout(exe, ["debug", "paths"], timeout)
        if out:
            for line in out.splitlines():
                parts = line.split(None, 1)
                if len(parts) == 2 and parts[0] == "db":
                    path = Path(parts[1].strip()).expanduser()
                    if path.is_file():
                        return path
                    break
        out = _cli_stdout(exe, ["db", "path"], timeout)
        if out:
            candidate = out.strip().splitlines()
            if candidate:
                path = Path(candidate[0].strip()).expanduser()
                if path.is_file():
                    return path
    fallback = default_db_path()
    return fallback if fallback.is_file() else None


# ----------------------------------------------------------------------
# CLI reading
# ----------------------------------------------------------------------

def _clamp_limit(value: Any, cap: int) -> int:
    """Clamp a requested row limit into ``[1, cap]`` (safe fallback)."""
    try:
        return max(1, min(int(value), cap))
    except (TypeError, ValueError):
        return cap


def list_sessions_cli(executable: Path | str | None = None,
                      limit: int = _MAX_SESSIONS_CLI,
                      timeout: int = 60) -> list[dict[str, Any]]:
    """List sessions via the official CLI (metadata only, no transcripts)."""
    exe = Path(executable) if executable else find_executable()
    if exe is None:
        raise OpencodeNotFound("Ejecutable «opencode» no encontrado.")
    count = _clamp_limit(limit, _MAX_SESSIONS_CLI)
    try:
        completed = subprocess.run(  # noqa: S603 - exe resuelto por find_executable, argv fijo
            [str(exe), "session", "list", "-n", str(count),
             "--format", "json"],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise OpencodeError(
            f"«opencode session list» agotó el tiempo de espera: {exc}"
        ) from exc
    except OSError as exc:
        raise OpencodeError(f"No se pudo ejecutar opencode: {exc}") from exc
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip()
        raise OpencodeError(
            "«opencode session list» falló"
            + (f": {detail}" if detail else ".")
        )
    try:
        data = json.loads(completed.stdout)
    except json.JSONDecodeError as exc:
        raise OpencodeError(
            f"La salida de «opencode session list» no es JSON: {exc}"
        ) from exc
    if not isinstance(data, list):
        raise OpencodeError(
            "Formato inesperado en «opencode session list» (no es una lista)."
        )
    return [item for item in data if isinstance(item, dict)]


# ----------------------------------------------------------------------
# Normalisation (pure, testable, no IO)
# ----------------------------------------------------------------------

def _as_text(value: Any) -> str:
    if value is None:
        return ""
    return str(value)


def _as_optional_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _as_optional_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _ms_to_iso(value: Any) -> str | None:
    """Convert epoch milliseconds to an ISO-8601 UTC string."""
    moment_ms = _as_optional_int(value)
    if moment_ms is None:
        return None
    try:
        moment = datetime.fromtimestamp(moment_ms / 1000, tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None
    return moment.isoformat(timespec="seconds")


def _parse_model(value: Any) -> tuple[str | None, str | None, str | None]:
    """Extract (model_id, provider_id, variant) from stored model JSON/text."""
    if value is None:
        return None, None, None
    if isinstance(value, dict):
        model_id = _as_text(value.get("id")).strip() or None
        provider = _as_text(value.get("providerID")).strip() or None
        variant = _as_text(value.get("variant")).strip() or None
        return model_id, provider, variant
    text = _as_text(value).strip()
    if not text:
        return None, None, None
    try:
        parsed = json.loads(text)
    except (json.JSONDecodeError, ValueError):
        return text, None, None
    if isinstance(parsed, dict):
        model_id = _as_text(parsed.get("id")).strip() or None
        provider = _as_text(parsed.get("providerID")).strip() or None
        variant = _as_text(parsed.get("variant")).strip() or None
        return model_id, provider, variant
    return text, None, None


def _project_short_name(directory: str) -> str:
    directory = directory.strip()
    if not directory:
        return "(sin proyecto)"
    name = Path(directory).name.strip()
    return name or directory


def normalize_session(raw: dict[str, Any]) -> dict[str, Any] | None:
    """Normalise one raw session dict (CLI or SQLite shape) to our schema.

    Returns ``None`` when the record has no usable id. Unknown or
    unavailable values stay ``None`` — never invented, never zero-filled.
    """
    if not isinstance(raw, dict):
        return None
    session_id = _as_text(raw.get("id")).strip()
    if not session_id:
        return None
    directory = _as_text(
        raw.get("directory") or raw.get("worktree")
    ).strip()
    project_id = _as_text(
        raw.get("projectId") or raw.get("project_id")
    ).strip() or None
    parent_id = _as_text(raw.get("parent_id")).strip() or None
    model_id, provider_id, model_variant = _parse_model(raw.get("model"))
    if model_id is None:
        model_id = _as_text(raw.get("model_id")).strip() or None
    if provider_id is None:
        provider_id = _as_text(raw.get("provider_id")).strip() or None
    if model_variant is None:
        model_variant = _as_text(raw.get("model_variant")).strip() or None
    created = raw.get("created_at")
    if created is None and raw.get("created") is not None:
        created = _ms_to_iso(raw.get("created"))
    if created is None and raw.get("time_created") is not None:
        created = _ms_to_iso(raw.get("time_created"))
    updated = raw.get("updated_at")
    if updated is None and raw.get("updated") is not None:
        updated = _ms_to_iso(raw.get("updated"))
    if updated is None and raw.get("time_updated") is not None:
        updated = _ms_to_iso(raw.get("time_updated"))
    return {
        "id": session_id,
        "source": SOURCE_ID,
        "title": _as_text(raw.get("title")).strip() or None,
        "project_id": project_id,
        "parent_id": parent_id,
        "directory": directory or None,
        "project": _as_text(raw.get("project")).strip()
        or _project_short_name(directory),
        "agent": _as_text(raw.get("agent")).strip() or None,
        "model_id": model_id,
        "provider_id": provider_id,
        "model_variant": model_variant,
        "created_at": _as_text(created).strip() or None,
        "updated_at": _as_text(updated).strip() or None,
        "tokens_input": _as_optional_int(raw.get("tokens_input")),
        "tokens_output": _as_optional_int(raw.get("tokens_output")),
        "tokens_reasoning": _as_optional_int(raw.get("tokens_reasoning")),
        "tokens_cache_read": _as_optional_int(raw.get("tokens_cache_read")),
        "tokens_cache_write": _as_optional_int(raw.get("tokens_cache_write")),
        # Coste calculado por OpenCode con sus tablas de precios:
        # estimación local, nunca facturación real.
        "cost_estimate": _as_optional_float(
            raw.get("cost_estimate")
            if raw.get("cost_estimate") is not None
            else raw.get("cost")
        ),
    }


# ----------------------------------------------------------------------
# Read-only SQLite
# ----------------------------------------------------------------------

def _is_safe_select(selected: list[str],
                    order: str | None = None) -> bool:
    """True si columnas/order pertenecen a las allowlists cerradas."""
    if not selected:
        return False
    if not set(selected) <= _SESSION_SELECTABLE_COLUMNS:
        return False
    return order is None or order in _SESSION_ORDER_COLUMNS


def _sqlite_column_names(connection: sqlite3.Connection,
                         table: str) -> set[str]:
    if table not in _SQLITE_TABLES:
        return set()
    try:
        rows = connection.execute(
            f"PRAGMA table_info({table})"  # noqa: S608 - table is allowlisted
        ).fetchall()
    except sqlite3.Error:
        return set()
    return {str(row[1]) for row in rows if len(row) > 1}


def _session_table(connection: sqlite3.Connection) -> str | None:
    """Live session table: ``session_v2`` (V2) preferred, ``session``
    (V1) fallback. Returns ``None`` when neither exists with an ``id``
    column. The returned name always comes from :data:`_SESSION_TABLES`,
    so interpolating it into SQL stays allowlisted."""
    for table in _SESSION_TABLES:
        if "id" in _sqlite_column_names(connection, table):
            return table
    return None


def read_sessions_sqlite(db_path: Path | str,
                         limit: int = _MAX_SESSIONS_SQLITE,
                         since_ms: int | None = None) -> list[dict[str, Any]]:
    """Read session metadata from OpenCode's SQLite DB (read-only).

    Never modifies, migrates, locks exclusively or repairs the database.
    Only metadata columns are selected; no message/part/transcript data.
    Raises :class:`OpencodeSchemaError` when the schema is unusable.
    """
    path = Path(db_path).expanduser()
    if not path.is_file():
        raise OpencodeNotFound(f"Base de datos no encontrada: {path}")
    count = _clamp_limit(limit, _MAX_SESSIONS_SQLITE)
    try:
        connection = sqlite3.connect(
            f"file:{path}?mode=ro", uri=True, timeout=5.0)
    except sqlite3.Error as exc:
        raise OpencodeError(
            f"No se pudo abrir la BD en solo lectura: {exc}") from exc
    try:
        try:
            connection.execute("PRAGMA query_only=ON")
        except sqlite3.Error:
            pass
        table = _session_table(connection)
        if table is None:
            raise OpencodeSchemaError(
                "Tablas «session_v2»/«session» ausentes o sin columna «id».")
        columns = _sqlite_column_names(connection, table)
        selected = ["id"] + [c for c in _SESSION_OPTIONAL_COLUMNS
                             if c in columns]
        # `table` comes from the _SESSION_TABLES allowlist only.
        query = f"SELECT {', '.join(selected)} FROM {table}"  # noqa: S608
        params: list[Any] = []
        if since_ms is not None and "time_updated" in columns:
            query += " WHERE time_updated > ?"
            params.append(int(since_ms))
        order = "time_updated" if "time_updated" in columns else "id"
        if not _is_safe_select(selected, order):
            raise OpencodeSchemaError(
                "Selección de columnas no permitida.")
        query += f" ORDER BY {order} DESC LIMIT ?"  # noqa: S608
        params.append(count)
        try:
            cursor = connection.execute(query, params)
            rows = cursor.fetchall()
            names = [d[0] for d in cursor.description or []]
        except sqlite3.Error as exc:
            raise OpencodeSchemaError(
                f"Consulta de sesiones falló: {exc}") from exc
        project_names: dict[str, str] = {}
        if "project_id" in columns:
            try:
                project_names = _read_project_names(
                    connection, limit=_MAX_PROJECTS)
            except sqlite3.Error:
                project_names = {}
        sessions: list[dict[str, Any]] = []
        for row in rows:
            raw = dict(zip(names, row))
            normalized = normalize_session(raw)
            if normalized is None:
                continue
            worktree = project_names.get(normalized["project_id"] or "")
            if worktree and not normalized.get("directory"):
                normalized["directory"] = worktree
                normalized["project"] = _project_short_name(worktree)
            sessions.append(normalized)
        return sessions
    finally:
        try:
            connection.close()
        except sqlite3.Error:
            pass


def _read_project_names(connection: sqlite3.Connection,
                        limit: int) -> dict[str, str]:
    columns = _sqlite_column_names(connection, "project")
    if "id" not in columns:
        return {}
    worktree_col = "worktree" if "worktree" in columns else None
    name_col = "name" if "name" in columns else None
    if worktree_col is None and name_col is None:
        return {}
    selected = ["id"] + [c for c in (worktree_col, name_col) if c]
    cursor = connection.execute(
        f"SELECT {', '.join(selected)} FROM project LIMIT ?",  # noqa: S608
        (max(1, int(limit)),),
    )
    names = [d[0] for d in cursor.description or []]
    result: dict[str, str] = {}
    for row in cursor.fetchall():
        record = dict(zip(names, row))
        key = _as_text(record.get("id")).strip()
        if not key:
            continue
        label = _as_text(record.get("worktree")).strip() or _as_text(
            record.get("name")).strip()
        if label:
            result[key] = label
    return result


def sqlite_inventory(db_path: Path | str,
                     limit: int = _MAX_SESSIONS_INVENTORY
                     ) -> tuple[list[dict[str, Any]], bool]:
    """Read sessions plus a proof of inventory completeness.

    Returns ``(sessions, complete)`` where ``complete`` is True only
    when the number of rows read equals ``SELECT COUNT(*) FROM session``,
    proving no row was left out by the LIMIT. Any concurrent modification
    between both statements, any failure, or any truncation yields
    ``complete=False`` (conservative: callers must then keep old records
    instead of pruning). Never raises for degradation causes beyond what
    :func:`read_sessions_sqlite` raises.
    """
    path = Path(db_path).expanduser()
    if not path.is_file():
        raise OpencodeNotFound(f"Base de datos no encontrada: {path}")
    count = _clamp_limit(limit, _MAX_SESSIONS_INVENTORY)
    try:
        connection = sqlite3.connect(
            f"file:{path}?mode=ro", uri=True, timeout=5.0)
    except sqlite3.Error as exc:
        raise OpencodeError(
            f"No se pudo abrir la BD en solo lectura: {exc}") from exc
    try:
        try:
            connection.execute("PRAGMA query_only=ON")
        except sqlite3.Error:
            pass
        table = _session_table(connection)
        if table is None:
            raise OpencodeSchemaError(
                "Tablas «session_v2»/«session» ausentes o sin columna «id».")
        columns = _sqlite_column_names(connection, table)
        selected = ["id"] + [c for c in _SESSION_OPTIONAL_COLUMNS
                             if c in columns]
        order = "time_updated" if "time_updated" in columns else "id"
        if not _is_safe_select(selected, order):
            raise OpencodeSchemaError(
                "Selección de columnas no permitida.")
        try:
            # `table` comes from the _SESSION_TABLES allowlist only.
            cursor = connection.execute(
                f"SELECT {', '.join(selected)} FROM {table} "  # noqa: S608
                f"ORDER BY {order} DESC LIMIT ?", (count,))  # noqa: S608
            rows = cursor.fetchall()
            names = [d[0] for d in cursor.description or []]
            total_row = connection.execute(
                f"SELECT COUNT(*) FROM {table}").fetchone()  # noqa: S608
        except sqlite3.Error as exc:
            raise OpencodeSchemaError(
                f"Consulta de sesiones falló: {exc}") from exc
        total = None
        try:
            total = int(total_row[0]) if total_row else None
        except (TypeError, ValueError):
            total = None
        # Proof of completeness: every row of the table was read.
        # A concurrent insert/delete between both statements (or any
        # truncation) makes the numbers disagree -> partial.
        complete = total is not None and len(rows) == total
        project_names: dict[str, str] = {}
        if "project_id" in columns:
            try:
                project_names = _read_project_names(
                    connection, limit=_MAX_PROJECTS)
            except sqlite3.Error:
                project_names = {}
        sessions: list[dict[str, Any]] = []
        for row in rows:
            raw = dict(zip(names, row))
            normalized = normalize_session(raw)
            if normalized is None:
                continue
            worktree = project_names.get(normalized["project_id"] or "")
            if worktree and not normalized.get("directory"):
                normalized["directory"] = worktree
                normalized["project"] = _project_short_name(worktree)
            sessions.append(normalized)
        # Normalisation drops (no usable id) break the proof.
        if len(sessions) != len(rows):
            complete = False
        return sessions, complete
    finally:
        try:
            connection.close()
        except sqlite3.Error:
            pass


# ----------------------------------------------------------------------
# Per-session detail (Fase 2, metadata and aggregates only)
# ----------------------------------------------------------------------

#: Cap for related-session lists in the detail view.
_MAX_DETAIL_CHILDREN = 50

#: Cap for affected-file lists in the detail view. Uniqueness and the
#: ``truncated`` flag are computed over normalised display paths
#: (see :func:`_relative_file_path`), never over raw candidates.
#: At most ``_MAX_DETAIL_FILES`` paths are returned; ``truncated`` is
#: True only when an additional valid normalised path exists beyond
#: those returned.
_MAX_DETAIL_FILES = 200

#: Cap for the per-session todo list (Fase 1). At most
#: ``_MAX_DETAIL_TODOS`` valid tasks are returned; ``truncated`` is
#: True only when an additional valid task exists beyond those
#: returned. Invalid rows (unparseable ``position``) are skipped and
#: never count towards the limit.
_MAX_DETAIL_TODOS = 500

#: Placeholder shown when a todo row has no usable text. The row is
#: kept (position/order preserved); no value is invented.
_TODO_EMPTY_CONTENT = "(sin texto)"

#: Todo states shown in the detail view. Unknown values only feed the
#: total; text content is never read (it may be private).
_DETAIL_TODO_STATUSES = ("completed", "in_progress", "pending", "cancelled")

#: Machine-readable reasons for an unavailable per-session todo list,
#: mirroring the ``files`` contract:
#:
#: - ``no_todo_table``: the ``todo`` table does not exist.
#: - ``no_todo_metadata``: the ``todo`` table lacks required columns.
#: - ``query_failed``: the bounded todo query could not run.
TODO_UNAVAILABLE_NO_TABLE = "no_todo_table"
TODO_UNAVAILABLE_METADATA = "no_todo_metadata"
TODO_UNAVAILABLE_QUERY = "query_failed"

#: Columns that must exist for the todo list. Time columns are
#: optional (schema-tolerant): when absent, ``created_at``/``updated_at``
#: are returned as ``None`` instead of degrading the whole list.
_TODO_REQUIRED_COLUMNS = (
    "session_id",
    "content",
    "status",
    "priority",
    "position",
)

#: Machine-readable reasons for an unavailable affected-file list:
#:
#: - ``no_part_table``: the ``part`` table does not exist.
#: - ``no_file_metadata``: the ``part`` table lacks the ``session_id`` or
#:   ``data`` columns needed to extract file paths safely.
#: - ``query_failed``: the bounded file query could not run.
FILES_UNAVAILABLE_NO_PART = "no_part_table"
FILES_UNAVAILABLE_METADATA = "no_file_metadata"
FILES_UNAVAILABLE_QUERY = "query_failed"

#: Backwards-compatibility alias. The detail view no longer reports a
#: generic "no local diff" state: file paths now come from safe tool
#: metadata (``state.metadata.filediff.file`` for edits and
#: ``state.metadata.filepath`` for writes). Kept so older imports keep
#: working; new code must use the specific reasons above.
FILES_UNAVAILABLE_NO_API = "no_local_diff"

#: Bounded query returning distinct candidate file paths for one session,
#: ordered deterministically. Only two JSON leaves are ever extracted:
#: ``state.metadata.filediff.file`` (edits) and
#: ``state.metadata.filepath`` (writes). Patch bodies, tool inputs and
#: outputs, diffs, messages and todo contents are never selected.
#:
#: NOTE on truncation: ``DISTINCT``/``LIMIT`` here apply to raw
#: candidates. Raw uniqueness is NOT the contract: after
#: :func:`_relative_file_path` normalisation several raws can collapse
#: to one display path (e.g. ``/tmp/api/src/a.py`` vs ``src/a.py``).
#: :func:`_read_affected_files` therefore pages through this query in
#: deterministic ``ORDER BY candidate`` batches, normalises first and
#: deduplicates over normalised paths, so ``truncated`` reflects an
#: additional valid normalised path beyond the ``_MAX_DETAIL_FILES``
#: returned (not an additional raw candidate).
_FILE_CANDIDATE_SQL = """
SELECT DISTINCT candidate FROM (
    SELECT CASE
        WHEN json_valid(data)
            AND json_type(data, '$.state.metadata.filediff.file') = 'text'
            AND TRIM(json_extract(data,
                '$.state.metadata.filediff.file')) <> ''
        THEN TRIM(json_extract(data,
            '$.state.metadata.filediff.file'))
        WHEN json_valid(data)
            AND json_type(data, '$.state.metadata.filepath') = 'text'
            AND TRIM(json_extract(data,
                '$.state.metadata.filepath')) <> ''
        THEN TRIM(json_extract(data, '$.state.metadata.filepath'))
    END AS candidate
    FROM part
    WHERE session_id = ?
) WHERE candidate IS NOT NULL
ORDER BY candidate
LIMIT ?
"""

#: Paged variant used by :func:`_read_affected_files` to iterate the
#: whole per-session distinct set in deterministic batches. Always
#: filtered by ``session_id``; never touches ``event``/``message``.
_FILE_CANDIDATE_PAGE_SQL = """
SELECT DISTINCT candidate FROM (
    SELECT CASE
        WHEN json_valid(data)
            AND json_type(data, '$.state.metadata.filediff.file') = 'text'
            AND TRIM(json_extract(data,
                '$.state.metadata.filediff.file')) <> ''
        THEN TRIM(json_extract(data,
            '$.state.metadata.filediff.file'))
        WHEN json_valid(data)
            AND json_type(data, '$.state.metadata.filepath') = 'text'
            AND TRIM(json_extract(data,
                '$.state.metadata.filepath')) <> ''
        THEN TRIM(json_extract(data, '$.state.metadata.filepath'))
    END AS candidate
    FROM part
    WHERE session_id = ?
) WHERE candidate IS NOT NULL
ORDER BY candidate
LIMIT ? OFFSET ?
"""

#: Raw candidates fetched per page while rebuilding the normalised set.
#: Small enough to stay bounded, large enough to avoid many roundtrips
#: for ordinary sessions.
_FILE_READ_BATCH = 500

#: Todo rows fetched per page while collecting valid tasks. Always
#: filtered by ``session_id`` with ``ORDER BY position ASC`` (backed by
#: ``todo_session_idx`` / PK ``(session_id, position)``); never a global
#: scan, never ``event``/``message``/``part.data``.
_TODO_READ_BATCH = 500


def _table_exists(connection: sqlite3.Connection, table: str) -> bool:
    try:
        row = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type IN ('table','view')"
            " AND name=? LIMIT 1",
            (table,),
        ).fetchone()
    except sqlite3.Error:
        return False
    return row is not None


def get_session_detail(db_path: Path | str,
                       session_id: str) -> dict[str, Any]:
    """Read detail aggregates for one session (strictly read-only).

    Returns metadata plus aggregates; never transcripts, prompts,
    reasoning, tool arguments, todo texts or file contents:

    - ``session``: normalised session record (includes ``parent_id``).
    - ``parent``: ``{"id","title","updated_at"}`` or ``None``.
    - ``children``: list of ``{"id","title","updated_at"}`` (capped).
    - ``tools``: ``[{"tool","count","percent"}]`` or ``None`` when the
      ``part`` table is unusable; ``tool_ops`` is their sum (0 is a
      real zero only when the table was readable).
    - ``todos``: counts per known state plus ``total``, or ``None``
      when the ``todo`` table is unusable.
    - ``files``: ``{"available": True, "files": [{"path": ...}],
      "count": n, "truncated": bool}`` with paths taken only from
      ``state.metadata.filediff.file`` (edits) and
      ``state.metadata.filepath`` (writes), unique, stable-ordered and
      capped at ``_MAX_DETAIL_FILES``; or ``{"available": False,
      "reason": ...}`` with one of ``FILES_UNAVAILABLE_NO_PART``,
      ``FILES_UNAVAILABLE_METADATA`` or ``FILES_UNAVAILABLE_QUERY``.
      Patch bodies, tool inputs/outputs, diffs and file contents are
      never read.

    Raises :class:`OpencodeNotFound` when the session does not exist,
    :class:`OpencodeSchemaError` when the schema is unusable and
    :class:`OpencodeError` on open failures.
    """
    key = _as_text(session_id).strip()
    if not key:
        raise OpencodeNotFound("Sesión sin identificador.")
    path = Path(db_path).expanduser()
    if not path.is_file():
        raise OpencodeNotFound(f"Base de datos no encontrada: {path}")
    try:
        connection = sqlite3.connect(
            f"file:{path}?mode=ro", uri=True, timeout=5.0)
    except sqlite3.Error as exc:
        raise OpencodeError(
            f"No se pudo abrir la BD en solo lectura: {exc}") from exc
    try:
        try:
            connection.execute("PRAGMA query_only=ON")
        except sqlite3.Error:
            pass
        table = _session_table(connection)
        if table is None:
            raise OpencodeSchemaError(
                "Tablas «session_v2»/«session» ausentes o sin columna «id».")
        columns = _sqlite_column_names(connection, table)
        wanted = ["id", "project_id", "directory", "title", "agent",
                  "model", "cost", "tokens_input", "tokens_output",
                  "tokens_reasoning", "tokens_cache_read",
                  "tokens_cache_write", "time_created", "time_updated",
                  "parent_id"]
        selected = [c for c in wanted if c in columns]
        try:
            # `table` comes from the _SESSION_TABLES allowlist only.
            cursor = connection.execute(
                f"SELECT {', '.join(selected)} FROM {table} "  # noqa: S608
                f"WHERE id=? LIMIT 1", (key,))  # noqa: S608
            row = cursor.fetchone()
            names = [d[0] for d in cursor.description or []]
        except sqlite3.Error as exc:
            raise OpencodeSchemaError(
                f"Consulta de sesión falló: {exc}") from exc
        if row is None:
            raise OpencodeNotFound(f"Sesión no encontrada: {key}")
        raw = dict(zip(names, row))
        session = normalize_session(raw)
        if session is None:  # pragma: no cover - id was just read
            raise OpencodeNotFound(f"Sesión no encontrada: {key}")
        parent = _read_parent(connection, columns, session["parent_id"],
                              session_table=table)
        children = _read_children(connection, columns, key,
                                  session_table=table)
        tools, tool_ops = _read_tool_usage(connection, key)
        todos = _read_todo_counts(connection, key)
        files = _read_affected_files(
            connection, key, session.get("directory"))
        return {
            "session": session,
            "parent": parent,
            "children": children,
            "tools": tools,
            "tool_ops": tool_ops,
            "todos": todos,
            "files": files,
        }
    finally:
        try:
            connection.close()
        except sqlite3.Error:
            pass


def _read_parent(connection: sqlite3.Connection, columns: set[str],
                 parent_id: str | None,
                 session_table: str = "session") -> dict[str, Any] | None:
    if not parent_id or session_table not in _SESSION_TABLES:
        return None
    selected = ["id"] + [c for c in ("title", "time_updated")
                         if c in columns]
    try:
        if not _is_safe_select(selected):
            return None
        cursor = connection.execute(
            f"SELECT {', '.join(selected)} FROM {session_table} "  # noqa: S608
            f"WHERE id=? LIMIT 1", (parent_id,))  # noqa: S608
        row = cursor.fetchone()
        names = [d[0] for d in cursor.description or []]
    except sqlite3.Error:
        return None
    if row is None:
        return None
    record = dict(zip(names, row))
    return {
        "id": str(record.get("id")),
        "title": _as_text(record.get("title")).strip() or None,
        "updated_at": _ms_to_iso(record.get("time_updated")),
    }


def _read_children(connection: sqlite3.Connection, columns: set[str],
                   session_id: str,
                   session_table: str = "session") -> list[dict[str, Any]]:
    if "parent_id" not in columns or session_table not in _SESSION_TABLES:
        return []
    selected = ["id"] + [c for c in ("title", "time_updated")
                         if c in columns]
    order = "time_updated" if "time_updated" in columns else "id"
    try:
        if not _is_safe_select(selected, order):
            return []
        cursor = connection.execute(
            f"SELECT {', '.join(selected)} FROM {session_table} "  # noqa: S608
            f"WHERE parent_id=? ORDER BY {order} DESC "  # noqa: S608
            f"LIMIT ?", (session_id, _MAX_DETAIL_CHILDREN))  # noqa: S608
        rows = cursor.fetchall()
        names = [d[0] for d in cursor.description or []]
    except sqlite3.Error:
        return []
    children: list[dict[str, Any]] = []
    for row in rows:
        record = dict(zip(names, row))
        if not _as_text(record.get("id")).strip():
            continue
        children.append({
            "id": str(record.get("id")),
            "title": _as_text(record.get("title")).strip() or None,
            "updated_at": _ms_to_iso(record.get("time_updated")),
        })
    return children


def _read_tool_usage(connection: sqlite3.Connection,
                     session_id: str,
                     ) -> tuple[list[dict[str, Any]] | None, int | None]:
    """Aggregate tool invocations; names and counts only, never arguments.

    V1 parts live in ``part`` (tool name at ``$.tool``); V2 parts live
    in ``session_part`` (tool name at ``$.name``). Both sources are
    summed when usable: a session is normally present in only one of
    them, and a table that fails to query degrades to the other one.
    ``(None, None)`` only when no source table is usable.
    """
    merged: dict[str, int] = {}
    usable = False
    for table, name_path in (("part", "$.tool"),
                             ("session_part", "$.name")):
        if not _table_exists(connection, table):
            continue
        if not {"session_id", "data"} <= _sqlite_column_names(
                connection, table):
            continue
        try:
            cursor = connection.execute(
                f"SELECT json_extract(data,'{name_path}') AS tool,"  # noqa: S608 - tabla/path literales internos validados arriba
                " COUNT(*) AS n"  # noqa: S608 - table/name_path literals
                f" FROM {table} WHERE session_id=?"
                " AND json_extract(data,'$.type')='tool'"
                " GROUP BY tool",
                (session_id,),
            )
            rows = cursor.fetchall()
        except sqlite3.Error:
            continue
        usable = True
        for tool, number in rows:
            name = _as_text(tool).strip()
            try:
                total = int(number)  # type: ignore[arg-type]
            except (TypeError, ValueError):
                continue
            if name and total > 0:
                merged[name] = merged.get(name, 0) + total
    if not usable:
        return None, None
    counts = sorted(merged.items(), key=lambda item: (-item[1], item[0]))
    operations = sum(count for _, count in counts)
    tools = [
        {"tool": name,
         "count": count,
         "percent": round(count * 100.0 / operations, 1)}
        for name, count in counts
    ] if operations else []
    return tools, operations


def _read_todo_counts(connection: sqlite3.Connection,
                      session_id: str) -> dict[str, int] | None:
    """Count internal todos by state; text content is never read."""
    if not _table_exists(connection, "todo"):
        return None
    todo_columns = _sqlite_column_names(connection, "todo")
    if not {"session_id", "status"} <= todo_columns:
        return None
    try:
        cursor = connection.execute(
            "SELECT status, COUNT(*) FROM todo WHERE session_id=?"
            " GROUP BY status",
            (session_id,),
        )
        rows = cursor.fetchall()
    except sqlite3.Error:
        return None
    counts: dict[str, int] = {state: 0 for state in _DETAIL_TODO_STATUSES}
    total = 0
    for status, number in rows:
        try:
            amount = int(number)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            continue
        if amount <= 0:
            continue
        total += amount
        key = _as_text(status).strip()
        if key in counts:
            counts[key] += amount
    counts["total"] = total
    return counts


def _relative_file_path(value: Any, directory: Any) -> str | None:
    """Render an affected-file path relative to the session directory.

    Returns ``None`` for missing, empty or non-string values. When both
    the file and the directory are absolute and compatible, the path is
    expressed relative to the directory; a path escaping the project is
    kept as an honest ``../...`` relative instead of being rewritten.
    On incompatible drives (Windows) the original path is returned
    unchanged rather than a fake relative. Separators are normalised to
    ``/`` for display.
    """
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    base = _as_text(directory).strip()
    if base and os.path.isabs(text) and os.path.isabs(base):
        try:
            relative = os.path.relpath(text, base)
        except (ValueError, OSError):
            relative = None
        if relative and relative != os.curdir:
            return Path(relative).as_posix()
    return Path(text).as_posix()


def _begin_read_snapshot(connection: sqlite3.Connection) -> bool:
    """Open a deferred read transaction for stable paged reads.

    ``BEGIN DEFERRED`` takes no locks and stays valid under
    ``mode=ro`` + ``PRAGMA query_only=ON`` (unlike ``IMMEDIATE``, which
    would request a write lock and fail on a read-only connection).
    Every subsequent ``SELECT`` on this connection then sees the same
    committed snapshot, so ``LIMIT``/``OFFSET`` pages cannot shift when
    a concurrent writer commits between two pages. Returns True when
    the snapshot started; False keeps the previous best-effort
    behaviour (pages still filtered by ``session_id``).
    """
    try:
        connection.execute("BEGIN DEFERRED")
        return True
    except sqlite3.Error:
        return False


def _end_read_snapshot(connection: sqlite3.Connection,
                       commit: bool) -> None:
    """Close the snapshot opened by :func:`_begin_read_snapshot`.

    A read-only transaction holds no changes, so ``COMMIT`` and
    ``ROLLBACK`` are equivalent here; both only release the snapshot.
    Never raises: cleanup must not mask the read result.
    """
    try:
        connection.execute("COMMIT" if commit else "ROLLBACK")
    except sqlite3.Error:
        pass


def _read_affected_files(connection: sqlite3.Connection,
                         session_id: str,
                         directory: Any) -> dict[str, Any]:
    """Collect affected-file paths for one session (strictly read-only).

    Strategy (correct over normalisation collisions): inside one
    deferred read snapshot (see :func:`_begin_read_snapshot`), page
    through the per-session distinct raw candidates in deterministic
    ``ORDER BY candidate`` batches (always ``WHERE session_id = ?``),
    normalise each candidate with :func:`_relative_file_path` first,
    then deduplicate over the normalised display paths. ``truncated``
    is True only when the set of valid normalised paths exceeds
    ``_MAX_DETAIL_FILES``; exactly ``_MAX_DETAIL_FILES`` unique paths
    yield ``truncated=False``. The returned list is sorted by the
    normalised representation. Only ``filediff.file``/``filepath``
    leaves are ever extracted; patch bodies, inputs, outputs, diffs
    and contents are never selected. Malformed JSON rows are skipped
    in isolation. No global scans, no ``event`` table.
    """
    # V1 parts in `part`, V2 parts in `session_part`; same candidate
    # leaves are extracted from whichever tables are usable. Table
    # names come only from this literal tuple.
    candidate_tables: list[str] = []
    for table in ("part", "session_part"):
        if _table_exists(connection, table) and (
                {"session_id", "data"} <= _sqlite_column_names(
                    connection, table)):
            candidate_tables.append(table)
    if not candidate_tables:
        if not _table_exists(connection, "part") and (
                not _table_exists(connection, "session_part")):
            return {"available": False,
                    "reason": FILES_UNAVAILABLE_NO_PART}
        return {"available": False,
                "reason": FILES_UNAVAILABLE_METADATA}
    unique: set[str] = set()
    snapshot = _begin_read_snapshot(connection)
    try:
        for table in candidate_tables:
            page_sql = (_FILE_CANDIDATE_PAGE_SQL if table == "part"
                        else _FILE_CANDIDATE_PAGE_SQL.replace(
                            "FROM part", f"FROM {table}"))
            offset = 0
            while True:
                cursor = connection.execute(
                    page_sql,
                    (session_id, _FILE_READ_BATCH, offset),
                )
                rows = cursor.fetchall()
                if not rows:
                    break
                for row in rows:
                    candidate = row[0] if row else None
                    display = _relative_file_path(candidate, directory)
                    if display:
                        unique.add(display)
                if len(rows) < _FILE_READ_BATCH:
                    break
                offset += len(rows)
    except sqlite3.Error:
        if snapshot:
            _end_read_snapshot(connection, False)
        return {"available": False,
                "reason": FILES_UNAVAILABLE_QUERY}
    if snapshot:
        _end_read_snapshot(connection, True)
    ordered = sorted(unique)
    truncated = len(ordered) > _MAX_DETAIL_FILES
    selection = ordered[:_MAX_DETAIL_FILES]
    return {
        "available": True,
        "files": [{"path": path} for path in selection],
        "count": len(selection),
        "truncated": truncated,
    }


def _normalize_todo_position(value: Any) -> int | None:
    """Return ``value`` as int, or ``None`` when it is not usable.

    ``bool`` is rejected explicitly (``int(True) == 1`` would invent a
    position). Unparseable rows are skipped by the caller and never
    count towards the truncation limit.
    """
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def _read_session_todos(connection: sqlite3.Connection,
                        session_id: str,
                        limit: int) -> dict[str, Any]:
    """Read the internal todo list of one session (strictly read-only).

    Selects exclusively ``content, status, priority, position`` plus
    ``time_created``/``time_updated`` when present, always with
    ``WHERE session_id = ?`` and ``ORDER BY position ASC, rowid ASC``
    in bounded ``LIMIT``/``OFFSET`` pages (no global scans, no
    ``event``/``message``/``part`` access). The ``rowid`` tiebreak keeps
    the order (and therefore the ``OFFSET`` windows) deterministic even
    when several rows share the same ``position``. All pages run inside
    one deferred read snapshot (see :func:`_begin_read_snapshot`), so a
    concurrent writer cannot shift rows between pages. Rows whose
    ``position`` is unparseable are skipped and never count as valid
    tasks, so ``truncated`` is True only when an additional *valid*
    task exists beyond ``limit``.
    """
    if not _table_exists(connection, "todo"):
        return {"available": False,
                "reason": TODO_UNAVAILABLE_NO_TABLE}
    todo_columns = _sqlite_column_names(connection, "todo")
    if not set(_TODO_REQUIRED_COLUMNS) <= todo_columns:
        return {"available": False,
                "reason": TODO_UNAVAILABLE_METADATA}
    selected = ["content", "status", "priority", "position"]
    has_created = "time_created" in todo_columns
    has_updated = "time_updated" in todo_columns
    if has_created:
        selected.append("time_created")
    if has_updated:
        selected.append("time_updated")
    query = (
        f"SELECT {', '.join(selected)} FROM todo "  # noqa: S608
        f"WHERE session_id=? ORDER BY position ASC, rowid ASC "  # noqa: S608
        f"LIMIT ? OFFSET ?"  # noqa: S608
    )
    valid: list[dict[str, Any]] = []
    offset = 0
    snapshot = _begin_read_snapshot(connection)
    try:
        while True:
            cursor = connection.execute(
                query, (session_id, _TODO_READ_BATCH, offset))
            rows = cursor.fetchall()
            if not rows:
                break
            names = [d[0] for d in cursor.description or []]
            for row in rows:
                record = dict(zip(names, row))
                position = _normalize_todo_position(
                    record.get("position"))
                if position is None:
                    continue
                content = _as_text(
                    record.get("content")).strip()
                if not content:
                    content = _TODO_EMPTY_CONTENT
                valid.append({
                    "content": content,
                    "status": _as_text(
                        record.get("status")).strip(),
                    "priority": _as_text(
                        record.get("priority")).strip(),
                    "position": position,
                    "created_at": _as_optional_int(
                        record.get("time_created"))
                    if has_created else None,
                    "updated_at": _as_optional_int(
                        record.get("time_updated"))
                    if has_updated else None,
                })
                if len(valid) > limit:
                    break
            if len(valid) > limit:
                break
            if len(rows) < _TODO_READ_BATCH:
                break
            offset += len(rows)
    except sqlite3.Error:
        if snapshot:
            _end_read_snapshot(connection, False)
        return {"available": False,
                "reason": TODO_UNAVAILABLE_QUERY}
    if snapshot:
        _end_read_snapshot(connection, True)
    truncated = len(valid) > limit
    selection = valid[:limit]
    return {
        "available": True,
        "todos": selection,
        "count": len(selection),
        "truncated": truncated,
    }


def get_session_todos(db_path: Path | str,
                      session_id: str,
                      limit: int = _MAX_DETAIL_TODOS) -> dict[str, Any]:
    """Read the internal tasks of one selected session (read-only).

    Returns ``{"available": True, "todos": [...], "count": n,
    "truncated": bool}`` where each todo holds exclusively
    ``content``/``status``/``priority``/``position``/``created_at``/
    ``updated_at`` ordered by ``position`` ASC (``rowid`` ASC breaks
    ties deterministically). Reads run inside one deferred read
    snapshot, so paged ``LIMIT``/``OFFSET`` windows stay stable under
    concurrent writers. Empty/NULL/blank
    ``content`` is kept as ``"(sin texto)"``; unknown states and
    priorities keep their normalised original value. Exactly ``limit``
    valid tasks yield ``truncated=False``; an additional valid task
    yields ``truncated=True`` (invalid rows never count).

    When the ``todo`` source is unusable, returns
    ``{"available": False, "reason": ...}`` with one of
    ``TODO_UNAVAILABLE_NO_TABLE`` / ``TODO_UNAVAILABLE_METADATA`` /
    ``TODO_UNAVAILABLE_QUERY``. No prompts, messages, transcripts,
    reasoning, tool arguments, inputs/outputs, patches, diffs, file
    contents or other sessions' data are ever read; the ``event``,
    ``message`` and ``part`` tables are never touched. Never logs todo
    content in errors.

    Raises :class:`OpencodeNotFound` when the session does not exist,
    :class:`OpencodeSchemaError` when the ``session`` schema is
    unusable and :class:`OpencodeError` on open failures.
    """
    key = _as_text(session_id).strip()
    if not key:
        raise OpencodeNotFound("Sesión sin identificador.")
    path = Path(db_path).expanduser()
    if not path.is_file():
        raise OpencodeNotFound(f"Base de datos no encontrada: {path}")
    try:
        connection = sqlite3.connect(
            f"file:{path}?mode=ro", uri=True, timeout=5.0)
    except sqlite3.Error as exc:
        raise OpencodeError(
            f"No se pudo abrir la BD en solo lectura: {exc}") from exc
    try:
        try:
            connection.execute("PRAGMA query_only=ON")
        except sqlite3.Error:
            pass
        if not _table_exists(connection, "session"):
            raise OpencodeSchemaError("Tabla «session» ausente.")
        session_columns = _sqlite_column_names(connection, "session")
        if "id" not in session_columns:
            raise OpencodeSchemaError(
                "Tabla «session» sin columna «id».")
        try:
            exists = connection.execute(
                "SELECT 1 FROM session WHERE id=? LIMIT 1",
                (key,),
            ).fetchone()
        except sqlite3.Error as exc:
            raise OpencodeSchemaError(
                f"Consulta de sesión falló: {exc}") from exc
        if exists is None:
            raise OpencodeNotFound(f"Sesión no encontrada: {key}")
        bounded = _clamp_limit(limit, _MAX_DETAIL_TODOS)
        return _read_session_todos(connection, key, bounded)
    finally:
        try:
            connection.close()
        except sqlite3.Error:
            pass


# ----------------------------------------------------------------------
# Merge + summaries (pure)
# ----------------------------------------------------------------------

def merge_sessions(primary: list[dict[str, Any]],
                   enrichment: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Merge CLI sessions with SQLite enrichment (by id, no duplicates).

    SQLite rows win for token/cost/model/agent fields; CLI rows win for
    title/directory when SQLite lacks them. Records without id are dropped.
    """
    by_id: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for raw in list(primary) + list(enrichment):
        normalized = raw if isinstance(raw, dict) and raw.get("source") \
            else normalize_session(raw)
        if normalized is None or not normalized.get("id"):
            continue
        key = str(normalized["id"])
        existing = by_id.get(key)
        if existing is None:
            by_id[key] = dict(normalized)
            order.append(key)
            continue
        for field, value in normalized.items():
            if value is None:
                continue
            if existing.get(field) is None or field in {
                    "tokens_input", "tokens_output", "tokens_reasoning",
                    "tokens_cache_read", "tokens_cache_write",
                    "cost_estimate", "model_id", "provider_id", "agent",
                    "parent_id"}:
                existing[field] = value
    return [by_id[key] for key in order]


def _parse_moment(value: Any) -> datetime | None:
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


def filter_sessions(sessions: list[dict[str, Any]],
                    days: int | None = None,
                    project: str | None = None,
                    model: str | None = None,
                    now: datetime | None = None) -> list[dict[str, Any]]:
    """Filter sessions by age, project and model (pure, no IO)."""
    moment_now = now or datetime.now(timezone.utc)
    result: list[dict[str, Any]] = []
    for item in sessions:
        if not isinstance(item, dict):
            continue
        if project and item.get("project") != project:
            continue
        if model and item.get("model_id") != model:
            continue
        if days is not None:
            try:
                window = max(0, int(days))
            except (TypeError, ValueError):
                window = 0
            moment = _parse_moment(item.get("updated_at"))
            if moment is None:
                continue
            if (moment_now - moment).total_seconds() > window * 86400:
                continue
        result.append(item)
    return result


def _sum_optional(values: list[int | None]) -> int | None:
    known = [v for v in values if v is not None]
    if not known:
        return None
    return sum(known)


def summarize(sessions: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate session metadata (counts, tokens, estimated cost).

    Token types are kept separate: cache tokens are NOT folded into
    input/output. Missing values propagate as ``None``, never as zero.
    """
    total_cost = 0.0
    has_cost = False
    per_model: dict[str, dict[str, Any]] = {}
    per_project: dict[str, dict[str, Any]] = {}
    for item in sessions:
        cost = item.get("cost_estimate")
        if isinstance(cost, bool):
            cost = None
        if isinstance(cost, (int, float)):
            total_cost += float(cost)
            has_cost = True
        model_key = item.get("model_id") or "(modelo desconocido)"
        model_entry = per_model.setdefault(model_key, {
            "model_id": item.get("model_id"),
            "provider_id": item.get("provider_id"),
            "sessions": 0,
        })
        model_entry["sessions"] += 1
        project_key = item.get("project") or "(sin proyecto)"
        project_entry = per_project.setdefault(project_key, {"sessions": 0})
        project_entry["sessions"] += 1
    return {
        "sessions": len(sessions),
        "tokens_input": _sum_optional(
            [s.get("tokens_input") for s in sessions]),
        "tokens_output": _sum_optional(
            [s.get("tokens_output") for s in sessions]),
        "tokens_reasoning": _sum_optional(
            [s.get("tokens_reasoning") for s in sessions]),
        "tokens_cache_read": _sum_optional(
            [s.get("tokens_cache_read") for s in sessions]),
        "tokens_cache_write": _sum_optional(
            [s.get("tokens_cache_write") for s in sessions]),
        "cost_estimate": total_cost if has_cost else None,
        "cost_label": COST_LABEL,
        "per_model": per_model,
        "per_project": per_project,
    }


def collect(executable: Path | str | None = None,
            db_path: Path | str | None = None,
            limit: int = _MAX_SESSIONS_CLI,
            timeout: int = 60) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Collect sessions from CLI, enriched with read-only SQLite.

    Returns ``(sessions, status)`` where status describes availability,
    the method used, any non-fatal warning and whether the inventory is
    proven complete (``complete_inventory``). Only a proven-complete
    inventory may be used to prune cached sessions that disappeared;
    any failure, truncation or ambiguity yields ``False`` and callers
    must then keep previous records. Never raises for degradation
    causes (missing executable, CLI failure, DB issues); only
    unexpected programming errors propagate.
    """
    try:
        exe = Path(executable) if executable else find_executable()
    except Exception:  # noqa: BLE001 - collect() degrada sin lanzar (contrato)
        exe = None
    if exe is None or not exe.exists():
        # Degraded local-data mode: no CLI, but a readable local DB still
        # yields sessions. Genuine absence (no DB) keeps not_installed;
        # DB access/schema problems get their own error reason, never
        # reported as a missing installation.
        try:
            degraded_db = Path(db_path).expanduser() if db_path else \
                default_db_path()
        except Exception:  # noqa: BLE001 - collect() degrada sin lanzar (contrato)
            degraded_db = None
        if degraded_db is not None:
            try:
                if degraded_db.is_file():
                    try:
                        enriched, sqlite_complete = sqlite_inventory(
                            degraded_db, limit=max(
                                limit * 4, _MAX_SESSIONS_INVENTORY))
                    except OpencodeSchemaError as exc:
                        return [], {"available": False,
                                    "reason": "db_error",
                                    "method": "none",
                                    "warning": f"Base local no válida: {exc}",
                                    "version": None,
                                    "db_path": None,
                                    "complete_inventory": False}
                    except OpencodeError as exc:
                        return [], {"available": False,
                                    "reason": "db_unreadable",
                                    "method": "none",
                                    "warning": f"No se pudo leer la base local: {exc}",
                                    "version": None,
                                    "db_path": None,
                                    "complete_inventory": False}
                    sessions = merge_sessions([], enriched)
                    return sessions, {
                        "available": True,
                        "reason": "cli_missing_db_only",
                        "method": "sqlite",
                        "warning": _CLI_DEGRADED_WARNING,
                        "version": None,
                        "db_path": str(degraded_db),
                        "complete_inventory": bool(sqlite_complete),
                    }
            except OSError:
                pass
        return [], {"available": False,
                    "reason": "not_installed",
                    "method": "none",
                    "warning": None,
                    "version": None,
                    "db_path": None,
                    "complete_inventory": False}
    version = get_version(exe, timeout=min(timeout, 15))
    cli_limit = _clamp_limit(limit, _MAX_SESSIONS_CLI)
    try:
        cli_raw = list_sessions_cli(exe, limit=cli_limit, timeout=timeout)
        cli_ok = True
        cli_warning = None
    except OpencodeError as exc:
        cli_raw = []
        cli_ok = False
        cli_warning = str(exc)
    # The CLI honours "-n N most recent": fewer rows than requested
    # proves nothing was left out. Exactly N rows is ambiguous (there
    # may be more) and therefore never counts as complete.
    cli_complete = cli_ok and len(cli_raw) < cli_limit
    try:
        resolved_db = Path(db_path).expanduser() if db_path else \
            resolve_db_path(exe, timeout=min(timeout, 15))
    except Exception:  # noqa: BLE001 - collect() degrada sin lanzar (contrato)
        resolved_db = None
    enriched_all: list[dict[str, Any]] = []
    sqlite_complete = False
    db_warning = None
    if resolved_db is not None and resolved_db.is_file():
        try:
            enriched_all, sqlite_complete = sqlite_inventory(
                resolved_db, limit=max(
                    limit * 4, _MAX_SESSIONS_INVENTORY))
        except OpencodeError as exc:
            db_warning = str(exc)
    sessions = merge_sessions(
        [s for r in cli_raw if (s := normalize_session(r)) is not None],
        enriched_all,
    )
    # Sessions known only to SQLite (beyond the CLI limit window) still
    # count: cli_raw is capped, the DB read is wider.
    #
    # Pruning rule: only a proven-complete source justifies treating an
    # absent id as deleted. A complete SQLite read covers every session;
    # a complete CLI read does too. Anything else -> keep old records.
    complete_inventory = bool(cli_complete or sqlite_complete)
    warnings = "; ".join(
        w for w in (cli_warning, db_warning) if w)
    status = {
        "available": True,
        "reason": None if cli_ok else "cli_failed",
        "method": "cli+sqlite" if enriched_all else "cli",
        "warning": warnings or None,
        "version": version,
        "db_path": str(resolved_db) if resolved_db else None,
        "complete_inventory": complete_inventory,
    }
    return sessions, status
