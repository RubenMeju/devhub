"""Regresión Fase 4: un primer arranque sin bóveda no debe cerrar la app.

Diagnóstico: la supuesta "auto-salida a los ~30 s" resultó ser un
artefacto del harness (`wait` devolvía 0 sin esperar); la aplicación
nunca se cerró sola (supervivencia demostrada 100-155 s en offscreen
y X, con HOME nuevo y con bóveda). Esta prueba fija el invariante
real: rechazar el diálogo inicial de creación de bóveda deja la
pestaña bloqueada y NO provoca cierre ni quit.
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


class VaultFirstRunTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def _make_tab(self, tmp: str):
        from core.vault_manager import VaultManager
        from ui.vault_tab import VaultTab

        return VaultTab(vault=VaultManager(str(Path(tmp) / "vault.enc")))

    def test_rejected_create_dialog_keeps_app_alive(self) -> None:
        """Rechazar «Crear bóveda» no cierra ni pide salir."""
        from PySide6.QtWidgets import QApplication, QDialog

        from ui import vault_tab as vault_tab_module

        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            quit_calls: list = []
            with (
                mock.patch.object(
                    vault_tab_module.MasterPasswordDialog,
                    "exec",
                    return_value=QDialog.DialogCode.Rejected,
                ),
                mock.patch.object(
                    QApplication, "quit", side_effect=lambda *a: quit_calls.append(a)
                ),
            ):
                tab._startup()
                self._app.processEvents()
            self.assertEqual(quit_calls, [])
            self.assertEqual(tab.stack.currentIndex(), 0)
            self.assertFalse(tab.vault.exists)
            tab.deleteLater()
            self._app.processEvents()

    def test_accepted_create_dialog_unlocks(self) -> None:
        """Aceptar «Crear bóveda» crea el fichero y desbloquea."""
        from PySide6.QtWidgets import QDialog

        from ui import vault_tab as vault_tab_module

        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            with (
                mock.patch.object(
                    vault_tab_module.MasterPasswordDialog,
                    "exec",
                    return_value=QDialog.DialogCode.Accepted,
                ),
                mock.patch.object(
                    vault_tab_module.MasterPasswordDialog,
                    "password",
                    return_value="ficticia-fase4-xyz",
                ),
            ):
                self.assertTrue(tab._create_loop())
            self.assertTrue(tab.vault.exists)
            self.assertTrue(tab.vault.is_unlocked)
            tab.lock_vault()
            self.assertFalse(tab.vault.is_unlocked)
            tab.deleteLater()
            self._app.processEvents()


if __name__ == "__main__":
    unittest.main()
