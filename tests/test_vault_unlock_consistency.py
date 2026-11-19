"""Regresión: coherencia entre VaultManager y vista de Bóveda.

Cubre el defecto donde el diálogo inicial desbloqueaba el gestor pero
la pestaña conservaba la vista bloqueada («Desbloquear bóveda»), y el
reintento desde el botón no daba feedback coherente.

Seguridad: bóvedas temporales, QT offscreen, diálogos y QMessageBox
mockeados. Nunca toca la bóveda real, auth.json ni secretos reales.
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

FICTITIOUS_PASSWORD = "consistencia-boveda-xyz-123"


class VaultUnlockConsistencyTests(unittest.TestCase):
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
        from ui.vault_tab import VaultTab

        with mock.patch.object(VaultTab, "_startup", lambda self: None):
            tab = VaultTab(vault=manager)
        tab._startup_timer.stop()
        self._app.processEvents()
        return tab

    def _pump(self) -> None:
        self._app.processEvents()
        self._app.processEvents()

    def _destroy(self, tab) -> None:
        from ui import vault_tab as mod

        with (
            mock.patch.object(
                mod.MasterPasswordDialog, "exec", return_value=1
            ),
            mock.patch.object(mod.QMessageBox, "critical"),
            mock.patch.object(mod.QMessageBox, "warning"),
            mock.patch.object(mod.QMessageBox, "information"),
        ):
            tab.deleteLater()
            self._pump()

    # 1. Inicio correcto y apertura posterior de Bóveda.
    def test_1_startup_correct_then_open_tab(self) -> None:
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
                self.assertTrue(tab.btn_lock.isEnabled())
                # Abrir la pestaña después no re-pregunta.
                with mock.patch.object(
                    mod.MasterPasswordDialog,
                    "exec",
                    return_value=QDialog.DialogCode.Accepted,
                ) as exec2:
                    tab.sync_vault_view()
                    tab.show()
                    self._pump()
                    self.assertEqual(exec2.call_count, 0)
                self.assertEqual(tab.stack.currentIndex(), 1)
            finally:
                self._destroy(tab)

    # 2. Inicio incorrecto seguido de correcto.
    def test_2_startup_wrong_then_correct(self) -> None:
        from PySide6.QtWidgets import QDialog

        from ui import vault_tab as mod

        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            manager.lock()
            tab = self._make_tab_no_autostart(manager)
            try:
                passwords = ["incorrecta-12345678", FICTITIOUS_PASSWORD]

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
                    mock.patch.object(mod.QMessageBox, "warning") as warn,
                ):
                    tab._startup()
                    self.assertEqual(exec_mock.call_count, 2)
                    self.assertEqual(warn.call_count, 1)
                self.assertTrue(tab.vault.is_unlocked)
                self.assertEqual(tab.stack.currentIndex(), 1)
            finally:
                self._destroy(tab)

    # 3. Botón con contraseña incorrecta.
    def test_3_button_wrong_password(self) -> None:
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
                ):
                    tab._startup()
                self.assertEqual(tab.stack.currentIndex(), 0)
                with (
                    mock.patch.object(
                        mod.MasterPasswordDialog,
                        "exec",
                        side_effect=[
                            QDialog.DialogCode.Accepted,
                            QDialog.DialogCode.Rejected,
                        ],
                    ) as exec_mock,
                    mock.patch.object(
                        mod.MasterPasswordDialog,
                        "password",
                        return_value="incorrecta-12345678",
                    ),
                    mock.patch.object(mod.QMessageBox, "warning") as warn,
                    mock.patch.object(
                        manager, "unlock", wraps=manager.unlock
                    ) as unlock_mock,
                ):
                    tab._unlock_or_create()
                    self.assertEqual(warn.call_count, 1)
                    self.assertEqual(unlock_mock.call_count, 1)
                    self.assertGreaterEqual(exec_mock.call_count, 1)
                self.assertFalse(tab.vault.is_unlocked)
                self.assertEqual(tab.stack.currentIndex(), 0)
                self.assertFalse(tab.btn_lock.isEnabled())
            finally:
                self._destroy(tab)

    # 4. Botón con contraseña correcta.
    def test_4_button_correct_password(self) -> None:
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
                ):
                    tab._startup()
                seen: list = []
                tab.vaultStateChanged.connect(seen.append)
                with (
                    mock.patch.object(
                        mod.MasterPasswordDialog,
                        "exec",
                        return_value=QDialog.DialogCode.Accepted,
                    ),
                    mock.patch.object(
                        mod.MasterPasswordDialog,
                        "password",
                        return_value=FICTITIOUS_PASSWORD,
                    ),
                ):
                    tab._unlock_or_create()
                self.assertTrue(tab.vault.is_unlocked)
                self.assertEqual(tab.stack.currentIndex(), 1)
                self.assertTrue(tab.btn_lock.isEnabled())
                self.assertIn(True, seen)
            finally:
                self._destroy(tab)

    # 5. Apertura con gestor previamente desbloqueado.
    def test_5_tab_opens_when_already_unlocked(self) -> None:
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
                self.assertEqual(tab.stack.currentIndex(), 1)
                # Simula el defecto histórico: vista bloqueada con
                # gestor desbloqueado; sync debe repararla sin dialogar.
                tab.stack.setCurrentIndex(0)
                with mock.patch.object(
                    mod.MasterPasswordDialog,
                    "exec",
                    return_value=QDialog.DialogCode.Accepted,
                ) as exec2:
                    tab.sync_vault_view()
                    self.assertEqual(exec2.call_count, 0)
                self.assertEqual(tab.stack.currentIndex(), 1)
            finally:
                self._destroy(tab)

    # 5b. Desbloqueo externo tras _startup_done (vista obsoleta).
    def test_5b_external_unlock_after_startup_syncs_on_show(self) -> None:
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
                ):
                    tab._startup()
                self.assertFalse(manager.is_unlocked)
                self.assertEqual(tab.stack.currentIndex(), 0)
                manager.unlock(FICTITIOUS_PASSWORD)
                # Estado incoherente (el bug): desbloqueado pero vista en 0.
                self.assertTrue(manager.is_unlocked)
                self.assertEqual(tab.stack.currentIndex(), 0)
                with mock.patch.object(
                    mod.MasterPasswordDialog,
                    "exec",
                    return_value=QDialog.DialogCode.Accepted,
                ) as exec_mock:
                    tab.sync_vault_view()
                    self.assertEqual(exec_mock.call_count, 0)
                self.assertEqual(tab.stack.currentIndex(), 1)
                self.assertTrue(tab.btn_lock.isEnabled())
            finally:
                self._destroy(tab)

    # 6. Bloqueo y posterior desbloqueo desde la UI.
    def test_6_lock_then_unlock_from_ui(self) -> None:
        from PySide6.QtWidgets import QDialog

        from ui import vault_tab as mod

        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            tab = self._make_tab_no_autostart(manager)
            try:
                with mock.patch.object(
                    mod.MasterPasswordDialog,
                    "exec",
                    return_value=QDialog.DialogCode.Accepted,
                ):
                    pass
                tab._show_unlocked()
                self.assertEqual(tab.stack.currentIndex(), 1)
                tab.lock_vault()
                self.assertFalse(manager.is_unlocked)
                self.assertEqual(tab.stack.currentIndex(), 0)
                with (
                    mock.patch.object(
                        mod.MasterPasswordDialog,
                        "exec",
                        return_value=QDialog.DialogCode.Accepted,
                    ),
                    mock.patch.object(
                        mod.MasterPasswordDialog,
                        "password",
                        return_value=FICTITIOUS_PASSWORD,
                    ),
                ):
                    tab._unlock_or_create()
                self.assertTrue(manager.is_unlocked)
                self.assertEqual(tab.stack.currentIndex(), 1)
            finally:
                self._destroy(tab)

    # 7. Señales y estado visual coherentes (sin duplicados).
    def test_7_signals_single_transition(self) -> None:
        from PySide6.QtWidgets import QDialog

        from ui import vault_tab as mod

        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            manager.lock()
            tab = self._make_tab_no_autostart(manager)
            try:
                seen: list = []
                tab.vaultStateChanged.connect(seen.append)
                with mock.patch.object(
                    mod.MasterPasswordDialog,
                    "exec",
                    return_value=QDialog.DialogCode.Rejected,
                ):
                    tab._startup()
                self.assertEqual(seen, [False])
                with (
                    mock.patch.object(
                        mod.MasterPasswordDialog,
                        "exec",
                        return_value=QDialog.DialogCode.Accepted,
                    ),
                    mock.patch.object(
                        mod.MasterPasswordDialog,
                        "password",
                        return_value=FICTITIOUS_PASSWORD,
                    ),
                ):
                    tab._unlock_or_create()
                self.assertEqual(seen, [False, True])
                # Sincronizaciones redundantes no re-emiten.
                tab.sync_vault_view()
                tab.sync_vault_view()
                self.assertEqual(seen, [False, True])
                self.assertEqual(tab.stack.currentIndex(), 1)
            finally:
                self._destroy(tab)

    # 8. Ausencia de instancias duplicadas del gestor.
    def test_8_no_duplicate_managers(self) -> None:
        from PySide6.QtWidgets import QDialog

        from core.tmdb_key_store import TmdbKeyStore
        from ui import vault_tab as mod
        from ui.main_window import MainWindow

        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_manager(tmp)
            store = TmdbKeyStore(manager)
            with mock.patch.object(
                mod.MasterPasswordDialog,
                "exec",
                return_value=QDialog.DialogCode.Rejected,
            ):
                window = MainWindow(
                    config={"close_to_tray": False, "window": {}},
                    vault=manager,
                    tmdb_store=store,
                )
                try:
                    window.vault_tab._startup_timer.stop()
                    self._app.processEvents()
                    self.assertIs(window.vault, manager)
                    self.assertIs(window.vault_tab.vault, manager)
                    self.assertIs(window.tmdb_store.vault, manager)
                    self.assertIs(window.tmdb_store, store)
                    self.assertIs(
                        window.vault_tab._tmdb_store, window.tmdb_store
                    )
                finally:
                    try:
                        window.shutdown()
                    except Exception:
                        pass
                    window.deleteLater()
                    self._pump()


if __name__ == "__main__":
    unittest.main()
