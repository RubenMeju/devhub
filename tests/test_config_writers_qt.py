"""M-1: fallbacks W1–W4 ante fallos de persistencia (Qt offscreen, tmp).

Datos ficticios; aldrig config/bóveda reales. Verifica: disco intacto,
interfaz restaurada al valor persistido, referencias alineadas y
recuperación posterior sin pérdida.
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

FAKE_PERSISTED = {"close_to_tray": True, "start_on_boot": False}


def _make_tray(window):
    from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon
    from ui import tray as tray_mod

    app = QApplication.instance() or QApplication([])
    instance = tray_mod.DevHubTray.__new__(tray_mod.DevHubTray)
    instance.window = window
    instance.app = app
    instance.tray = QSystemTrayIcon(app)
    instance._test_menu = QMenu()
    instance.toggle_action = instance._test_menu.addAction("x")
    instance.autostart_action = instance._test_menu.addAction("y")
    instance.autostart_action.setCheckable(True)
    instance.close_to_tray_action = instance._test_menu.addAction("z")
    instance.close_to_tray_action.setCheckable(True)
    return instance


def _drop_tray_widgets(instance) -> None:
    """Destrucción determinista del QMenu de prueba (Etapa 1).

    Sin exec(), processEvents() no entrega su DeferredDelete y el
    menú sobrevivía hasta destroyQCoreApplication.
    """
    try:
        from PySide6.QtCore import QCoreApplication, QEvent
    except ImportError:  # pragma: no cover
        return
    for obj in (getattr(instance, "_test_menu", None),):
        if obj is None:
            continue
        try:
            obj.deleteLater()
            QCoreApplication.sendPostedEvents(obj, QEvent.Type.DeferredDelete)
        except RuntimeError:
            pass


class TrayFallbackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def test_close_to_tray_failure_restores_visual_and_refs(self) -> None:
        from ui import tray as tray_mod

        window = mock.Mock()
        window.config = {"close_to_tray": True}
        window.ocio_tab.config = window.config
        window.tasks_tab.config = window.config
        instance = _make_tray(window)
        self.addCleanup(_drop_tray_widgets, instance)
        instance.close_to_tray_action.setChecked(False)
        with (
            mock.patch(
                "core.config.update_config",
                side_effect=__import__("core.config_lock", fromlist=["ConfigWriteError"]).ConfigWriteError(
                    "fallo ficticio"
                ),
            ),
            mock.patch(
                "core.config.load_config", return_value=dict(FAKE_PERSISTED)
            ),
            mock.patch("ui.tray.QMessageBox"),
        ):
            tray_mod.DevHubTray._on_close_to_tray_toggled(instance, False)
        # Visual revertido al persistido y refs alineadas al mismo objeto.
        self.assertTrue(instance.close_to_tray_action.isChecked())
        self.assertTrue(window.config["close_to_tray"])
        self.assertIs(window.ocio_tab.config, window.config)
        self.assertIs(window.tasks_tab.config, window.config)

    def test_autostart_failure_reverts_action(self) -> None:
        from ui import tray as tray_mod

        window = mock.Mock()
        window.config = {"start_on_boot": False}
        window.save_autostart_state = mock.Mock(return_value=False)
        instance = _make_tray(window)
        self.addCleanup(_drop_tray_widgets, instance)
        instance.autostart_action.setChecked(True)
        with (
            mock.patch("core.autostart.set_enabled", return_value=True),
            mock.patch("ui.tray.QMessageBox") as box,
        ):
            tray_mod.DevHubTray._on_autostart_toggled(instance, True)
        self.assertFalse(instance.autostart_action.isChecked())
        self.assertTrue(box.warning.called)


class MainWindowFallbackTests(unittest.TestCase):
    def _make_win(self, config):
        import types

        from ui.main_window import MainWindow

        ocio = types.SimpleNamespace(config=config)
        tasks = types.SimpleNamespace(config=config)
        win = types.SimpleNamespace(config=config, ocio_tab=ocio, tasks_tab=tasks)
        win._realign_config_refs = lambda fresh: MainWindow._realign_config_refs(
            win, fresh
        )
        return win

    def test_save_autostart_failure_realigns_and_reports_false(self) -> None:
        from core.config_lock import ConfigWriteError
        from ui.main_window import MainWindow

        persisted = {"start_on_boot": False, "x": 1}
        win = self._make_win({"start_on_boot": False, "x": 1})
        with (
            mock.patch(
                "core.config.update_config", side_effect=ConfigWriteError("x")
            ),
            mock.patch("core.config.load_config", return_value=persisted),
        ):
            ok = MainWindow.save_autostart_state(win, True)
        self.assertFalse(ok)
        self.assertIs(win.config, persisted)
        self.assertIs(win.ocio_tab.config, persisted)
        self.assertIs(win.tasks_tab.config, persisted)

    def test_save_autostart_success_realigns_refs(self) -> None:
        import copy

        from core.config import WriteResult
        from ui.main_window import MainWindow

        win = self._make_win({"start_on_boot": False})
        fresh = {"start_on_boot": True}
        res = WriteResult(
            state="REPLACED_VERIFIED",
            verified=True,
            durability_confirmed=True,
            needs_verify=False,
            warning=None,
        )
        with mock.patch(
            "core.config.update_config", return_value=(copy.deepcopy(fresh), res)
        ):
            ok = MainWindow.save_autostart_state(win, True)
        self.assertTrue(ok)
        self.assertTrue(win.config["start_on_boot"])
        self.assertIs(win.ocio_tab.config, win.config)
        self.assertIs(win.tasks_tab.config, win.config)


class OcioFallbackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def _make_ocio(self):
        from ui.ocio_tab import OcioTab

        tab = OcioTab.__new__(OcioTab)
        from PySide6.QtWidgets import QLabel

        tab.config = {"media": {}}
        tab.movies_folder_label = QLabel("Películas: —")
        tab.series_folder_label = QLabel("Series: —")

        def _drop_labels():
            try:
                from PySide6.QtCore import QCoreApplication, QEvent
            except ImportError:  # pragma: no cover
                return
            for label in (
                tab.movies_folder_label,
                tab.series_folder_label,
            ):
                try:
                    label.deleteLater()
                    QCoreApplication.sendPostedEvents(
                        label, QEvent.Type.DeferredDelete
                    )
                except RuntimeError:
                    pass

        # Etapa 1: los QLabel sin padre sobrevivían hasta el apagado
        # (processEvents sin exec no entrega DeferredDelete aquí).
        self.addCleanup(_drop_labels)
        return tab

    def test_save_failure_returns_false_and_realigns(self) -> None:
        from core.config_lock import ConfigWriteError

        tab = self._make_ocio()
        persisted = {"media": {"movies_folder": "PERSISTIDA"}}
        with (
            mock.patch(
                "ui.ocio_tab.update_media_preferences",
                side_effect=ConfigWriteError("fallo ficticio"),
            ),
            mock.patch("core.config.load_config", return_value=persisted),
            mock.patch("ui.ocio_tab.QMessageBox"),
        ):
            ok = tab._save_media_config("movies_folder", "NUEVA")
        self.assertFalse(ok)
        self.assertIs(tab.config, persisted)

    def test_select_failure_restores_label_without_scan(self) -> None:
        from core.config_lock import ConfigWriteError

        tab = self._make_ocio()
        before = tab.movies_folder_label.text()
        with (
            mock.patch(
                "PySide6.QtWidgets.QFileDialog.getExistingDirectory",
                return_value="/tmp/ficticio-nuevo",
            ),
            mock.patch(
                "ui.ocio_tab.update_media_preferences",
                side_effect=ConfigWriteError("fallo ficticio"),
            ),
            mock.patch("core.config.load_config", return_value={"media": {}}),
            mock.patch("ui.ocio_tab.QMessageBox"),
            mock.patch.object(tab, "_start_scan") as scan,
        ):
            tab._select_movies_folder()
        self.assertEqual(tab.movies_folder_label.text(), before)
        scan.assert_not_called()

    def test_select_success_scans(self) -> None:
        import copy

        from core.config import WriteResult

        tab = self._make_ocio()
        fresh = {"media": {"movies_folder": "/tmp/ficticio-nuevo"}}
        res = WriteResult(
            state="REPLACED_VERIFIED",
            verified=True,
            durability_confirmed=True,
            needs_verify=False,
            warning=None,
        )
        with (
            mock.patch(
                "PySide6.QtWidgets.QFileDialog.getExistingDirectory",
                return_value="/tmp/ficticio-nuevo",
            ),
            mock.patch(
                "ui.ocio_tab.update_media_preferences",
                return_value=(copy.deepcopy(fresh), res),
            ),
            mock.patch.object(tab, "_start_scan") as scan,
        ):
            tab._select_movies_folder()
        self.assertIn("ficticio-nuevo", tab.movies_folder_label.text())
        scan.assert_called_once_with()


class OcioRealignRealDiskTests(unittest.TestCase):
    """M-1a/M-1b con disco real temporal: identidad + contenido."""

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def _make_wired_trio(self, initial: dict):
        """Trío window/ocio/tasks sin QWidget: evita fugas Qt en suite única.

        Usa SimpleNamespace + método desvinculado de OcioTab para no crear
        top-level widgets que contaminen los tests multimedia posteriores.
        """
        import types

        from ui.main_window import MainWindow
        from ui.ocio_tab import OcioTab

        window = types.SimpleNamespace(config=initial)
        window.ocio_tab = None
        window.tasks_tab = types.SimpleNamespace(config=initial)

        def _realign(fresh):
            MainWindow._realign_config_refs(window, fresh)

        tab = types.SimpleNamespace(config=initial, _on_config_fresh=_realign)
        tab._save_media_config = OcioTab._save_media_config.__get__(tab)
        tab._notify_config_fresh = OcioTab._notify_config_fresh.__get__(tab)
        window.ocio_tab = tab
        return window, tab

    def test_success_realigns_all_refs_with_content(self) -> None:
        import json

        import core.config as C

        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "config.json"
            cfg.write_text(
                json.dumps({"media": {"movies_folder": "OLD", "series_folder": "S"}}),
                encoding="utf-8",
            )
            initial = {"media": {"movies_folder": "OLD", "series_folder": "S"}}
            window, tab = self._make_wired_trio(initial)
            with (
                mock.patch.object(C, "CONFIG_FILE", cfg),
                mock.patch("ui.ocio_tab.QMessageBox") as message_box,
            ):
                ok = tab._save_media_config("movies_folder", "NUEVA-REAL")
            self.assertTrue(
                ok, msg=f"aviso al usuario: {message_box.warning.call_args!r}")
            on_disk = json.loads(cfg.read_text(encoding="utf-8"))
            self.assertEqual(on_disk["media"]["movies_folder"], "NUEVA-REAL")
            # Identidad: las tres refs son el mismo objeto, con contenido.
            self.assertIs(window.config, tab.config)
            self.assertIs(window.tasks_tab.config, window.config)
            self.assertEqual(window.config["media"]["movies_folder"], "NUEVA-REAL")

    def test_failure_realigns_all_refs_to_persisted(self) -> None:
        import json

        from core.config_lock import ConfigWriteError

        persisted = {"media": {"movies_folder": "PERSISTIDA"}}
        initial = {"media": {"movies_folder": "STALE"}}
        window, tab = self._make_wired_trio(initial)
        with (
            mock.patch(
                "ui.ocio_tab.update_media_preferences",
                side_effect=ConfigWriteError("fallo ficticio"),
            ),
            mock.patch("core.config.load_config", return_value=persisted),
            mock.patch("ui.ocio_tab.QMessageBox"),
        ):
            ok = tab._save_media_config("movies_folder", "NUEVA")
        self.assertFalse(ok)
        self.assertIs(tab.config, persisted)
        self.assertIs(window.config, persisted)
        self.assertIs(window.tasks_tab.config, persisted)

    def test_generic_key_nonempty_media_writes_to_disk(self) -> None:
        """M-1b: con media no vacío, la clave genérica cambia en disco."""
        import json

        import core.config as C

        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "config.json"
            cfg.write_text(
                json.dumps(
                    {"media": {"movies_folder": "A", "other": 1}, "x": 1}
                ),
                encoding="utf-8",
            )
            window, tab = self._make_wired_trio(
                {"media": {"movies_folder": "A", "other": 1}, "x": 1}
            )
            with (
                mock.patch.object(C, "CONFIG_FILE", cfg),
                mock.patch("ui.ocio_tab.QMessageBox") as message_box,
            ):
                ok = tab._save_media_config("custom_key", "custom-val")
            self.assertTrue(
                ok, msg=f"aviso al usuario: {message_box.warning.call_args!r}")
            on_disk = json.loads(cfg.read_text(encoding="utf-8"))
            self.assertEqual(on_disk["media"]["custom_key"], "custom-val")
            self.assertEqual(on_disk["media"]["movies_folder"], "A")
            self.assertIs(window.config, tab.config)


class TrayRestoreMemoryFallbackTests(unittest.TestCase):
    def test_load_failure_falls_back_to_memory(self) -> None:
        """Sin Qt: stub de acción; la memoria vigente manda si falla disco."""
        import types

        from ui import tray as tray_mod

        class _StubAction:
            def __init__(self) -> None:
                self._checked = False

            def setChecked(self, value) -> None:  # noqa: ANN001, ANN202
                self._checked = bool(value)

            def isChecked(self):  # noqa: ANN202
                return self._checked

        window = types.SimpleNamespace(
            config={"close_to_tray": True},
            ocio_tab=types.SimpleNamespace(config=None),
            tasks_tab=types.SimpleNamespace(config=None),
        )
        window.ocio_tab.config = window.config
        window.tasks_tab.config = window.config
        instance = tray_mod.DevHubTray.__new__(tray_mod.DevHubTray)
        instance.window = window
        instance.close_to_tray_action = _StubAction()
        instance.close_to_tray_action.setChecked(False)
        before = window.config
        with mock.patch(
            "core.config.load_config", side_effect=OSError("fallo ficticio")
        ):
            restored = tray_mod.DevHubTray._restore_persisted_config(
                instance, "close_to_tray", False
            )
        # Memoria vigente (True), no el fallback (False).
        self.assertTrue(restored)
        self.assertTrue(instance.close_to_tray_action.isChecked())
        self.assertIs(window.config, before)


if __name__ == "__main__":
    unittest.main()
