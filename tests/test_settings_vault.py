"""Tests de la pestaña Bóveda de Ajustes (Fase 3, auditoría 2026-12).

Cubre ui/settings_tabs_vault.py: verificación de copias, persistencia de
autolock y de copias automáticas (éxito, fuera de rango y fallo de
escritura), toggles con sus textos de estado, defaults al refrescar y
propagación a la pestaña Bóveda. update_config se sustituye por un
fake en memoria (nunca se toca la config real); QMessageBox mockeado.
"""

from __future__ import annotations

import copy
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _fake_update_factory(base: dict):
    from core.config import WriteResult

    state = {"current": copy.deepcopy(base)}

    def fake_update(mutator):
        fresh = copy.deepcopy(state["current"])
        mutator(fresh)
        state["current"] = fresh
        return fresh, WriteResult(
            state="REPLACED_VERIFIED",
            verified=True,
            durability_confirmed=True,
            needs_verify=False,
            warning=None,
        )

    return fake_update


class SettingsVaultTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def _pump(self) -> None:
        self._app.processEvents()
        self._app.processEvents()

    def _make_dialog(self, tmp: str, extra: dict | None = None,
                     fresh_sink: list | None = None):
        from ui.settings_dialog import SettingsDialog

        config = {"media": {}, **(extra or {})}
        dlg = SettingsDialog(
            config=config,
            vault_path=Path(tmp) / "vault.enc",
            on_config_fresh=(fresh_sink.append if fresh_sink is not None else None),
        )
        self.addCleanup(dlg.deleteLater)
        return dlg

    # -- verificación de copias ---------------------------------------
    def test_verify_backups_without_vault_path_is_noop(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dlg = self._make_dialog(tmp)
            with mock.patch.object(
                    dlg, "_vault_path_resolved", return_value=None):
                dlg._verify_backups()
            self.assertEqual(dlg.vault_status.text(), "")

    def test_verify_backups_empty_and_mixed_and_ok(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dlg = self._make_dialog(tmp)
            with mock.patch("core.vault_backup.backup_dir_for_vault",
                            return_value=Path(tmp)), \
                 mock.patch("core.vault_backup.list_backups",
                            return_value=[]):
                dlg._verify_backups()
            self.assertIn("Sin copias", dlg.vault_status.text())

            infos = [SimpleNamespace(status="ok"),
                     SimpleNamespace(status="corrupt")]
            with mock.patch("core.vault_backup.backup_dir_for_vault",
                            return_value=Path(tmp)), \
                 mock.patch("core.vault_backup.list_backups",
                            return_value=infos):
                dlg._verify_backups()
            self.assertIn("1 verificadas, 1 con error", dlg.vault_status.text())

            infos = [SimpleNamespace(status="ok"), SimpleNamespace(status="ok")]
            with mock.patch("core.vault_backup.backup_dir_for_vault",
                            return_value=Path(tmp)), \
                 mock.patch("core.vault_backup.list_backups",
                            return_value=infos):
                dlg._verify_backups()
            self.assertIn("Copias verificadas: 2 de 2", dlg.vault_status.text())

    def test_verify_backups_failure_reports(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dlg = self._make_dialog(tmp)
            with mock.patch("core.vault_backup.backup_dir_for_vault",
                            side_effect=RuntimeError("boom")):
                dlg._verify_backups()
            self.assertIn("No se pudieron verificar", dlg.vault_status.text())

    # -- autolock: guardado -------------------------------------------
    def test_save_autolock_success_emits_fresh(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sink: list = []
            dlg = self._make_dialog(tmp, fresh_sink=sink)
            base = {"vault_autolock": {"enabled": True, "minutes": 10}}
            with mock.patch("core.config.update_config",
                            side_effect=_fake_update_factory(base)):
                self.assertTrue(dlg._save_autolock(enabled=False, minutes=15))
            self.assertEqual(
                sink[-1]["vault_autolock"], {"enabled": False, "minutes": 15})

    def test_save_autolock_out_of_range_warns(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dlg = self._make_dialog(tmp)
            base = {"vault_autolock": {"enabled": True, "minutes": 10}}
            with mock.patch("core.config.update_config",
                            side_effect=_fake_update_factory(base)), \
                 mock.patch("ui.settings_tabs_vault.QMessageBox") as box:
                self.assertFalse(dlg._save_autolock(minutes=0))
            box.warning.assert_called_once()

    def test_save_autolock_update_failure_warns(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dlg = self._make_dialog(tmp)
            with mock.patch("core.config.update_config",
                            side_effect=RuntimeError("disco lleno")), \
                 mock.patch("ui.settings_tabs_vault.QMessageBox") as box:
                self.assertFalse(dlg._save_autolock(enabled=True))
            box.warning.assert_called_once()

    def test_autolock_toggle_and_minutes_flow(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sink: list = []
            dlg = self._make_dialog(tmp, fresh_sink=sink)
            base = {"vault_autolock": {"enabled": True, "minutes": 10}}
            with mock.patch("core.config.update_config",
                            side_effect=_fake_update_factory(base)):
                dlg._on_autolock_toggled(False)
                self.assertFalse(dlg.spin_autolock.isEnabled())
                dlg._on_autolock_minutes_changed(25)
            self.assertEqual(sink[-1]["vault_autolock"]["minutes"], 25)
            self.assertFalse(sink[-1]["vault_autolock"]["enabled"])

    # -- copias automáticas -------------------------------------------
    def test_save_backup_success_and_range(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sink: list = []
            dlg = self._make_dialog(tmp, fresh_sink=sink)
            base = {"vault_backup": {"enabled": True, "count": 5}}
            with mock.patch("core.config.update_config",
                            side_effect=_fake_update_factory(base)):
                self.assertTrue(dlg._save_backup(enabled=False, count=3))
            self.assertEqual(
                sink[-1]["vault_backup"], {"enabled": False, "count": 3})
            with mock.patch("core.config.update_config",
                            side_effect=_fake_update_factory(base)), \
                 mock.patch("ui.settings_tabs_vault.QMessageBox") as box:
                self.assertFalse(dlg._save_backup(count=99))
            box.warning.assert_called_once()

    def test_backup_toggles_set_status_text(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dlg = self._make_dialog(tmp)
            base = {"vault_backup": {"enabled": True, "count": 5}}
            with mock.patch("core.config.update_config",
                            side_effect=_fake_update_factory(base)):
                dlg._on_backup_enabled_toggled(False)
                self.assertFalse(dlg.spin_backup_count.isEnabled())
                self.assertIn("desactivadas", dlg.vault_status.text())
                dlg._on_backup_enabled_toggled(True)
                self.assertTrue(dlg.spin_backup_count.isEnabled())
                self.assertIn("activadas", dlg.vault_status.text())
                dlg._on_backup_count_changed(7)
            self.assertIn("7 copia(s)", dlg.vault_status.text())

    # -- refresh / propagación ----------------------------------------
    def test_refresh_vault_from_config_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dlg = self._make_dialog(tmp)
            # El refresh directo emite toggled/valueChanged: sin este
            # fake, los handlers escribirían en la config REAL.
            with mock.patch("core.config.update_config",
                            side_effect=_fake_update_factory({})):
                dlg._refresh_vault_from_config({})
                # Sin sección: autolock ON 10 min (default Fase 1) y copias ON 5.
                self.assertTrue(dlg.chk_autolock.isChecked())
                self.assertEqual(dlg.spin_autolock.value(), 10)
                self.assertTrue(dlg.spin_autolock.isEnabled())
                self.assertTrue(dlg.chk_backup.isChecked())
                self.assertEqual(dlg.spin_backup_count.value(), 5)
                dlg._refresh_vault_from_config({
                    "vault_autolock": {"enabled": False, "minutes": 30},
                    "vault_backup": {"enabled": False, "count": 2},
                })
            self.assertFalse(dlg.chk_autolock.isChecked())
            self.assertEqual(dlg.spin_autolock.value(), 30)
            self.assertFalse(dlg.spin_autolock.isEnabled())
            self.assertFalse(dlg.chk_backup.isChecked())
            self.assertEqual(dlg.spin_backup_count.value(), 2)

    def test_refresh_autolock_propagates_to_vault_tab(self) -> None:
        from PySide6.QtWidgets import QWidget

        with tempfile.TemporaryDirectory() as tmp:
            dlg = self._make_dialog(tmp)
            parent = QWidget()
            calls: list = []
            parent.vault_tab = SimpleNamespace(  # type: ignore[attr-defined]
                refresh_autolock_settings=lambda: calls.append("x"))
            dlg.setParent(parent)
            try:
                dlg._refresh_vault_autolock()
                self.assertEqual(calls, ["x"])
            finally:
                dlg.setParent(None)
                parent.deleteLater()
                self._pump()


if __name__ == "__main__":
    unittest.main()
