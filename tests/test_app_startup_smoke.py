"""Smoke de arranque (Fase 3-P1): MainWindow real offscreen, 4 pestañas.

Construye la ventana principal completa con dependencias pesadas
neutralizadas (monitor/tareas sin arrancar, startup de bóveda
silenciado, bóveda sintética temporal), verifica las 4 secciones,
conmuta entre ellas, comprueba atajos registrados y apaga limpio dos
veces (shutdown idempotente). Corre en la suite rápida.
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

FAKE_PASSWORD = "smoke-arranque-ficticia-xyz"


class AppStartupSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def _pump(self) -> None:
        self._app.processEvents()
        self._app.processEvents()

    def test_main_window_builds_four_tabs_and_shuts_down_clean(self) -> None:
        from core.vault_manager import VaultManager
        from ui import vault_tab as vault_mod
        from ui.main_window import MainWindow

        with tempfile.TemporaryDirectory() as tmp:
            vault = VaultManager(str(Path(tmp) / "vault.enc"))
            vault.create(FAKE_PASSWORD)
            config = {
                "close_to_tray": False,
                "window": {},
                "media": {
                    "movies_folder": str(Path(tmp) / "pelis"),
                    "series_folder": "",
                    "scan_on_startup": False,
                },
            }
            with mock.patch.object(vault_mod.VaultTab, "_startup",
                                   lambda self: None), \
                 mock.patch("ui.main_window.MonitorThread.start",
                            lambda self: None), \
                 mock.patch("ui.tasks_tab.TasksTab.start", lambda self: None):
                window = MainWindow(config=config, vault=vault)
                try:
                    self.assertEqual(window.tabs.count(), 4)
                    titles = [
                        window.tabs.tabText(i) for i in range(window.tabs.count())]
                    self.assertEqual(
                        titles, ["Dashboard", "Actividad", "Bóveda", "Ocio"])
                    # Conmutar por las 4 secciones sin tocar red ni disco
                    # real (carpetas temporales, escaneo desactivado).
                    for index in range(window.tabs.count()):
                        window.tabs.setCurrentIndex(index)
                        self._pump()
                        self.assertEqual(window.tabs.currentIndex(), index)
                    # Atajos de navegación registrados (Ctrl+1..4 / F1).
                    from PySide6.QtGui import QShortcut

                    self.assertGreaterEqual(
                        len(window.findChildren(QShortcut)), 4)
                    window.show()
                    self._pump()
                    self.assertTrue(window.isVisible())
                finally:
                    window.shutdown()
                    window.shutdown()  # idempotente
                    window.deleteLater()
                    self._pump()


if __name__ == "__main__":
    unittest.main()
