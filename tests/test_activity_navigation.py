"""Navigation tests for Fase 3: visible entry is "Actividad".

Qt offscreen. Verifies the main tab shows "Actividad" (not "Tareas"),
keeps exactly four tabs, keeps a single OpenCode experience, drives the
badge text and preserves the historical ``TasksTab`` / ``window.tasks_tab``
compatibility surface. Never touches real data, vault or network.
"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _sync_delete_window(window) -> None:
    """deleteLater + entrega determinista del DeferredDelete (Etapa 1).

    Sin exec(), processEvents() no entrega DeferredDelete en este
    entorno; la entrega dirigida por objeto sí destruye el C++ de
    inmediato, sin dejar MainWindows zombies hasta el apagado.
    """
    try:
        window.deleteLater()
    except RuntimeError:
        return
    try:
        from PySide6.QtCore import QCoreApplication, QEvent

        QCoreApplication.sendPostedEvents(
            window, QEvent.Type.DeferredDelete
        )
    except RuntimeError:
        pass


class ActivityNavigationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def _make_window(self):
        from ui.main_window import MainWindow

        patches = [
            # Etapa 1: suprime el arranque diferido de VaultTab (antes
            # se hacía parcheando QTimer.singleShot estático; el timer
            # ahora es un hijo del tab y ese parche ya no lo cubre).
            mock.patch(
                "ui.vault_tab.VaultTab._startup", lambda self: None
            ),
            mock.patch(
                "ui.main_window.MonitorThread.start", lambda self: None
            ),
            mock.patch("ui.tasks_tab.TasksTab.start", lambda self: None),
        ]
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)
        window = MainWindow(
            config={"close_to_tray": False, "window": {}},
        )
        # Orden LIFO: se ejecutan shutdown -> borrado síncrono.
        # shutdown primero para detener hilos y reproductor con el
        # C++ aún vivo (Etapa 1: evita fugas que colapsaban en
        # destroyQCoreApplication).
        self.addCleanup(_sync_delete_window, window)
        self.addCleanup(window.shutdown)
        return window

    def _tab_texts(self, window) -> list[str]:
        return [
            window.tabs.tabText(i) for i in range(window.tabs.count())
        ]

    def test_visible_tabs_are_dashboard_actividad_boveda_ocio(self) -> None:
        window = self._make_window()
        self.assertEqual(
            self._tab_texts(window),
            ["Dashboard", "Actividad", "Bóveda", "Ocio"],
        )

    def test_no_second_entry_for_opencode_experience(self) -> None:
        from ui.opencode_tab import OpencodeTab

        window = self._make_window()
        self.assertEqual(window.tabs.count(), 4)
        self.assertEqual(
            window.tabs.tabText(window.tabs.indexOf(window.tasks_tab)),
            "Actividad",
        )
        # Single experience: TasksTab IS the OpencodeTab instance.
        found = window.findChildren(OpencodeTab)
        self.assertEqual(len(found), 1)
        self.assertIs(found[0], window.tasks_tab)

    def test_badge_shows_actividad_with_and_without_count(self) -> None:
        window = self._make_window()
        window._update_tasks_badge(0)
        self.assertEqual(
            window.tabs.tabText(window._tasks_tab_index), "Actividad"
        )
        window._update_tasks_badge(3)
        self.assertEqual(
            window.tabs.tabText(window._tasks_tab_index), "Actividad (3)"
        )
        window._update_tasks_badge(0)
        self.assertEqual(
            window.tabs.tabText(window._tasks_tab_index), "Actividad"
        )

    def test_selecting_activity_tab_calls_mark_seen(self) -> None:
        window = self._make_window()
        with mock.patch.object(
            window.tasks_tab, "mark_seen"
        ) as mark_seen_mock:
            window._on_tab_changed(window._tasks_tab_index)
            mark_seen_mock.assert_called_once_with()
        with mock.patch.object(
            window.tasks_tab, "mark_seen"
        ) as mark_seen_mock:
            other = (window._tasks_tab_index + 1) % window.tabs.count()
            window._on_tab_changed(other)
            mark_seen_mock.assert_not_called()

    def test_tasks_tab_compatibility_surface_preserved(self) -> None:
        from ui.opencode_tab import OpencodeCache, OpencodeTab, TodoWorker
        from ui.tasks_tab import TasksTab

        window = self._make_window()
        self.assertTrue(issubclass(TasksTab, OpencodeTab))
        self.assertIsInstance(window.tasks_tab, TasksTab)
        self.assertIsInstance(window.tasks_tab, OpencodeTab)
        for name in (
            "_tasks_tab_index",
            "_update_tasks_badge",
            "_on_tab_changed",
            "tasks_tab",
        ):
            self.assertTrue(hasattr(window, name), msg=name)
        for name in (
            "unread_changed",
            "mark_seen",
            "start",
            "cleanup",
        ):
            self.assertTrue(
                hasattr(window.tasks_tab, name), msg=name
            )
        # Historical patch target still resolves.
        with mock.patch(
            "ui.tasks_tab.TasksTab.start", lambda self: None
        ):
            from ui.tasks_tab import TasksTab as Patched

            self.assertTrue(hasattr(Patched, "start"))
        self.assertTrue(issubclass(TodoWorker, object))
        self.assertTrue(issubclass(OpencodeCache, object))

    def test_session_column_tareas_preserved(self) -> None:
        from ui.opencode_tab import SESSION_HEADERS

        self.assertEqual(
            SESSION_HEADERS,
            ["Hora", "Título", "Proyecto", "Modelo", "Tareas"],
        )
        window = self._make_window()
        headers = [
            window.tasks_tab.sessions_table.horizontalHeaderItem(i).text()
            for i in range(window.tasks_tab.sessions_table.columnCount())
        ]
        self.assertEqual(headers, SESSION_HEADERS)


if __name__ == "__main__":
    unittest.main()
