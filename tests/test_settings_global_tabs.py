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


class GeneralVersionUpdatesTests(unittest.TestCase):
    """General: version actual visible + buscar actualizaciones."""

    @classmethod
    def setUpClass(cls) -> None:
        _app()

    def _dialog(self, config: dict | None = None) -> object:
        from ui.settings_dialog import SettingsDialog

        dlg = SettingsDialog(config=config or {})
        self.addCleanup(dlg.deleteLater)
        return dlg

    def test_general_shows_current_version(self) -> None:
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

    def test_general_button_launches_manual_check(self) -> None:
        dlg = self._dialog()
        calls: list[bool] = []
        parent = mock.Mock()
        parent.check_updates_manual = lambda: calls.append(True)
        with mock.patch.object(dlg, "parent", return_value=parent):
            dlg.btn_check_updates_general.click()
        self.assertEqual(calls, [True])
        self.assertIn("lanzada", dlg.general_status.text())

    def test_general_shows_last_update_check_from_config(self) -> None:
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

    def test_general_button_opens_updates_tab(self) -> None:
        dlg = self._dialog()
        dlg.btn_open_updates_tab.click()
        _app().processEvents()
        self.assertIs(dlg.tabs.currentWidget(), dlg._updates_tab)


if __name__ == "__main__":
    unittest.main()
