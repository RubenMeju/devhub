"""Tests Fase 2: registro de atajos, ayuda y cableado en MainWindow.

Conjunto mínimo cerrado (Ctrl+1..4, Ctrl+,, Ctrl+R, Ctrl+L, F1, Esc
documental). Excluidos: Ctrl+K/búsqueda global, Ctrl+B, Ctrl+F, `?`
enlazado. Datos sintéticos, bóveda temporal, Qt offscreen. Nunca toca
datos reales.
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

FICTITIOUS_PASSWORD = "fase2-atajos-ficticia-xyz"

REQUIRED_IDS = {
    "tab_dashboard",
    "tab_activity",
    "tab_vault",
    "tab_ocio",
    "open_settings",
    "contextual_refresh",
    "lock_vault",
    "shortcuts_help",
    "cancel_close",
}


class ShortcutRegistryTests(unittest.TestCase):
    def test_closed_minimal_set(self) -> None:
        from ui.shortcuts import FORBIDDEN_SEQUENCES, shortcut_list

        entries = shortcut_list()
        ids = {e["id"] for e in entries}
        self.assertTrue(REQUIRED_IDS.issubset(ids))
        self.assertNotIn("Ctrl+K", [e["sequence"] for e in entries])
        self.assertNotIn("Ctrl+B", [e["sequence"] for e in entries])
        self.assertNotIn("Ctrl+F", [e["sequence"] for e in entries])
        for seq in FORBIDDEN_SEQUENCES:
            self.assertIn("Ctrl+K", seq)

    def test_no_duplicate_sequences(self) -> None:
        from ui.shortcuts import shortcut_sequences

        seqs = shortcut_sequences()
        self.assertEqual(len(seqs), len(set(seqs)))

    def test_no_question_mark_binding(self) -> None:
        from ui.shortcuts import shortcut_sequences

        for seq in shortcut_sequences():
            self.assertNotIn("?", seq)


class FocusGuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def test_editors_are_guarded(self) -> None:
        from PySide6.QtWidgets import (
            QComboBox,
            QLineEdit,
            QPlainTextEdit,
            QSpinBox,
            QTextEdit,
        )

        from ui.shortcuts import is_text_edit_focused

        for widget in (
            QLineEdit(),
            QTextEdit(),
            QPlainTextEdit(),
            QSpinBox(),
            QComboBox(),
        ):
            self.assertTrue(is_text_edit_focused(widget), type(widget))
            widget.deleteLater()
        self._app.processEvents()

    def test_non_editors_are_free(self) -> None:
        from PySide6.QtWidgets import QLabel, QPushButton, QSlider

        from ui.shortcuts import is_text_edit_focused

        self.assertFalse(is_text_edit_focused(None))
        self.assertFalse(is_text_edit_focused("not-a-widget"))
        for widget in (QLabel("x"), QPushButton("x"), QSlider()):
            self.assertFalse(is_text_edit_focused(widget))
            widget.deleteLater()
        self._app.processEvents()


class ShortcutsHelpDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def test_lists_every_registered_shortcut(self) -> None:
        from ui.shortcuts import shortcut_list
        from ui.shortcuts_help_dialog import ShortcutsHelpDialog

        dlg = ShortcutsHelpDialog()
        try:
            entries = shortcut_list()
            tables = dlg.findChildren(
                __import__(
                    "PySide6.QtWidgets", fromlist=["QTableWidget"]
                ).QTableWidget
            )
            self.assertTrue(tables)
            table = tables[0]
            self.assertEqual(table.rowCount(), len(entries))
            shown = {
                table.item(r, 0).text() for r in range(table.rowCount())
            }
            for entry in entries:
                self.assertIn(entry["sequence"], shown)
        finally:
            dlg.deleteLater()
            self._app.processEvents()


def _make_window():
    from ui.main_window import MainWindow

    patches = [
        mock.patch("ui.main_window.MonitorThread.start", lambda self: None),
        mock.patch("ui.tasks_tab.TasksTab.start", lambda self: None),
    ]
    for p in patches:
        p.start()
    tmp = tempfile.mkdtemp(prefix="devhub-fase2-")
    from core.vault_manager import VaultManager

    vault = VaultManager(str(Path(tmp) / "vault.enc"))
    vault.create(FICTITIOUS_PASSWORD)
    window = MainWindow(config={"close_to_tray": False, "window": {}}, vault=vault)
    return window, patches, tmp


class MainWindowShortcutsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def _teardown(self, window, patches) -> None:
        try:
            window.shutdown()
        except Exception:
            pass
        try:
            window.deleteLater()
        except Exception:
            pass
        self._app.processEvents()
        for p in patches:
            try:
                p.stop()
            except Exception:
                pass
        self._app.processEvents()

    def test_shortcuts_installed_once(self) -> None:
        window, patches, _tmp = _make_window()
        try:
            self.assertTrue(getattr(window, "_shortcuts_installed", False))
            first = list(getattr(window, "_app_shortcuts", []))
            self.assertGreaterEqual(len(first), 8)
            window._install_shortcuts()
            self.assertEqual(len(window._app_shortcuts), len(first))
            seqs = set()
            for sc in window._app_shortcuts:
                try:
                    seqs.add(sc.key().toString())
                except Exception:
                    pass
            self.assertNotIn("Ctrl+K", seqs)
        finally:
            self._teardown(window, patches)

    def test_goto_tabs(self) -> None:
        window, patches, _tmp = _make_window()
        try:
            window._goto_tab("vault")
            self.assertIs(window.tabs.currentWidget(), window.vault_tab)
            window._goto_tab("ocio")
            self.assertIs(window.tabs.currentWidget(), window.ocio_tab)
            window._goto_tab("dashboard")
            self.assertIs(window.tabs.currentWidget(), window.dashboard_tab)
            window._goto_tab("tasks")
            self.assertIs(window.tabs.currentWidget(), window.tasks_tab)
            window._goto_tab("nonexistent")  # no-op, no raise
        finally:
            self._teardown(window, patches)

    def _is_unlocked(self, vault) -> bool:
        value = vault.is_unlocked
        return bool(value() if callable(value) else value)

    def test_ctrl_l_locks_but_never_unlocks(self) -> None:
        window, patches, _tmp = _make_window()
        try:
            # Locked already: no-op, stays locked.
            window._lock_vault_only()
            self.assertFalse(self._is_unlocked(window.vault))
            # Simulate unlocked vault: Ctrl+L must lock.
            window.vault.unlock(FICTITIOUS_PASSWORD)
            self.assertTrue(self._is_unlocked(window.vault))
            window._lock_vault_only()
            self.assertFalse(self._is_unlocked(window.vault))
        finally:
            self._teardown(window, patches)

    def test_refresh_contextual_no_crash(self) -> None:
        window, patches, _tmp = _make_window()
        try:
            for tab in (
                window.dashboard_tab,
                window.tasks_tab,
                window.vault_tab,
                window.ocio_tab,
            ):
                window.tabs.setCurrentWidget(tab)
                window._refresh_current_tab()  # never raises
            self._app.processEvents()
        finally:
            self._teardown(window, patches)

    def test_settings_has_shortcuts_button(self) -> None:
        from ui.settings_dialog import SettingsDialog

        dlg = SettingsDialog(config={"close_to_tray": True})
        try:
            self.assertTrue(hasattr(dlg, "btn_shortcuts"))
            self.assertIn("F1", dlg.btn_shortcuts.text())
        finally:
            dlg.deleteLater()
            self._app.processEvents()

    def test_dashboard_tables_keyboard_focusable(self) -> None:
        from PySide6.QtCore import Qt

        window, patches, _tmp = _make_window()
        try:
            for table in (
                window.dashboard_tab.cpu_table,
                window.dashboard_tab.ram_table,
                window.dashboard_tab.gpu_table,
                window.dashboard_tab.docker_table,
            ):
                self.assertNotEqual(
                    table.focusPolicy(), Qt.FocusPolicy.NoFocus
                )
        finally:
            self._teardown(window, patches)


if __name__ == "__main__":
    unittest.main()
