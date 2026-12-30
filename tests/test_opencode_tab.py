"""Tests de ui.opencode_tab (puros, workers y render offscreen)."""

from __future__ import annotations

import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class _FakeCache:
    def __init__(self, *_a, **_k) -> None:
        self.sessions: dict = {}

    def load_safe(self):
        return dict(self.sessions), None

    def synced_at(self):
        return "2026-12-30 10:00"


class GroupTodosTests(unittest.TestCase):
    def test_group_todos(self) -> None:
        from ui.opencode_tab import group_todos

        todos = [
            {"status": "completed", "content": "hecho"},
            {"status": "pending", "content": "pend"},
            {"status": "in_progress", "content": "curso"},
            {"status": "raro", "content": "otro"},
            {"status": "", "content": "sin estado"},
            "no-dict",
        ]
        groups = group_todos(todos)  # type: ignore[arg-type]
        self.assertEqual(
            [g[0] for g in groups],
            ["En curso", "Pendientes", "Completadas", "Otros estados"],
        )
        self.assertEqual(groups[0][1][0]["content"], "curso")
        self.assertEqual(len(groups[3][1]), 2)
        self.assertEqual(group_todos([]), [])


class FormattingTests(unittest.TestCase):
    def test_format_helpers(self) -> None:
        from ui.opencode_tab import OpencodeTab

        self.assertEqual(OpencodeTab._format_reset_text(None), "")
        past = datetime.now(timezone.utc) - timedelta(hours=1)
        self.assertRegex(OpencodeTab._format_reset_text(past), r"^\d{2}/\d{2}/\d{4} \d{2}:\d{2}$")
        future_days = datetime.now(timezone.utc) + timedelta(days=2, hours=3)
        self.assertIn("· en 2 d", OpencodeTab._format_reset_text(future_days))
        future_hours = datetime.now(timezone.utc) + timedelta(hours=3, minutes=20)
        self.assertIn("· en 3 h", OpencodeTab._format_reset_text(future_hours))
        future_min = datetime.now(timezone.utc) + timedelta(minutes=5, seconds=30)
        self.assertIn("· en 5 min", OpencodeTab._format_reset_text(future_min))
        # Sin tz (naive) → TypeError interno → solo sello.
        naive = datetime(2026, 12, 30, 10, 0)
        self.assertNotIn("· en", OpencodeTab._format_reset_text(naive))

    def test_usage_error_text(self) -> None:
        from ui.opencode_tab import OpencodeTab

        self.assertIn("Sin credencial", OpencodeTab._usage_error_text(("no_credential", "")))
        self.assertIn("no compatible", OpencodeTab._usage_error_text(("forbidden", "")))
        self.assertIn("autenticación", OpencodeTab._usage_error_text(("auth", "")))
        self.assertIn("Sin conexión", OpencodeTab._usage_error_text(("network", "")))
        self.assertIn("falló (500)", OpencodeTab._usage_error_text(("server", "500")))
        self.assertIn("incompleta", OpencodeTab._usage_error_text(("format", "")))
        self.assertEqual(OpencodeTab._usage_error_text(("x", "mensaje")), "mensaje")
        self.assertEqual(
            OpencodeTab._usage_error_text(("x", "")), "No se pudo actualizar el consumo."
        )

    def test_clock_full_tooltip_cell(self) -> None:
        from PySide6.QtWidgets import QApplication, QLabel

        from ui.opencode_tab import OpencodeTab

        app = QApplication.instance() or QApplication([])
        self.assertEqual(OpencodeTab._format_clock(None), "—")
        self.assertEqual(OpencodeTab._format_full("basura"), "—")
        now = datetime.now(timezone.utc).isoformat()
        self.assertRegex(OpencodeTab._format_clock(now), r"^\d{2}:\d{2}:\d{2}$")
        old = (datetime.now(timezone.utc) - timedelta(days=3)).isoformat()
        self.assertRegex(OpencodeTab._format_clock(old), r"^\d{2}/\d{2} \d{2}:\d{2}$")
        self.assertRegex(OpencodeTab._format_full(old), r"^\d{2}/\d{2}/\d{4} \d{2}:\d{2}$")
        self.assertEqual(
            OpencodeTab._todo_tooltip({"status": "pending", "priority": "high", "position": 2}),
            "Estado: pending\nPrioridad: high\nPosición: 2",
        )
        item = OpencodeTab._cell("hola")
        self.assertEqual(item.text(), "hola")
        lbl = QLabel("x")
        OpencodeTab._apply_visual_state(lbl, "state", "ok")
        self.assertEqual(lbl.property("state"), "ok")
        _ = app


class WorkerTests(unittest.TestCase):
    def test_todo_worker_run(self) -> None:
        from ui.opencode_tab import TodoWorker

        ok: list = []
        fail: list = []
        w = TodoWorker("/tmp/db", "s1", 10)
        w.succeeded.connect(lambda sid, res: ok.append((sid, res)))
        w.failed.connect(lambda sid, kind: fail.append((sid, kind)))
        with mock.patch(
            "core.opencode_source.get_session_todos",
            return_value={"available": True, "todos": []},
        ):
            w.run()
        self.assertEqual(ok, [("s1", {"available": True, "todos": []})])
        from core.opencode_source import OpencodeNotFound

        with mock.patch(
            "core.opencode_source.get_session_todos",
            side_effect=OpencodeNotFound("x"),
        ):
            w.run()
        self.assertIn(("s1", "not_found"), fail)
        with mock.patch(
            "core.opencode_source.get_session_todos",
            side_effect=RuntimeError("boom"),
        ):
            w.run()
        self.assertIn(("s1", "error"), fail)

    def test_usage_worker_run(self) -> None:
        from ui.opencode_tab import UsageWorker

        ok: list = []
        fail: list = []
        w = UsageWorker(timeout=3)
        w.succeeded.connect(ok.append)
        w.failed.connect(lambda k, m: fail.append((k, m)))
        with mock.patch("core.opencode_usage.fetch_usage", return_value={"plan": "Go"}):
            w.run()
        self.assertEqual(ok, [{"plan": "Go"}])

        class _Err(Exception):
            kind = "network"

        with mock.patch("core.opencode_usage.fetch_usage", side_effect=_Err("sin red")):
            w.run()
        self.assertEqual(fail, [("network", "sin red")])

    def test_sync_worker_run(self) -> None:
        from ui.opencode_tab import SyncWorker

        cache = _FakeCache()
        ok: list = []
        fail: list = []
        w = SyncWorker(cache)
        w.succeeded.connect(lambda: ok.append(1))
        w.failed.connect(lambda: fail.append(1))
        with mock.patch(
            "core.opencode_source.collect",
            return_value=({"s1": {"id": "s1"}}, {"available": True}),
        ):
            w.run()
        self.assertEqual(ok, [1])
        self.assertEqual(w.result["cached"], {})
        self.assertFalse(fail)
        with mock.patch("core.opencode_source.collect", side_effect=RuntimeError("caído")):
            w.run()
        self.assertEqual(len(fail), 1)
        self.assertIn("caído", w.result["error"])


class OpencodeTabTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def _make_tab(self):
        from ui.opencode_tab import OpencodeTab

        with mock.patch("ui.opencode_tab.OpencodeCache", _FakeCache):
            return OpencodeTab()

    def test_render_sessions_usage_and_detail(self) -> None:
        tab = self._make_tab()
        tab._opencode_cache = _FakeCache()
        now = datetime.now(timezone.utc).isoformat()
        tab._opencode_sessions = {
            "s1": {
                "id": "s1",
                "title": "Sesión 1",
                "project": "proj",
                "model_id": "modelo",
                "updated_at": now,
                "directory": "/tmp/proj",
            },
            "s2": {
                "id": "s2",
                "title": "Sesión 2",
                "project": "otro",
                "updated_at": now,
            },
        }
        tab._opencode_status = {"available": True, "version": "1.2", "db_path": "/tmp/db"}
        tab._todo_totals = {"s1": (3, False), "s2": (500, True)}
        tab._render_sessions()
        self.assertEqual(tab.sessions_table.rowCount(), 2)
        self.assertIn("2 de 2 sesiones", tab.count_label.text())
        self.assertIn("v1.2", tab.status_label.text())
        self.assertEqual(tab._todo_total_text("s1"), "3")
        self.assertEqual(tab._todo_total_text("s2"), "500+")
        self.assertEqual(tab._todo_total_text("nope"), "—")
        # Filtro por proyecto.
        idx = tab.project_filter.findData("proj")
        self.assertGreaterEqual(idx, 0)
        tab.project_filter.setCurrentIndex(idx)
        self.assertEqual(tab.sessions_table.rowCount(), 1)
        tab.project_filter.setCurrentIndex(0)
        # Selección y detalle con tareas.
        self.assertTrue(tab._select_row("s1"))
        tab._on_session_selected()
        self.assertEqual(tab._selected_id, "s1")
        tab._render_todo_result(
            tab._opencode_sessions["s1"],
            {
                "available": True,
                "count": 2,
                "truncated": True,
                "todos": [
                    {
                        "status": "pending",
                        "content": "<b>uno</b>",
                        "priority": "high",
                        "position": 1,
                    },
                    {"status": "completed", "content": "dos"},
                ],
            },
        )
        groups = tab._todo_items()
        self.assertEqual(groups["Pendientes"], ["<b>uno</b>"])
        self.assertEqual(groups["Completadas"], ["dos"])
        tab._render_todo_result(
            tab._opencode_sessions["s1"], {"available": False, "reason": "query_failed"}
        )
        tab._render_todo_result(tab._opencode_sessions["s1"], {"available": True, "todos": []})
        tab._show_session_detail("inexistente")
        self.assertIsNone(tab._selected_id)

        # Consumo: snapshot + error.
        snapshot = {
            "plan": "OpenCode Go",
            "fetched_at": now,
            "windows": {
                "monthly": {"used": 40, "remaining": 60, "resets_at": now, "status": "ok"},
                "weekly": {"used": 10, "remaining": 90, "resets_at": now},
                "rolling": {"used": "basura"},
            },
        }
        tab._usage_snapshot = snapshot
        tab._usage_error = None
        tab._usage_loading = False
        tab._render_usage()
        self.assertTrue(tab.usage_plan_label.text().startswith("Plan:"))
        self.assertIn("Última actualización correcta:", tab.usage_updated_label.text())
        tab._usage_error = ("network", "")
        tab._render_usage()
        self.assertIn("datos antiguos", tab.usage_updated_label.text())
        tab._usage_snapshot = None
        tab._render_usage()
        self.assertIn("Sin conexión", tab.usage_updated_label.text())
        tab._usage_loading = True
        tab._render_usage()
        self.assertEqual(tab.usage_updated_label.text(), "Cargando consumo…")

        # Estados de sync.
        tab._opencode_status = {"available": False, "reason": "not_installed"}
        tab._render_sessions()
        self.assertIn("no detectado", tab.status_label.text())
        tab._opencode_status = {"available": False, "reason": "otro"}
        tab._render_sessions()
        self.assertIn("no disponible", tab.status_label.text())
        tab._opencode_status = {"available": True, "reason": "cli_missing_db_only"}
        tab._render_sessions()
        self.assertIn("CLI no encontrado", tab.status_label.text())
        tab._opencode_error = "aviso"
        tab._render_sessions()
        self.assertIn("Aviso: aviso", tab.status_label.text())
        tab.deleteLater()

    def test_sync_handlers_and_invalidation(self) -> None:
        from ui.opencode_tab import OpencodeTab

        tab = self._make_tab()
        now = datetime.now(timezone.utc).isoformat()
        worker = SimpleNamespace(
            result={"error": "fallo", "status": {"available": False}, "cached": {}}
        )
        tab._sync_worker = worker
        tab._sync_gen = 0
        with (
            mock.patch.object(tab, "sender", return_value=worker),
            mock.patch.object(OpencodeTab, "_is_current_sync_worker", return_value=True),
        ):
            tab._on_sync_failed()
        self.assertEqual(tab._opencode_error, "fallo")
        tab._opencode_sessions = {
            "s1": {"id": "s1", "updated_at": now},
            "s2": {"id": "s2", "updated_at": "viejo"},
        }
        tab._todo_cache = {"s1": (now, {}), "s2": ("otro", {}), "s3": (now, {})}
        tab._todo_totals = {"s1": (1, False), "s2": (2, False), "s3": (3, False)}
        tab._invalidate_stale_todos(tab._opencode_sessions)
        self.assertIn("s1", tab._todo_cache)
        self.assertNotIn("s2", tab._todo_cache)
        self.assertIsNone(tab._todo_totals["s2"])
        self.assertNotIn("s3", tab._todo_cache)
        self.assertNotIn("s3", tab._todo_totals)

    def test_cleanup_without_workers(self) -> None:
        from ui.opencode_tab import OpencodeTab

        tab = self._make_tab()
        tab.cleanup()
        tab.mark_seen()
        tab.deleteLater()
        _ = OpencodeTab


if __name__ == "__main__":
    unittest.main()
