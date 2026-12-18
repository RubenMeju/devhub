"""La aplicación debe arrancar maximizada (salvo con --minimized/bandeja).

Datos sintéticos y configuración aislada en directorio temporal. Nunca toca
la configuración ni la bóveda reales.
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

FAKE_PASSWORD = "cerrado-ctest-startup-harness"


def _make_window():
    """MainWindow real con dependencias pesadas neutralizadas."""
    from ui.main_window import MainWindow
    from ui import vault_tab as vault_mod

    patches = [
        mock.patch.object(vault_mod.VaultTab, "_startup", lambda self: None),
        mock.patch("ui.main_window.MonitorThread.start", lambda self: None),
        mock.patch("ui.tasks_tab.TasksTab.start", lambda self: None),
    ]
    for p in patches:
        p.start()
    tmp = tempfile.mkdtemp(prefix="devhub-startup-")
    from core.vault_manager import VaultManager

    vault = VaultManager(str(Path(tmp) / "vault.enc"))
    vault.create(FAKE_PASSWORD)
    window = MainWindow(config={"close_to_tray": False, "window": {}}, vault=vault)
    return window, patches, tmp


class StartupMaximizedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def _teardown(self, window, patches, tmp) -> None:
        try:
            window.shutdown()
        except Exception:
            pass
        try:
            window.deleteLater()
        except Exception:
            pass
        self._app.processEvents()
        for p in patches:
            try:
                p.stop()
            except Exception:
                pass
        import shutil

        shutil.rmtree(tmp, ignore_errors=True)

    def test_start_maximized_shows_maximized_and_syncs_button(self) -> None:
        window, patches, tmp = _make_window()
        try:
            window.start_maximized()
            self._app.processEvents()
            self.assertTrue(window.isVisible())
            self.assertTrue(window.isMaximized())
            # El icono debe anunciar "restaurar", no "maximizar".
            self.assertEqual(window.title_bar.btn_max.text(), "\u2750")
        finally:
            self._teardown(window, patches, tmp)

    def test_restore_syncs_button_back(self) -> None:
        window, patches, tmp = _make_window()
        try:
            window.start_maximized()
            self._app.processEvents()
            window.title_bar._toggle_maximize()
            self._app.processEvents()
            self.assertFalse(window.isMaximized())
            self.assertEqual(window.title_bar.btn_max.text(), "\u25a1")
        finally:
            self._teardown(window, patches, tmp)

    def test_start_minimized_without_tray_falls_back_to_maximized(self) -> None:
        window, patches, tmp = _make_window()
        try:
            window._tray = None
            window.start_minimized()
            self._app.processEvents()
            self.assertTrue(window.isVisible())
            self.assertTrue(window.isMaximized())
        finally:
            self._teardown(window, patches, tmp)

    def test_main_uses_start_maximized_on_normal_startup(self) -> None:
        """El arranque normal de main.py no debe volver a un show() a secas."""
        source = (PROJECT_ROOT / "main.py").read_text(encoding="utf-8")
        self.assertIn("window.start_maximized()", source)


if __name__ == "__main__":
    unittest.main()
