"""Tests for OpenCode session detail (Fase 2).

All fixtures are synthetic with temporary databases. These tests never
touch the real OpenCode database, auth.json, the vault or the network.
"""

from __future__ import annotations

import json
import os
import sqlite3
import stat
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from core import opencode_source as src  # noqa: E402

SECRET_TODO = "SECRET_TODO_TEXT_9f8a"
SECRET_ARG = "SECRET_TOOL_ARG_7b2c"
SECRET_PATCH = "SECRET_PATCH_CONTENT_4d1e"
SECRET_MSG = "SECRET_MESSAGE_TEXT_6a3f"
SECRET_INPUT = "SECRET_TOOL_INPUT_1a2b"
SECRET_OUTPUT = "SECRET_TOOL_OUTPUT_3c4d"
SECRET_DIFF = "SECRET_METADATA_DIFF_5e6f"
SECRET_CONTENT = "SECRET_WRITE_CONTENT_7a8b"


def _make_detail_db(path: Path, *, with_parts: bool = True,
                    with_todos: bool = True) -> None:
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
            " time_created INTEGER, time_updated INTEGER,"
            " parent_id TEXT)"
        )
        connection.execute(
            "CREATE TABLE message (id TEXT PRIMARY KEY, session_id TEXT,"
            " time_created INTEGER, time_updated INTEGER, data TEXT)"
        )
        connection.execute(
            "INSERT INTO session VALUES ('ses_parent', 'proj-1',"
            " '/tmp/api', 'Parent session', 'plan',"
            " '{\"id\":\"m\",\"providerID\":\"p\",\"variant\":\"v\"}',"
            " 0.01, 50, 10, 2, 500, 0,"
            " 1795076200000, 1795076300000, NULL)"
        )
        connection.execute(
            "INSERT INTO session VALUES ('ses_main', 'proj-1',"
            " '/tmp/api', 'Main session', 'build',"
            " '{\"id\":\"m\",\"providerID\":\"p\"}', 0.02,"
            " 100, 20, 5, 1000, 7,"
            " 1795076300000, 1795076400000, 'ses_parent')"
        )
        for child in ("ses_child1", "ses_child2"):
            connection.execute(
                "INSERT INTO session VALUES (?, 'proj-1', '/tmp/api',"
                " ?, 'build', NULL, NULL, NULL, NULL, NULL, NULL, NULL,"
                " 1795076300000, 1795076400000, 'ses_main')",
                (child, f"Child {child}"),
            )
        connection.execute(
            "INSERT INTO message VALUES ('msg1', 'ses_main',"
            f" 1795076300000, 1795076400000, '{SECRET_MSG}')"
        )
        if with_parts:
            connection.execute(
                "CREATE TABLE part (id TEXT PRIMARY KEY, message_id TEXT,"
                " session_id TEXT, time_created INTEGER,"
                " time_updated INTEGER, data TEXT)"
            )
            parts = [
                ("p1", "tool", "read", '{"note":"%s"}' % SECRET_ARG),
                ("p2", "tool", "read", "{}"),
                ("p3", "tool", "read", "{}"),
                ("p4", "tool", "bash", "{}"),
                ("p5", "text", None, "{}"),
                ("p6", "reasoning", None, "{}"),
                ("p7", "patch", None, '{"diff":"%s"}' % SECRET_PATCH),
            ]
            for pid, kind, tool, extra in parts:
                payload = {"type": kind}
                if tool:
                    payload["tool"] = tool
                try:
                    payload.update(json.loads(extra))
                except ValueError:
                    pass
                connection.execute(
                    "INSERT INTO part VALUES (?, 'msg1', 'ses_main',"
                    " 1795076300000, 1795076400000, ?)",
                    (pid, json.dumps(payload)),
                )
            # Safe file metadata only: paths are exposed, patch bodies,
            # inputs and outputs never leave the database.
            edit_state = {
                "status": "completed",
                "output": {"result": SECRET_OUTPUT},
                "metadata": {
                    "truncated": False,
                    "diff": SECRET_DIFF,
                    "filediff": {
                        "file": "/tmp/api/src/svg_importer.py",
                        "patch": SECRET_PATCH,
                        "additions": 2,
                        "deletions": 1,
                    },
                },
                "input": {
                    "filePath": "/tmp/api/src/svg_importer.py",
                    "oldString": SECRET_INPUT,
                    "newString": "patched",
                },
            }
            connection.execute(
                "INSERT INTO part VALUES ('p8', 'msg1', 'ses_main',"
                " 1795076300000, 1795076400000, ?)",
                (json.dumps({"type": "tool", "tool": "edit",
                             "state": edit_state}),),
            )
            write_state = {
                "status": "completed",
                "output": {"saved": True, "detail": SECRET_OUTPUT},
                "metadata": {
                    "truncated": False,
                    "exists": False,
                    "filepath": "/tmp/api/tests/test_write.py",
                },
                "input": {
                    "filePath": "/tmp/api/tests/test_write.py",
                    "content": SECRET_CONTENT,
                },
            }
            connection.execute(
                "INSERT INTO part VALUES ('p9', 'msg1', 'ses_main',"
                " 1795076300000, 1795076400000, ?)",
                (json.dumps({"type": "tool", "tool": "write",
                             "state": write_state}),),
            )
            # Duplicate path: must be deduplicated, not counted twice.
            dup_state = {
                "status": "completed",
                "metadata": {
                    "filediff": {
                        "file": "/tmp/api/src/svg_importer.py",
                        "patch": "another-patch",
                        "additions": 1,
                        "deletions": 0,
                    },
                },
            }
            connection.execute(
                "INSERT INTO part VALUES ('p10', 'msg1', 'ses_main',"
                " 1795076300000, 1795076400000, ?)",
                (json.dumps({"type": "tool", "tool": "edit",
                             "state": dup_state}),),
            )
        if with_todos:
            connection.execute(
                "CREATE TABLE todo (session_id TEXT, content TEXT,"
                " status TEXT, priority TEXT, position INTEGER,"
                " time_created INTEGER, time_updated INTEGER,"
                " PRIMARY KEY (session_id, position))"
            )
            todos = [
                ("completed", "high", "done 1"),
                ("completed", "low", "done 2"),
                ("in_progress", "high", "doing"),
                ("pending", "medium", "later"),
                ("cancelled", "low", "dropped"),
                ("weird_state", "low", SECRET_TODO),
            ]
            for index, (status, priority, content) in enumerate(todos):
                connection.execute(
                    "INSERT INTO todo VALUES ('ses_main', ?, ?, ?, ?,"
                    " 1795076300000, 1795076400000)",
                    (content, status, priority, index),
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


class DetailSourceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.directory = Path(self._temporary.name)
        self.db_path = self.directory / "detail.db"
        _make_detail_db(self.db_path)

    def tearDown(self) -> None:
        self._temporary.cleanup()

    def test_full_detail(self) -> None:
        detail = src.get_session_detail(self.db_path, "ses_main")
        session = detail["session"]
        self.assertEqual(session["id"], "ses_main")
        self.assertEqual(session["title"], "Main session")
        self.assertEqual(session["parent_id"], "ses_parent")
        self.assertEqual(session["model_variant"], None)  # sin variante
        parent = detail["parent"]
        self.assertEqual(parent["id"], "ses_parent")
        self.assertEqual(parent["title"], "Parent session")
        children = detail["children"]
        self.assertEqual([c["id"] for c in children],
                         ["ses_child1", "ses_child2"])
        tools = {t["tool"]: t for t in detail["tools"]}
        self.assertEqual(set(tools), {"read", "bash", "edit", "write"})
        self.assertEqual(tools["read"]["count"], 3)
        self.assertEqual(tools["bash"]["count"], 1)
        self.assertEqual(tools["edit"]["count"], 2)
        self.assertEqual(tools["write"]["count"], 1)
        self.assertAlmostEqual(
            tools["read"]["percent"], 42.9, places=1)
        self.assertAlmostEqual(
            tools["edit"]["percent"], 28.6, places=1)
        self.assertEqual(detail["tool_ops"], 7)
        todos = detail["todos"]
        self.assertEqual(todos["completed"], 2)
        self.assertEqual(todos["in_progress"], 1)
        self.assertEqual(todos["pending"], 1)
        self.assertEqual(todos["cancelled"], 1)
        self.assertEqual(todos["total"], 6)  # incluye estado desconocido
        files = detail["files"]
        self.assertTrue(files["available"])
        self.assertEqual(
            sorted(e["path"] for e in files["files"]),
            ["src/svg_importer.py", "tests/test_write.py"])
        self.assertEqual(files["count"], 2)
        self.assertFalse(files["truncated"])

    def test_model_variant_parsed(self) -> None:
        detail = src.get_session_detail(self.db_path, "ses_parent")
        self.assertEqual(detail["session"]["model_variant"], "v")
        self.assertEqual(detail["parent"], None)
        self.assertEqual([c["id"] for c in detail["children"]],
                         ["ses_main"])

    def test_no_private_content_leaks(self) -> None:
        detail = src.get_session_detail(self.db_path, "ses_main")
        blob = "\n".join(_all_strings(detail))
        for secret in (SECRET_TODO, SECRET_ARG, SECRET_PATCH, SECRET_MSG,
                       SECRET_INPUT, SECRET_OUTPUT, SECRET_DIFF,
                       SECRET_CONTENT):
            self.assertNotIn(secret, blob)

    def test_files_truncate_only_with_extra_route(self) -> None:
        with mock.patch.object(src, "_MAX_DETAIL_FILES", 1):
            detail = src.get_session_detail(self.db_path, "ses_main")
        files = detail["files"]
        self.assertTrue(files["available"])
        self.assertTrue(files["truncated"])
        self.assertEqual(files["count"], 1)
        self.assertEqual(len(files["files"]), 1)

    def test_exact_boundary_is_not_truncated(self) -> None:
        # Two valid paths with cap 2: full list, no truncation flag.
        with mock.patch.object(src, "_MAX_DETAIL_FILES", 2):
            detail = src.get_session_detail(self.db_path, "ses_main")
        files = detail["files"]
        self.assertTrue(files["available"])
        self.assertFalse(files["truncated"])
        self.assertEqual(files["count"], 2)

    def test_session_without_extras(self) -> None:
        detail = src.get_session_detail(self.db_path, "ses_child1")
        self.assertEqual(detail["tools"], [])
        self.assertEqual(detail["tool_ops"], 0)
        self.assertEqual(detail["todos"]["total"], 0)
        self.assertEqual(detail["parent"]["id"], "ses_main")
        # Table readable but no edit/write rows: honest empty, not error.
        files = detail["files"]
        self.assertTrue(files["available"])
        self.assertEqual(files["files"], [])
        self.assertEqual(files["count"], 0)
        self.assertFalse(files["truncated"])

    def test_missing_session(self) -> None:
        with self.assertRaises(src.OpencodeNotFound):
            src.get_session_detail(self.db_path, "nope")
        with self.assertRaises(src.OpencodeNotFound):
            src.get_session_detail(self.db_path, "  ")

    def test_missing_database(self) -> None:
        with self.assertRaises(src.OpencodeNotFound):
            src.get_session_detail(self.directory / "missing.db", "x")

    def test_incompatible_schema(self) -> None:
        bad = self.directory / "bad.db"
        connection = sqlite3.connect(str(bad))
        connection.execute("CREATE TABLE other (id TEXT)")
        connection.commit()
        connection.close()
        with self.assertRaises(src.OpencodeSchemaError):
            src.get_session_detail(bad, "x")

    def test_missing_part_and_todo_tables(self) -> None:
        minimal = self.directory / "minimal.db"
        connection = sqlite3.connect(str(minimal))
        connection.execute(
            "CREATE TABLE session (id TEXT PRIMARY KEY, title TEXT)")
        connection.execute("INSERT INTO session VALUES ('s1', 'Solo')")
        connection.commit()
        connection.close()
        detail = src.get_session_detail(minimal, "s1")
        self.assertIsNone(detail["tools"])
        self.assertIsNone(detail["tool_ops"])
        self.assertIsNone(detail["todos"])
        self.assertEqual(detail["parent"], None)
        self.assertEqual(detail["children"], [])
        self.assertFalse(detail["files"]["available"])
        self.assertEqual(detail["files"]["reason"],
                         src.FILES_UNAVAILABLE_NO_PART)

    def test_read_only_database_untouched(self) -> None:
        before = self.db_path.read_bytes()
        before_stat = self.db_path.stat()
        src.get_session_detail(self.db_path, "ses_main")
        self.assertEqual(self.db_path.read_bytes(), before)
        self.assertEqual(self.db_path.stat().st_mtime_ns,
                         before_stat.st_mtime_ns)
        leftovers = list(self.directory.glob("detail.db-*"))
        self.assertEqual(leftovers, [])

    def test_normalize_keeps_variant(self) -> None:
        record = src.normalize_session(
            {"id": "a", "model": {"id": "m", "providerID": "p"}})
        assert record is not None
        self.assertIsNone(record["model_variant"])
        record = src.normalize_session({"id": "b"})
        assert record is not None
        self.assertIsNone(record["model_variant"])


def _make_files_edge_db(path: Path) -> None:
    """Session plus part rows covering every file-extraction edge case."""
    connection = sqlite3.connect(str(path))
    try:
        connection.execute(
            "CREATE TABLE session (id TEXT PRIMARY KEY, directory TEXT)")
        connection.execute(
            "INSERT INTO session VALUES ('edge', '/tmp/api')")
        connection.execute(
            "CREATE TABLE part (id TEXT PRIMARY KEY, session_id TEXT,"
            " data TEXT)"
        )
        rows = [
            ("e1", {"type": "tool", "tool": "edit",
                    "state": {"metadata": {"filediff": {
                        "file": "/tmp/api/src/keep.py",
                        "patch": SECRET_PATCH}}}}),
            ("e2", "not json {{{"),
            ("e3", {"type": "tool", "tool": "write",
                    "state": {"metadata": {"filepath": ""}}}),
            ("e4", {"type": "tool", "tool": "edit",
                    "state": {"metadata": {"filediff": {"file": 123}}}}),
            ("e5", {"type": "tool", "tool": "read",
                    "state": {"input": {
                        "filePath": "/tmp/api/src/only-read.py"}}}),
            ("e6", {"type": "tool", "tool": "write",
                    "state": {"metadata": {
                        "filepath": "src/relative.py"}}}),
            ("e7", {"type": "tool", "tool": "edit",
                    "state": {"metadata": {"filediff": {
                        "file": "/other/outside.py"}}}}),
            ("e8", {"type": "tool", "tool": "bash"}),
        ]
        for pid, payload in rows:
            data = payload if isinstance(payload, str) \
                else json.dumps(payload)
            connection.execute(
                "INSERT INTO part VALUES (?, 'edge', ?)", (pid, data))
        connection.commit()
    finally:
        connection.close()


class FilesEdgeTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.directory = Path(self._temporary.name)
        self.db_path = self.directory / "edge.db"
        _make_files_edge_db(self.db_path)

    def tearDown(self) -> None:
        self._temporary.cleanup()

    def test_only_valid_paths_survive(self) -> None:
        detail = src.get_session_detail(self.db_path, "edge")
        files = detail["files"]
        self.assertTrue(files["available"])
        self.assertEqual(
            [entry["path"] for entry in files["files"]],
            ["../../other/outside.py", "src/keep.py",
             "src/relative.py"])
        self.assertEqual(files["count"], 3)
        self.assertFalse(files["truncated"])

    def test_malformed_row_does_not_leak_or_break(self) -> None:
        detail = src.get_session_detail(self.db_path, "edge")
        blob = "\n".join(_all_strings(detail))
        self.assertNotIn(SECRET_PATCH, blob)
        self.assertEqual(detail["files"]["count"], 3)

    def test_missing_data_column_degrades(self) -> None:
        nocol = self.directory / "nocol.db"
        connection = sqlite3.connect(str(nocol))
        connection.execute(
            "CREATE TABLE session (id TEXT PRIMARY KEY, directory TEXT)")
        connection.execute("INSERT INTO session VALUES ('s', '/tmp/api')")
        connection.execute("CREATE TABLE part (session_id TEXT)")
        connection.commit()
        connection.close()
        detail = src.get_session_detail(nocol, "s")
        self.assertFalse(detail["files"]["available"])
        self.assertEqual(detail["files"]["reason"],
                         src.FILES_UNAVAILABLE_METADATA)

    def test_query_failure_degrades(self) -> None:
        class _BoomConnection:
            def execute(self, *args, **kwargs):
                raise sqlite3.Error("boom")

        with mock.patch.object(src, "_table_exists", return_value=True), \
                mock.patch.object(src, "_sqlite_column_names",
                                  return_value={"session_id", "data"}):
            result = src._read_affected_files(
                _BoomConnection(), "s", "/tmp/api")  # type: ignore[arg-type]
        self.assertFalse(result["available"])
        self.assertEqual(result["reason"], src.FILES_UNAVAILABLE_QUERY)


class RelativePathTests(unittest.TestCase):
    def test_non_string_and_empty(self) -> None:
        self.assertIsNone(src._relative_file_path(None, "/tmp/api"))
        self.assertIsNone(src._relative_file_path(123, "/tmp/api"))
        self.assertIsNone(src._relative_file_path("   ", "/tmp/api"))

    def test_relative_to_directory(self) -> None:
        self.assertEqual(
            src._relative_file_path("/tmp/api/src/a.py", "/tmp/api"),
            "src/a.py")

    def test_outside_project_kept_honest(self) -> None:
        self.assertEqual(
            src._relative_file_path("/other/x.py", "/tmp/api"),
            "../../other/x.py")

    def test_relative_input_passthrough(self) -> None:
        self.assertEqual(
            src._relative_file_path("src/a.py", "/tmp/api"), "src/a.py")

    def test_no_directory_fallback(self) -> None:
        self.assertEqual(
            src._relative_file_path("/tmp/api/a.py", None),
            "/tmp/api/a.py")

    def test_windows_drive_fallback(self) -> None:
        with mock.patch("os.path.relpath",
                        side_effect=ValueError("drive")):
            result = src._relative_file_path("/tmp/api/a.py", "/tmp/api")
        self.assertEqual(result, "/tmp/api/a.py")


class CacheCompatTests(unittest.TestCase):
    def test_v1_cache_records_still_load(self) -> None:
        from core.opencode_cache import OpencodeCache

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "opencode_sessions.json"
            cache = OpencodeCache(path)
            # Registro v1 sin model_variant: debe seguir válido.
            cache.replace([{"id": "a", "source": "opencode",
                            "title": "Old", "project": "api"}])
            loaded = cache.load()
            self.assertEqual(loaded["a"]["title"], "Old")
            record = src.normalize_session(loaded["a"])
            assert record is not None
            self.assertIsNone(record.get("model_variant"))


class DialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def _detail(self, **overrides):
        session = {
            "id": "ses_main", "source": "opencode",
            "title": "Main session", "project": "api",
            "directory": "/tmp/api", "model_id": "m",
            "provider_id": "p", "model_variant": "v",
            "agent": "build",
            "created_at": "2026-11-19T08:00:00+00:00",
            "updated_at": "2026-11-19T08:30:00+00:00",
            "tokens_input": 100, "tokens_output": 20,
            "tokens_reasoning": 5, "tokens_cache_read": 1000,
            "tokens_cache_write": 0, "cost_estimate": 0.0123,
        }
        detail = {
            "session": session,
            "parent": {"id": "ses_parent", "title": "Parent",
                       "updated_at": "2026-11-19T07:00:00+00:00"},
            "children": [{"id": "ses_child1", "title": "Child 1",
                          "updated_at": "2026-11-19T08:30:00+00:00"}],
            "tools": [{"tool": "read", "count": 3, "percent": 75.0},
                      {"tool": "bash", "count": 1, "percent": 25.0}],
            "tool_ops": 4,
            "todos": {"completed": 2, "in_progress": 1, "pending": 1,
                      "cancelled": 0, "total": 4},
            "files": {"available": False,
                      "reason": src.FILES_UNAVAILABLE_NO_API},
        }
        detail.update(overrides)
        return session, detail

    def test_dialog_sections_present(self) -> None:
        from PySide6.QtWidgets import QGroupBox

        from ui.session_detail_dialog import SessionDetailDialog

        session, detail = self._detail()
        dialog = SessionDetailDialog(session, detail=detail)
        try:
            titles = {box.title() for box in
                      dialog.findChildren(QGroupBox)}
            self.assertEqual(titles, {"Resumen", "Herramientas utilizadas",
                                      "Tareas internas de OpenCode",
                                      "Archivos afectados",
                                      "Sesiones relacionadas"})
        finally:
            dialog.deleteLater()
            # Entrega determinista del DeferredDelete: processEvents()
            # sin exec() no lo entrega en este entorno y los diálogos
            # quedaban zombies hasta la salida (Etapa 1: SIGBUS en
            # destroyQCoreApplication).
            from PySide6.QtCore import QCoreApplication, QEvent

            QCoreApplication.sendPostedEvents(
                dialog, QEvent.Type.DeferredDelete
            )

    def test_files_section_honest_when_unavailable(self) -> None:
        from ui.session_detail_dialog import SessionDetailDialog

        session, detail = self._detail()
        dialog = SessionDetailDialog(session, detail=detail)
        try:
            from PySide6.QtWidgets import QLabel

            texts = [label.text() for label in dialog.findChildren(QLabel)]
            self.assertTrue(any("No disponible" in text for text in texts))
        finally:
            dialog.deleteLater()
            # Entrega determinista del DeferredDelete: processEvents()
            # sin exec() no lo entrega en este entorno y los diálogos
            # quedaban zombies hasta la salida (Etapa 1: SIGBUS en
            # destroyQCoreApplication).
            from PySide6.QtCore import QCoreApplication, QEvent

            QCoreApplication.sendPostedEvents(
                dialog, QEvent.Type.DeferredDelete
            )

    def test_unavailable_detail_renders_placeholders(self) -> None:
        from ui.session_detail_dialog import SessionDetailDialog

        session, _ = self._detail()
        dialog = SessionDetailDialog(
            session, detail=None, error="BD no localizada")
        try:
            from PySide6.QtWidgets import QLabel

            texts = [label.text() for label in dialog.findChildren(QLabel)]
            joined = "\n".join(texts)
            self.assertIn("No disponible", joined)
            self.assertIn("BD no localizada", joined)
        finally:
            dialog.deleteLater()
            # Entrega determinista del DeferredDelete: processEvents()
            # sin exec() no lo entrega en este entorno y los diálogos
            # quedaban zombies hasta la salida (Etapa 1: SIGBUS en
            # destroyQCoreApplication).
            from PySide6.QtCore import QCoreApplication, QEvent

            QCoreApplication.sendPostedEvents(
                dialog, QEvent.Type.DeferredDelete
            )

    def test_child_navigation_calls_back_and_closes(self) -> None:
        from PySide6.QtWidgets import QDialog, QPushButton

        from ui.session_detail_dialog import SessionDetailDialog

        session, detail = self._detail()
        opened = []
        dialog = SessionDetailDialog(
            session, detail=detail,
            on_open_session=opened.append)
        try:
            buttons = [button for button in dialog.findChildren(QPushButton)
                       if button.toolTip().startswith("Abrir sesión")]
            self.assertTrue(buttons)
            child_button = next(
                button for button in buttons
                if "ses_child1" in button.toolTip())
            child_button.click()
            self.assertEqual(opened, ["ses_child1"])
            self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
        finally:
            dialog.deleteLater()
            # Entrega determinista del DeferredDelete: processEvents()
            # sin exec() no lo entrega en este entorno y los diálogos
            # quedaban zombies hasta la salida (Etapa 1: SIGBUS en
            # destroyQCoreApplication).
            from PySide6.QtCore import QCoreApplication, QEvent

            QCoreApplication.sendPostedEvents(
                dialog, QEvent.Type.DeferredDelete
            )

    def test_missing_values_show_placeholder(self) -> None:
        from ui.session_detail_dialog import SessionDetailDialog

        session, detail = self._detail()
        session = dict(session, model_id=None, provider_id=None,
                       tokens_input=None, cost_estimate=None)
        dialog = SessionDetailDialog(session, detail=detail)
        try:
            from PySide6.QtWidgets import QLabel

            texts = [label.text() for label in dialog.findChildren(QLabel)]
            self.assertIn("—", texts)
        finally:
            dialog.deleteLater()
            # Entrega determinista del DeferredDelete: processEvents()
            # sin exec() no lo entrega en este entorno y los diálogos
            # quedaban zombies hasta la salida (Etapa 1: SIGBUS en
            # destroyQCoreApplication).
            from PySide6.QtCore import QCoreApplication, QEvent

            QCoreApplication.sendPostedEvents(
                dialog, QEvent.Type.DeferredDelete
            )


class OpenSessionIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.directory = Path(self._temporary.name)
        tasks_file = self.directory / "tasks.json"
        cache_file = self.directory / "opencode_sessions.json"
        from core.opencode_cache import OpencodeCache
        from core.task_manager import TaskManager

        self._opencode_cache_patch = mock.patch(
            "ui.opencode_tab.OpencodeCache",
            lambda *args, **kwargs: OpencodeCache(cache_file),
        )
        self._opencode_cache_patch.start()
        from ui.tasks_tab import TasksTab

        self.manager = TaskManager(tasks_file)
        self.tab = TasksTab(
            config={"task_history_limit": 50,
                    "task_poll_interval_ms": 60000,
                    "notifications": {"enabled": False}},
            manager=self.manager,
        )
        import time

        self.tab._opencode_last_sync_attempt = time.monotonic()

    def tearDown(self) -> None:
        try:
            self.tab.cleanup()
        except Exception:
            pass
        try:
            # Drenar workers y destruir el tab de forma determinista
            # (Etapa 1). Sin exec(), processEvents() no entrega
            # DeferredDelete: entrega dirigida por objeto. Cota de 5 s
            # (workers de solo SQLite acotado).
            import time as _time

            from PySide6.QtCore import QCoreApplication, QEvent
            from PySide6.QtWidgets import QApplication
            from ui import opencode_tab as _opencode_tab

            _app = QApplication.instance()
            _deadline = _time.monotonic() + 5.0
            while (
                _opencode_tab._LIVE_WORKERS
                and _time.monotonic() < _deadline
            ):
                if _app is not None:
                    _app.processEvents()
                _time.sleep(0.01)
            _workers = list(getattr(self.tab, "_retired_workers", []) or [])
            try:
                self.tab.deleteLater()
            except Exception:
                pass
            try:
                QCoreApplication.sendPostedEvents(
                    self.tab, QEvent.Type.DeferredDelete
                )
            except Exception:
                pass
            for _w in _workers:
                try:
                    # Solo hilos ya detenidos: nunca se libera un
                    # QThread en marcha.
                    if not _w.isRunning():
                        QCoreApplication.sendPostedEvents(
                            _w, QEvent.Type.DeferredDelete
                        )
                except RuntimeError:
                    pass
            # Barrer huérfanos desprendidos por _clear_detail_body
            # (setParent(None) + deleteLater deliberado): sin exec()
            # el loop nunca los recoge (Etapa 1). La entrega dirigida
            # solo vacía DeferredDelete ya publicados: se publica
            # primero explícitamente.
            try:
                for _w in list(QApplication.instance().allWidgets()):
                    try:
                        if _w.parent() is None:
                            _w.deleteLater()
                            QCoreApplication.sendPostedEvents(
                                _w, QEvent.Type.DeferredDelete
                            )
                    except RuntimeError:
                        pass
            except RuntimeError:
                pass
            if _app is not None:
                try:
                    _app.processEvents()
                except RuntimeError:
                    pass
        except Exception:
            pass
        self._opencode_cache_patch.stop()
        self._temporary.cleanup()

    def _run_worker_sync(self, db_path: str, session_id: str) -> None:
        from ui.opencode_tab import TodoWorker

        self.tab._todo_gen += 1
        worker = TodoWorker(db_path, session_id, 500)
        worker._gen = self.tab._todo_gen
        self.tab._todo_worker = worker
        worker.succeeded.connect(self.tab._on_todos_succeeded)
        worker.failed.connect(self.tab._on_todos_failed)
        worker.run()

    def test_select_session_without_db_shows_unavailable(self) -> None:
        self.tab._opencode_sessions = {
            "ses_main": {"id": "ses_main", "title": "Main",
                         "project": "api"}}
        self.tab._opencode_status = {"available": True,
                                     "db_path": "/tmp/nonexistent.db"}
        from PySide6.QtWidgets import QLabel

        self.tab._selected_id = "ses_main"
        self.tab._show_session_detail("ses_main")
        deadline = time.monotonic() + 10
        while self.tab._todo_worker is not None \
                and time.monotonic() < deadline:
            self._app.processEvents()
            time.sleep(0.02)
        self.assertIsNone(self.tab._todo_worker)
        # Sin BD válida: estado honesto, sin tareas inventadas.
        self.assertEqual(self.tab._todo_items(), {})
        texts = [label.text() for label in
                 self.tab.detail_body.findChildren(QLabel)]
        self.assertTrue(any("disponibles" in text for text in texts))

    def test_select_session_with_real_detail_db(self) -> None:
        db_path = self.directory / "detail.db"
        _make_detail_db(db_path)
        self.tab._opencode_sessions = {
            "ses_main": {"id": "ses_main", "title": "Main",
                         "project": "api"}}
        self.tab._opencode_status = {"available": True,
                                     "db_path": str(db_path)}
        self.tab._selected_id = "ses_main"
        self.tab._show_session_detail("ses_main")
        self._run_worker_sync(str(db_path), "ses_main")
        groups = self.tab._todo_items()
        # La BD de detalle tiene 6 todos (incluido uno con texto
        # privado, que aquí sí está autorizado mostrar al estar la
        # sesión seleccionada): verificar aislamiento por sesión.
        total = sum(len(items) for items in groups.values())
        self.assertEqual(total, 6)
        self.assertIn("doing", groups.get("En curso", []))
        self.assertIn("later", groups.get("Pendientes", []))
        # El indicador de la lista refleja el total cargado
        # (conteo exacto, no truncado).
        self.assertEqual(
            self.tab._todo_totals.get("ses_main"), (6, False))

    def test_select_unknown_session_does_nothing(self) -> None:
        self.tab._opencode_sessions = {}
        self.tab._selected_id = "missing"
        self.tab._show_session_detail("missing")
        self.assertEqual(self.tab._todo_items(), {})
        self.assertIsNone(self.tab._todo_worker)


if __name__ == "__main__":
    unittest.main()
