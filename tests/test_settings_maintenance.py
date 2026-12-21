"""Tests de la pestaña Mantenimiento de Ajustes (Fase 3-P1, 2026-12).

ui/settings_tabs_maintenance.py (27% de cobertura): medición de
almacenamiento (tabla/total/corrupt), hilo de medición, apertura de la
carpeta, limpieza de caché TMDB y de pósters huérfanos con
confirmación. Todo sobre temporales ficticios; QMessageBox y el hilo
de medición se mockean por módulo.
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


class SettingsMaintenanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def _pump(self) -> None:
        self._app.processEvents()
        self._app.processEvents()

    def _make_dialog(self, tmp: str):
        from ui.settings_dialog import SettingsDialog

        dlg = SettingsDialog(
            config={"media": {}},
            data_dir=Path(tmp),
            vault_path=Path(tmp) / "vault.enc",
        )
        self.addCleanup(dlg.deleteLater)
        return dlg

    def _patch_question(self, box, answer) -> None:
        from PySide6.QtWidgets import QMessageBox as RealBox

        box.StandardButton.Yes = RealBox.StandardButton.Yes
        box.StandardButton.No = RealBox.StandardButton.No
        box.question.return_value = answer

    # -- tabla de almacenamiento ---------------------------------------
    def test_apply_storage_info_paints_rows_total_and_corrupt(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dlg = self._make_dialog(tmp)
            dlg._apply_storage_info({
                "entries": [
                    {"label": "Bóveda", "bytes": 2048, "exists": True,
                     "path": "/x/vault.enc"},
                    {"label": "Caché", "bytes": 10, "exists": False},
                ],
                "total_bytes": 4096,
                "truncated": True,
                "corrupt_files": [f"f{i}.corrupt-1" for i in range(7)],
            })
            self.assertEqual(dlg.storage_table.rowCount(), 2)
            self.assertEqual(dlg.storage_table.item(0, 0).text(), "Bóveda")
            self.assertEqual(dlg.storage_table.item(1, 1).text(), "—")
            self.assertIn("medición parcial", dlg.storage_total_label.text())
            self.assertIn("7 [", dlg.corrupt_label.text())
            self.assertIn("+2 más", dlg.corrupt_label.text())
            self.assertIn("Se conservan", dlg.corrupt_label.text())

    def test_apply_storage_info_empty_and_non_dict(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dlg = self._make_dialog(tmp)
            dlg._apply_storage_info("basura")
            self.assertEqual(dlg.storage_table.rowCount(), 0)
            self.assertEqual(
                dlg.storage_total_label.text(), "Total: No disponible")
            self.assertIn("ninguno", dlg.corrupt_label.text())

    def test_refresh_storage_starts_thread_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dlg = self._make_dialog(tmp)
            with mock.patch(
                    "ui.settings_tabs_maintenance._StorageInfoThread") as cls:
                dlg._refresh_storage()
                cls.assert_called_once()
                cls.return_value.start.assert_called_once()
                self.assertIs(dlg._storage_thread, cls.return_value)
            # Con un hilo ya corriendo no duplica.
            running = mock.Mock()
            running.isRunning.return_value = True
            dlg._storage_thread = running
            with mock.patch(
                    "ui.settings_tabs_maintenance._StorageInfoThread") as cls:
                dlg._refresh_storage()
                cls.assert_not_called()

    def test_storage_thread_finished_clears_reference(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dlg = self._make_dialog(tmp)
            fake = mock.Mock()
            fake.deleteLater = mock.Mock()
            dlg._storage_thread = fake
            dlg._on_storage_thread_finished()
            self.assertIsNone(dlg._storage_thread)
            fake.deleteLater.assert_called_once()

    def test_storage_thread_run_collects_real_info(self) -> None:
        from ui.settings_tabs_maintenance import _StorageInfoThread

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "config.json").write_bytes(b"x" * 100)
            results: list = []
            thread = _StorageInfoThread(root, root)
            thread.done.connect(results.append)
            thread.run()
            self.assertEqual(len(results), 1)
            info = results[0]
            self.assertIn("entries", info)
            config_entry = next(
                e for e in info["entries"] if e.get("key") == "config")
            self.assertTrue(config_entry["exists"])
            self.assertEqual(config_entry["bytes"], 100)
            # Faltan entradas conocidas: el total es None (no se inventa).
            self.assertIsNone(info["total_bytes"])

    # -- abrir carpeta ---------------------------------------------------
    def test_open_data_folder_reports_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dlg = self._make_dialog(tmp)
            with mock.patch(
                    "ui.settings_tabs_maintenance.QDesktopServices"
                    ) as services:
                services.openUrl.return_value = True
                dlg._open_data_folder()
                self.assertEqual(dlg.maintenance_status.text(), "")
                services.openUrl.return_value = False
                dlg._open_data_folder()
            self.assertIn("No se pudo abrir", dlg.maintenance_status.text())

    # -- limpiar caché TMDB ----------------------------------------------
    def test_clean_cache_without_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dlg = self._make_dialog(tmp)
            dlg._clean_cache()
            self.assertIn("No hay caché", dlg.maintenance_status.text())

    def test_clean_cache_no_then_yes(self) -> None:
        from PySide6.QtWidgets import QMessageBox as RealBox

        with tempfile.TemporaryDirectory() as tmp:
            dlg = self._make_dialog(tmp)
            cache = Path(tmp) / "media_tmdb_cache.json"
            cache.write_text("{}", encoding="utf-8")
            with mock.patch.object(dlg, "_refresh_storage") as refresh, \
                 mock.patch("ui.settings_tabs_maintenance.QMessageBox") as box:
                self._patch_question(box, RealBox.StandardButton.No)
                dlg._clean_cache()
                self.assertTrue(cache.is_file())
                self._patch_question(box, RealBox.StandardButton.Yes)
                dlg._clean_cache()
            self.assertFalse(cache.exists())
            self.assertIn("eliminada", dlg.maintenance_status.text())
            refresh.assert_called()

    # -- limpiar huérfanos -------------------------------------------------
    def test_clean_orphans_no_then_yes(self) -> None:
        from PySide6.QtWidgets import QMessageBox as RealBox

        with tempfile.TemporaryDirectory() as tmp:
            dlg = self._make_dialog(tmp)
            posters = Path(tmp) / "media_posters"
            posters.mkdir()
            keep = posters / "keep.jpg"
            orphan = posters / "orphan.jpg"
            corrupt = posters / "algo.jpg.corrupt-2026"
            keep.write_bytes(b"k")
            orphan.write_bytes(b"o")
            corrupt.write_bytes(b"c")
            with mock.patch.object(dlg, "_maintenance_referenced_names",
                                   return_value={"keep.jpg"}), \
                 mock.patch.object(dlg, "_refresh_storage") as refresh, \
                 mock.patch("ui.settings_tabs_maintenance.QMessageBox") as box:
                self._patch_question(box, RealBox.StandardButton.No)
                dlg._clean_orphans()
                self.assertTrue(orphan.exists())
                self._patch_question(box, RealBox.StandardButton.Yes)
                dlg._clean_orphans()
            self.assertFalse(orphan.exists())
            self.assertTrue(keep.exists())
            self.assertTrue(corrupt.exists())
            self.assertIn("Pósters eliminados: 1", dlg.maintenance_status.text())
            refresh.assert_called()

    def test_clean_orphans_none_referenced(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dlg = self._make_dialog(tmp)
            posters = Path(tmp) / "media_posters"
            posters.mkdir()
            with mock.patch.object(dlg, "_maintenance_referenced_names",
                                   return_value={"x.jpg"}):
                dlg._clean_orphans()
            self.assertIn("Sin pósters huérfanos",
                          dlg.maintenance_status.text())


if __name__ == "__main__":
    unittest.main()
