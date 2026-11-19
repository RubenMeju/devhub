"""Tests for Fase 1: file-truncation fix + get_session_todos().

All fixtures are synthetic with temporary databases. These tests never
touch the real OpenCode database, auth.json, the vault or the network.
"""

from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core import opencode_source as src  # noqa: E402

SECRET_MSG = "SECRET_MSG_9f1a_TODOS"
SECRET_ARG = "SECRET_TOOL_ARG_7b2c_TODOS"
SECRET_PATCH = "SECRET_PATCH_CONTENT_4d1e_TODOS"
SECRET_INPUT = "SECRET_TOOL_INPUT_1a2b_TODOS"
SECRET_OUTPUT = "SECRET_TOOL_OUTPUT_3c4d_TODOS"
SECRET_DIFF = "SECRET_METADATA_DIFF_5e6f_TODOS"
SECRET_OTHER_SESSION = "SECRET_OTHER_SESSION_ab12_TODOS"


def _make_session_with_parts(path: Path, session_id: str = "s1",
                             directory: str = "/tmp/api") -> None:
    connection = sqlite3.connect(str(path))
    try:
        connection.execute(
            "CREATE TABLE session (id TEXT PRIMARY KEY, directory TEXT)"
        )
        connection.execute(
            "INSERT INTO session VALUES (?, ?)", (session_id, directory)
        )
        connection.execute(
            "CREATE TABLE part (id TEXT PRIMARY KEY, session_id TEXT,"
            " data TEXT)"
        )
        connection.commit()
    finally:
        connection.close()


def _add_file_part(path: Path, pid: str, session_id: str,
                   payload: dict) -> None:
    connection = sqlite3.connect(str(path))
    try:
        connection.execute(
            "INSERT INTO part VALUES (?, ?, ?)",
            (pid, session_id, json.dumps(payload)),
        )
        connection.commit()
    finally:
        connection.close()


def _edit_payload(abs_path: str) -> dict:
    return {"type": "tool", "tool": "edit",
            "state": {"metadata": {"filediff": {"file": abs_path,
                                                "patch": "x"}}}}


def _write_payload(rel_path: str) -> dict:
    return {"type": "tool", "tool": "write",
            "state": {"metadata": {"filepath": rel_path}}}


def _make_todo_db(path: Path, session_ids=("ses_main",),
                  with_extra_tables: bool = False) -> None:
    connection = sqlite3.connect(str(path))
    try:
        connection.execute(
            "CREATE TABLE session (id TEXT PRIMARY KEY, directory TEXT)"
        )
        for sid in session_ids:
            connection.execute(
                "INSERT INTO session VALUES (?, '/tmp/api')", (sid,))
        connection.execute(
            "CREATE TABLE todo (session_id TEXT, content TEXT,"
            " status TEXT, priority TEXT, position INTEGER,"
            " time_created INTEGER, time_updated INTEGER,"
            " PRIMARY KEY (session_id, position))"
        )
        if with_extra_tables:
            connection.execute(
                "CREATE TABLE message (id TEXT PRIMARY KEY,"
                " session_id TEXT, data TEXT)"
            )
            connection.execute(
                "INSERT INTO message VALUES ('m1', 'ses_main', ?)",
                (SECRET_MSG,),
            )
            connection.execute(
                "CREATE TABLE part (id TEXT PRIMARY KEY,"
                " session_id TEXT, data TEXT)"
            )
            connection.execute(
                "INSERT INTO part VALUES ('p1', 'ses_main', ?)",
                (json.dumps({"type": "tool", "tool": "read",
                             "state": {"input": {"x": SECRET_ARG},
                                       "output": SECRET_OUTPUT}}),),
            )
            connection.execute(
                "CREATE TABLE event (id TEXT PRIMARY KEY,"
                " session_id TEXT, data TEXT)"
            )
            connection.execute(
                "INSERT INTO event VALUES ('e1', 'ses_main', ?)",
                (json.dumps({"prompt": SECRET_INPUT,
                             "patch": SECRET_PATCH,
                             "diff": SECRET_DIFF}),),
            )
        connection.commit()
    finally:
        connection.close()


def _insert_todo(path: Path, session_id: str, position,
                 content="task", status="pending",
                 priority="medium", created=1000, updated=2000) -> None:
    connection = sqlite3.connect(str(path))
    try:
        connection.execute(
            "INSERT INTO todo VALUES (?, ?, ?, ?, ?, ?, ?)",
            (session_id, content, status, priority, position,
             created, updated),
        )
        connection.commit()
    finally:
        connection.close()


def _all_strings(value) -> list:
    found = []
    if isinstance(value, str):
        found.append(value)
    elif isinstance(value, dict):
        for item in value.values():
            found.extend(_all_strings(item))
    elif isinstance(value, (list, tuple)):
        for item in value:
            found.extend(_all_strings(item))
    return found


class FilesNormalizationTruncationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.directory = Path(self._temporary.name)
        self.db_path = self.directory / "files.db"

    def tearDown(self) -> None:
        self._temporary.cleanup()

    def test_absolute_relative_collision(self) -> None:
        _make_session_with_parts(self.db_path, "s1", "/tmp/api")
        _add_file_part(self.db_path, "p1", "s1",
                       _edit_payload("/tmp/api/src/a.py"))
        _add_file_part(self.db_path, "p2", "s1",
                       _write_payload("src/a.py"))
        _add_file_part(self.db_path, "p3", "s1",
                       _edit_payload("/tmp/api/src/b.py"))
        detail = src.get_session_detail(self.db_path, "s1")
        files = detail["files"]
        self.assertTrue(files["available"])
        self.assertEqual([e["path"] for e in files["files"]],
                         ["src/a.py", "src/b.py"])
        self.assertEqual(files["count"], 2)
        self.assertFalse(files["truncated"])

    def test_dot_and_repeated_separators_collapse(self) -> None:
        _make_session_with_parts(self.db_path, "s1", "/tmp/api")
        _add_file_part(self.db_path, "p1", "s1",
                       _write_payload("./src/a.py"))
        _add_file_part(self.db_path, "p2", "s1",
                       _write_payload("src//a.py"))
        _add_file_part(self.db_path, "p3", "s1",
                       _edit_payload("/tmp/api/src/a.py"))
        detail = src.get_session_detail(self.db_path, "s1")
        files = detail["files"]
        self.assertEqual([e["path"] for e in files["files"]],
                         ["src/a.py"])
        self.assertEqual(files["count"], 1)
        self.assertFalse(files["truncated"])

    def test_duplicates_hiding_extra_unique_are_detected(self) -> None:
        # Old logic (DISTINCT+LIMIT on raws, dedupe after) reports
        # truncated=False here: the LIMIT window fills with variants
        # of a.py and never sees b.py. Correct behaviour is True.
        _make_session_with_parts(self.db_path, "s1", "/tmp/api")
        variants = ["/tmp/api/src/a.py", "src/a.py", "./src/a.py",
                    "src//a.py"]
        for i, raw in enumerate(variants):
            _add_file_part(self.db_path, f"p{i}", "s1",
                           _write_payload(raw))
        _add_file_part(self.db_path, "pb", "s1",
                       _edit_payload("/tmp/api/src/b.py"))
        with mock.patch.object(src, "_MAX_DETAIL_FILES", 1):
            detail = src.get_session_detail(self.db_path, "s1")
        files = detail["files"]
        self.assertTrue(files["available"])
        self.assertTrue(files["truncated"])
        self.assertEqual(files["count"], 1)
        self.assertEqual(len(files["files"]), 1)

    def test_many_raws_collapsing_to_few_uniques_not_truncated(self) -> None:
        _make_session_with_parts(self.db_path, "s1", "/tmp/api")
        for i in range(250):
            variant = ("/tmp/api/src/a.py" if i % 2 == 0
                       else "src/a.py")
            _add_file_part(self.db_path, f"p{i}", "s1",
                           _write_payload(variant))
        _add_file_part(self.db_path, "pb", "s1",
                       _edit_payload("/tmp/api/src/b.py"))
        with mock.patch.object(src, "_MAX_DETAIL_FILES", 200):
            detail = src.get_session_detail(self.db_path, "s1")
        files = detail["files"]
        self.assertTrue(files["available"])
        self.assertFalse(files["truncated"])
        self.assertEqual(files["count"], 2)

    def test_exactly_200_uniques_not_truncated(self) -> None:
        _make_session_with_parts(self.db_path, "s1", "/tmp/api")
        connection = sqlite3.connect(str(self.db_path))
        try:
            for i in range(200):
                connection.execute(
                    "INSERT INTO part VALUES (?, 's1', ?)",
                    (f"p{i}", json.dumps(
                        _edit_payload(f"/tmp/api/src/f{i:03d}.py"))),
                )
            connection.commit()
        finally:
            connection.close()
        detail = src.get_session_detail(self.db_path, "s1")
        files = detail["files"]
        self.assertTrue(files["available"])
        self.assertFalse(files["truncated"])
        self.assertEqual(files["count"], 200)
        self.assertEqual(len(files["files"]), 200)

    def test_more_than_200_uniques_truncated(self) -> None:
        _make_session_with_parts(self.db_path, "s1", "/tmp/api")
        connection = sqlite3.connect(str(self.db_path))
        try:
            for i in range(205):
                connection.execute(
                    "INSERT INTO part VALUES (?, 's1', ?)",
                    (f"p{i}", json.dumps(
                        _edit_payload(f"/tmp/api/src/g{i:03d}.py"))),
                )
            connection.commit()
        finally:
            connection.close()
        detail = src.get_session_detail(self.db_path, "s1")
        files = detail["files"]
        self.assertTrue(files["available"])
        self.assertTrue(files["truncated"])
        self.assertEqual(files["count"], 200)
        self.assertEqual(len(files["files"]), 200)

    def test_result_ordered_by_normalized_path(self) -> None:
        _make_session_with_parts(self.db_path, "s1", "/tmp/api")
        # Insert in reverse order; result must still be sorted.
        _add_file_part(self.db_path, "p1", "s1",
                       _write_payload("src/z.py"))
        _add_file_part(self.db_path, "p2", "s1",
                       _edit_payload("/tmp/api/src/a.py"))
        _add_file_part(self.db_path, "p3", "s1",
                       _edit_payload("/other/out.py"))
        detail = src.get_session_detail(self.db_path, "s1")
        paths = [e["path"] for e in detail["files"]["files"]]
        self.assertEqual(paths, sorted(paths))
        self.assertEqual(paths, ["../../other/out.py", "src/a.py",
                                 "src/z.py"])


class SessionTodosTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.directory = Path(self._temporary.name)
        self.db_path = self.directory / "todos.db"
        _make_todo_db(self.db_path, ("ses_main", "ses_other",))

    def tearDown(self) -> None:
        self._temporary.cleanup()

    def test_read_and_order_by_position(self) -> None:
        _insert_todo(self.db_path, "ses_main", 2, "third",
                     "pending", "low", 1000, 1001)
        _insert_todo(self.db_path, "ses_main", 0, "first",
                     "completed", "high", 1000, 1002)
        _insert_todo(self.db_path, "ses_main", 1, "second",
                     "in_progress", "medium", 1000, 1003)
        result = src.get_session_todos(self.db_path, "ses_main")
        self.assertTrue(result["available"])
        self.assertFalse(result["truncated"])
        self.assertEqual(result["count"], 3)
        self.assertEqual([t["position"] for t in result["todos"]],
                         [0, 1, 2])
        self.assertEqual([t["content"] for t in result["todos"]],
                         ["first", "second", "third"])
        first = result["todos"][0]
        self.assertEqual(first["status"], "completed")
        self.assertEqual(first["priority"], "high")
        self.assertEqual(first["created_at"], 1000)
        self.assertEqual(first["updated_at"], 1002)

    def test_isolation_between_sessions(self) -> None:
        _insert_todo(self.db_path, "ses_main", 0, "mine")
        _insert_todo(self.db_path, "ses_other", 0,
                     SECRET_OTHER_SESSION)
        result = src.get_session_todos(self.db_path, "ses_main")
        blob = "\n".join(_all_strings(result))
        self.assertIn("mine", blob)
        self.assertNotIn(SECRET_OTHER_SESSION, blob)
        self.assertEqual(result["count"], 1)

    def test_unknown_status_and_priority_preserved(self) -> None:
        _insert_todo(self.db_path, "ses_main", 0, "x",
                     "weird_state", "ultra")
        _insert_todo(self.db_path, "ses_main", 1, "y",
                     "completed", "high")
        result = src.get_session_todos(self.db_path, "ses_main")
        by_pos = {t["position"]: t for t in result["todos"]}
        self.assertEqual(by_pos[0]["status"], "weird_state")
        self.assertEqual(by_pos[0]["priority"], "ultra")
        self.assertEqual(by_pos[1]["status"], "completed")

    def test_empty_content_kept_with_placeholder(self) -> None:
        for pos, content in ((0, ""), (1, "   "), (2, None)):
            connection = sqlite3.connect(str(self.db_path))
            try:
                connection.execute(
                    "INSERT INTO todo VALUES (?, ?, ?, ?, ?, ?, ?)",
                    ("ses_main", content, "pending", "low", pos,
                     1000, 2000),
                )
                connection.commit()
            finally:
                connection.close()
        result = src.get_session_todos(self.db_path, "ses_main")
        self.assertEqual(result["count"], 3)
        for todo in result["todos"]:
            self.assertEqual(todo["content"], "(sin texto)")

    def test_session_without_todos(self) -> None:
        result = src.get_session_todos(self.db_path, "ses_main")
        self.assertTrue(result["available"])
        self.assertEqual(result["todos"], [])
        self.assertEqual(result["count"], 0)
        self.assertFalse(result["truncated"])

    def test_missing_todo_table(self) -> None:
        minimal = self.directory / "minimal.db"
        connection = sqlite3.connect(str(minimal))
        connection.execute(
            "CREATE TABLE session (id TEXT PRIMARY KEY)")
        connection.execute("INSERT INTO session VALUES ('s1')")
        connection.commit()
        connection.close()
        result = src.get_session_todos(minimal, "s1")
        self.assertFalse(result["available"])
        self.assertEqual(result["reason"],
                         src.TODO_UNAVAILABLE_NO_TABLE)

    def test_missing_columns_degrades(self) -> None:
        nocol = self.directory / "nocol.db"
        connection = sqlite3.connect(str(nocol))
        connection.execute(
            "CREATE TABLE session (id TEXT PRIMARY KEY)")
        connection.execute("INSERT INTO session VALUES ('s1')")
        connection.execute(
            "CREATE TABLE todo (session_id TEXT, status TEXT)")
        connection.commit()
        connection.close()
        result = src.get_session_todos(nocol, "s1")
        self.assertFalse(result["available"])
        self.assertEqual(result["reason"],
                         src.TODO_UNAVAILABLE_METADATA)

    def test_missing_time_columns_still_reads(self) -> None:
        no_time = self.directory / "notime.db"
        connection = sqlite3.connect(str(no_time))
        connection.execute(
            "CREATE TABLE session (id TEXT PRIMARY KEY)")
        connection.execute("INSERT INTO session VALUES ('s1')")
        connection.execute(
            "CREATE TABLE todo (session_id TEXT, content TEXT,"
            " status TEXT, priority TEXT, position INTEGER,"
            " PRIMARY KEY (session_id, position))"
        )
        connection.execute(
            "INSERT INTO todo VALUES ('s1', 't', 'pending',"
            " 'high', 0)")
        connection.commit()
        connection.close()
        result = src.get_session_todos(no_time, "s1")
        self.assertTrue(result["available"])
        self.assertEqual(result["count"], 1)
        self.assertIsNone(result["todos"][0]["created_at"])
        self.assertIsNone(result["todos"][0]["updated_at"])
        self.assertEqual(result["todos"][0]["content"], "t")

    def test_query_failure_degrades(self) -> None:
        class _BoomConnection:
            def execute(self, *args, **kwargs):
                raise sqlite3.Error("boom")

        with mock.patch.object(src, "_table_exists",
                               return_value=True), \
                mock.patch.object(src, "_sqlite_column_names",
                                  return_value={"session_id",
                                                "content", "status",
                                                "priority", "position",
                                                "time_created",
                                                "time_updated"}):
            result = src._read_session_todos(
                _BoomConnection(), "s1", 10)  # type: ignore[arg-type]
        self.assertFalse(result["available"])
        self.assertEqual(result["reason"], src.TODO_UNAVAILABLE_QUERY)

    def test_small_limit_truncation(self) -> None:
        for i in range(3):
            _insert_todo(self.db_path, "ses_main", i, f"t{i}")
        result = src.get_session_todos(self.db_path, "ses_main",
                                       limit=2)
        self.assertTrue(result["truncated"])
        self.assertEqual(result["count"], 2)
        self.assertEqual(len(result["todos"]), 2)
        self.assertEqual([t["position"] for t in result["todos"]],
                         [0, 1])

    def test_exactly_500_not_truncated(self) -> None:
        connection = sqlite3.connect(str(self.db_path))
        try:
            for i in range(500):
                connection.execute(
                    "INSERT INTO todo VALUES (?, ?, ?, ?, ?, ?, ?)",
                    ("ses_main", f"t{i}", "pending", "low", i,
                     1000, 2000),
                )
            connection.commit()
        finally:
            connection.close()
        result = src.get_session_todos(self.db_path, "ses_main")
        self.assertTrue(result["available"])
        self.assertFalse(result["truncated"])
        self.assertEqual(result["count"], 500)

    def test_more_than_500_truncated(self) -> None:
        connection = sqlite3.connect(str(self.db_path))
        try:
            for i in range(502):
                connection.execute(
                    "INSERT INTO todo VALUES (?, ?, ?, ?, ?, ?, ?)",
                    ("ses_main", f"task-{i}", "pending", "low", i,
                     1000, 2000),
                )
            connection.commit()
        finally:
            connection.close()
        result = src.get_session_todos(self.db_path, "ses_main")
        self.assertTrue(result["truncated"])
        self.assertEqual(result["count"], 500)
        self.assertEqual(len(result["todos"]), 500)
        self.assertEqual(result["todos"][0]["position"], 0)
        self.assertEqual(result["todos"][-1]["position"], 499)

    def test_invalid_rows_do_not_count_as_extra(self) -> None:
        _insert_todo(self.db_path, "ses_main", 0, "ok-0")
        _insert_todo(self.db_path, "ses_main", 1, "ok-1")
        connection = sqlite3.connect(str(self.db_path))
        try:
            # Unparseable position: skipped, never counts as valid.
            connection.execute(
                "INSERT INTO todo VALUES (?, ?, ?, ?, ?, ?, ?)",
                ("ses_main", "bad-row", "pending", "low", "bad",
                 1000, 2000),
            )
            connection.commit()
        finally:
            connection.close()
        result = src.get_session_todos(self.db_path, "ses_main",
                                       limit=2)
        self.assertTrue(result["available"])
        self.assertFalse(result["truncated"])
        self.assertEqual(result["count"], 2)

    def test_unknown_session_raises_not_found(self) -> None:
        with self.assertRaises(src.OpencodeNotFound):
            src.get_session_todos(self.db_path, "missing")
        with self.assertRaises(src.OpencodeNotFound):
            src.get_session_todos(self.db_path, "   ")

    def test_missing_database_raises_not_found(self) -> None:
        with self.assertRaises(src.OpencodeNotFound):
            src.get_session_todos(self.directory / "missing.db",
                                  "s1")

    def test_read_only_database_untouched(self) -> None:
        _insert_todo(self.db_path, "ses_main", 0, "t")
        before = self.db_path.read_bytes()
        before_stat = self.db_path.stat()
        src.get_session_todos(self.db_path, "ses_main")
        self.assertEqual(self.db_path.read_bytes(), before)
        self.assertEqual(self.db_path.stat().st_mtime_ns,
                         before_stat.st_mtime_ns)
        leftovers = list(self.directory.glob("todos.db-*"))
        self.assertEqual(leftovers, [])


class TodosPrivacyTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.directory = Path(self._temporary.name)
        self.db_path = self.directory / "privacy.db"
        _make_todo_db(self.db_path, ("ses_main", "ses_other",),
                      with_extra_tables=True)
        _insert_todo(self.db_path, "ses_main", 0, "real task",
                     "pending", "high", 1000, 2000)
        _insert_todo(self.db_path, "ses_other", 0,
                     SECRET_OTHER_SESSION, "pending", "low",
                     1000, 2000)

    def tearDown(self) -> None:
        self._temporary.cleanup()

    def test_no_private_fields_leak(self) -> None:
        result = src.get_session_todos(self.db_path, "ses_main")
        blob = "\n".join(_all_strings(result))
        for secret in (SECRET_MSG, SECRET_ARG, SECRET_PATCH,
                       SECRET_INPUT, SECRET_OUTPUT, SECRET_DIFF,
                       SECRET_OTHER_SESSION):
            self.assertNotIn(secret, blob)
        # Real task content is the only authorised text.
        self.assertIn("real task", blob)

    def test_errors_do_not_contain_content(self) -> None:
        try:
            src.get_session_todos(self.db_path, "nope")
        except src.OpencodeNotFound as exc:
            self.assertNotIn("real task", str(exc))
            self.assertNotIn(SECRET_OTHER_SESSION, str(exc))
        else:
            self.fail("expected OpencodeNotFound")

    def test_query_uses_only_authorized_columns(self) -> None:
        seen = []

        class _SpyConnection:
            def __init__(self, real):
                self._real = real

            def execute(self, sql, params=()):
                seen.append(str(sql))
                return self._real.execute(sql, params)

        real = sqlite3.connect(f"file:{self.db_path}?mode=ro",
                               uri=True, timeout=5.0)
        try:
            real.execute("PRAGMA query_only=ON")
            cols = src._sqlite_column_names(real, "todo")
            self.assertTrue({"session_id", "content", "status",
                             "priority", "position"} <= cols)
            spy = _SpyConnection(real)
            result = src._read_session_todos(spy, "ses_main", 10)
            self.assertTrue(result["available"])
        finally:
            real.close()
        combined = "\n".join(seen).lower()
        self.assertIn("where session_id", combined)
        self.assertNotIn("select *", combined)
        for forbidden in ("event", "message", "part",
                          "input", "output", "patch", "diff"):
            self.assertNotIn(forbidden, combined)


def _make_no_pk_todo_db(path: Path) -> None:
    """Todo table WITHOUT primary key, allowing duplicate positions."""
    connection = sqlite3.connect(str(path))
    try:
        connection.execute(
            "CREATE TABLE session (id TEXT PRIMARY KEY)")
        connection.execute("INSERT INTO session VALUES ('s1')")
        connection.execute(
            "CREATE TABLE todo (session_id TEXT, content TEXT,"
            " status TEXT, priority TEXT, position INTEGER,"
            " time_created INTEGER, time_updated INTEGER)"
        )
        # Insertion (rowid) order: c2, a, b, z, c, d.
        rows = [(2, "c2"), (1, "a"), (1, "b"),
                (0, "z"), (1, "c"), (3, "d")]
        for position, content in rows:
            connection.execute(
                "INSERT INTO todo VALUES (?, ?, ?, ?, ?, ?, ?)",
                ("s1", content, "pending", "low", position,
                 1000, 2000),
            )
        connection.commit()
    finally:
        connection.close()


class DuplicatePositionTests(unittest.TestCase):
    """Ties on ``position`` keep insertion (rowid) order, stably."""

    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.directory = Path(self._temporary.name)
        self.db_path = self.directory / "dup.db"
        _make_no_pk_todo_db(self.db_path)
        self.expected = ["z", "a", "b", "c", "c2", "d"]

    def tearDown(self) -> None:
        self._temporary.cleanup()

    def test_ties_follow_rowid_and_stable(self) -> None:
        seen = set()
        for _ in range(3):
            result = src.get_session_todos(self.db_path, "s1")
            self.assertTrue(result["available"])
            self.assertFalse(result["truncated"])
            order = tuple(t["content"] for t in result["todos"])
            self.assertEqual(list(order), self.expected)
            seen.add(order)
        # Deterministic: identical order on every call.
        self.assertEqual(len(seen), 1)

    def test_pagination_no_dup_no_omission(self) -> None:
        with mock.patch.object(src, "_TODO_READ_BATCH", 2):
            result = src.get_session_todos(self.db_path, "s1",
                                           limit=4)
        self.assertTrue(result["available"])
        self.assertTrue(result["truncated"])
        self.assertEqual([t["content"] for t in result["todos"]],
                         self.expected[:4])
        with mock.patch.object(src, "_TODO_READ_BATCH", 2):
            full = src.get_session_todos(self.db_path, "s1",
                                         limit=6)
        self.assertFalse(full["truncated"])
        self.assertEqual([t["content"] for t in full["todos"]],
                         self.expected)


class InvalidRowsAcrossPagesTests(unittest.TestCase):
    """Invalid ``position`` rows interleaved across several pages."""

    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.directory = Path(self._temporary.name)
        self.db_path = self.directory / "mixed.db"
        connection = sqlite3.connect(str(self.db_path))
        try:
            connection.execute(
                "CREATE TABLE session (id TEXT PRIMARY KEY)")
            connection.execute("INSERT INTO session VALUES ('s1')")
            connection.execute(
                "CREATE TABLE todo (session_id TEXT, content TEXT,"
                " status TEXT, priority TEXT, position INTEGER,"
                " time_created INTEGER, time_updated INTEGER,"
                " PRIMARY KEY (session_id, position))"
            )
            for i in range(5):
                connection.execute(
                    "INSERT INTO todo VALUES (?, ?, ?, ?, ?, ?, ?)",
                    ("s1", f"v{i}", "pending", "low", i,
                     1000, 2000),
                )
            # INTEGER positions sort before these TEXT markers, so the
            # invalid rows land on later pages with a small batch.
            for tag in ("bad-a", "bad-b", "bad-c"):
                connection.execute(
                    "INSERT INTO todo VALUES (?, ?, ?, ?, ?, ?, ?)",
                    ("s1", f"row-{tag}", "pending", "low", tag,
                     1000, 2000),
                )
            connection.commit()
        finally:
            connection.close()

    def tearDown(self) -> None:
        self._temporary.cleanup()

    def test_valid_prefix_and_truncated(self) -> None:
        with mock.patch.object(src, "_TODO_READ_BATCH", 3):
            result = src.get_session_todos(self.db_path, "s1",
                                           limit=4)
        self.assertTrue(result["available"])
        self.assertTrue(result["truncated"])
        self.assertEqual([t["content"] for t in result["todos"]],
                         ["v0", "v1", "v2", "v3"])
        self.assertEqual(result["count"], 4)

    def test_invalid_never_count_as_extra(self) -> None:
        with mock.patch.object(src, "_TODO_READ_BATCH", 3):
            result = src.get_session_todos(self.db_path, "s1",
                                           limit=5)
        self.assertTrue(result["available"])
        self.assertFalse(result["truncated"])
        self.assertEqual(result["count"], 5)
        self.assertEqual([t["content"] for t in result["todos"]],
                         ["v0", "v1", "v2", "v3", "v4"])


class FilesMultiPageTests(unittest.TestCase):
    """More than one raw-candidate page (>500) with normalisation."""

    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.directory = Path(self._temporary.name)
        self.db_path = self.directory / "multi.db"

    def tearDown(self) -> None:
        self._temporary.cleanup()

    def _insert_abs_files(self, session_id: str, count: int,
                          start: int = 0) -> None:
        connection = sqlite3.connect(str(self.db_path))
        try:
            for i in range(start, start + count):
                connection.execute(
                    "INSERT INTO part VALUES (?, ?, ?)",
                    (f"p{i}", session_id, json.dumps(
                        _edit_payload(f"/tmp/api/src/f{i:04d}.py"))),
                )
            connection.commit()
        finally:
            connection.close()

    def test_more_than_500_raws_truncated(self) -> None:
        _make_session_with_parts(self.db_path, "s1", "/tmp/api")
        self._insert_abs_files("s1", 520)
        # Duplicate raw collapsing onto an existing normalised path.
        _add_file_part(self.db_path, "pdup", "s1",
                       _write_payload("src/f0000.py"))
        detail = src.get_session_detail(self.db_path, "s1")
        files = detail["files"]
        self.assertTrue(files["available"])
        self.assertTrue(files["truncated"])
        self.assertEqual(files["count"], 200)
        expected = [f"src/f{i:04d}.py" for i in range(200)]
        self.assertEqual([e["path"] for e in files["files"]],
                         expected)

    def test_200_uniques_from_600_raws_not_truncated(self) -> None:
        _make_session_with_parts(self.db_path, "s1", "/tmp/api")
        connection = sqlite3.connect(str(self.db_path))
        try:
            for i in range(200):
                base = f"src/g{i:04d}.py"
                raws = (f"/tmp/api/{base}", base, f"./{base}")
                for j, raw in enumerate(raws):
                    connection.execute(
                        "INSERT INTO part VALUES (?, ?, ?)",
                        (f"q{i}_{j}", "s1", json.dumps(
                            _write_payload(raw))),
                    )
            connection.commit()
        finally:
            connection.close()
        detail = src.get_session_detail(self.db_path, "s1")
        files = detail["files"]
        self.assertTrue(files["available"])
        self.assertFalse(files["truncated"])
        self.assertEqual(files["count"], 200)
        expected = [f"src/g{i:04d}.py" for i in range(200)]
        self.assertEqual([e["path"] for e in files["files"]],
                         expected)


class ReadSnapshotTests(unittest.TestCase):
    """The deferred snapshot works on ro + query_only connections."""

    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.directory = Path(self._temporary.name)
        self.db_path = self.directory / "snap.db"
        _make_todo_db(self.db_path, ("ses_main",))
        _insert_todo(self.db_path, "ses_main", 0, "t")

    def tearDown(self) -> None:
        self._temporary.cleanup()

    def _ro_connection(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            f"file:{self.db_path}?mode=ro", uri=True, timeout=5.0)
        connection.execute("PRAGMA query_only=ON")
        return connection

    def test_begin_commit_keeps_connection_usable(self) -> None:
        connection = self._ro_connection()
        try:
            self.assertTrue(src._begin_read_snapshot(connection))
            first = connection.execute(
                "SELECT COUNT(*) FROM todo WHERE session_id=?",
                ("ses_main",)).fetchone()[0]
            src._end_read_snapshot(connection, True)
            # Usable after COMMIT; same snapshot content.
            second = connection.execute(
                "SELECT COUNT(*) FROM todo WHERE session_id=?",
                ("ses_main",)).fetchone()[0]
            self.assertEqual(first, second)
            self.assertEqual(first, 1)
        finally:
            connection.close()

    def test_rollback_keeps_connection_usable(self) -> None:
        connection = self._ro_connection()
        try:
            self.assertTrue(src._begin_read_snapshot(connection))
            src._end_read_snapshot(connection, False)
            count = connection.execute(
                "SELECT COUNT(*) FROM todo WHERE session_id=?",
                ("ses_main",)).fetchone()[0]
            self.assertEqual(count, 1)
        finally:
            connection.close()


if __name__ == "__main__":
    unittest.main()
