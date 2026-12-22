"""Tests de bandeja (modo headless) e instancia única.

La entrega real del mensaje "show" entre procesos y el icono visible
requieren SO real; aquí se valida el ciclo de vida sin colgarse.
"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class TrayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def test_attach_returns_none_without_system_tray(self) -> None:
        from ui import tray

        window = mock.Mock()
        window.isVisible.return_value = False
        with mock.patch.object(
            tray.QSystemTrayIcon, "isSystemTrayAvailable", return_value=False
        ):
            self.assertIsNone(tray.attach_tray(window, self._app))

    def test_find_app_icon_never_raises(self) -> None:
        from ui import tray

        icon = tray.find_app_icon()
        self.assertIsNotNone(icon)

    def test_notify_fails_gracefully_when_hidden(self) -> None:
        from ui import tray

        with mock.patch.object(
            tray.QSystemTrayIcon, "isSystemTrayAvailable", return_value=True
        ):
            window = mock.Mock()
            window.isVisible.return_value = False
            instance = tray.DevHubTray.__new__(tray.DevHubTray)
            # Construcción manual mínima sin mostrar nada.
            instance.window = window
            instance.app = self._app
            from PySide6.QtWidgets import QSystemTrayIcon

            instance.tray = QSystemTrayIcon(self._app)
            result = tray.DevHubTray.notify(instance, "T", "B")
            self.assertFalse(result)


class TrayMenuTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def _make_tray(self, config: dict) -> object:
        from ui import tray

        window = mock.Mock()
        window.config = config
        window.isVisible.return_value = True
        instance = tray.DevHubTray.__new__(tray.DevHubTray)
        instance.window = window
        instance.app = self._app
        from PySide6.QtWidgets import QMenu, QSystemTrayIcon

        instance.tray = QSystemTrayIcon(self._app)
        instance._test_menu = QMenu()
        instance.toggle_action = instance._test_menu.addAction("x")
        instance.autostart_action = instance._test_menu.addAction("y")
        instance.autostart_action.setCheckable(True)
        return instance

    def test_close_to_tray_toggle_persists(self) -> None:
        # 2E.3.6: escritores parciales usan update_config (sin dict obsoleto).
        from ui import tray

        config = {"close_to_tray": True}
        instance = self._make_tray(config)
        import copy as _copy

        from core.config import WriteResult as _WR

        def _fake_update(mutator):
            fresh = _copy.deepcopy(instance.window.config)
            mutator(fresh)
            from core.config import _strip_legacy_secret as _strip

            _strip(fresh)
            return fresh, _WR(
                state="REPLACED_VERIFIED",
                verified=True,
                durability_confirmed=True,
                needs_verify=False,
                warning=None,
            )

        with mock.patch(
            "core.config.update_config", side_effect=_fake_update
        ) as upd:
            tray.DevHubTray._on_close_to_tray_toggled(instance, False)
            self.assertFalse(instance.window.config["close_to_tray"])
            self.assertEqual(upd.call_count, 1)
            tray.DevHubTray._on_close_to_tray_toggled(instance, True)
            self.assertTrue(instance.window.config["close_to_tray"])


class SingleInstanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    # Socket exclusivo de pruebas: el nombre de producción
    # ("devhub-single-instance") puede estar ocupado por una instancia
    # real de DevHub en el equipo. Parchear el atributo del módulo (sin
    # tocar producción) aísla ambos tests sin interferir con la app viva.
    # Único por test (uuid): dos workers xdist en paralelo ya no
    # colisionan y la clase corre en la suite rápida.
    def setUp(self) -> None:
        import uuid

        self._server_name = f"devhub-test-{uuid.uuid4().hex}"

    def test_second_instance_raises_busy_then_release_allows_new(self) -> None:
        from unittest import mock

        import core.singleinstance as _singleinstance

        with mock.patch.object(_singleinstance, "SERVER_NAME",
                               self._server_name):
            first = _singleinstance.SingleInstance()
            try:
                with self.assertRaises(
                        _singleinstance.SingleInstanceBusy):
                    _singleinstance.SingleInstance()
            finally:
                first.release()
            # Tras liberar, se puede crear otra.
            third = _singleinstance.SingleInstance()
            third.release()

    def test_set_on_show_registers_callback(self) -> None:
        from unittest import mock

        from PySide6.QtNetwork import QLocalSocket

        import core.singleinstance as _singleinstance

        with mock.patch.object(_singleinstance, "SERVER_NAME",
                               self._server_name):
            first = _singleinstance.SingleInstance()
            try:
                called: list[str] = []
                first.set_on_show(lambda: called.append("show"))
                # Conexión real de loopback contra el servidor del test.
                probe = QLocalSocket()
                probe.connectToServer(_singleinstance.SERVER_NAME)
                self.assertTrue(probe.waitForConnected(2000))
                probe.write(b"show\n")
                probe.waitForBytesWritten(2000)
                self._app.processEvents()
                first._handle_connection()
                self._app.processEvents()
                self.assertEqual(called, ["show"])
            finally:
                first.release()

    def test_play_line_dispatches_open_callback(self) -> None:
        from PySide6.QtNetwork import QLocalSocket

        import core.singleinstance as _singleinstance

        with mock.patch.object(_singleinstance, "SERVER_NAME",
                               self._server_name):
            first = _singleinstance.SingleInstance()
            try:
                shown: list[str] = []
                opened: list[str] = []
                first.set_on_show(lambda: shown.append("show"))
                first.set_on_open(opened.append)
                probe = QLocalSocket()
                probe.connectToServer(_singleinstance.SERVER_NAME)
                self.assertTrue(probe.waitForConnected(2000))
                probe.write(b"show\nplay:/tmp/ejemplo.mkv\n")
                probe.waitForBytesWritten(2000)
                probe.disconnectFromServer()
                # La señal newConnection y el readyRead llegan con el
                # bucle; el llamamiento manual cubre el caso encolado.
                for _ in range(20):
                    self._app.processEvents()
                    first._handle_connection()
                    if opened:
                        break
                self._app.processEvents()
                self.assertEqual(opened, ["/tmp/ejemplo.mkv"])
                self.assertIn("show", shown)
            finally:
                first.release()

    def test_second_instance_forwards_open_paths_then_busy(self) -> None:
        import time

        import core.singleinstance as _singleinstance

        with mock.patch.object(_singleinstance, "SERVER_NAME",
                               self._server_name):
            first = _singleinstance.SingleInstance()
            try:
                opened: list[str] = []
                first.set_on_open(opened.append)
                with self.assertRaises(_singleinstance.SingleInstanceBusy):
                    _singleinstance.SingleInstance(
                        open_paths=["/tmp/segunda instancia.mkv"]
                    )
                deadline = time.time() + 5
                while time.time() < deadline and not opened:
                    self._app.processEvents()
                    time.sleep(0.02)
                self.assertEqual(opened, ["/tmp/segunda instancia.mkv"])
            finally:
                first.release()


class CloseToTrayConfigTests(unittest.TestCase):
    def test_defaults_include_tray_and_autostart_keys(self) -> None:
        from core.config import DEFAULT_CONFIG, load_config

        self.assertTrue(DEFAULT_CONFIG["close_to_tray"])
        self.assertIn("tray_hint_shown", DEFAULT_CONFIG)
        self.assertIn("start_on_boot", DEFAULT_CONFIG)
        # load_config sin fichero devuelve los defaults.
        with mock.patch("core.config.CONFIG_FILE", Path("/no/existe/config.json")):
            config = load_config()
            self.assertTrue(config["close_to_tray"])


if __name__ == "__main__":
    unittest.main()
