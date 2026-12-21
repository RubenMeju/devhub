"""Tests del rediseño de la Bóveda (visual + interacciones + TMDB en Ajustes).

Qt offscreen con bóvedas sintéticas en directorios temporales y diálogos
mockeados. Nunca toca datos reales, config ni red.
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

MASTER = "redisenyo-test-12345"
FAKE_TMDB_KEY = "tmdb-ficticia-redisenyo"


class VaultRedesignTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def _make_unlocked_tab(self, tmp: str):
        from core.vault_manager import VaultManager
        from ui.vault_tab import VaultTab

        manager = VaultManager(str(Path(tmp) / "vault.enc"))
        manager.create(MASTER)
        entry = manager.add_entry("GitHub", "demo@example.com", "secreto-demo")
        tab = VaultTab(vault=manager)
        self._app.processEvents()
        self.assertEqual(tab.stack.currentIndex(), 1)
        if tab.table.rowCount():
            tab.table.selectRow(0)
        return manager, tab, entry

    # -- tabla / revelar por fila --------------------------------------
    def test_table_has_actions_column_and_edit_button(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            _mgr, tab, _entry = self._make_unlocked_tab(tmp)
            self.assertEqual(tab.table.columnCount(), 4)
            self.assertEqual(tab.table.objectName(), "vaultTable")
            self.assertTrue(hasattr(tab, "btn_edit"))
            self.assertFalse(hasattr(tab, "show_check"))

    def test_reveal_by_row_and_hide_all(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            _mgr, tab, entry = self._make_unlocked_tab(tmp)
            row = tab.table.currentRow()
            self.assertEqual(tab.table.item(row, 2).text(), "\u2022" * 10)
            tab._toggle_reveal(entry["id"])
            self.assertEqual(tab.table.item(row, 2).text(), "secreto-demo")
            tab._hide_all_revealed()
            self.assertEqual(tab.table.item(row, 2).text(), "\u2022" * 10)

    def test_lock_hides_revealed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            _mgr, tab, entry = self._make_unlocked_tab(tmp)
            tab._toggle_reveal(entry["id"])
            tab.lock_vault()
            self.assertEqual(tab._revealed_ids, set())

    def test_clipboard_clears_only_our_copy(self) -> None:
        from PySide6.QtWidgets import QApplication

        with tempfile.TemporaryDirectory() as tmp:
            _mgr, tab, entry = self._make_unlocked_tab(tmp)
            clip = QApplication.clipboard()
            tab._copy_password(entry["id"])
            self.assertEqual(clip.text(), "secreto-demo")
            tab._clear_clipboard_if_unchanged()
            self.assertEqual(clip.text(), "")
            # Si el usuario copió otra cosa, no se toca.
            tab._copy_password(entry["id"])
            clip.setText("otra-cosa-del-usuario")
            tab._clear_clipboard_if_unchanged()
            self.assertEqual(clip.text(), "otra-cosa-del-usuario")

    def test_lock_clears_only_our_clipboard_copy(self) -> None:
        from PySide6.QtWidgets import QApplication

        clip = QApplication.clipboard()
        # Bloquear con nuestra copia vigente: se limpia.
        with tempfile.TemporaryDirectory() as tmp:
            _mgr, tab, entry = self._make_unlocked_tab(tmp)
            tab._copy_password(entry["id"])
            self.assertEqual(clip.text(), "secreto-demo")
            tab.lock_vault()
            self.assertEqual(clip.text(), "")
        # Bloquear tras copiar otra cosa: no se destruye.
        with tempfile.TemporaryDirectory() as tmp:
            _mgr, tab, entry = self._make_unlocked_tab(tmp)
            tab._copy_password(entry["id"])
            clip.setText("no-tocar")
            tab.lock_vault()
            self.assertEqual(clip.text(), "no-tocar")

    # -- editar credencial ---------------------------------------------
    def test_edit_entry_updates_vault(self) -> None:
        from PySide6.QtWidgets import QDialog

        from ui import vault_tab as vault_mod

        with tempfile.TemporaryDirectory() as tmp:
            manager, tab, entry = self._make_unlocked_tab(tmp)
            seen: dict = {}

            class FakeDialog:
                def __init__(self, entry=None, parent=None):
                    seen["entry"] = entry

                def exec(self):
                    return QDialog.DialogCode.Accepted

                def data(self):
                    return {
                        "service": "GitHub",
                        "username": "nuevo@example.com",
                        "password": "secreto-nuevo",
                    }

            with mock.patch.object(vault_mod, "CredentialDialog", FakeDialog):
                tab._edit_entry()
            self.assertEqual(seen["entry"]["id"], entry["id"])
            updated = manager.get_entry(entry["id"])
            self.assertEqual(updated["username"], "nuevo@example.com")
            self.assertEqual(updated["password"], "secreto-nuevo")

    # -- QSS scoped ------------------------------------------------------
    def test_vault_qss_scoped_block(self) -> None:
        from ui.theme import VAULT_QSS

        self.assertIn("#vaultTable", VAULT_QSS)
        self.assertIn("#vaultStatus", VAULT_QSS)
        self.assertIn("#vaultLockedCard", VAULT_QSS)

    # -- TMDB en Ajustes -------------------------------------------------
    def test_tmdb_group_locked_and_unlocked_in_settings(self) -> None:
        from core.tmdb_key_store import TmdbKeyStore
        from core.vault_manager import VaultManager
        from ui.settings_dialog import SettingsDialog

        with tempfile.TemporaryDirectory() as tmp:
            manager = VaultManager(str(Path(tmp) / "vault.enc"))
            store = TmdbKeyStore(manager)
            dlg = SettingsDialog(
                config={"media": {}}, vault=manager, tmdb_store=store
            )
            # Bloqueada: grupo deshabilitado + nota visible.
            self.assertFalse(dlg.btn_tmdb_save.isEnabled())
            self.assertFalse(dlg.tmdb_locked_note.isHidden())
            manager.create(MASTER)
            dlg.refresh_tmdb_status()
            self.assertTrue(dlg.btn_tmdb_save.isEnabled())
            self.assertFalse(dlg.btn_tmdb_delete.isEnabled())
            self.assertTrue(dlg.tmdb_locked_note.isHidden())
            store.set_key(FAKE_TMDB_KEY)
            dlg.refresh_tmdb_status()
            self.assertTrue(dlg.btn_tmdb_delete.isEnabled())
            self.assertEqual(dlg.btn_tmdb_save.text(), "Sustituir clave")

    def test_tmdb_save_in_settings_emits_signal(self) -> None:
        from core.tmdb_key_store import TmdbKeyStore
        from core.vault_manager import VaultManager
        from ui.settings_dialog import SettingsDialog

        with tempfile.TemporaryDirectory() as tmp:
            manager = VaultManager(str(Path(tmp) / "vault.enc"))
            manager.create(MASTER)
            store = TmdbKeyStore(manager)
            dlg = SettingsDialog(
                config={"media": {}}, vault=manager, tmdb_store=store
            )
            seen: list[bool] = []
            dlg.tmdbKeyStateChanged.connect(seen.append)
            with mock.patch.object(
                SettingsDialog, "_prompt_tmdb_key", return_value=FAKE_TMDB_KEY
            ):
                dlg._on_tmdb_save()
            self.assertEqual(seen, [True])
            self.assertTrue(store.has_key())


if __name__ == "__main__":
    unittest.main()
