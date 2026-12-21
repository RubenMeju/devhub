"""Tests Fase 1 (F3): bloqueo automático por inactividad.

Configuración sintética y bóvedas temporales. La lectura de la
configuración real se evita parcheando ``core.config.load_config``.
Nunca toca datos reales.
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

FICTITIOUS_PASSWORD = "autolock-fase1-ficticia-xyz"


class AutolockConfigTests(unittest.TestCase):
    def test_defaults_enabled(self) -> None:
        from core.config import (
            AUTOLOCK_DEFAULT_ENABLED,
            AUTOLOCK_DEFAULT_MINUTES,
            DEFAULT_CONFIG,
            sanitize_vault_autolock_settings,
        )

        self.assertTrue(AUTOLOCK_DEFAULT_ENABLED)
        self.assertTrue(DEFAULT_CONFIG["vault_autolock"]["enabled"])
        self.assertEqual(AUTOLOCK_DEFAULT_MINUTES, 10)
        self.assertEqual(
            DEFAULT_CONFIG["vault_autolock"]["minutes"], AUTOLOCK_DEFAULT_MINUTES
        )
        enabled, minutes = sanitize_vault_autolock_settings(None)
        self.assertTrue(enabled)
        self.assertEqual(minutes, AUTOLOCK_DEFAULT_MINUTES)
        # Una sección sin la clave cae al default ON, no a OFF.
        enabled, _minutes = sanitize_vault_autolock_settings({})
        self.assertTrue(enabled)

    def test_sanitize_valid_and_edges(self) -> None:
        from core.config import sanitize_vault_autolock_settings

        self.assertEqual(
            sanitize_vault_autolock_settings({"enabled": True, "minutes": 1}),
            (True, 1),
        )
        self.assertEqual(
            sanitize_vault_autolock_settings({"enabled": True, "minutes": 120}),
            (True, 120),
        )
        self.assertEqual(
            sanitize_vault_autolock_settings({"enabled": False, "minutes": 30}),
            (False, 30),
        )

    def test_sanitize_invalid_falls_back_safe(self) -> None:
        from core.config import (
            AUTOLOCK_DEFAULT_MINUTES,
            sanitize_vault_autolock_settings,
        )

        for raw in (
            {},
            {"enabled": "yes", "minutes": "mucho"},
            {"enabled": True, "minutes": 0},
            {"enabled": True, "minutes": 999},
            {"enabled": True, "minutes": -5},
            {"enabled": True, "minutes": True},
            "no-un-dict",
            None,
        ):
            enabled, minutes = sanitize_vault_autolock_settings(raw)
            self.assertIsInstance(enabled, bool)
            self.assertTrue(1 <= minutes <= 120, raw)
        self.assertEqual(
            sanitize_vault_autolock_settings({})[1], AUTOLOCK_DEFAULT_MINUTES
        )


class AutolockTimerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def _make_unlocked_tab(self, tmp: str, autolock: dict):
        from PySide6.QtWidgets import QDialog

        from core.vault_manager import VaultManager
        from ui import vault_tab as vault_mod
        from ui.vault_tab import VaultTab

        manager = VaultManager(str(Path(tmp) / "vault.enc"))
        manager.create(FICTITIOUS_PASSWORD)
        manager.lock()
        # El timer de arranque mostraría diálogos modales: rechazarlos.
        for target, attr, kwargs in (
            (vault_mod.MasterPasswordDialog, "exec", {"return_value": QDialog.DialogCode.Rejected}),
            (vault_mod.QMessageBox, "critical", {}),
            (vault_mod.QMessageBox, "warning", {}),
            (vault_mod.QMessageBox, "information", {}),
        ):
            patcher = mock.patch.object(target, attr, **kwargs)
            patcher.start()
            self.addCleanup(patcher.stop)
        tab = VaultTab(vault=manager)
        patcher = mock.patch(
            "core.config.load_config", return_value={"vault_autolock": autolock}
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        # Dejar que el arranque diferido se asiente (diálogos rechazados
        # por los mocks) antes de desbloquear manualmente.
        self._pump()
        manager.unlock(FICTITIOUS_PASSWORD)
        tab._show_unlocked()
        return tab, manager

    def _pump(self) -> None:
        self._app.processEvents()
        self._app.processEvents()

    def test_disabled_explicit_no_timer(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab, manager = self._make_unlocked_tab(
                tmp, {"enabled": False, "minutes": 10}
            )
            try:
                self.assertFalse(tab._autolock_enabled)
                self.assertEqual(tab.autolock_label.text(), "Bloqueo auto: off")
                self.assertFalse(tab._autolock_timer.isActive())
            finally:
                tab.cleanup()
                tab.deleteLater()
                self._pump()

    def test_default_on_arms_timer(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab, manager = self._make_unlocked_tab(tmp, {})
            try:
                self.assertTrue(tab._autolock_enabled)
                self.assertIn("10 min", tab.autolock_label.text())
                self.assertTrue(tab._autolock_timer.isActive())
            finally:
                tab.cleanup()
                tab.deleteLater()
                self._pump()

    def test_enabled_arms_timer_on_unlock(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab, manager = self._make_unlocked_tab(
                tmp, {"enabled": True, "minutes": 10}
            )
            try:
                self.assertTrue(tab._autolock_enabled)
                self.assertIn("10 min", tab.autolock_label.text())
                self.assertTrue(tab._autolock_timer.isActive())
                self.assertEqual(tab._autolock_timer.interval(), 10 * 60 * 1000)
            finally:
                tab.cleanup()
                tab.deleteLater()
                self._pump()

    def test_timeout_locks_with_notice(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab, manager = self._make_unlocked_tab(
                tmp, {"enabled": True, "minutes": 10}
            )
            try:
                tab._on_autolock_timeout()
                self._pump()
                self.assertFalse(manager.is_unlocked)
                self.assertFalse(tab._autolock_timer.isActive())
                self.assertIn("automáticamente", tab.locked_info.text())
            finally:
                tab.cleanup()
                tab.deleteLater()
                self._pump()

    def test_activity_restarts_counter(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab, manager = self._make_unlocked_tab(
                tmp, {"enabled": True, "minutes": 10}
            )
            try:
                self.assertTrue(tab._autolock_timer.isActive())
                tab.search_edit.setText("consulta ficticia")
                self._pump()
                self.assertTrue(tab._autolock_timer.isActive())
                # El intervalo configurado se mantiene tras la actividad.
                self.assertEqual(tab._autolock_timer.interval(), 10 * 60 * 1000)
            finally:
                tab.cleanup()
                tab.deleteLater()
                self._pump()

    def test_modal_open_postpones_lock(self) -> None:
        from PySide6.QtWidgets import QApplication

        with tempfile.TemporaryDirectory() as tmp:
            tab, manager = self._make_unlocked_tab(
                tmp, {"enabled": True, "minutes": 10}
            )
            try:
                with mock.patch.object(
                    QApplication, "activeModalWidget", return_value=object()
                ):
                    tab._on_autolock_timeout()
                    self._pump()
                self.assertTrue(manager.is_unlocked)
                self.assertTrue(tab._autolock_timer.isActive())
            finally:
                tab.cleanup()
                tab.deleteLater()
                self._pump()

    def test_manual_lock_and_cleanup_stop_timer(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab, manager = self._make_unlocked_tab(
                tmp, {"enabled": True, "minutes": 10}
            )
            try:
                tab.lock_vault()
                self._pump()
                self.assertFalse(tab._autolock_timer.isActive())
                # Nuevo ciclo: desbloquear rearma.
                manager.unlock(FICTITIOUS_PASSWORD)
                tab._show_unlocked()
                self.assertTrue(tab._autolock_timer.isActive())
                tab.cleanup()
                self.assertFalse(tab._autolock_timer.isActive())
            finally:
                try:
                    tab.cleanup()
                except Exception:
                    pass
                tab.deleteLater()
                self._pump()

    def test_single_timer_reused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab, manager = self._make_unlocked_tab(
                tmp, {"enabled": True, "minutes": 10}
            )
            try:
                first = tab._autolock_timer
                tab._restart_autolock()
                tab._restart_autolock()
                self.assertIs(tab._autolock_timer, first)
                self.assertTrue(first.isActive())
            finally:
                tab.cleanup()
                tab.deleteLater()
                self._pump()


class AutolockSettingsDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def _pump(self) -> None:
        self._app.processEvents()
        self._app.processEvents()

    def test_dialog_reflects_config_without_file_io(self) -> None:
        from ui.settings_dialog import SettingsDialog

        cfg = {
            "media": {},
            "close_to_tray": True,
            "notifications": {"enabled": True},
            "vault_autolock": {"enabled": True, "minutes": 25},
        }
        dlg = SettingsDialog(config=cfg)
        try:
            self.assertTrue(dlg.chk_autolock.isChecked())
            self.assertEqual(dlg.spin_autolock.value(), 25)
            self.assertTrue(dlg.spin_autolock.isEnabled())
        finally:
            dlg.deleteLater()
            self._pump()

    def test_dialog_defaults_on(self) -> None:
        from ui.settings_dialog import SettingsDialog

        dlg = SettingsDialog(config={"media": {}})
        try:
            self.assertTrue(dlg.chk_autolock.isChecked())
            self.assertTrue(dlg.spin_autolock.isEnabled())
            self.assertEqual(dlg.spin_autolock.value(), 10)
        finally:
            dlg.deleteLater()
            self._pump()

    def test_dialog_explicit_off(self) -> None:
        from ui.settings_dialog import SettingsDialog

        dlg = SettingsDialog(
            config={"media": {}, "vault_autolock": {"enabled": False}}
        )
        try:
            self.assertFalse(dlg.chk_autolock.isChecked())
            self.assertFalse(dlg.spin_autolock.isEnabled())
        finally:
            dlg.deleteLater()
            self._pump()


if __name__ == "__main__":
    unittest.main()
