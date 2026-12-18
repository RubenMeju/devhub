"""Tests de Ajustes globales: botón en title-bar, pestañas y opciones nuevas.

Datos sintéticos y configuración aislada en directorio temporal. Nunca toca
la configuración ni la bóveda reales.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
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


class GlobalSettingsButtonTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        _app()

    def test_titlebar_settings_is_global_and_labelled(self) -> None:
        from PySide6.QtWidgets import QWidget

        from ui.widgets import TitleBar

        window = QWidget()
        self.addCleanup(window.deleteLater)
        bar = TitleBar(window)
        self.assertTrue(hasattr(bar, "btn_settings"))
        self.assertIn("Ctrl+,", bar.btn_settings.toolTip())
        self.assertIn("Ajustes", bar.btn_settings.accessibleName())

    def test_ocio_has_no_duplicate_settings_button(self) -> None:
        from ui.ocio_tab import OcioTab

        tab = OcioTab(config={"media": {}})
        try:
            self.assertFalse(hasattr(tab, "btn_settings"))
            # El banner contextual solo existe como CTA sin carpetas.
            self.assertTrue(hasattr(tab, "_btn_banner_settings"))
        finally:
            try:
                tab.cleanup()
            except Exception:
                pass
            tab.deleteLater()
            _app().processEvents()

    def test_open_settings_forwards_initial_tab(self) -> None:
        from ui.main_window import MainWindow

        captured: dict = {}

        class FakeDialog:
            def __init__(self, **kwargs):
                captured["kwargs"] = kwargs

            def show_tab(self, name):
                captured["tab"] = name
                return True

            def exec(self):
                captured["exec"] = True

        dummy = SimpleNamespace(
            config={"close_to_tray": True},
            ocio_tab=None,
            _on_ocio_config_fresh=lambda fresh: None,
        )
        with mock.patch("ui.settings_dialog.SettingsDialog", FakeDialog):
            MainWindow.open_settings(dummy, initial_tab="Bóveda")
        self.assertEqual(captured.get("tab"), "Bóveda")
        self.assertTrue(captured.get("exec"))


class SettingsTabsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        _app()

    def test_tab_structure(self) -> None:
        from ui.settings_dialog import SettingsDialog

        dlg = SettingsDialog(config={})
        try:
            labels = [dlg.tabs.tabText(i) for i in range(dlg.tabs.count())]
            self.assertEqual(
                labels,
                [
                    "Biblioteca",
                    "Reproducción",
                    "General",
                    "Apariencia",
                    "Bóveda",
                    "Panel",
                    "Mantenimiento",
                    "Actualizaciones",
                ],
            )
        finally:
            dlg.deleteLater()
            _app().processEvents()

    def test_show_tab_aliases(self) -> None:
        from ui.settings_dialog import SettingsDialog

        dlg = SettingsDialog(config={})
        try:
            self.assertTrue(dlg.show_tab("Meteorología"))
            self.assertEqual(dlg.tabs.currentIndex(), 5)
            self.assertTrue(dlg.show_tab("Multimedia"))
            self.assertEqual(dlg.tabs.currentIndex(), 0)
            self.assertTrue(dlg.show_tab("Red"))
            self.assertEqual(dlg.tabs.currentIndex(), 5)
            self.assertTrue(dlg.show_tab("Mantenimiento"))
            self.assertEqual(dlg.tabs.currentIndex(), 6)
            self.assertFalse(dlg.show_tab("No existe"))
        finally:
            dlg.deleteLater()
            _app().processEvents()

    def test_new_controls_reflect_config(self) -> None:
        from ui.settings_dialog import SettingsDialog

        cfg = {
            "media": {
                "download_posters": False,
                "audio_output": "alsa_usb-x",
                "autoplay_next": False,
                "history_limit": 321,
            },
            "notifications": {"enabled": False, "expire_ms": 12000},
            "vault_autolock": {"enabled": True, "minutes": 25},
            "vault_backup": {"enabled": False, "count": 7},
            "update_check": {
                "auto_check_enabled": False,
                "check_interval_hours": 12,
                "skipped_version": "9.9.9",
            },
            "monitor_interval_ms": 2000,
            "task_poll_interval_ms": 1500,
            "task_history_limit": 150,
        }
        dlg = SettingsDialog(config=cfg)
        try:
            self.assertFalse(dlg.chk_download_posters.isChecked())
            self.assertEqual(dlg.combo_audio_output.currentData(), "alsa_usb-x")
            self.assertFalse(dlg.chk_autoplay_next.isChecked())
            self.assertEqual(dlg.spin_history.value(), 321)
            self.assertFalse(dlg.chk_notifications.isChecked())
            self.assertEqual(dlg.spin_notif_expire.value(), 12)
            self.assertFalse(dlg.spin_notif_expire.isEnabled())
            self.assertTrue(dlg.chk_autolock.isChecked())
            self.assertEqual(dlg.spin_autolock.value(), 25)
            self.assertFalse(dlg.chk_backup.isChecked())
            self.assertEqual(dlg.spin_backup_count.value(), 7)
            self.assertFalse(dlg.chk_auto_update_check.isChecked())
            self.assertEqual(dlg.spin_update_interval.value(), 12)
            self.assertIn("9.9.9", dlg.update_skipped_label.text())
            self.assertEqual(dlg.spin_monitor_interval.value(), 2000)
            self.assertEqual(dlg.spin_task_poll.value(), 1500)
            self.assertEqual(dlg.spin_task_history_limit.value(), 150)
        finally:
            dlg.deleteLater()
            _app().processEvents()

    def test_monitor_interval_lives_in_panel_tab(self) -> None:
        """El intervalo del monitor es del Dashboard: vive en Panel."""
        from ui.settings_dialog import SettingsDialog

        dlg = SettingsDialog(config={})
        try:
            spin_type = type(dlg.spin_monitor_interval)
            self.assertIn(
                dlg.spin_monitor_interval,
                dlg._panel_tab.findChildren(spin_type),
            )
            self.assertNotIn(
                dlg.spin_monitor_interval,
                dlg._general_tab.findChildren(spin_type),
            )
            self.assertTrue(hasattr(dlg, "monitor_status"))
        finally:
            dlg.deleteLater()
            _app().processEvents()

    def test_weather_subcontrols_disabled_when_off(self) -> None:
        """Sin tarjeta meteorológica, sus subcontroles quedan inertes."""
        from ui.settings_dialog import SettingsDialog

        off = SettingsDialog(config={"weather": {"enabled": False}})
        try:
            self.assertFalse(off.chk_weather.isChecked())
            for widget in (
                off.weather_search_edit,
                off.btn_weather_search,
                off.weather_results,
                off.btn_weather_pick,
                off.chk_weather_update_open,
                off.spin_weather_minutes,
            ):
                self.assertFalse(widget.isEnabled(), widget)
        finally:
            off.deleteLater()
            _app().processEvents()

        on = SettingsDialog(
            config={
                "weather": {
                    "enabled": True,
                    "place_name": "Sevilla",
                    "latitude": 37.38,
                    "longitude": -5.99,
                }
            }
        )
        try:
            self.assertTrue(on.chk_weather.isChecked())
            self.assertTrue(on.spin_weather_minutes.isEnabled())
            self.assertTrue(on.weather_search_edit.isEnabled())
        finally:
            on.deleteLater()
            _app().processEvents()


class SettingsPersistenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        _app()

    def _dialog(self):
        import core.config as config_mod
        from ui.settings_dialog import SettingsDialog

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        fake_file = Path(tmp.name) / "config.json"
        patcher = mock.patch.object(config_mod, "CONFIG_FILE", fake_file)
        patcher.start()
        self.addCleanup(patcher.stop)
        dlg = SettingsDialog(config={})
        dlg.show()
        _app().processEvents()
        self.addCleanup(dlg.deleteLater)
        return dlg, fake_file

    def test_media_and_new_sections_persist(self) -> None:
        import core.config as config_mod

        dlg, fake_file = self._dialog()
        dlg.chk_download_posters.setChecked(False)
        dlg.chk_autoplay_next.setChecked(False)
        # Dispositivo sintético añadido al combo (sin hardware real).
        dlg.combo_audio_output.addItem("USB sintético", "alsa_usb-x")
        row = dlg.combo_audio_output.findData("alsa_usb-x")
        dlg.combo_audio_output.setCurrentIndex(row)
        dlg.spin_notif_expire.setValue(15)
        dlg.chk_notifications.setChecked(False)
        dlg.chk_backup.setChecked(False)
        dlg.spin_backup_count.setValue(8)
        dlg.chk_auto_update_check.setChecked(False)
        dlg.spin_update_interval.setValue(12)
        dlg.spin_monitor_interval.setValue(2500)
        dlg.spin_task_poll.setValue(1500)
        dlg.spin_task_history_limit.setValue(250)
        _app().processEvents()
        saved = json.loads(config_mod.CONFIG_FILE.read_text(encoding="utf-8"))
        self.assertFalse(saved["media"]["download_posters"])
        self.assertFalse(saved["media"]["autoplay_next"])
        self.assertEqual(saved["media"]["audio_output"], "alsa_usb-x")
        self.assertEqual(saved["notifications"]["expire_ms"], 15000)
        self.assertFalse(saved["notifications"]["enabled"])
        self.assertFalse(saved["vault_backup"]["enabled"])
        self.assertEqual(saved["vault_backup"]["count"], 8)
        self.assertFalse(saved["update_check"]["auto_check_enabled"])
        self.assertEqual(saved["update_check"]["check_interval_hours"], 12)
        self.assertEqual(saved["monitor_interval_ms"], 2500)
        self.assertEqual(saved["task_poll_interval_ms"], 1500)
        self.assertEqual(saved["task_history_limit"], 250)

    def test_clear_skipped_version(self) -> None:
        dlg, fake_file = self._dialog()
        fake_file.write_text(
            json.dumps(
                {
                    "update_check": {
                        "auto_check_enabled": True,
                        "check_interval_hours": 24,
                        "skipped_version": "1.2.3",
                    }
                }
            ),
            encoding="utf-8",
        )
        dlg._on_clear_skipped_update()
        saved = json.loads(fake_file.read_text(encoding="utf-8"))
        self.assertEqual(saved["update_check"]["skipped_version"], "")

    def test_clear_folder_buttons(self) -> None:
        dlg, fake_file = self._dialog()
        dlg.movies_edit.setText("/tmp/pelis")
        dlg.series_edit.setText("/tmp/series")
        dlg.music_edit.setText("/tmp/musica")
        dlg._clear_movies()
        dlg._clear_series()
        dlg._clear_music()
        _app().processEvents()
        saved = json.loads(fake_file.read_text(encoding="utf-8"))
        self.assertEqual(saved["media"]["movies_folder"], "")
        self.assertEqual(saved["media"]["series_folder"], "")
        self.assertEqual(saved["media"]["music_folder"], "")
        self.assertEqual(dlg.movies_edit.text(), "")
        self.assertEqual(dlg.series_edit.text(), "")
        self.assertEqual(dlg.music_edit.text(), "")
        # Quitar sin carpeta configurada: no rompe ni guarda basura.
        dlg._clear_movies()
        self.assertIn("Sin carpeta", dlg.media_status.text())

    def test_reset_defaults_restores_and_preserves_internal(self) -> None:
        from PySide6.QtWidgets import QMessageBox

        dlg, fake_file = self._dialog()
        fake_file.write_text(
            json.dumps(
                {
                    "window": {"width": 1111, "height": 722},
                    "tray_hint_shown": True,
                    "monitor_interval_ms": 9999,
                    "media": {"movies_folder": "/tmp/pelis"},
                    "ui": {"theme": "dark", "density": "compact"},
                    "weather": {
                        "enabled": True,
                        "place_name": "Sevilla",
                        "latitude": 37.38,
                        "longitude": -5.99,
                    },
                }
            ),
            encoding="utf-8",
        )
        dlg.refresh(json.loads(fake_file.read_text(encoding="utf-8")))
        with mock.patch(
            "ui.settings_dialog.QMessageBox.question",
            return_value=QMessageBox.StandardButton.Yes,
        ):
            dlg._on_reset_defaults()
        _app().processEvents()
        saved = json.loads(fake_file.read_text(encoding="utf-8"))
        self.assertEqual(saved["monitor_interval_ms"], 1500)
        self.assertEqual(saved["media"]["movies_folder"], "")
        self.assertEqual(saved["media"]["volume"], 70)
        self.assertEqual(saved["ui"]["density"], "comfortable")
        self.assertFalse(saved["weather"]["enabled"])
        # Interno preservado: geometría y aviso de bandeja ya mostrado.
        self.assertEqual(saved["window"]["width"], 1111)
        self.assertTrue(saved["tray_hint_shown"])
        # La UI refleja los valores restablecidos.
        self.assertEqual(dlg.spin_monitor_interval.value(), 1500)
        self.assertEqual(dlg.movies_edit.text(), "")
        self.assertFalse(dlg.chk_weather.isChecked())
        self.assertFalse(dlg.spin_weather_minutes.isEnabled())
        self.assertIn("restablecidos", dlg.general_status.text())

    def test_reset_defaults_cancelled_keeps_config(self) -> None:
        from PySide6.QtWidgets import QMessageBox

        dlg, fake_file = self._dialog()
        fake_file.write_text(
            json.dumps({"monitor_interval_ms": 9999}),
            encoding="utf-8",
        )
        with mock.patch(
            "ui.settings_dialog.QMessageBox.question",
            return_value=QMessageBox.StandardButton.No,
        ):
            dlg._on_reset_defaults()
        saved = json.loads(fake_file.read_text(encoding="utf-8"))
        self.assertEqual(saved["monitor_interval_ms"], 9999)


class NotificationAndUpdateConfigTests(unittest.TestCase):
    def test_sanitize_notifications(self) -> None:
        from core.config import sanitize_notifications_settings

        self.assertEqual(sanitize_notifications_settings(None), (True, 8000))
        self.assertEqual(
            sanitize_notifications_settings({"enabled": False, "expire_ms": 5000}),
            (False, 5000),
        )
        self.assertEqual(
            sanitize_notifications_settings({"enabled": "no", "expire_ms": 1}),
            (True, 8000),
        )

    def test_sanitize_headset_low(self) -> None:
        from core.config import sanitize_headset_low_setting

        self.assertTrue(sanitize_headset_low_setting(None))
        self.assertTrue(sanitize_headset_low_setting({}))
        self.assertTrue(
            sanitize_headset_low_setting({"headset_low_enabled": True}))
        self.assertFalse(
            sanitize_headset_low_setting({"headset_low_enabled": False}))
        self.assertTrue(
            sanitize_headset_low_setting({"headset_low_enabled": "no"}))

    def test_sanitize_update_check(self) -> None:
        from core.config import sanitize_update_check_settings

        self.assertEqual(sanitize_update_check_settings(None), (True, 24))
        self.assertEqual(
            sanitize_update_check_settings(
                {"auto_check_enabled": False, "check_interval_hours": 48}
            ),
            (False, 48),
        )
        self.assertEqual(
            sanitize_update_check_settings({"check_interval_hours": 999}),
            (True, 24),
        )

    def test_send_respects_disabled_and_configured_expire(self) -> None:
        from core import notifications as nt
        from core import platform_utils as pu

        if pu.is_windows():
            self.skipTest("Solo Linux")
        with mock.patch.object(
            nt, "_config_notification_prefs", return_value=(False, 8000)
        ), mock.patch.object(
            nt.shutil, "which", return_value="/usr/bin/notify-send"
        ), mock.patch.object(nt.subprocess, "Popen") as popen:
            self.assertFalse(nt.send("Hola", "mundo"))
            popen.assert_not_called()
        with mock.patch.object(
            nt, "_config_notification_prefs", return_value=(True, 5000)
        ), mock.patch.object(
            nt.shutil, "which", return_value="/usr/bin/notify-send"
        ), mock.patch.object(nt.subprocess, "Popen") as popen:
            self.assertTrue(nt.send("Hola", "mundo"))
            args = popen.call_args[0][0]
            self.assertIn("5000", args)


class UpdatesTabVersionTests(unittest.TestCase):
    """Actualizaciones: version actual visible + buscar actualizaciones.

    Todo lo de actualizaciones vive solo en esta pestaña; General no
    duplica ni la versión ni el chequeo manual.
    """

    @classmethod
    def setUpClass(cls) -> None:
        _app()

    def _dialog(self, config: dict | None = None) -> object:
        from ui.settings_dialog import SettingsDialog

        dlg = SettingsDialog(config=config or {})
        self.addCleanup(dlg.deleteLater)
        return dlg

    def test_updates_shows_current_version(self) -> None:
        from core.version import __version__

        dlg = self._dialog()
        self.assertEqual(
            dlg.lbl_app_version.text(), f"Versión actual: {__version__}"
        )
        texts = [
            w.text()
            for w in dlg.findChildren(type(dlg.lbl_app_version))
        ]
        self.assertIn(f"Versión actual: {__version__}", texts)

    def test_updates_button_launches_manual_check(self) -> None:
        dlg = self._dialog()
        calls: list[bool] = []
        parent = mock.Mock()
        parent.check_updates_manual = lambda: calls.append(True)
        with mock.patch.object(dlg, "parent", return_value=parent):
            dlg.btn_check_updates_now.click()
        self.assertEqual(calls, [True])
        self.assertIn("lanzada", dlg.updates_status.text())

    def test_no_update_controls_in_general(self) -> None:
        dlg = self._dialog()
        self.assertFalse(hasattr(dlg, "btn_check_updates_general"))
        self.assertFalse(hasattr(dlg, "btn_open_updates_tab"))
        self.assertFalse(hasattr(dlg, "_on_open_updates_tab"))
        # La versión y la última comprobación viven en la pestaña
        # Actualizaciones, no en General.
        texts = [
            w.text() for w in dlg._updates_tab.findChildren(type(dlg.lbl_app_version))
        ]
        self.assertIn(dlg.lbl_app_version.text(), texts)
        self.assertIn(dlg.lbl_last_update_check.text(), texts)

    def test_updates_shows_last_update_check_from_config(self) -> None:
        dlg = self._dialog()
        dlg.refresh(
            {
                "update_check": {
                    "auto_check_enabled": True,
                    "check_interval_hours": 24,
                    "last_check_iso": "2026-12-17T08:36:32+00:00",
                    "skipped_version": "",
                }
            }
        )
        _app().processEvents()
        self.assertIn("Última comprobación:", dlg.lbl_last_update_check.text())
        self.assertIn("2026-12-17", dlg.lbl_last_update_check.text())

    def test_show_tab_updates_selects_updates_page(self) -> None:
        dlg = self._dialog()
        self.assertTrue(dlg.show_tab("Actualizaciones"))
        _app().processEvents()
        self.assertIs(dlg.tabs.currentWidget(), dlg._updates_tab)


if __name__ == "__main__":
    unittest.main()
