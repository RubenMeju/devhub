"""UI integration tests for the OpenCode section in TasksTab (Fase 1).

Qt offscreen with temporary directories. Never touches real DevHub
data, the vault, the real OpenCode database or the network.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _make_session(session_id: str, **extra) -> dict:
    record = {
        "id": session_id,
        "source": "opencode",
        "title": f"Session {session_id}",
        "project": "api",
        "directory": "/tmp/api",
        "model_id": "m-test",
        "provider_id": "p-test",
        "agent": "build",
        "created_at": "2026-11-19T08:00:00+00:00",
        "updated_at": "2026-11-19T08:30:00+00:00",
        "tokens_input": 100,
        "tokens_output": 20,
        "tokens_reasoning": 5,
        "tokens_cache_read": 1000,
        "tokens_cache_write": 0,
        "cost_estimate": 0.0123,
    }
    record.update(extra)
    return record


class OpencodeTabTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        import time

        self._temporary = tempfile.TemporaryDirectory()
        self.directory = Path(self._temporary.name)
        tasks_file = self.directory / "tasks.json"
        cache_file = self.directory / "opencode_sessions.json"
        from core.opencode_cache import OpencodeCache
        from core.task_manager import TaskManager

        self._opencode_cache_patch = mock.patch(
            "ui.tasks_tab.OpencodeCache",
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
        # Los tests nunca consultan el OpenCode real: desactivar el
        # auto-sync salvo que el test lo pida explícitamente.
        self.tab._opencode_last_sync_attempt = time.monotonic()

    def tearDown(self) -> None:
        try:
            self.tab.cleanup()
        except Exception:
            pass
        self._opencode_cache_patch.stop()
        self._temporary.cleanup()

    def test_manual_table_intact(self) -> None:
        headers = [
            self.tab.table.horizontalHeaderItem(i).text()
            for i in range(self.tab.table.columnCount())
        ]
        self.assertEqual(headers[0], "Proyecto")
        self.assertEqual(headers[1], "Tarea / Comando")
        self.assertEqual(self.tab.table.columnCount(), 10)
        # Manual tasks still work alongside the new section.
        self.manager.add_task("api", command="pytest -q", status="success")
        self.tab._on_tasks(self.manager.load(), None)
        self.assertEqual(len(self.tab._tasks), 1)
        self.assertEqual(self.tab._opencode_sessions, {})

    def test_opencode_group_exists(self) -> None:
        self.assertTrue(hasattr(self.tab, "opencode_table"))
        self.assertTrue(hasattr(self.tab, "opencode_summary_label"))
        self.assertTrue(hasattr(self.tab, "opencode_refresh_button"))
        headers = [
            self.tab.opencode_table.horizontalHeaderItem(i).text()
            for i in range(self.tab.opencode_table.columnCount())
        ]
        self.assertIn("Coste est.", headers)
        self.assertIn("Razon.", headers)

    def test_opencode_render_with_cached_sessions(self) -> None:
        from ui.tasks_tab import OPENCODE_HEADERS

        self.assertEqual(len(OPENCODE_HEADERS), 9)
        self.tab._opencode_cache.replace(
            [_make_session("a"), _make_session("b", project="web")])
        self.tab._opencode_status = {"available": True, "version": "1.18.35"}
        self.tab._load_opencode_cache()
        self.assertEqual(len(self.tab._opencode_sessions), 2)
        self.assertEqual(self.tab.opencode_table.rowCount(), 2)
        summary = self.tab.opencode_summary_label.text()
        self.assertIn("2 sesiones", summary)
        self.assertIn("coste estimado", summary)

    def test_opencode_unavailable_degrades(self) -> None:
        self.tab._opencode_status = {"available": False,
                                     "reason": "not_installed"}
        self.tab._opencode_sessions = {}
        self.tab._render_opencode()
        self.assertIn("no detectado",
                      self.tab.opencode_status_label.text().lower())
        self.assertEqual(self.tab.opencode_table.rowCount(), 0)
        # Manual section is unaffected by the degradation.
        self.assertFalse(self.tab.empty_label.isHidden())

    def test_opencode_tokens_show_placeholder_when_missing(self) -> None:
        self.tab._opencode_cache.replace(
            [_make_session("a", tokens_reasoning=None,
                           cost_estimate=None)])
        self.tab._opencode_status = {"available": True}
        self.tab._load_opencode_cache()
        self.assertEqual(self.tab.opencode_table.rowCount(), 1)
        # Razon. column (6) and Coste est. column (8) show placeholder.
        self.assertEqual(self.tab.opencode_table.item(0, 6).text(), "—")
        self.assertEqual(self.tab.opencode_table.item(0, 8).text(), "—")

    def test_cost_label_marks_estimate(self) -> None:
        from core.opencode_source import COST_LABEL

        self.assertIn("no equivale a facturación real", COST_LABEL)

    def test_refresh_handles_collect_failure(self) -> None:
        with mock.patch("core.opencode_source.collect",
                        side_effect=RuntimeError("boom")):
            self.tab._refresh_opencode(manual=True)
        self.assertIn("boom", self.tab.opencode_status_label.text())

    def test_no_auto_sync_before_tab_shown(self) -> None:
        """Regresión: construir la pestaña (p. ej. MainWindow en otros
        tests) no debe consultar OpenCode ni escribir ninguna caché."""
        with mock.patch("core.opencode_source.collect") as collect_mock:
            self.tab._on_tasks([], None)
            self._app.processEvents()
            collect_mock.assert_not_called()
        self.assertFalse(self.tab._opencode_seen)

    def test_start_does_not_sync_without_showing(self) -> None:
        """R1: start() carga la caché pero no lanza sincronización;
        el primer sync ocurre en showEvent o manualmente."""
        with mock.patch("core.opencode_source.collect") as collect_mock:
            self.tab.start()
            self._app.processEvents()
            collect_mock.assert_not_called()
        self.assertFalse(self.tab._opencode_seen)

    def test_show_triggers_sync_once_visible(self) -> None:
        import time

        self.tab._opencode_last_sync_attempt = 0.0
        with mock.patch("core.opencode_source.collect",
                        return_value=([], {"available": False,
                                           "reason": "not_installed",
                                           "method": "none",
                                           "warning": None,
                                           "version": None,
                                           "db_path": None})) as collect_mock:
            self.tab.show()
            self._app.processEvents()
            collect_mock.assert_called_once()
        self.assertTrue(self.tab._opencode_seen)


if __name__ == "__main__":
    unittest.main()
