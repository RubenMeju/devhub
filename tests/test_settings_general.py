"""Tests de pestañas General y Actualizaciones de Ajustes (Fase 3-P1).

Handlers de ui/settings_tabs_general.py y ui/settings_tabs_updates.py:
persistencia vía update_config (fake en memoria con estado), toggles,
autostart, restablecer valores por defecto (conserva claves internas),
comprobación manual y refresh desde config. QMessageBox y autostart
mockeados; nunca se toca la config real.
"""

from __future__ import annotations

import copy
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


class _DialogFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def _pump(self) -> None:
        self._app.processEvents()
        self._app.processEvents()

    def _make_dialog(self, tmp: str, extra: dict | None = None,
                     sink: list | None = None):
        from ui.settings_dialog import SettingsDialog

        dlg = SettingsDialog(
            config={"media": {}, **(extra or {})},
            data_dir=Path(tmp),
            vault_path=Path(tmp) / "vault.enc",
            on_config_fresh=(sink.append if sink is not None else None),
        )
        self.addCleanup(dlg.deleteLater)
        return dlg


class SettingsGeneralTests(_DialogFixture):
    def test_close_to_tray_toggle_success_and_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sink: list = []
            dlg = self._make_dialog(tmp, sink=sink)
            with mock.patch("core.config.update_config",
                            side_effect=_fake_update_factory({})):
                dlg._on_close_to_tray_toggled(False)
            self.assertFalse(sink[-1]["close_to_tray"])

            with mock.patch("core.config.update_config",
                            side_effect=RuntimeError("boom")), \
                 mock.patch("ui.settings_tabs_general.QMessageBox") as box:
                dlg._on_close_to_tray_toggled(True)
            box.warning.assert_called_once()

    def test_autostart_toggle_success_and_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sink: list = []
            dlg = self._make_dialog(tmp, sink=sink)
            with mock.patch("core.autostart.set_enabled",
                            return_value=True), \
                 mock.patch("core.config.update_config",
                            side_effect=_fake_update_factory({})):
                dlg._on_autostart_toggled(True)
            self.assertTrue(sink[-1]["start_on_boot"])

            with mock.patch("core.autostart.set_enabled",
                            return_value=False), \
                 mock.patch("ui.settings_tabs_general.QMessageBox") as box:
                dlg._on_autostart_toggled(False)
            box.warning.assert_called_once()

    def test_notifications_save_success_range_and_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sink: list = []
            dlg = self._make_dialog(tmp, sink=sink)
            base = {"notifications": {"enabled": True, "expire_ms": 8000}}
            fake = _fake_update_factory(base)
            with mock.patch("core.config.update_config", side_effect=fake):
                self.assertTrue(dlg._save_notifications(
                    enabled=False, expire_ms=5000, headset_low_enabled=True))
            section = sink[-1]["notifications"]
            self.assertFalse(section["enabled"])
            self.assertEqual(section["expire_ms"], 5000)
            self.assertTrue(section["headset_low_enabled"])

            with mock.patch("core.config.update_config", side_effect=fake), \
                 mock.patch("ui.settings_tabs_general.QMessageBox") as box:
                self.assertFalse(dlg._save_notifications(expire_ms=10**9))
                self.assertFalse(dlg._save_notifications(expire_ms=1))
            self.assertEqual(box.warning.call_count, 2)

            with mock.patch("core.config.update_config",
                            side_effect=RuntimeError("boom")), \
                 mock.patch("ui.settings_tabs_general.QMessageBox") as box:
                self.assertFalse(dlg._save_notifications(enabled=True))
            box.warning.assert_called_once()

    def test_notification_toggles_and_expire_flow(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sink: list = []
            dlg = self._make_dialog(tmp, sink=sink)
            base = {"notifications": {"enabled": True, "expire_ms": 8000}}
            with mock.patch("core.config.update_config",
                            side_effect=_fake_update_factory(base)):
                dlg._on_notifications_toggled(False)
                self.assertFalse(dlg.spin_notif_expire.isEnabled())
                self.assertFalse(dlg.chk_headset_low.isEnabled())
                dlg._on_headset_low_toggled(True)
                dlg._on_notif_expire_changed(12)
            section = sink[-1]["notifications"]
            self.assertFalse(section["enabled"])
            self.assertTrue(section["headset_low_enabled"])
            self.assertEqual(section["expire_ms"], 12000)

    def test_advanced_changed_clamps_and_reports(self) -> None:
        from core.config import (
            TASK_HISTORY_LIMIT_MAX,
            sanitize_task_history_limit,
        )

        # Sanitizador (lo consumen devhub-task/devhub-notify): clamp
        # 50-5000; bool/no numérico -> 500. Nunca lanza.
        self.assertEqual(sanitize_task_history_limit(None), 500)
        self.assertEqual(sanitize_task_history_limit(True), 500)
        self.assertEqual(sanitize_task_history_limit("x"), 500)
        self.assertEqual(sanitize_task_history_limit(1), 50)
        self.assertEqual(sanitize_task_history_limit(10**9),
                         TASK_HISTORY_LIMIT_MAX)
        self.assertEqual(sanitize_task_history_limit(77), 77)

        with tempfile.TemporaryDirectory() as tmp:
            sink: list = []
            dlg = self._make_dialog(tmp, sink=sink)
            # Sin bloquear, setValue dispararía el handler (y la config real).
            dlg.spin_task_history_limit.blockSignals(True)
            dlg.spin_task_history_limit.setValue(10**9)
            dlg.spin_task_history_limit.blockSignals(False)
            with mock.patch("core.config.update_config",
                            side_effect=_fake_update_factory({})):
                dlg._on_advanced_changed()
            self.assertEqual(
                sink[-1]["task_history_limit"], TASK_HISTORY_LIMIT_MAX)
            self.assertIn("Límite de tareas guardado",
                          dlg.general_status.text())

    def test_reset_defaults_no_then_yes_preserves_internal_keys(self) -> None:
        from PySide6.QtWidgets import QMessageBox as RealBox

        from core.config import DEFAULT_CONFIG

        with tempfile.TemporaryDirectory() as tmp:
            sink: list = []
            base = {
                "window": {"geometry": "abc"},
                "tray_hint_shown": True,
                "start_on_boot": False,
                "close_to_tray": False,
                "future_key": {"x": 1},
                "media": {"movies_folder": "/custom"},
            }
            dlg = self._make_dialog(tmp, sink=sink)
            fake = _fake_update_factory(base)
            with mock.patch("ui.settings_tabs_general.QMessageBox") as box, \
                 mock.patch("core.autostart.is_enabled", return_value=True):
                box.StandardButton.Yes = RealBox.StandardButton.Yes
                box.StandardButton.No = RealBox.StandardButton.No
                box.question.return_value = RealBox.StandardButton.No
                dlg._on_reset_defaults()
                self.assertEqual(sink, [])

                box.question.return_value = RealBox.StandardButton.Yes
                with mock.patch("core.config.update_config", side_effect=fake):
                    dlg._on_reset_defaults()
            fresh = sink[-1]
            self.assertEqual(fresh["window"], {"geometry": "abc"})
            self.assertTrue(fresh["tray_hint_shown"])
            self.assertTrue(fresh["start_on_boot"])  # autostart real manda
            self.assertEqual(fresh["future_key"], {"x": 1})
            self.assertEqual(
                fresh["close_to_tray"], DEFAULT_CONFIG["close_to_tray"])
            self.assertNotIn("movies_folder", str(fresh.get("media", {}))
                             .replace(str(DEFAULT_CONFIG.get("media", {})), "")) \
                if fresh.get("media", {}).get("movies_folder") == "/custom" else None
            self.assertIn("restablecidos", dlg.general_status.text())

    def test_refresh_general_from_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dlg = self._make_dialog(tmp)
            # El refresh directo emite toggled/valueChanged: fake
            # update_config para no escribir en la config REAL, y
            # set_enabled/QMessageBox mockeados: sin ellos, en Windows
            # el setChecked dispara el toggle real, set_enabled puede
            # devolver False y el QMessageBox.warning real (modal, sin
            # usuario en offscreen) bloquea el test para siempre
            # (cuelgue del job test-fast-windows, dic-2026).
            with mock.patch("core.autostart.is_enabled", return_value=True), \
                 mock.patch("core.autostart.set_enabled", return_value=True), \
                 mock.patch("ui.settings_tabs_general.QMessageBox"), \
                 mock.patch("core.config.update_config",
                            side_effect=_fake_update_factory({})):
                dlg._refresh_general_from_config({
                    "close_to_tray": False,
                    "notifications": {
                        "enabled": False, "expire_ms": 30000,
                        "headset_low_enabled": False,
                    },
                    "monitor_interval_ms": 999999,
                    "task_history_limit": 500,
                })
            self.assertFalse(dlg.chk_close_to_tray.isChecked())
            self.assertFalse(dlg.chk_notifications.isChecked())
            self.assertFalse(dlg.chk_headset_low.isChecked())
            self.assertFalse(dlg.chk_headset_low.isEnabled())
            self.assertEqual(dlg.spin_notif_expire.value(), 30)
            self.assertFalse(dlg.spin_notif_expire.isEnabled())
            self.assertTrue(dlg.chk_autostart.isChecked())
            from core.config import MONITOR_INTERVAL_MAX_MS

            self.assertEqual(
                dlg.spin_monitor_interval.value(), MONITOR_INTERVAL_MAX_MS)


class SettingsUpdatesTests(_DialogFixture):
    def test_save_update_check_success_and_range(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sink: list = []
            dlg = self._make_dialog(tmp, sink=sink)
            base = {"update_check": {"auto_check_enabled": True,
                                     "check_interval_hours": 24,
                                     "skipped_version": "9.9.9"}}
            fake = _fake_update_factory(base)
            with mock.patch("core.config.update_config", side_effect=fake):
                self.assertTrue(dlg._save_update_check(
                    auto_enabled=False, interval_hours=12))
            section = sink[-1]["update_check"]
            self.assertFalse(section["auto_check_enabled"])
            self.assertEqual(section["check_interval_hours"], 12)

            with mock.patch("core.config.update_config", side_effect=fake), \
                 mock.patch("ui.settings_tabs_updates.QMessageBox") as box:
                self.assertFalse(dlg._save_update_check(interval_hours=9999))
            box.warning.assert_called_once()

    def test_update_toggles_set_status_texts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dlg = self._make_dialog(tmp)
            base = {"update_check": {"auto_check_enabled": True,
                                     "check_interval_hours": 24}}
            with mock.patch("core.config.update_config",
                            side_effect=_fake_update_factory(base)):
                dlg._on_auto_update_check_toggled(False)
                self.assertFalse(dlg.spin_update_interval.isEnabled())
                self.assertIn("desactivada", dlg.updates_status.text())
                dlg._on_update_interval_changed(48)
            self.assertIn("cada 48 h", dlg.updates_status.text())

    def test_clear_skipped_update(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sink: list = []
            dlg = self._make_dialog(tmp, sink=sink)
            base = {"update_check": {"skipped_version": "9.9.9"}}
            with mock.patch("core.config.update_config",
                            side_effect=_fake_update_factory(base)):
                dlg._on_clear_skipped_update()
            self.assertEqual(sink[-1]["update_check"]["skipped_version"], "")
            self.assertEqual(
                dlg.update_skipped_label.text(), "Sin versión omitida.")
            self.assertIn("olvidada", dlg.updates_status.text())

    def test_check_updates_now_with_and_without_parent_handler(self) -> None:
        from PySide6.QtWidgets import QWidget

        with tempfile.TemporaryDirectory() as tmp:
            dlg = self._make_dialog(tmp)
            # Sin handler en el padre: texto de fallo honesto.
            dlg._on_check_updates_now()
            self.assertIn("No se pudo lanzar", dlg.updates_status.text())

            parent = QWidget()
            calls: list = []
            parent.check_updates_manual = lambda: calls.append(True)  # type: ignore[attr-defined]
            dlg.setParent(parent)
            try:
                dlg._on_check_updates_now()
                self.assertEqual(calls, [True])
                self.assertIn("Comprobación manual lanzada",
                              dlg.updates_status.text())
            finally:
                dlg.setParent(None)
                parent.deleteLater()
                self._pump()

    def test_refresh_updates_from_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dlg = self._make_dialog(tmp)
            # Fake update_config: el refresh emite toggled/valueChanged.
            _ctx = mock.patch("core.config.update_config",
                              side_effect=_fake_update_factory({}))
            _ctx.start()
            self.addCleanup(_ctx.stop)
            dlg._refresh_updates_from_config({})
            self.assertTrue(dlg.chk_auto_update_check.isChecked())
            self.assertEqual(
                dlg.update_skipped_label.text(), "Sin versión omitida.")
            self.assertIn("nunca", dlg.lbl_last_update_check.text())

            dlg._refresh_updates_from_config({"update_check": {
                "auto_check_enabled": False,
                "check_interval_hours": 48,
                "skipped_version": "9.9.9",
                "last_check_iso": "2026-06-15T10:30:00",
            }})
            self.assertFalse(dlg.chk_auto_update_check.isChecked())
            self.assertEqual(dlg.spin_update_interval.value(), 48)
            self.assertFalse(dlg.spin_update_interval.isEnabled())
            self.assertIn("9.9.9", dlg.update_skipped_label.text())
            self.assertIn("2026-06-15", dlg.lbl_last_update_check.text())


class SettingsPlaybackLedTests(_DialogFixture):
    """Toggle LED del raton en Reproduccion: persiste y se aplica en
    caliente al reproductor (hot-apply de _save_media)."""

    def test_mouse_led_toggle_persists_and_hot_applies(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sink: list = []
            dlg = self._make_dialog(
                tmp,
                extra={"media": {"mouse_led_off_in_fullscreen": True}},
                sink=sink,
            )
            self.assertTrue(dlg.chk_mouse_led_off.isChecked())
            player = mock.Mock()
            ocio = mock.Mock()
            ocio._player_widget = player
            dlg._ocio = ocio
            base = {"media": {"mouse_led_off_in_fullscreen": True}}
            with mock.patch("core.config.update_config",
                            side_effect=_fake_update_factory(base)):
                dlg._on_mouse_led_off_toggled(False)
            self.assertFalse(
                sink[-1]["media"]["mouse_led_off_in_fullscreen"])
            player.set_mouse_led_off_in_fullscreen.assert_called_once_with(
                False)
            with mock.patch("core.config.update_config",
                            side_effect=_fake_update_factory(sink[-1])):
                dlg._on_mouse_led_off_toggled(True)
            self.assertTrue(
                sink[-1]["media"]["mouse_led_off_in_fullscreen"])


class SettingsNetworkPingTests(_DialogFixture):
    """Latencia de red: host/puerto editables antes de activar y
    primera activacion persistente (host+enabled atomicos)."""

    def test_ping_fields_editable_when_disabled(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dlg = self._make_dialog(tmp)
            self.assertFalse(dlg.chk_ping.isChecked())
            self.assertTrue(dlg.ping_host_edit.isEnabled())
            self.assertTrue(dlg.spin_ping_port.isEnabled())

    def test_first_activation_persists_host_and_enabled(self) -> None:
        from core.config import sanitize_network_settings

        with tempfile.TemporaryDirectory() as tmp:
            sink: list = []
            dlg = self._make_dialog(tmp, sink=sink)
            base = {"network": {"ping_enabled": False,
                                "ping_host": "", "ping_port": 443}}
            # Texto aun sin guardar (sin editingFinished): al activar
            # debe persistirse junto con enabled en la misma escritura.
            dlg.ping_host_edit.setText("192.168.1.1")
            with mock.patch("core.config.update_config",
                            side_effect=_fake_update_factory(base)):
                dlg.chk_ping.setChecked(True)
            self.assertTrue(sink[-1]["network"]["ping_enabled"])
            self.assertEqual(sink[-1]["network"]["ping_host"],
                             "192.168.1.1")
            self.assertEqual(
                sanitize_network_settings(sink[-1]["network"]),
                (True, "192.168.1.1", 443),
            )
            self.assertTrue(dlg.ping_host_edit.isEnabled())
            self.assertTrue(dlg.spin_ping_port.isEnabled())

    def test_activation_without_host_stays_off(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sink: list = []
            dlg = self._make_dialog(tmp, sink=sink)
            dlg.ping_host_edit.setText("")
            with mock.patch.object(dlg, "refresh", lambda: None):
                dlg._on_ping_enabled_toggled(True)
            self.assertEqual(sink, [])
            self.assertIn("Indica primero un host",
                          dlg.network_status.text())

    def test_port_saved_without_host_while_disabled(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sink: list = []
            dlg = self._make_dialog(tmp, sink=sink)
            base = {"network": {"ping_enabled": False,
                                "ping_host": "", "ping_port": 443}}
            with mock.patch("core.config.update_config",
                            side_effect=_fake_update_factory(base)):
                dlg.spin_ping_port.setValue(8443)
            self.assertEqual(sink[-1]["network"]["ping_port"], 8443)
            self.assertFalse(sink[-1]["network"]["ping_enabled"])


if __name__ == "__main__":
    unittest.main()
