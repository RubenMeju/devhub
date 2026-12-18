"""Rediseño de Ajustes: opciones a la izquierda, contenido a la derecha.

Qt offscreen. Comprueba ``SettingsNav`` (API compatible con QTabWidget),
la integración en ``SettingsDialog`` y los estilos del tema. Datos
sintéticos; nunca toca configuración, bóveda ni red reales.
"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class SettingsNavWidgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def _make_nav(self):
        from PySide6.QtWidgets import QLabel

        from ui.settings_nav import SettingsNav

        nav = SettingsNav()
        pages = [QLabel(f"página {i}") for i in range(4)]
        for page, label in zip(
            pages, ("Biblioteca", "Reproducción", "General", "Apariencia")
        ):
            nav.addTab(page, label)
        nav.resize(900, 620)
        nav.show()
        self._app.processEvents()
        self.addCleanup(nav.deleteLater)
        return nav, pages

    def test_options_left_and_content_right(self) -> None:
        nav, _pages = self._make_nav()
        self.assertEqual(nav.count(), 4)
        sidebar_right = nav.sidebar.geometry().right()
        stack_left = nav.stack.geometry().left()
        self.assertLess(sidebar_right, stack_left)
        self.assertGreater(nav.stack.width(), nav.sidebar.width())
        for button in nav._buttons:
            self.assertTrue(nav.sidebar.isAncestorOf(button))

    def test_click_switches_page_and_active(self) -> None:
        nav, pages = self._make_nav()
        seen: list[int] = []
        nav.currentChanged.connect(seen.append)
        self.assertEqual(nav.currentIndex(), 0)
        self.assertIs(nav.currentWidget(), pages[0])
        nav._buttons[2].click()
        self._app.processEvents()
        self.assertEqual(nav.currentIndex(), 2)
        self.assertIs(nav.currentWidget(), pages[2])
        self.assertEqual(seen, [2])
        states = [b.property("active") for b in nav._buttons]
        self.assertEqual(states, ["false", "false", "true", "false"])
        nav.setCurrentWidget(pages[1])
        self.assertIs(nav.currentWidget(), pages[1])
        self.assertEqual(
            [b.property("active") for b in nav._buttons],
            ["false", "true", "false", "false"],
        )

    def test_labels_tooltips_and_accessible_names(self) -> None:
        nav, _pages = self._make_nav()
        self.assertEqual(
            [nav.tabText(i) for i in range(nav.count())],
            ["Biblioteca", "Reproducción", "General", "Apariencia"],
        )
        nav.setTabText(1, "Reproducción (nuevo)")
        self.assertEqual(nav._buttons[1].text(), "Reproducción (nuevo)")
        self.assertEqual(nav.tabText(1), "Reproducción (nuevo)")
        self.assertIn("Reproducción (nuevo)", nav._buttons[1].accessibleName())
        nav.setTabToolTip(1, "Preferencias del reproductor")
        self.assertEqual(
            nav._buttons[1].toolTip(), "Preferencias del reproductor"
        )
        self.assertEqual(nav.tabToolTip(1), "Preferencias del reproductor")
        self.assertEqual(nav.tabText(99), "")
        nav.setTabText(99, "x")  # índice inválido: no rompe

    def test_icons_loaded_when_svg_available(self) -> None:
        from ui.icons import has_svg_support

        if not has_svg_support():
            self.skipTest("QtSvg no disponible")
        nav, _pages = self._make_nav()
        for button in nav._buttons:
            self.assertFalse(button.icon().isNull())


class SettingsDialogSidebarTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def _dialog(self):
        from ui.settings_dialog import SettingsDialog

        dlg = SettingsDialog(config={})
        self.addCleanup(dlg.deleteLater)
        return dlg

    def test_dialog_uses_vertical_navigation(self) -> None:
        from ui.settings_nav import SettingsNav

        dlg = self._dialog()
        dlg.show()
        self._app.processEvents()
        self.assertIsInstance(dlg.tabs, SettingsNav)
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
        self.assertEqual(
            [b.text() for b in dlg.tabs._buttons], labels
        )
        self.assertLess(
            dlg.tabs.sidebar.geometry().right(),
            dlg.tabs.stack.geometry().left(),
        )
        self.assertIs(dlg.tabs.currentWidget(), dlg._media_tab)

    def test_sidebar_click_selects_page(self) -> None:
        dlg = self._dialog()
        dlg.tabs._buttons[5].click()
        self._app.processEvents()
        self.assertEqual(dlg.tabs.currentIndex(), 5)
        self.assertIs(dlg.tabs.currentWidget(), dlg._panel_tab)
        dlg.tabs._buttons[7].click()
        self._app.processEvents()
        self.assertIs(dlg.tabs.currentWidget(), dlg._updates_tab)
        self.assertTrue(dlg.show_tab("Bóveda"))
        self.assertIs(dlg.tabs.currentWidget(), dlg._vault_tab)

    def test_show_tab_updates_selects_updates_page(self) -> None:
        dlg = self._dialog()
        self.assertTrue(dlg.show_tab("Actualizaciones"))
        self._app.processEvents()
        self.assertIs(dlg.tabs.currentWidget(), dlg._updates_tab)

    def test_theme_has_settings_sidebar_styles(self) -> None:
        from ui.theme import APP_QSS, COMPACT_QSS, HIGH_CONTRAST_QSS

        for extra in (APP_QSS, HIGH_CONTRAST_QSS):
            self.assertIn("QFrame#settingsSidebar", extra)
            self.assertIn(
                'QPushButton#settingsNavButton[active="true"]', extra
            )
        self.assertIn("QStackedWidget#settingsContent", APP_QSS)
        self.assertIn("QPushButton#settingsNavButton", COMPACT_QSS)


if __name__ == "__main__":
    unittest.main()
