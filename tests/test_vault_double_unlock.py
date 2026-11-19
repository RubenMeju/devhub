"""Regresión: la bóveda desbloqueada no debe re-pedir contraseña.

Cubre el defecto de ``VaultTab._startup()`` que comprobaba
``vault.exists`` sin comprobar antes ``vault.is_unlocked``.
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

FICTITIOUS_PASSWORD = "ficticia-doble-unlock-xyz"


class VaultDoubleUnlockTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def _make_manager(self, tmp: str):
        from core.vault_manager import VaultManager

        manager = VaultManager(str(Path(tmp) / "vault.enc"))
        manager.create(FICTITIOUS_PASSWORD)
        return manager

    def _make_tab_no_autostart(self, manager):
        """Crea VaultTab bloqueando el arranque automático (Etapa 1)."""
        from ui.vault_tab import VaultTab

        with mock.patch.object(VaultTab, "_startup", lambda self: None):
            return VaultTab(vault=manager)

    def test_startup_already_unlocked_no_dialog(self) -> None:
        """Caso 1: vault ya desbloqueado -> sin diálogo, vista abierta."""
        from PySide6.QtWidgets import QDialog

        from ui import vault_tab as mod

        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            self.assertTrue(manager.is_unlocked)
            tab = self._make_tab_no_autostart(manager)
            try:
                with mock.patch.object(
                    mod.MasterPasswordDialog,
                    "exec",
                    return_value=QDialog.DialogCode.Accepted,
                ) as exec_mock:
                    tab._startup()
                    self.assertEqual(exec_mock.call_count, 0)
                self.assertTrue(tab.vault.is_unlocked)
                self.assertEqual(tab.stack.currentIndex(), 1)
            finally:
                tab.deleteLater()
                self._app.processEvents()

    def test_unlock_or_create_already_unlocked_no_dialog(self) -> None:
        """Caso 1b: botón con vault abierto -> sin diálogo ni re-unlock."""
        from PySide6.QtWidgets import QDialog

        from ui import vault_tab as mod

        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            tab = self._make_tab_no_autostart(manager)
            try:
                with (
                    mock.patch.object(
                        mod.MasterPasswordDialog,
                        "exec",
                        return_value=QDialog.DialogCode.Accepted,
                    ) as exec_mock,
                    mock.patch.object(
                        manager, "unlock", wraps=manager.unlock
                    ) as unlock_mock,
                ):
                    tab._unlock_or_create()
                    self.assertEqual(exec_mock.call_count, 0)
                    self.assertEqual(unlock_mock.call_count, 0)
                self.assertEqual(tab.stack.currentIndex(), 1)
                self.assertTrue(tab.vault.is_unlocked)
            finally:
                tab.deleteLater()
                self._app.processEvents()

    def test_startup_locked_single_dialog_unlocks(self) -> None:
        """Caso 2: bloqueada + correcta -> un diálogo y desbloquea."""
        from PySide6.QtWidgets import QDialog

        from ui import vault_tab as mod

        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            manager.lock()
            tab = self._make_tab_no_autostart(manager)
            try:
                with (
                    mock.patch.object(
                        mod.MasterPasswordDialog,
                        "exec",
                        return_value=QDialog.DialogCode.Accepted,
                    ) as exec_mock,
                    mock.patch.object(
                        mod.MasterPasswordDialog,
                        "password",
                        return_value=FICTITIOUS_PASSWORD,
                    ),
                ):
                    tab._startup()
                    self.assertEqual(exec_mock.call_count, 1)
                self.assertTrue(tab.vault.is_unlocked)
                self.assertEqual(tab.stack.currentIndex(), 1)
            finally:
                tab.deleteLater()
                self._app.processEvents()

    def test_cancel_keeps_locked_and_button_retries_once(self) -> None:
        """Caso 3: cancelar -> bloqueada; Desbloquear -> un solo diálogo."""
        from PySide6.QtWidgets import QDialog

        from ui import vault_tab as mod

        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            manager.lock()
            tab = self._make_tab_no_autostart(manager)
            try:
                with mock.patch.object(
                    mod.MasterPasswordDialog,
                    "exec",
                    return_value=QDialog.DialogCode.Rejected,
                ) as exec_mock:
                    tab._startup()
                    self.assertEqual(exec_mock.call_count, 1)
                self.assertFalse(tab.vault.is_unlocked)
                self.assertEqual(tab.stack.currentIndex(), 0)
                with (
                    mock.patch.object(
                        mod.MasterPasswordDialog,
                        "exec",
                        return_value=QDialog.DialogCode.Accepted,
                    ) as exec2,
                    mock.patch.object(
                        mod.MasterPasswordDialog,
                        "password",
                        return_value=FICTITIOUS_PASSWORD,
                    ),
                ):
                    tab._unlock_or_create()
                    self.assertEqual(exec2.call_count, 1)
                self.assertTrue(tab.vault.is_unlocked)
                self.assertEqual(tab.stack.currentIndex(), 1)
            finally:
                tab.deleteLater()
                self._app.processEvents()

    def test_wrong_password_retries_then_succeeds(self) -> None:
        """Caso 2b: incorrecta -> aviso y reintento; correcta entra."""
        from PySide6.QtWidgets import QDialog

        from ui import vault_tab as mod

        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            manager.lock()
            tab = self._make_tab_no_autostart(manager)
            try:
                passwords = ["erronea-12345678", FICTITIOUS_PASSWORD]

                def fake_password(_self):
                    return passwords.pop(0)

                with (
                    mock.patch.object(
                        mod.MasterPasswordDialog,
                        "exec",
                        return_value=QDialog.DialogCode.Accepted,
                    ) as exec_mock,
                    mock.patch.object(
                        mod.MasterPasswordDialog, "password", fake_password
                    ),
                    mock.patch(
                        "PySide6.QtWidgets.QMessageBox.warning",
                        return_value=None,
                    ),
                ):
                    tab._startup()
                    self.assertEqual(exec_mock.call_count, 2)
                self.assertTrue(tab.vault.is_unlocked)
                self.assertEqual(tab.stack.currentIndex(), 1)
            finally:
                tab.deleteLater()
                self._app.processEvents()

    def test_tab_switch_does_not_ask_again(self) -> None:
        """Caso 4: cambiar a Bóveda tras desbloquear no re-pregunta."""
        from PySide6.QtWidgets import QDialog

        from ui import vault_tab as mod

        with tempfile.TemporaryDirectory() as tmp:
            import core.vault_manager as vm

            fake_vault = Path(tmp) / "vault.enc"
            orig = vm.VAULT_FILE
            vm.VAULT_FILE = fake_vault
            try:
                seed = vm.VaultManager(str(fake_vault))
                seed.create(FICTITIOUS_PASSWORD)
                seed.lock()
                with (
                    mock.patch.object(
                        mod.MasterPasswordDialog,
                        "exec",
                        return_value=QDialog.DialogCode.Accepted,
                    ) as exec_mock,
                    mock.patch.object(
                        mod.MasterPasswordDialog,
                        "password",
                        return_value=FICTITIOUS_PASSWORD,
                    ),
                ):
                    from ui.main_window import MainWindow

                    window = MainWindow(
                        config={"close_to_tray": False, "window": {}}
                    )
                    try:
                        self._app.processEvents()
                        self._app.processEvents()
                        self.assertTrue(window.vault_tab.vault.is_unlocked)
                        count_after_startup = exec_mock.call_count
                        self.assertGreaterEqual(count_after_startup, 1)
                        window.tabs.setCurrentWidget(window.vault_tab)
                        self._app.processEvents()
                        self.assertEqual(
                            exec_mock.call_count, count_after_startup
                        )
                        self.assertTrue(window.vault_tab.vault.is_unlocked)
                    finally:
                        window.shutdown()
                        window.deleteLater()
                        # Entrega determinista (Etapa 1): processEvents()
                        # sin exec() no entrega DeferredDelete aquí.
                        from PySide6.QtCore import QCoreApplication, QEvent

                        QCoreApplication.sendPostedEvents(
                            window, QEvent.Type.DeferredDelete
                        )
            finally:
                vm.VAULT_FILE = orig

    def test_duplicate_startup_no_double_dialog(self) -> None:
        """Dos llamadas a _startup no generan dos diálogos."""
        from PySide6.QtWidgets import QDialog

        from ui import vault_tab as mod

        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            manager.lock()
            tab = self._make_tab_no_autostart(manager)
            try:
                with (
                    mock.patch.object(
                        mod.MasterPasswordDialog,
                        "exec",
                        return_value=QDialog.DialogCode.Accepted,
                    ) as exec_mock,
                    mock.patch.object(
                        mod.MasterPasswordDialog,
                        "password",
                        return_value=FICTITIOUS_PASSWORD,
                    ),
                ):
                    tab._startup()
                    tab._startup()
                    self.assertEqual(exec_mock.call_count, 1)
                self.assertTrue(tab.vault.is_unlocked)
                self.assertEqual(tab.stack.currentIndex(), 1)
            finally:
                tab.deleteLater()
                self._app.processEvents()


if __name__ == "__main__":
    unittest.main()
