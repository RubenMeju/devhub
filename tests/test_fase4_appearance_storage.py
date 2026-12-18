"""Tests Fase 4: apariencia, layout del Dashboard y mantenimiento.

- ``sanitize_ui_settings`` + defaults (solo dark / alto contraste).
- ``apply_theme`` con tema/densidad y fallback seguro (offscreen).
- ``storage_info`` en directorios sintéticos: medición, huérfanos,
  ``*.corrupt-*`` intocables, limpiezas solo regenerables.
- Ajustes (Apariencia/Mantenimiento) aislados con ``data_dir`` temporal.
- Dashboard: distribución 50/50 sin bloque Resumen + actualización.

Sin datos reales, sin red, sin bóveda real.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from PySide6.QtWidgets import QApplication  # noqa: E402


def _app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


class UiConfigTests(unittest.TestCase):
    def test_defaults(self) -> None:
        from core.config import DEFAULT_CONFIG, UI_DEFAULT_DENSITY, UI_DEFAULT_THEME

        self.assertEqual(DEFAULT_CONFIG["ui"]["theme"], UI_DEFAULT_THEME)
        self.assertEqual(DEFAULT_CONFIG["ui"]["density"], UI_DEFAULT_DENSITY)

    def test_sanitize_valid(self) -> None:
        from core.config import sanitize_ui_settings

        self.assertEqual(
            sanitize_ui_settings(
                {"theme": "dark-high-contrast", "density": "compact"}
            ),
            ("dark-high-contrast", "compact"),
        )

    def test_sanitize_invalid_falls_back(self) -> None:
        from core.config import sanitize_ui_settings

        self.assertEqual(sanitize_ui_settings(None), ("dark", "comfortable"))
        self.assertEqual(
            sanitize_ui_settings({"theme": "light", "density": "huge"}),
            ("dark", "comfortable"),
        )
        self.assertEqual(
            sanitize_ui_settings({"theme": "dark"}), ("dark", "comfortable")
        )

    def test_legacy_config_without_ui_loads(self) -> None:
        from core.config import load_config_ex

        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "config.json"
            cfg.write_text(json.dumps({"close_to_tray": True}), encoding="utf-8")
            result = load_config_ex(cfg)
            self.assertEqual(result.status, "OK")
            self.assertEqual(result.config["ui"]["theme"], "dark")


class ThemeTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()

    def test_base_theme_unchanged(self) -> None:
        from ui.theme import APP_QSS, apply_theme

        apply_theme(_app())
        self.assertIn("QTabBar::tab", APP_QSS)
        self.assertNotIn("font-size: 12px", APP_QSS.split("QWidget")[0])

    def test_high_contrast_and_compact(self) -> None:
        from ui.theme import apply_theme

        apply_theme(_app(), "dark-high-contrast", "compact")
        ss = _app().styleSheet()
        self.assertIn("#000000", ss)
        self.assertIn("font-size: 12px", ss)

    def test_unknown_falls_back_safe(self) -> None:
        from ui.theme import apply_theme

        apply_theme(_app(), "light", "huge")  # sin tema claro: cae a oscuro
        self.assertNotIn("#000000", _app().styleSheet().split("QWidget")[0])


class StorageInfoTests(unittest.TestCase):
    def _layout(self, tmp: str) -> tuple[Path, Path]:
        config_dir = Path(tmp) / "config"
        data_dir = Path(tmp) / "data"
        config_dir.mkdir()
        data_dir.mkdir()
        (config_dir / "config.json").write_text("{}", encoding="utf-8")
        (data_dir / "tasks.json").write_text("[]", encoding="utf-8")
        (data_dir / "media_history.json").write_text(
            json.dumps({"version": 1, "items": []}), encoding="utf-8"
        )
        (data_dir / "media_tmdb_cache.json").write_text(
            json.dumps({"abc123": {"title": "X"}}), encoding="utf-8"
        )
        posters = data_dir / "media_posters"
        posters.mkdir()
        (posters / "abc123.jpg").write_bytes(b"\x00" * 100)
        (posters / "huerfano.jpg").write_bytes(b"\x00" * 50)
        (data_dir / "x.corrupt-20240101-000000").write_bytes(b"resto")
        backups = data_dir / "vault_backups"
        backups.mkdir()
        (backups / "vault-20240101-000000-deadbeef.enc").write_bytes(b"\x00" * 10)
        return config_dir, data_dir

    def test_collect_lists_everything(self) -> None:
        from core import storage_info

        with tempfile.TemporaryDirectory() as tmp:
            config_dir, data_dir = self._layout(tmp)
            info = storage_info.collect_storage_info(config_dir, data_dir)
            keys = {e["key"] for e in info["entries"]}
            self.assertTrue(
                {"config", "tasks", "history", "tmdb_cache",
                 "posters", "backups"}.issubset(keys)
            )
            self.assertIsNotNone(info["total_bytes"])
            self.assertGreater(info["total_bytes"], 0)
            # .corrupt-* detectado pero jamás en limpieza.
            self.assertEqual(len(info["corrupt_files"]), 1)

    def test_missing_files_reported_not_invented(self) -> None:
        from core import storage_info

        with tempfile.TemporaryDirectory() as tmp:
            info = storage_info.collect_storage_info(
                Path(tmp) / "c", Path(tmp) / "d")
            self.assertIsNone(info["total_bytes"])
            for entry in info["entries"]:
                self.assertFalse(entry["exists"])

    def test_format_bytes(self) -> None:
        from core.storage_info import format_bytes

        self.assertEqual(format_bytes(None), "—")
        self.assertEqual(format_bytes(-5), "—")
        self.assertEqual(format_bytes(512), "512 B")
        self.assertIn("KB", format_bytes(2048))
        self.assertIn("MB", format_bytes(3 * 1024 * 1024))

    def test_orphans_respect_references(self) -> None:
        from core import storage_info

        with tempfile.TemporaryDirectory() as tmp:
            _config_dir, data_dir = self._layout(tmp)
            posters = data_dir / "media_posters"
            referenced = storage_info.referenced_poster_names(
                [{"path": "/no/existe/peli.mkv"}],
                [],
                {"abc123": {"title": "X"}},
            )
            self.assertIn("abc123.jpg", referenced)
            orphans = storage_info.find_orphan_posters(posters, referenced)
            names = [p.name for p in orphans]
            self.assertIn("huerfano.jpg", names)
            self.assertNotIn("abc123.jpg", names)
            # .corrupt-* nunca es huérfano (aunque esté en pósters).
            (posters / "z.corrupt-1").write_bytes(b"r")
            self.assertNotIn(
                "z.corrupt-1",
                [p.name for p in storage_info.find_orphan_posters(
                    posters, referenced)],
            )

    def test_clean_cache_deletes_only_cache(self) -> None:
        from core import storage_info

        with tempfile.TemporaryDirectory() as tmp:
            _config_dir, data_dir = self._layout(tmp)
            cache = data_dir / "media_tmdb_cache.json"
            tasks = data_dir / "tasks.json"
            result = storage_info.clean_tmdb_cache(cache)
            self.assertTrue(result["deleted"])
            self.assertFalse(cache.exists())
            self.assertTrue(tasks.exists())  # intacto
            again = storage_info.clean_tmdb_cache(cache)
            self.assertFalse(again["deleted"])

    def test_clean_posters_refuses_unsafe(self) -> None:
        from core import storage_info

        with tempfile.TemporaryDirectory() as tmp:
            _config_dir, data_dir = self._layout(tmp)
            posters = data_dir / "media_posters"
            target = posters / "huerfano.jpg"
            vault_like = data_dir / "vault.enc"
            vault_like.write_bytes(b"secreto")
            result = storage_info.clean_poster_files(
                [target, vault_like, data_dir / "media_history.json",
                 Path("/etc/passwd"), posters / "x.corrupt-1",
                 posters / "nota.txt"],
                posters,
            )
            self.assertEqual(result["deleted"], ["huerfano.jpg"])
            self.assertFalse(target.exists())
            self.assertTrue(vault_like.exists())
            self.assertTrue((data_dir / "media_history.json").exists())
            self.assertEqual(len(result["refused"]), 5)


class AppearanceDialogTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()

    def _dialog(self, tmp: str):
        from ui.settings_dialog import SettingsDialog

        return SettingsDialog(
            config={"close_to_tray": True},
            data_dir=str(Path(tmp) / "data"),
            vault_path=str(Path(tmp) / "vault.enc"),
        )

    def test_tabs_and_combos(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dlg = self._dialog(tmp)
            try:
                labels = [
                    dlg.tabs.tabText(i) for i in range(dlg.tabs.count())
                ]
                self.assertIn("Apariencia", labels)
                self.assertIn("Mantenimiento", labels)
                self.assertEqual(
                    dlg.theme_combo.currentData(), "dark")
                dlg.show_maintenance()
                self.assertIs(
                    dlg.tabs.currentWidget(), dlg._maintenance_tab)
            finally:
                dlg.deleteLater()
                _app().processEvents()

    def test_appearance_persists_and_applies(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dlg = self._dialog(tmp)
            try:
                seen: dict = {}

                def fake_update(mutator):
                    import copy

                    cfg: dict = {"ui": {"theme": "dark",
                                        "density": "comfortable"}}
                    mutator(cfg)
                    seen.update(cfg)
                    from core.config import WriteResult

                    return copy.deepcopy(cfg), WriteResult(
                        state="REPLACED_VERIFIED", verified=True,
                        durability_confirmed=True, needs_verify=False)

                with mock.patch("core.config.update_config",
                                 side_effect=fake_update):
                    row = dlg.theme_combo.findData("dark-high-contrast")
                    dlg.theme_combo.setCurrentIndex(row)
                    _app().processEvents()
                self.assertEqual(
                    seen.get("ui", {}).get("theme"), "dark-high-contrast")
                self.assertIn("Apariencia aplicada", dlg.appearance_status.text())
            finally:
                dlg.deleteLater()
                _app().processEvents()

    def test_storage_table_and_corrupt_note(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "data"
            data.mkdir()
            (data / "tasks.json").write_text("[]", encoding="utf-8")
            (data / "x.corrupt-20240101-000000").write_bytes(b"r")
            dlg = self._dialog(tmp)
            try:
                dlg._refresh_storage()
                _app().processEvents()
                self.assertGreater(dlg.storage_table.rowCount(), 0)
                self.assertIn("Total:", dlg.storage_total_label.text())
                self.assertIn("Se conservan",
                              dlg.corrupt_label.text())
            finally:
                dlg.deleteLater()
                _app().processEvents()

    def test_clean_cache_flow_yes_and_no(self) -> None:
        from PySide6.QtWidgets import QMessageBox

        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "data"
            data.mkdir()
            cache = data / "media_tmdb_cache.json"
            cache.write_text("{}", encoding="utf-8")
            dlg = self._dialog(tmp)
            try:
                with mock.patch(
                    "ui.settings_dialog.QMessageBox.question",
                    return_value=QMessageBox.StandardButton.Yes,
                ):
                    dlg._clean_cache()
                self.assertFalse(cache.exists())
                self.assertIn("regenerará",
                              dlg.maintenance_status.text())
                cache.write_text("{}", encoding="utf-8")
                with mock.patch(
                    "ui.settings_dialog.QMessageBox.question",
                    return_value=QMessageBox.StandardButton.No,
                ):
                    dlg._clean_cache()
                self.assertTrue(cache.exists())
            finally:
                dlg.deleteLater()
                _app().processEvents()

    def test_clean_orphans_only_unreferenced(self) -> None:
        from PySide6.QtWidgets import QMessageBox

        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "data"
            data.mkdir()
            posters = data / "media_posters"
            posters.mkdir()
            (posters / "huerfano.jpg").write_bytes(b"\x00" * 20)
            (posters / "nota.txt").write_bytes("no es poster".encode())
            (data / "media_tmdb_cache.json").write_text("{}", encoding="utf-8")
            dlg = self._dialog(tmp)
            try:
                with mock.patch(
                    "ui.settings_dialog.QMessageBox.question",
                    return_value=QMessageBox.StandardButton.Yes,
                ):
                    dlg._clean_orphans()
                self.assertFalse((posters / "huerfano.jpg").exists())
                self.assertTrue((posters / "nota.txt").exists())
                # Sin huérfanos: informa sin preguntar.
                with mock.patch(
                    "ui.settings_dialog.QMessageBox.question"
                ) as question:
                    dlg._clean_orphans()
                    question.assert_not_called()
                self.assertIn("Sin pósters huérfanos",
                              dlg.maintenance_status.text())
            finally:
                dlg.deleteLater()
                _app().processEvents()

    def test_verify_backups_reports(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            from core.vault_backup import create_backup
            from core.vault_manager import VaultManager

            vault_path = Path(tmp) / "vault.enc"
            vault = VaultManager(str(vault_path))
            vault.create("mantenimiento-ficticia-xyz")
            vault.lock()
            created = create_backup(vault_path, enabled=True, count=5)
            self.assertIn(created.status, ("created", "identical"))
            dlg = self._dialog(tmp)
            try:
                dlg._verify_backups()
                self.assertIn("verificad",
                              dlg.maintenance_status.text().lower())
            finally:
                dlg.deleteLater()
                _app().processEvents()


class DashboardLayoutTests(unittest.TestCase):
    """Distribución 50/50 del Dashboard sin bloque Resumen."""

    def setUp(self) -> None:
        _app()

    def _tab(self):
        from ui.dashboard_tab import DashboardTab

        tab = DashboardTab()
        self.addCleanup(tab.deleteLater)
        return tab

    def _columns(self, tab):
        from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout

        body = tab._body_layout
        self.assertIsInstance(body, QHBoxLayout)
        left = body.itemAt(0).layout()
        right = body.itemAt(1).layout()
        self.assertIsInstance(left, QVBoxLayout)
        self.assertIsInstance(right, QVBoxLayout)
        return body, left, right

    def test_no_summary_block(self) -> None:
        from PySide6.QtWidgets import QGroupBox

        from ui.dashboard_tab import DashboardTab

        tab = self._tab()
        titles = [g.title() for g in tab.findChildren(QGroupBox)]
        self.assertNotIn("Resumen", titles)
        self.assertFalse(hasattr(tab, "_summary_labels"))
        self.assertFalse(hasattr(tab, "navigate_requested"))
        self.assertFalse(hasattr(tab, "refresh_summary"))
        self.assertFalse(hasattr(DashboardTab, "navigate_requested"))
        self.assertFalse(hasattr(DashboardTab, "refresh_summary"))

    def test_no_go_buttons(self) -> None:
        from PySide6.QtWidgets import QPushButton

        tab = self._tab()
        go_buttons = [
            b for b in tab.findChildren(QPushButton) if b.text() == "Ir →"
        ]
        self.assertEqual(go_buttons, [])

    def test_columns_weighted_stretch(self) -> None:
        tab = self._tab()
        body, _left, _right = self._columns(tab)
        self.assertEqual(body.count(), 2)
        self.assertEqual(body.stretch(0), 3)
        self.assertEqual(body.stretch(1), 2)

    def test_kpis_grouped_horizontally_full_width(self) -> None:
        from PySide6.QtWidgets import QHBoxLayout, QScrollArea

        tab = self._tab()
        _body, _left, _right = self._columns(tab)
        gauge_row = None
        for layout in tab.findChildren(QHBoxLayout):
            widgets = [
                layout.itemAt(i).widget() for i in range(layout.count())
            ]
            if widgets == [tab.cpu_gauge, tab.ram_gauge, tab.gpu_gauge,
                           tab.disk_gauge]:
                gauge_row = layout
                break
        self.assertIsNotNone(gauge_row)
        # La fila KPI vive a ancho completo, primera en la raíz del
        # scroll (antes era la primera fila de la columna izquierda).
        scroll = tab.findChild(QScrollArea)
        self.assertIs(gauge_row, scroll.widget().layout().itemAt(0).layout())
        self.assertIs(gauge_row, tab._kpi_layout)

    def test_top3_segmented_single_visible(self) -> None:
        from PySide6.QtWidgets import QGroupBox

        tab = self._tab()
        _body, left, _right = self._columns(tab)
        groups = [
            g for g in tab.findChildren(QGroupBox)
            if g.title() == "Top 3 procesos consumidores"
        ]
        self.assertEqual(len(groups), 1)
        # Las tres tablas viven en el grupo; solo la de CPU se muestra.
        for table in (tab.cpu_table, tab.ram_table, tab.gpu_table):
            self.assertIsNotNone(table.parentWidget())
            self.assertIn(table, groups[0].findChildren(type(table)))
        self.assertFalse(tab.cpu_table.isHidden())
        self.assertTrue(tab.ram_table.isHidden())
        self.assertTrue(tab.gpu_table.isHidden())
        self.assertTrue(tab._proc_seg_buttons["cpu"].isChecked())
        # El grupo Top 3 está en la columna izquierda.
        left_widgets = [
            left.itemAt(i).widget()
            for i in range(left.count())
            if left.itemAt(i).widget() is not None
        ]
        self.assertIn(groups[0], left_widgets)

    def test_right_column_and_bottom_row_order(self) -> None:
        from PySide6.QtWidgets import QGroupBox

        tab = self._tab()
        _body, _left, right = self._columns(tab)
        widgets = [
            right.itemAt(i).widget()
            for i in range(right.count())
            if right.itemAt(i).widget() is not None
        ]
        docker_groups = [
            w for w in widgets
            if isinstance(w, QGroupBox) and w.title() == "Docker"
        ]
        self.assertEqual(len(docker_groups), 1)
        # Columna derecha: unidades y Docker (el contexto va abajo).
        self.assertEqual(
            widgets[:2], [tab.drives_widget, docker_groups[0]]
        )
        # Fila inferior: meteo compacta + auriculares compactos.
        bottom_widgets = [
            tab._bottom_layout.itemAt(i).widget()
            for i in range(tab._bottom_layout.count())
            if tab._bottom_layout.itemAt(i).widget() is not None
        ]
        self.assertEqual(
            bottom_widgets, [tab.weather_widget, tab.headset_group]
        )

    def test_update_still_works(self) -> None:
        tab = self._tab()
        seen_refresh: list = []
        seen_weather: list = []
        tab.refresh_requested.connect(lambda: seen_refresh.append(True))
        tab.weather_refresh_requested.connect(
            lambda _force: seen_weather.append(True)
        )
        # «Actualizar ahora» sin hilo: sigue emitiendo ambas señales.
        tab._request_update()
        self.assertEqual(len(seen_refresh), 1)
        self.assertEqual(len(seen_weather), 1)
        # Las métricas siguen pintando gauges, Top 3 y Docker.
        tab.apply_metrics(
            {
                "timestamp": 1.0,
                "cpu_percent": 12.0,
                "cpu_temp": 50.0,
                "cpu_cores": 8,
                "ram_percent": 30.0,
                "ram_used_gb": 4.0,
                "ram_total_gb": 16.0,
                "ram_available_gb": 12.0,
                "gpu": {"utilization": 5.0, "temperature": 45.0},
                "top_cpu": [("proc-a", 111, 9.5)],
                "top_ram": [("proc-b", 222, 1.25)],
                "top_gpu": [],
                "docker": {"available": False, "error": "sin docker"},
            }
        )
        _app().processEvents()
        self.assertIn("ltima actualizaci", tab.last_update.text())
        self.assertEqual(tab.cpu_table.item(0, 0).text(), "proc-a")
        self.assertEqual(tab.ram_table.item(0, 0).text(), "proc-b")
        self.assertEqual(tab.gpu_table.item(0, 0).text(), "-")
        self.assertIn("Docker no disponible", tab.docker_summary.text())

    def test_mainwindow_without_summary_still_refreshes(self) -> None:
        from unittest import mock

        from core.vault_manager import VaultManager
        from ui.dashboard_tab import DashboardTab
        from ui.main_window import MainWindow

        patches = [
            mock.patch("ui.main_window.MonitorThread.start",
                       lambda self: None),
            mock.patch("ui.tasks_tab.TasksTab.start", lambda self: None),
        ]
        for p in patches:
            p.start()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                vault = VaultManager(str(Path(tmp) / "vault.enc"))
                vault.create("fase4-ficticia-xyz")
                window = MainWindow(
                    config={"close_to_tray": False, "window": {}},
                    vault=vault)
                try:
                    self.assertFalse(
                        hasattr(window.dashboard_tab, "refresh_summary"))
                    self.assertFalse(
                        hasattr(window, "_refresh_dashboard_summary"))
                    self.assertFalse(
                        hasattr(window, "_on_dashboard_navigate"))
                    # Ctrl+R en Dashboard: actualización + unidades.
                    window.tabs.setCurrentWidget(window.dashboard_tab)
                    with mock.patch.object(
                        DashboardTab, "_request_update"
                    ) as req_update, mock.patch.object(
                        window, "request_drives_refresh"
                    ) as req_drives:
                        window._refresh_current_tab()
                        self.assertEqual(req_update.call_count, 1)
                        self.assertEqual(req_drives.call_count, 1)
                    # Entrar al Dashboard: unidades + meteo, sin resumen.
                    with mock.patch.object(
                        window, "request_drives_refresh"
                    ) as req_drives, mock.patch.object(
                        window, "_refresh_weather"
                    ) as req_weather:
                        window._on_tab_changed(
                            window.tabs.indexOf(window.dashboard_tab))
                        self.assertEqual(req_drives.call_count, 1)
                        self.assertEqual(req_weather.call_count, 1)
                finally:
                    try:
                        window.shutdown()
                    except Exception:
                        pass
                    window.deleteLater()
                    _app().processEvents()
        finally:
            for p in patches:
                try:
                    p.stop()
                except Exception:
                    pass
            _app().processEvents()


if __name__ == "__main__":
    unittest.main()
