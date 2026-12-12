"""UI integration tests for the OpenCode activity tab (Fase 2).

Qt offscreen with temporary directories. Never touches real DevHub
data, the vault, the real OpenCode database or the network.
"""

from __future__ import annotations

import gc
import os
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from core import opencode_source  # noqa: E402
from ui import opencode_tab  # noqa: E402

SECRET_OTHER = "SECRET_OTHER_SESSION_ui9x"


def _iso(moment: datetime) -> str:
    return moment.replace(microsecond=0).isoformat()


def _make_session(session_id: str, **extra) -> dict:
    updated_at = datetime.now(timezone.utc)
    record = {
        "id": session_id,
        "source": "opencode",
        "title": f"Session {session_id}",
        "project": "api",
        "directory": "/tmp/api",
        "model_id": "m-test",
        "provider_id": "p-test",
        "agent": "build",
        "created_at": _iso(updated_at - timedelta(minutes=30)),
        "updated_at": _iso(updated_at),
        "tokens_input": 100,
        "tokens_output": 20,
        "tokens_reasoning": 5,
        "tokens_cache_read": 1000,
        "tokens_cache_write": 0,
        "cost_estimate": 0.0123,
    }
    record.update(extra)
    return record


def _make_db(path: Path, todos: dict[str, list[tuple]] | None = None,
             other_content: str | None = None) -> None:
    """Synthetic session+todo database. ``todos`` maps session id to a
    list of (position, content, status, priority) tuples."""
    connection = sqlite3.connect(str(path))
    try:
        connection.execute(
            "CREATE TABLE session (id TEXT PRIMARY KEY, directory TEXT)")
        for sid in ("s1", "s2"):
            connection.execute(
                "INSERT INTO session VALUES (?, '/tmp/api')", (sid,))
        connection.execute(
            "CREATE TABLE todo (session_id TEXT, content TEXT,"
            " status TEXT, priority TEXT, position INTEGER,"
            " time_created INTEGER, time_updated INTEGER,"
            " PRIMARY KEY (session_id, position))"
        )
        for sid, rows in (todos or {}).items():
            for position, content, status, priority in rows:
                connection.execute(
                    "INSERT INTO todo VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (sid, content, status, priority, position,
                     1000, 2000),
                )
        if other_content is not None:
            connection.execute(
                "INSERT INTO todo VALUES (?, ?, ?, ?, ?, ?, ?)",
                ("s2", other_content, "pending", "low", 99,
                 1000, 2000),
            )
        connection.commit()
    finally:
        connection.close()


class OpencodeTabTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.directory = Path(self._temporary.name)
        cache_file = self.directory / "opencode_sessions.json"
        self.db_path = self.directory / "opencode.db"
        from core.opencode_cache import OpencodeCache
        from core.task_manager import TaskManager

        self._cache_patch = mock.patch(
            "ui.opencode_tab.OpencodeCache",
            lambda *args, **kwargs: OpencodeCache(cache_file),
        )
        self._cache_patch.start()
        from ui.tasks_tab import TasksTab

        self.manager = TaskManager(self.directory / "tasks.json")
        self.tab = TasksTab(
            config={"task_history_limit": 50,
                    "notifications": {"enabled": False}},
            manager=self.manager,
        )
        # Tests never query the real OpenCode: disable auto-sync unless
        # the test asks for it explicitly.
        self.tab._opencode_last_sync_attempt = time.monotonic()

    def tearDown(self) -> None:
        tab = getattr(self, "tab", None)
        try:
            if tab is not None:
                tab.cleanup()
        except Exception:
            pass
        try:
            # Drenar workers y destruir el tab de forma determinista
            # (Etapa 1: evitó SIGBUS/SIGSEGV en teardown). Sin exec(),
            # processEvents() no entrega DeferredDelete en este
            # entorno: la entrega se dirige por objeto. Cota de 5 s:
            # los workers solo hacen SQLite acotado.
            import time as _time

            from PySide6.QtCore import QCoreApplication, QEvent
            from PySide6.QtWidgets import QApplication

            _app = QApplication.instance()
            _deadline = _time.monotonic() + 5.0
            while opencode_tab._LIVE_WORKERS and _time.monotonic() < _deadline:
                if _app is not None:
                    _app.processEvents()
                _time.sleep(0.01)
            _workers = list(getattr(tab, "_retired_workers", []) or [])
            if tab is not None:
                try:
                    tab.deleteLater()
                except Exception:
                    pass
                try:
                    QCoreApplication.sendPostedEvents(
                        tab, QEvent.Type.DeferredDelete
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
            # (setParent(None) + deleteLater deliberado para evitar
            # parpadeo): sin exec() el loop nunca los recoge y quedan
            # hasta el apagado. Síncrono entre tests: nada más puede
            # haber creado top-levels en este punto. La entrega
            # dirigida solo vacía DeferredDelete ya publicados, por
            # eso se publica primero explícitamente.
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
        self._cache_patch.stop()
        self._temporary.cleanup()

    # -- helpers ------------------------------------------------------
    def _load_sessions(self, *sessions: dict) -> None:
        self.tab._opencode_cache.replace(list(sessions))
        self.tab._opencode_status = {"available": True,
                                     "db_path": str(self.db_path)}
        self.tab._load_opencode_cache()

    def _run_worker(self, db_path: str, session_id: str,
                    limit: int = 500):
        """Drive a TodoWorker synchronously (deterministic, no threads)."""
        from ui.opencode_tab import TodoWorker

        # Retire any live worker first: dropping its last reference
        # would destroy a running C++ QThread.
        self.tab._discard_todo_worker()
        self.tab._todo_gen += 1
        worker = TodoWorker(db_path, session_id, limit)
        worker._gen = self.tab._todo_gen
        self.tab._todo_worker = worker
        worker.succeeded.connect(self.tab._on_todos_succeeded)
        worker.failed.connect(self.tab._on_todos_failed)
        worker.run()
        return worker

    def _select(self, session_id: str) -> None:
        self.assertTrue(self.tab._select_row(session_id))
        self.tab._selected_id = session_id
        self.tab._show_session_detail(session_id)

    def _wait_for_worker(self, timeout: float = 10.0) -> None:
        deadline = time.monotonic() + timeout
        while self.tab._todo_worker is not None \
                and time.monotonic() < deadline:
            self._app.processEvents()
            time.sleep(0.02)

    def _pump_until_reaped(self, worker, timeout: float = 5.0) -> bool:
        """Pump until a finished worker leaves the live registry."""
        deadline = time.monotonic() + timeout
        while worker in opencode_tab._LIVE_WORKERS \
                and time.monotonic() < deadline:
            self._app.processEvents()
            time.sleep(0.01)
        return worker not in opencode_tab._LIVE_WORKERS

    # -- sessions list -----------------------------------------------
    def test_session_columns_are_essential_only(self) -> None:
        from ui.opencode_tab import SESSION_HEADERS

        self.assertEqual(SESSION_HEADERS,
                         ["Hora", "Título", "Proyecto", "Modelo",
                          "Tareas"])
        headers = [
            self.tab.sessions_table.horizontalHeaderItem(i).text()
            for i in range(self.tab.sessions_table.columnCount())
        ]
        self.assertEqual(headers, SESSION_HEADERS)

    def test_sessions_render_without_token_columns(self) -> None:
        self._load_sessions(_make_session("s1"),
                            _make_session("s2", project="web"))
        self.assertEqual(self.tab.sessions_table.rowCount(), 2)
        self.assertIn("2 de 2 sesiones", self.tab.count_label.text())
        # No manual-task widgets and no section switcher in this view.
        # (usage_group exists since R0: the Go subscription panel.)
        for name in ("table", "section_switcher", "opencode_table",
                     "chip_running"):
            self.assertFalse(hasattr(self.tab, name), msg=name)

    def test_todo_indicator_empty_until_detail_loads(self) -> None:
        _make_db(self.db_path, {"s1": [(0, "t", "pending", "low")]})
        self._load_sessions(_make_session("s1"))
        self.assertEqual(self.tab.sessions_table.item(0, 4).text(), "—")
        self._select("s1")
        self._run_worker(str(self.db_path), "s1")
        self.assertEqual(self.tab.sessions_table.item(0, 4).text(), "1")

    def test_no_auto_sync_before_tab_shown(self) -> None:
        with mock.patch("core.opencode_source.collect") as collect_mock:
            self.tab.start()
            self._app.processEvents()
            collect_mock.assert_not_called()
        self.assertFalse(self.tab._opencode_seen)

    def test_show_triggers_sync_once_visible(self) -> None:
        # Expirado de verdad: 0.0 como "hace mucho" solo vale si el
        # reloj monotónico de la máquina supera el intervalo, falso en
        # runners recién arrancados (veto determinista en CI).
        self.tab._opencode_last_sync_attempt = time.monotonic() - 1000.0
        with mock.patch("core.opencode_source.collect",
                        return_value=([], {"available": False,
                                           "reason": "not_installed",
                                           "method": "none",
                                           "warning": None,
                                           "version": None,
                                           "db_path": None})) as collect_mock:
            # Transición oculta→visible garantizada: en runners cargados
            # el showEvent puede llegar tarde (un solo processEvents no
            # basta) o no haber transición si la ventana ya estaba visible.
            self.tab.hide()
            self._app.processEvents()
            self.tab.show()
            deadline = time.monotonic() + 5.0
            while collect_mock.call_count == 0 \
                    and time.monotonic() < deadline:
                self._app.processEvents()
                time.sleep(0.01)
            collect_mock.assert_called_once()
        self.assertTrue(self.tab._opencode_seen)

    def test_selection_preserved_across_refresh(self) -> None:
        self._load_sessions(_make_session("s1"), _make_session("s2"))
        self.tab._selected_id = "s2"
        self.tab._render_sessions()
        self.assertEqual(self.tab._selected_session_id(), "s2")

    # -- detail --------------------------------------------------------
    def test_select_session_loads_grouped_todos(self) -> None:
        _make_db(self.db_path, {
            "s1": [(0, "doing", "in_progress", "high"),
                   (1, "later", "pending", "low"),
                   (2, "done", "completed", "medium"),
                   (3, "mystery", "weird", "ultra")]})
        self._load_sessions(_make_session("s1", title="Main work"))
        self._select("s1")
        self._run_worker(str(self.db_path), "s1")
        self.assertEqual(self.tab.detail_title.text(), "Main work")
        groups = self.tab._todo_items()
        self.assertEqual(list(groups),
                         ["En curso", "Pendientes", "Completadas",
                          "Otros estados"])
        self.assertEqual(groups["En curso"], ["doing"])
        self.assertEqual(groups["Pendientes"], ["later"])
        self.assertEqual(groups["Completadas"], ["done"])
        # Unknown state kept verbatim, grouped under Otros estados.
        self.assertEqual(groups["Otros estados"], ["mystery"])

    def test_empty_content_uses_placeholder(self) -> None:
        _make_db(self.db_path, {"s1": [(0, "   ", "pending", "low")]})
        self._load_sessions(_make_session("s1"))
        self._select("s1")
        self._run_worker(str(self.db_path), "s1")
        self.assertEqual(self.tab._todo_items()["Pendientes"],
                         ["(sin texto)"])

    def test_session_without_todos_shows_empty_state(self) -> None:
        _make_db(self.db_path)
        self._load_sessions(_make_session("s1"))
        self._select("s1")
        self._run_worker(str(self.db_path), "s1")
        self.assertEqual(self.tab._todo_items(), {})
        from PySide6.QtWidgets import QLabel

        texts = [label.text()
                 for label in self.tab.detail_body.findChildren(QLabel)]
        self.assertTrue(any("Sin tareas internas" in t for t in texts))

    def test_unavailable_source_shows_reason(self) -> None:
        _make_db(self.db_path)
        self.tab._opencode_cache.replace([_make_session("s1")])
        self.tab._opencode_status = {"available": True, "db_path": None}
        with mock.patch("core.opencode_source.resolve_db_path",
                        return_value=None):
            self.tab._load_opencode_cache()
            self._select("s1")
        self.assertEqual(self.tab._todo_items(), {})
        from PySide6.QtWidgets import QLabel

        texts = [label.text()
                 for label in self.tab.detail_body.findChildren(QLabel)]
        joined = "\n".join(texts)
        self.assertIn("no localizada", joined)
        self.assertNotIn("Traceback", joined)

    def test_truncation_note(self) -> None:
        todos = [(i, f"t{i}", "pending", "low") for i in range(502)]
        connection = sqlite3.connect(str(self.db_path))
        try:
            connection.execute(
                "CREATE TABLE session (id TEXT PRIMARY KEY,"
                " directory TEXT)")
            connection.execute("INSERT INTO session VALUES ('s1', '/x')")
            connection.execute(
                "CREATE TABLE todo (session_id TEXT, content TEXT,"
                " status TEXT, priority TEXT, position INTEGER,"
                " time_created INTEGER, time_updated INTEGER,"
                " PRIMARY KEY (session_id, position))"
            )
            for position, content, status, priority in todos:
                connection.execute(
                    "INSERT INTO todo VALUES (?, ?, ?, ?, ?, ?, ?)",
                    ("s1", content, status, priority, position,
                     1000, 2000))
            connection.commit()
        finally:
            connection.close()
        self._load_sessions(_make_session("s1"))
        self._select("s1")
        self._run_worker(str(self.db_path), "s1")
        groups = self.tab._todo_items()
        self.assertEqual(len(groups["Pendientes"]), 500)
        self.assertIn("500", self.tab.detail_status.text()
                      + self._detail_text())

    def _detail_text(self) -> str:
        from PySide6.QtWidgets import QLabel

        return "\n".join(label.text() for label in
                         self.tab.detail_body.findChildren(QLabel))

    def test_no_todo_content_leaks_from_other_session(self) -> None:
        _make_db(self.db_path, {"s1": [(0, "mine", "pending", "low")]},
                 other_content=SECRET_OTHER)
        self._load_sessions(_make_session("s1"), _make_session("s2"))
        self._select("s1")
        self._run_worker(str(self.db_path), "s1")
        blob = "\n".join(
            t for items in self.tab._todo_items().values() for t in items)
        self.assertIn("mine", blob)
        self.assertNotIn(SECRET_OTHER, blob)

    def test_rapid_selection_change_ignores_stale_result(self) -> None:
        from ui.opencode_tab import TodoWorker

        _make_db(self.db_path, {
            "s1": [(0, "old-task", "pending", "low")],
            "s2": [(0, "new-task", "pending", "low")]})
        self._load_sessions(_make_session("s1"), _make_session("s2"))
        # First load started for s1…
        self.tab._selected_id = "s1"
        self.tab._todo_gen += 1
        stale = TodoWorker(str(self.db_path), "s1", 500)
        stale._gen = self.tab._todo_gen
        self.tab._todo_worker = stale
        stale.succeeded.connect(self.tab._on_todos_succeeded)
        stale.failed.connect(self.tab._on_todos_failed)
        # …then the user selects s2 before s1 finishes. The tab never
        # disconnects the stale worker (that races with its emission);
        # the generation guard alone must ignore its late result.
        self.tab._selected_id = "s2"
        self.tab._todo_gen += 1
        current = TodoWorker(str(self.db_path), "s2", 500)
        current._gen = self.tab._todo_gen
        self.tab._todo_worker = current
        current.succeeded.connect(self.tab._on_todos_succeeded)
        current.failed.connect(self.tab._on_todos_failed)
        stale.run()  # stale result must be ignored
        self.assertEqual(self.tab._todo_items(), {})
        current.run()
        groups = self.tab._todo_items()
        self.assertEqual(groups["Pendientes"], ["new-task"])

    def test_cleanup_during_load_does_not_crash(self) -> None:
        _make_db(self.db_path, {"s1": [(0, "t", "pending", "low")]})
        self._load_sessions(_make_session("s1"))
        self.tab._selected_id = "s1"
        self.tab._show_session_detail("s1")
        self.assertIsNotNone(self.tab._todo_worker)
        self.tab.cleanup()
        self.assertIsNone(self.tab._todo_worker)
        self._app.processEvents()

    def test_real_async_worker_renders_detail(self) -> None:
        _make_db(self.db_path, {"s1": [(0, "async-t", "done-x", "low")]})
        self._load_sessions(_make_session("s1"))
        self.tab._selected_id = "s1"
        self.tab._show_session_detail("s1")
        self._wait_for_worker()
        self.assertIsNone(self.tab._todo_worker)
        groups = self.tab._todo_items()
        self.assertEqual(len(groups), 1)
        self.assertIn("async-t", groups["Otros estados"])

    def test_unknown_session_selection_is_honest(self) -> None:
        self._load_sessions(_make_session("s1"))
        self.tab._selected_id = "missing"
        self.tab._show_session_detail("missing")
        self.assertEqual(self.tab._todo_items(), {})
        self.assertIn("no disponible",
                      self.tab.detail_title.text().lower())

    # -- indicator: exact vs truncated vs unknown ----------------------
    def _cell_text(self, session_id: str) -> str:
        from PySide6.QtCore import Qt

        for row in range(self.tab.sessions_table.rowCount()):
            item = self.tab.sessions_table.item(row, 1)
            if item is not None and str(
                    item.data(Qt.ItemDataRole.UserRole)) == session_id:
                return self.tab.sessions_table.item(row, 4).text()
        self.fail(f"session row not found: {session_id}")

    def test_indicator_exact_500_vs_truncated(self) -> None:
        connection = sqlite3.connect(str(self.db_path))
        try:
            connection.execute(
                "CREATE TABLE session (id TEXT PRIMARY KEY,"
                " directory TEXT)")
            for sid in ("exact", "over"):
                connection.execute(
                    "INSERT INTO session VALUES (?, '/tmp/api')", (sid,))
            connection.execute(
                "CREATE TABLE todo (session_id TEXT, content TEXT,"
                " status TEXT, priority TEXT, position INTEGER,"
                " time_created INTEGER, time_updated INTEGER,"
                " PRIMARY KEY (session_id, position))"
            )
            for i in range(500):
                connection.execute(
                    "INSERT INTO todo VALUES (?, ?, ?, ?, ?, ?, ?)",
                    ("exact", f"t{i}", "pending", "low", i, 1000, 2000))
            for i in range(502):
                connection.execute(
                    "INSERT INTO todo VALUES (?, ?, ?, ?, ?, ?, ?)",
                    ("over", f"t{i}", "pending", "low", i, 1000, 2000))
            connection.commit()
        finally:
            connection.close()
        self._load_sessions(_make_session("exact"), _make_session("over"))
        for sid, expected in (("exact", "500"), ("over", "500+")):
            self._select(sid)
            self._run_worker(str(self.db_path), sid)
            self.assertEqual(self._cell_text(sid), expected)
        # Totals keep the truncated flag, never a bare 500 as exact.
        self.assertEqual(self.tab._todo_totals["over"], (500, True))
        self.assertEqual(self.tab._todo_totals["exact"], (500, False))

    def test_indicator_unavailable_and_not_loaded(self) -> None:
        _make_db(self.db_path)
        self._load_sessions(_make_session("s1"))
        # Not loaded yet.
        self.assertEqual(self._cell_text("s1"), "—")
        # Source unavailable.
        self.tab._opencode_sessions = {
            "s1": _make_session("s1"),
            "s2": _make_session("s2"),
        }
        self.tab._opencode_status = {"available": True, "db_path": None}
        self.tab._render_sessions()
        with mock.patch("core.opencode_source.resolve_db_path",
                        return_value=None):
            self.tab._selected_id = "s2"
            self.tab._show_session_detail("s2")
        self.assertEqual(self._cell_text("s2"), "—")

    # -- invalidation on sync ------------------------------------------
    def _sync_with(self, sessions: list[dict]) -> None:
        status = {"available": True, "version": "1.18.35",
                  "warning": None, "method": "cli+sqlite",
                  "complete_inventory": True,
                  "db_path": str(self.db_path)}
        with mock.patch.object(opencode_source, "collect",
                              return_value=(sessions, status)):
            self.tab._refresh_opencode(manual=True)

    def test_totals_invalidated_when_updated_at_changes(self) -> None:
        _make_db(self.db_path, {"s1": [(0, "one", "pending", "low")]})
        self._load_sessions(_make_session("s1"))
        self._select("s1")
        self._run_worker(str(self.db_path), "s1")
        self.assertEqual(self._cell_text("s1"), "1")
        # Sync brings the same session with a newer updated_at (and the
        # database gains a second todo meanwhile).
        connection = sqlite3.connect(str(self.db_path))
        try:
            connection.execute(
                "INSERT INTO todo VALUES (?, ?, ?, ?, ?, ?, ?)",
                ("s1", "two", "pending", "low", 1, 1000, 2000))
            connection.commit()
        finally:
            connection.close()
        self._sync_with([_make_session(
            "s1",
            updated_at=_iso(datetime.now(timezone.utc)
                            + timedelta(minutes=1)))])
        # Old count no longer shown, no query fired by the sync itself.
        self.assertEqual(self._cell_text("s1"), "—")
        self.assertNotIn("s1", self.tab._todo_cache)
        # Reselecting loads the fresh count.
        self.tab._selected_id = "s1"
        self.tab._show_session_detail("s1")
        self._run_worker(str(self.db_path), "s1")
        self.assertEqual(self._cell_text("s1"), "2")

    def test_purged_selected_session_clears_detail(self) -> None:
        _make_db(self.db_path, {"s1": [(0, "one", "pending", "low")]})
        self._load_sessions(_make_session("s1"), _make_session("s2"))
        self._select("s1")
        self._run_worker(str(self.db_path), "s1")
        self.assertEqual(self._cell_text("s1"), "1")
        # Upstream prunes s1: no ghost detail, no extra todo query.
        with mock.patch.object(
                opencode_source, "get_session_todos",
                side_effect=AssertionError("must not query")):
            self._sync_with([_make_session("s2")])
        self.assertIsNone(self.tab._selected_id)
        self.assertIsNone(self.tab._todo_worker)
        self.assertEqual(self.tab._todo_items(), {})
        self.assertIn("no disponible",
                      self.tab.detail_title.text().lower())

    def test_purged_while_loading_leaves_honest_state(self) -> None:
        entered = threading.Event()
        release = threading.Event()
        real = opencode_source.get_session_todos

        def gated(db_path, session_id, limit=500):
            entered.set()
            self.assertTrue(release.wait(10))
            return real(db_path, session_id, limit=limit)

        _make_db(self.db_path, {"s1": [(0, "one", "pending", "low")]})
        self._load_sessions(_make_session("s1"), _make_session("s2"))
        with mock.patch.object(opencode_source, "get_session_todos",
                              side_effect=gated):
            self.tab._selected_id = "s1"
            self.tab._show_session_detail("s1")
            self.assertTrue(entered.wait(5))
            worker = self.tab._todo_worker
            self.assertIsNotNone(worker)
            # Purge arrives while the worker is blocked.
            self._sync_with([_make_session("s2")])
            self.assertIsNone(self.tab._selected_id)
            release.set()
            self.assertTrue(worker.wait(10))
            self._app.processEvents()
        # Late result ignored: honest placeholder, empty groups.
        self.assertEqual(self.tab._todo_items(), {})
        self.assertIn("no disponible",
                      self.tab.detail_title.text().lower())
        self.assertNotIn("Cargando", self.tab.detail_status.text())

    # -- concurrency and thread lifecycle -------------------------------
    def test_rapid_real_loads_only_latest_renders(self) -> None:
        entered = threading.Event()
        release = threading.Event()
        real = opencode_source.get_session_todos

        def gated(db_path, session_id, limit=500):
            if session_id == "s1":
                entered.set()
                self.assertTrue(release.wait(10))
            return real(db_path, session_id, limit=limit)

        _make_db(self.db_path, {
            "s1": [(0, "old-task", "pending", "low")],
            "s2": [(0, "new-task", "pending", "low")]})
        self._load_sessions(_make_session("s1"), _make_session("s2"))
        with mock.patch.object(opencode_source, "get_session_todos",
                              side_effect=gated):
            self.tab._selected_id = "s1"
            self.tab._show_session_detail("s1")
            self.assertTrue(entered.wait(5))
            first = self.tab._todo_worker
            self.assertIsNotNone(first)
            # Second selection discards the blocked first worker.
            self.tab._selected_id = "s2"
            self.tab._show_session_detail("s2")
            self._wait_for_worker()
            groups = self.tab._todo_items()
            self.assertEqual(groups.get("Pendientes"), ["new-task"])
            release.set()
            # The stale thread really finishes…
            self.assertTrue(first.wait(10))
        # …its late result never renders, and it releases itself.
        self.assertEqual(self.tab._todo_items().get("Pendientes"),
                         ["new-task"])
        self.assertTrue(first.isFinished())
        self.assertTrue(self._pump_until_reaped(first))

    def test_cleanup_while_running_never_destroys_thread(self) -> None:
        entered = threading.Event()
        release = threading.Event()
        real = opencode_source.get_session_todos

        def gated(db_path, session_id, limit=500):
            entered.set()
            self.assertTrue(release.wait(10))
            return real(db_path, session_id, limit=limit)

        _make_db(self.db_path, {"s1": [(0, "t", "pending", "low")]})
        self._load_sessions(_make_session("s1"))
        with mock.patch.object(opencode_source, "get_session_todos",
                              side_effect=gated):
            self.tab._selected_id = "s1"
            self.tab._show_session_detail("s1")
            self.assertTrue(entered.wait(5))
            worker = self.tab._todo_worker
            self.assertIsNotNone(worker)
            self.tab.cleanup()
            self.assertIsNone(self.tab._todo_worker)
            # Still nothing rendered, no crash, thread alive…
            self.assertTrue(worker.isRunning())
            release.set()
            # …and it finishes on its own and frees itself.
            self.assertTrue(worker.wait(10))
            self.assertEqual(self.tab._todo_items(), {})
            self.assertTrue(worker.isFinished())
            self.assertTrue(self._pump_until_reaped(worker))

    def test_view_destroyed_during_load(self) -> None:
        entered = threading.Event()
        release = threading.Event()
        real = opencode_source.get_session_todos

        def gated(db_path, session_id, limit=500):
            entered.set()
            self.assertTrue(release.wait(10))
            return real(db_path, session_id, limit=limit)

        _make_db(self.db_path, {"s1": [(0, "t", "pending", "low")]})
        self._load_sessions(_make_session("s1"))
        with mock.patch.object(opencode_source, "get_session_todos",
                              side_effect=gated):
            self.tab._selected_id = "s1"
            self.tab._show_session_detail("s1")
            self.assertTrue(entered.wait(5))
            worker = self.tab._todo_worker
            self.assertIsNotNone(worker)
            # Destroying the view must not take the running thread down:
            # the worker is parentless and registry-held, and Qt
            # auto-disconnects its slots with the dead receiver.
            del self.tab
            gc.collect()
            release.set()
            self.assertTrue(worker.wait(10))
            self.assertTrue(self._pump_until_reaped(worker))
            # Etapa 1: destrucción determinista del worker ya unido.
            # Su deleteLater de _reap nunca se entregaría sin exec()
            # y sus slots retenían al tab hasta el apagado.
            from PySide6.QtCore import QCoreApplication, QEvent

            try:
                self.assertFalse(worker.isRunning())
                QCoreApplication.sendPostedEvents(
                    worker, QEvent.Type.DeferredDelete
                )
            except RuntimeError:
                pass


if __name__ == "__main__":
    unittest.main()
