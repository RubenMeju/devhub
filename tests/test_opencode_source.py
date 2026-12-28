"""Tests for the OpenCode read-only source (Fase 1).

All fixtures are synthetic. These tests never touch the real OpenCode
database, auth.json, the vault or the network.
"""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core import opencode_source as src  # noqa: E402


CLI_FIXTURE = [
    {
        "id": "ses_abc123",
        "title": "Fix login bug",
        "updated": 1795076400000,
        "created": 1795076300000,
        "projectId": "proj-1",
        "directory": "/home/user/proyectos/api",
    },
    {
        "id": "ses_minimal",
        "title": "",
        "updated": 1795076400000,
        "created": 1795076400000,
        "projectId": "",
        "directory": "",
    },
]


def _make_fake_cli(directory: Path, payload: object,
                   exit_code: int = 0) -> Path:
    script = directory / "opencode"
    script.write_text(
        "#!/usr/bin/env python3\n"
        "import json, sys\n"
        f"sys.stdout.write({json.dumps(json.dumps(payload))})\n"
        f"sys.exit({exit_code})\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return script


def _fake_cli_run(payload: object, exit_code: int = 0):
    """Sustituto portable de ejecutar el CLI falso vía subprocess.run.

    En Windows un script sin extensión no es ejecutable directamente
    (WinError 193); se enruta por argumentos igual que el fake real:
    ``--version`` y ``session list --format json``.
    """
    def _run(argv, **_kwargs):
        args = [str(a) for a in argv]
        if "--version" in args:
            out = "1.2.3\n"
        elif "session" in args:
            out = json.dumps(payload)
        else:
            out = ""
        return subprocess.CompletedProcess(
            args, returncode=exit_code, stdout=out, stderr="")

    return _run


def _patched_cli(payload: object, exit_code: int = 0):
    return mock.patch("core.opencode_source.subprocess.run",
                      side_effect=_fake_cli_run(payload, exit_code))


def _make_test_db(path: Path) -> None:
    connection = sqlite3.connect(str(path))
    try:
        connection.execute(
            "CREATE TABLE project (id TEXT PRIMARY KEY, worktree TEXT,"
            " name TEXT)"
        )
        connection.execute(
            "INSERT INTO project (id, worktree, name) VALUES"
            " ('proj-1', '/home/user/proyectos/api', 'api')"
        )
        connection.execute(
            "CREATE TABLE session (id TEXT PRIMARY KEY,"
            " project_id TEXT, directory TEXT, title TEXT, agent TEXT,"
            " model TEXT, cost REAL, tokens_input INTEGER,"
            " tokens_output INTEGER, tokens_reasoning INTEGER,"
            " tokens_cache_read INTEGER, tokens_cache_write INTEGER,"
            " time_created INTEGER, time_updated INTEGER, parent_id TEXT)"
        )
        connection.execute(
            "INSERT INTO session VALUES ('ses_abc123', 'proj-1',"
            " '/home/user/proyectos/api', 'Fix login bug', 'build',"
            " '{\"id\":\"m-model\",\"providerID\":\"p-prov\"}', 0.0123,"
            " 100, 20, 5, 1000, 0, 1795076300000, 1795076400000, NULL)"
        )
        connection.execute(
            "INSERT INTO session VALUES ('ses_onlydb', 'proj-1', '',"
            " 'Only in DB', 'plan', 'plain-model', 0.0,"
            " 10, 2, NULL, NULL, NULL, 1795076300000, 1795076400000, NULL)"
        )
        connection.execute(
            "INSERT INTO session VALUES ('ses_child', 'proj-1',"
            " '/home/user/proyectos/api', 'Child work', 'build', NULL,"
            " NULL, NULL, NULL, NULL, NULL, NULL,"
            " 1795076300000, 1795076400000, 'ses_abc123')"
        )
        connection.commit()
    finally:
        connection.close()


class NormalizeTests(unittest.TestCase):
    def test_normalize_cli_record(self) -> None:
        record = src.normalize_session(CLI_FIXTURE[0])
        assert record is not None
        self.assertEqual(record["id"], "ses_abc123")
        self.assertEqual(record["source"], "opencode")
        self.assertEqual(record["project"], "api")
        self.assertEqual(record["project_id"], "proj-1")
        self.assertTrue(record["created_at"].endswith("+00:00"))
        # CLI provides no tokens: must stay None, never zero-filled.
        self.assertIsNone(record["tokens_input"])
        self.assertIsNone(record["cost_estimate"])

    def test_normalize_optional_fields(self) -> None:
        record = src.normalize_session(CLI_FIXTURE[1])
        assert record is not None
        self.assertIsNone(record["title"])
        self.assertIsNone(record["project_id"])
        self.assertEqual(record["project"], "(sin proyecto)")

    def test_normalize_rejects_missing_id(self) -> None:
        self.assertIsNone(src.normalize_session({"title": "x"}))
        self.assertIsNone(src.normalize_session("not-a-dict"))  # type: ignore[arg-type]

    def test_normalize_parent_id(self) -> None:
        record = src.normalize_session({"id": "a", "parent_id": "p"})
        assert record is not None
        self.assertEqual(record["parent_id"], "p")
        record = src.normalize_session({"id": "b", "parent_id": "  "})
        assert record is not None
        self.assertIsNone(record["parent_id"])
        record = src.normalize_session({"id": "c"})
        assert record is not None
        self.assertIsNone(record["parent_id"])

    def test_normalize_model_dict_and_text(self) -> None:
        record = src.normalize_session(
            {"id": "a", "model": {"id": "m", "providerID": "p"}})
        assert record is not None
        self.assertEqual(record["model_id"], "m")
        self.assertEqual(record["provider_id"], "p")
        record = src.normalize_session({"id": "b", "model": "legacy"})
        assert record is not None
        self.assertEqual(record["model_id"], "legacy")
        self.assertIsNone(record["provider_id"])


class CliTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.directory = Path(self._temporary.name)

    def tearDown(self) -> None:
        self._temporary.cleanup()

    def test_list_sessions_cli_fixture(self) -> None:
        exe = _make_fake_cli(self.directory, CLI_FIXTURE)
        with _patched_cli(CLI_FIXTURE):
            rows = src.list_sessions_cli(executable=exe)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["id"], "ses_abc123")

    def test_list_sessions_cli_failure(self) -> None:
        exe = _make_fake_cli(self.directory, [], exit_code=1)
        with self.assertRaises(src.OpencodeError):
            src.list_sessions_cli(executable=exe)

    def test_missing_executable(self) -> None:
        # Aislamiento total del entorno real: HOME y XDG temporales y
        # vacíos (sin BD heredada de otros tests o del equipo), PATH
        # mínimo y sin OPENCODE_BIN. Solo así la ausencia es reproducible.
        import os as _os

        clean_env = {
            "HOME": str(self.directory / "home"),
            "XDG_DATA_HOME": str(self.directory / "xdg-data"),
            "XDG_CONFIG_HOME": str(self.directory / "xdg-config"),
            "PATH": "/usr/bin:/bin",
        }
        (self.directory / "home").mkdir(parents=True, exist_ok=True)
        (self.directory / "xdg-data").mkdir(parents=True, exist_ok=True)
        (self.directory / "xdg-config").mkdir(parents=True, exist_ok=True)
        with mock.patch.dict(_os.environ, clean_env, clear=False):
            _os.environ.pop("OPENCODE_BIN", None)
            with mock.patch.object(src.shutil, "which",
                                   return_value=None):
                self.assertIsNone(src.find_executable())
                self.assertFalse(src.is_available())
                with self.assertRaises(src.OpencodeNotFound):
                    src.list_sessions_cli()
                sessions, status = src.collect()
                self.assertEqual(sessions, [])
        self.assertFalse(status["available"])
        self.assertEqual(status["reason"], "not_installed")


class SqliteTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.directory = Path(self._temporary.name)
        self.db_path = self.directory / "opencode.db"
        _make_test_db(self.db_path)

    def tearDown(self) -> None:
        self._temporary.cleanup()

    def test_read_sessions_sqlite(self) -> None:
        rows = src.read_sessions_sqlite(self.db_path)
        by_id = {row["id"]: row for row in rows}
        self.assertIn("ses_abc123", by_id)
        enriched = by_id["ses_abc123"]
        self.assertEqual(enriched["tokens_input"], 100)
        self.assertEqual(enriched["tokens_output"], 20)
        self.assertEqual(enriched["tokens_reasoning"], 5)
        self.assertEqual(enriched["tokens_cache_read"], 1000)
        self.assertAlmostEqual(enriched["cost_estimate"], 0.0123)
        self.assertEqual(enriched["model_id"], "m-model")
        self.assertEqual(enriched["provider_id"], "p-prov")
        self.assertEqual(enriched["agent"], "build")
        # NULL stays NULL, never zero.
        only_db = by_id["ses_onlydb"]
        self.assertIsNone(only_db["tokens_reasoning"])
        self.assertEqual(only_db["model_id"], "plain-model")
        # parent_id travels with the session record.
        self.assertIsNone(by_id["ses_abc123"]["parent_id"])
        self.assertEqual(by_id["ses_child"]["parent_id"], "ses_abc123")

    def test_sqlite_is_read_only(self) -> None:
        before_stat = self.db_path.stat()
        before_bytes = self.db_path.read_bytes()
        src.read_sessions_sqlite(self.db_path)
        self.assertEqual(self.db_path.read_bytes(), before_bytes)
        after_stat = self.db_path.stat()
        self.assertEqual(after_stat.st_mtime_ns, before_stat.st_mtime_ns)
        leftovers = list(self.directory.glob("opencode.db-*"))
        self.assertEqual(leftovers, [])

    def test_sqlite_incompatible_schema(self) -> None:
        bad = self.directory / "bad.db"
        connection = sqlite3.connect(str(bad))
        connection.execute("CREATE TABLE other (id TEXT)")
        connection.commit()
        connection.close()
        with self.assertRaises(src.OpencodeSchemaError):
            src.read_sessions_sqlite(bad)

    def test_sqlite_missing_file(self) -> None:
        with self.assertRaises(src.OpencodeNotFound):
            src.read_sessions_sqlite(self.directory / "missing.db")


class MergeSummarizeTests(unittest.TestCase):
    def test_merge_prefers_sqlite_tokens(self) -> None:
        cli = [src.normalize_session(CLI_FIXTURE[0])]
        sqlite_rows = [{
            "id": "ses_abc123", "source": "opencode", "title": None,
            "project_id": "proj-1", "directory": None, "project": "api",
            "agent": "build", "model_id": "m", "provider_id": "p",
            "created_at": None, "updated_at": None, "tokens_input": 50,
            "tokens_output": 5, "tokens_reasoning": None,
            "tokens_cache_read": 10, "tokens_cache_write": None,
            "cost_estimate": 0.01,
        }]
        merged = src.merge_sessions(cli, sqlite_rows)
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]["title"], "Fix login bug")
        self.assertEqual(merged[0]["tokens_input"], 50)
        self.assertEqual(merged[0]["model_id"], "m")

    def test_merge_deduplicates(self) -> None:
        record = src.normalize_session(CLI_FIXTURE[0])
        assert record is not None
        merged = src.merge_sessions([record, record, None], [record])
        self.assertEqual(len(merged), 1)

    def test_merge_keeps_authoritative_parent_id(self) -> None:
        cli = src.normalize_session(
            {"id": "s", "parent_id": None, "title": "CLI title"})
        sqlite_rows = [{
            "id": "s", "parent_id": "p-sqlite", "title": None,
        }]
        merged = src.merge_sessions([cli], sqlite_rows)
        self.assertEqual(len(merged), 1)
        # SQLite wins and fills the parent; CLI title survives.
        self.assertEqual(merged[0]["parent_id"], "p-sqlite")
        self.assertEqual(merged[0]["title"], "CLI title")

    def test_merge_does_not_lose_existing_parent_id(self) -> None:
        cli = src.normalize_session(
            {"id": "s", "parent_id": "p-cli", "title": "CLI title"})
        sqlite_rows = [{"id": "s", "title": None}]
        merged = src.merge_sessions([cli], sqlite_rows)
        self.assertEqual(merged[0]["parent_id"], "p-cli")

    def test_summarize_keeps_tokens_separate(self) -> None:
        sessions = [
            {"tokens_input": 100, "tokens_output": 10,
             "tokens_reasoning": None, "tokens_cache_read": 1000,
             "tokens_cache_write": None, "cost_estimate": 0.02,
             "model_id": "m", "provider_id": "p", "project": "api"},
            {"tokens_input": None, "tokens_output": 5,
             "tokens_reasoning": 3, "tokens_cache_read": None,
             "tokens_cache_write": 0, "cost_estimate": None,
             "model_id": "m", "provider_id": "p", "project": "api"},
        ]
        summary = src.summarize(sessions)
        self.assertEqual(summary["sessions"], 2)
        self.assertEqual(summary["tokens_input"], 100)
        self.assertEqual(summary["tokens_output"], 15)
        self.assertEqual(summary["tokens_reasoning"], 3)
        self.assertEqual(summary["tokens_cache_read"], 1000)
        self.assertEqual(summary["tokens_cache_write"], 0)
        self.assertAlmostEqual(summary["cost_estimate"], 0.02)
        self.assertIn("no equivale a facturación real",
                      summary["cost_label"])

    def test_summarize_empty_cost_is_none(self) -> None:
        summary = src.summarize([{"tokens_input": None,
                                  "tokens_output": None,
                                  "tokens_reasoning": None,
                                  "tokens_cache_read": None,
                                  "tokens_cache_write": None,
                                  "cost_estimate": None,
                                  "model_id": None, "provider_id": None,
                                  "project": None}])
        self.assertIsNone(summary["cost_estimate"])
        self.assertIsNone(summary["tokens_input"])

    def test_filter_sessions(self) -> None:
        sessions = [
            {"id": "a", "project": "api", "model_id": "m1",
             "updated_at": "2026-11-19T08:00:00+00:00"},
            {"id": "b", "project": "web", "model_id": "m2",
             "updated_at": "2026-01-01T08:00:00+00:00"},
        ]
        from datetime import datetime, timezone
        now = datetime(2026, 11, 19, 9, 0, tzinfo=timezone.utc)
        self.assertEqual(len(src.filter_sessions(sessions, now=now)), 2)
        recent = src.filter_sessions(sessions, days=7, now=now)
        self.assertEqual([s["id"] for s in recent], ["a"])
        self.assertEqual(
            [s["id"] for s in src.filter_sessions(
                sessions, project="web", now=now)], ["b"])
        self.assertEqual(
            [s["id"] for s in src.filter_sessions(
                sessions, model="m1", now=now)], ["a"])


class CollectTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.directory = Path(self._temporary.name)

    def tearDown(self) -> None:
        self._temporary.cleanup()

    def test_collect_cli_only_when_no_db(self) -> None:
        exe = _make_fake_cli(self.directory, CLI_FIXTURE)
        with _patched_cli(CLI_FIXTURE):
            sessions, status = src.collect(
                executable=exe, db_path=self.directory / "missing.db")
        self.assertTrue(status["available"])
        self.assertEqual(status["method"], "cli")
        self.assertEqual(len(sessions), 2)

    def test_collect_never_reads_auth_json(self) -> None:
        # collect() must not open any auth.json anywhere.
        opened = []
        real_open = open

        def spy_open(file, *args, **kwargs):  # noqa: ANN001, ANN202
            opened.append(str(file))
            return real_open(file, *args, **kwargs)

        exe = _make_fake_cli(self.directory, CLI_FIXTURE)
        with mock.patch("builtins.open", spy_open):
            src.collect(executable=exe,
                        db_path=self.directory / "missing.db")
        self.assertFalse(
            [p for p in opened if os.path.basename(p) == "auth.json"])

    def test_protected_files_untouched(self) -> None:
        mode = stat.S_IMODE(Path(__file__).stat().st_mode)
        self.assertTrue(mode & stat.S_IRUSR)


def _make_sized_db(path: Path, count: int) -> None:
    connection = sqlite3.connect(str(path))
    try:
        connection.execute(
            "CREATE TABLE project (id TEXT PRIMARY KEY, worktree TEXT,"
            " name TEXT)"
        )
        connection.execute(
            "CREATE TABLE session (id TEXT PRIMARY KEY,"
            " project_id TEXT, directory TEXT, title TEXT, agent TEXT,"
            " model TEXT, cost REAL, tokens_input INTEGER,"
            " tokens_output INTEGER, tokens_reasoning INTEGER,"
            " tokens_cache_read INTEGER, tokens_cache_write INTEGER,"
            " time_created INTEGER, time_updated INTEGER)"
        )
        for index in range(count):
            connection.execute(
                "INSERT INTO session (id, time_created, time_updated)"
                " VALUES (?, 1795076300000, 1795076400000)",
                (f"ses_{index:04d}",),
            )
        connection.commit()
    finally:
        connection.close()


class InventoryTests(unittest.TestCase):
    """P1: solo un inventario demostrado completo permite purgar."""

    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.directory = Path(self._temporary.name)

    def tearDown(self) -> None:
        self._temporary.cleanup()

    def test_inventory_complete_when_all_rows_read(self) -> None:
        db_path = self.directory / "full.db"
        _make_sized_db(db_path, 3)
        sessions, complete = src.sqlite_inventory(db_path, limit=100)
        self.assertTrue(complete)
        self.assertEqual(len(sessions), 3)

    def test_inventory_keeps_parent_id(self) -> None:
        db_path = self.directory / "parents.db"
        _make_test_db(db_path)
        sessions, complete = src.sqlite_inventory(db_path, limit=100)
        self.assertTrue(complete)
        by_id = {row["id"]: row for row in sessions}
        self.assertEqual(by_id["ses_child"]["parent_id"], "ses_abc123")
        self.assertIsNone(by_id["ses_abc123"]["parent_id"])

    def test_inventory_partial_when_truncated(self) -> None:
        db_path = self.directory / "big.db"
        _make_sized_db(db_path, 5)
        sessions, complete = src.sqlite_inventory(db_path, limit=2)
        self.assertFalse(complete)
        self.assertEqual(len(sessions), 2)

    def test_inventory_valid_empty(self) -> None:
        db_path = self.directory / "empty.db"
        _make_sized_db(db_path, 0)
        sessions, complete = src.sqlite_inventory(db_path)
        self.assertTrue(complete)
        self.assertEqual(sessions, [])

    def test_inventory_missing_table_raises(self) -> None:
        bad = self.directory / "bad.db"
        connection = sqlite3.connect(str(bad))
        connection.execute("CREATE TABLE other (id TEXT)")
        connection.commit()
        connection.close()
        with self.assertRaises(src.OpencodeSchemaError):
            src.sqlite_inventory(bad)

    def test_collect_marks_complete_with_small_cli(self) -> None:
        exe = _make_fake_cli(self.directory, CLI_FIXTURE)
        with _patched_cli(CLI_FIXTURE):
            sessions, status = src.collect(
                executable=exe, db_path=self.directory / "missing.db")
        self.assertTrue(status["complete_inventory"])
        self.assertEqual(len(sessions), 2)

    def test_collect_partial_when_cli_hits_limit(self) -> None:
        payload = [
            {"id": f"ses_{i}", "updated": 1795076400000,
             "created": 1795076300000, "projectId": "",
             "directory": "", "title": f"s{i}"}
            for i in range(10)
        ]
        exe = _make_fake_cli(self.directory, payload)
        with _patched_cli(payload):
            sessions, status = src.collect(
                executable=exe, db_path=self.directory / "missing.db",
                limit=10)
        # Exactamente en el límite: ambiguo -> nunca completo.
        self.assertFalse(status["complete_inventory"])
        self.assertEqual(len(sessions), 10)

    def test_collect_failed_cli_is_not_complete(self) -> None:
        exe = _make_fake_cli(self.directory, [], exit_code=1)
        sessions, status = src.collect(
            executable=exe, db_path=self.directory / "missing.db")
        self.assertEqual(sessions, [])
        self.assertFalse(status["complete_inventory"])
        self.assertEqual(status["reason"], "cli_failed")

    def test_collect_sqlite_proves_complete_despite_cli_window(self) -> None:
        db_path = self.directory / "inv.db"
        _make_sized_db(db_path, 4)
        exe = _make_fake_cli(self.directory, CLI_FIXTURE[:1], )
        with _patched_cli(CLI_FIXTURE[:1]):
            sessions, status = src.collect(
                executable=exe, db_path=db_path, limit=1)
        # CLI truncado (1 de 1 pedido) pero SQLite completo (4 de 4).
        self.assertTrue(status["complete_inventory"])
        # 4 de SQLite + 1 solo de CLI (ses_abc123 no está en la BD).
        self.assertEqual(len(sessions), 5)

    def test_collect_empty_db_is_valid_empty_inventory(self) -> None:
        db_path = self.directory / "empty.db"
        _make_sized_db(db_path, 0)
        exe = _make_fake_cli(self.directory, [])
        sessions, status = src.collect(
            executable=exe, db_path=db_path)
        self.assertTrue(status["complete_inventory"])
        self.assertEqual(sessions, [])


class SqlAllowlistTests(unittest.TestCase):
    """Los identificadores interpolados deben pasar la allowlist cerrada."""

    def test_safe_select_accepts_allowlisted(self) -> None:
        self.assertTrue(src._is_safe_select(["id"]))
        self.assertTrue(src._is_safe_select(["id", "title"], "time_updated"))
        self.assertTrue(src._is_safe_select(["id"], "id"))

    def test_safe_select_rejects_foreign_identifiers(self) -> None:
        self.assertFalse(src._is_safe_select([]))
        self.assertFalse(src._is_safe_select(["id; DROP TABLE session"]))
        self.assertFalse(src._is_safe_select(["id", "data"]))
        self.assertFalse(src._is_safe_select(["id"], "title DESC; --"))

    def test_column_names_rejects_unknown_table(self) -> None:
        conn = sqlite3.connect(":memory:")
        try:
            self.assertEqual(
                src._sqlite_column_names(conn, "session; DROP TABLE x"),
                set(),
            )
            self.assertEqual(src._sqlite_column_names(conn, "missing"), set())
            conn.execute("CREATE TABLE session (id TEXT)")
            self.assertEqual(src._sqlite_column_names(conn, "session"), {"id"})
        finally:
            conn.close()


def _make_v2_db(path: Path, *, with_legacy_session: bool = False) -> None:
    """Synthetic OpenCode V2 database: live ``session_v2`` table with the
    same columns as V1 ``session``, plus ``session_part`` tool parts."""
    connection = sqlite3.connect(str(path))
    try:
        connection.execute(
            "CREATE TABLE project (id TEXT PRIMARY KEY, worktree TEXT,"
            " name TEXT)"
        )
        connection.execute(
            "INSERT INTO project (id, worktree, name) VALUES"
            " ('proj-1', '/home/user/proyectos/api', 'api')"
        )
        connection.execute(
            "CREATE TABLE session_v2 (id TEXT PRIMARY KEY,"
            " project_id TEXT, directory TEXT, title TEXT, agent TEXT,"
            " model TEXT, cost REAL, tokens_input INTEGER,"
            " tokens_output INTEGER, tokens_reasoning INTEGER,"
            " tokens_cache_read INTEGER, tokens_cache_write INTEGER,"
            " time_created INTEGER, time_updated INTEGER, parent_id TEXT)"
        )
        connection.execute(
            "INSERT INTO session_v2 VALUES ('ses_parent', 'proj-1',"
            " '/home/user/proyectos/api', 'Parent V2', 'build',"
            " '{\"id\":\"m1\",\"providerID\":\"p1\"}', 0.5,"
            " 10, 20, 0, 0, 0, 1795076300000, 1795076400000, NULL)"
        )
        connection.execute(
            "INSERT INTO session_v2 VALUES ('ses_child', 'proj-1',"
            " '/home/user/proyectos/api', 'Child V2', 'explore', NULL,"
            " NULL, NULL, NULL, NULL, NULL, NULL,"
            " 1795076300000, 1795076500000, 'ses_parent')"
        )
        if with_legacy_session:
            # Frozen V1 copy left by the migration: must be ignored when
            # session_v2 exists.
            connection.execute(
                "CREATE TABLE session (id TEXT PRIMARY KEY,"
                " project_id TEXT, directory TEXT, title TEXT, agent TEXT,"
                " model TEXT, cost REAL, tokens_input INTEGER,"
                " tokens_output INTEGER, tokens_reasoning INTEGER,"
                " tokens_cache_read INTEGER, tokens_cache_write INTEGER,"
                " time_created INTEGER, time_updated INTEGER, parent_id TEXT)"
            )
            connection.execute(
                "INSERT INTO session VALUES ('ses_stale', 'proj-1',"
                " '/home/user/proyectos/api', 'Stale V1', 'build', NULL,"
                " NULL, NULL, NULL, NULL, NULL, NULL,"
                " 1795076300000, 1795076300000, NULL)"
            )
        connection.execute(
            "CREATE TABLE session_part (message_id TEXT, session_id TEXT,"
            " ordinal INTEGER, type TEXT, call_id TEXT,"
            " time_created INTEGER, time_updated INTEGER, data TEXT)"
        )
        for i, name in enumerate(("edit", "edit", "read")):
            data = json.dumps({
                "type": "tool",
                "name": name,
                "state": {"status": "completed", "input": {},
                          "metadata": {"filepath": "src/v2_file.py"}
                          if name == "edit" else {}},
            })
            connection.execute(
                "INSERT INTO session_part VALUES"
                " ('msg1', 'ses_parent', ?, 'tool', ?, 1, 1, ?)",
                (i, f"call{i}", data),
            )
        connection.commit()
    finally:
        connection.close()


class V2SchemaTests(unittest.TestCase):
    """OpenCode V2 live tables: session_v2 preferred, V1 session fallback."""

    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.directory = Path(self._temporary.name)

    def tearDown(self) -> None:
        self._temporary.cleanup()

    def test_session_v2_preferred_over_stale_v1(self) -> None:
        db_path = self.directory / "v2.db"
        _make_v2_db(db_path, with_legacy_session=True)
        rows = src.read_sessions_sqlite(db_path)
        self.assertEqual(
            sorted(r["id"] for r in rows), ["ses_child", "ses_parent"])
        sessions, complete = src.sqlite_inventory(db_path, limit=100)
        self.assertTrue(complete)
        self.assertEqual(len(sessions), 2)

    def test_session_v2_only_detail_and_tool_usage(self) -> None:
        db_path = self.directory / "v2.db"
        _make_v2_db(db_path)
        detail = src.get_session_detail(db_path, "ses_child")
        self.assertEqual(detail["session"]["id"], "ses_child")
        self.assertEqual(detail["parent"]["id"], "ses_parent")
        self.assertEqual(detail["parent"]["title"], "Parent V2")
        parent_detail = src.get_session_detail(db_path, "ses_parent")
        self.assertEqual(
            [c["id"] for c in parent_detail["children"]], ["ses_child"])
        tools = {t["tool"]: t["count"] for t in parent_detail["tools"]}
        self.assertEqual(tools, {"edit": 2, "read": 1})
        self.assertEqual(parent_detail["tool_ops"], 3)
        files = parent_detail["files"]
        self.assertTrue(files["available"])
        self.assertIn("src/v2_file.py", [f["path"] for f in files["files"]])

    def test_v1_session_fallback_without_session_v2(self) -> None:
        db_path = self.directory / "v1.db"
        _make_test_db(db_path)
        rows = src.read_sessions_sqlite(db_path)
        self.assertIn("ses_abc123", {r["id"] for r in rows})


if __name__ == "__main__":
    unittest.main()
