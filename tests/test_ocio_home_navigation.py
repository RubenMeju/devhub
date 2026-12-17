"""Navegación de Inicio de Ocio: fondo negro, chips, páginas y topbar.

Datos sintéticos, Qt offscreen. Sin biblioteca ni configuración reales.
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


def _app():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def _pump(rounds: int = 10) -> None:
    app = _app()
    for _ in range(rounds):
        app.processEvents()


def _rows():
    from core.row_model import Row

    return [
        Row("continue", "Continuar viendo", [
            {"id": "c1", "title": "Peli en curso", "kind": "movie"},
        ]),
        Row("novedades", "Novedades · Estrenos de cine", [
            {"id": "n1", "title": "Estreno", "kind": "movie", "external": True},
        ]),
        Row("downloads", "Descargadas", [
            {"id": "d1", "title": "Descarga", "kind": "movie"},
        ]),
        Row("movies", "Películas", [
            {"id": "m1", "title": "Peli 1", "kind": "movie"},
            {"id": "m2", "title": "Peli 2", "kind": "movie"},
        ]),
        Row("series", "Series", [
            {"id": "s1", "title": "Serie 1", "kind": "series"},
        ]),
    ]


class HomeCategoryNavigationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = _app()

    def _home(self):
        from ui.ocio_home import OcioHomeView

        home = OcioHomeView(image_service=None)
        home.resize(1100, 700)
        home.show()
        self.addCleanup(home.deleteLater)
        return home

    def test_chips_show_only_nonempty_categories_with_counts(self) -> None:
        home = self._home()
        home.set_rows(_rows())
        _pump()
        buttons = home.categories._buttons
        for rid in ("continue", "novedades", "downloads", "movies", "series"):
            self.assertFalse(buttons[rid].isHidden(), rid)
        self.assertIn("Películas · 2", buttons["movies"].text())
        self.assertIn("6", buttons["all"].text())
        self.assertEqual(home.current_category(), "all")
        self.assertTrue(buttons["all"].isVisible() or not buttons["all"].isHidden())

    def test_selecting_chip_filters_rows_and_keeps_widgets(self) -> None:
        home = self._home()
        home.set_rows(_rows())
        _pump()
        rails_before = dict(home._rails)
        seen: list[str] = []
        home.category_changed.connect(seen.append)
        home.categories._buttons["movies"].click()
        _pump()
        self.assertEqual(home.current_category(), "movies")
        self.assertEqual(seen, ["movies"])
        for rid, rail in rails_before.items():
            self.assertIs(home._rails[rid], rail)
            self.assertEqual(rail.isHidden(), rid != "movies")
        home.categories._buttons["all"].click()
        _pump()
        self.assertEqual(home.current_category(), "all")
        for rail in rails_before.values():
            self.assertFalse(rail.isHidden())

    def test_hero_only_visible_in_all_category(self) -> None:
        home = self._home()
        home.set_rows(_rows())
        home.set_hero({"id": "h1", "title": "Destacado", "kind": "movie"}, "")
        _pump()
        self.assertFalse(home.hero.isHidden())
        home.categories._buttons["series"].click()
        _pump()
        self.assertTrue(home.hero.isHidden())
        home.categories._buttons["all"].click()
        _pump()
        self.assertFalse(home.hero.isHidden())

    def test_category_falls_back_when_row_disappears(self) -> None:
        home = self._home()
        home.set_rows(_rows())
        home.categories._buttons["movies"].click()
        _pump()
        self.assertEqual(home.current_category(), "movies")
        rows = [r for r in _rows() if r.row_id != "movies"]
        home.set_rows(rows)
        _pump()
        self.assertEqual(home.current_category(), "all")
        self.assertTrue(home.categories._buttons["movies"].isHidden())

    def test_all_rows_have_see_all_and_continue_label(self) -> None:
        home = self._home()
        home.set_rows(_rows())
        _pump()
        self.assertTrue(home._rails["movies"].btn_more.isVisibleTo(home._rails["movies"]))
        self.assertEqual(home._rails["continue"].btn_more.text(), "Ver historial ›")
        self.assertEqual(home._rails["novedades"].btn_more.text(), "Ver todo ›")
        self.assertFalse(home._rails["downloads"].btn_more.isHidden())
        self.assertFalse(home._rails["series"].btn_more.isHidden())

    def test_category_selection_survives_search_page_roundtrip(self) -> None:
        from ui.ocio_home import OcioStack

        stack = OcioStack(image_service=None)
        self.addCleanup(stack.deleteLater)
        stack.show()
        stack.home.set_rows(_rows())
        stack.home.categories._buttons["downloads"].click()
        _pump()
        stack.show_search()
        stack.show_home()
        _pump()
        self.assertEqual(stack.home.current_category(), "downloads")

    def test_chip_keyboard_moves_focus_between_visible_categories(self) -> None:
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest

        home = self._home()
        home.set_rows(_rows())
        _pump()
        first = home.categories._buttons["continue"]
        first.setFocus()
        _pump()
        QTest.keyClick(first, Qt.Key.Key_Right)
        _pump()
        focused = self._app.focusWidget()
        self.assertIsNotNone(focused)
        self.assertEqual(getattr(focused, "category", None), "novedades")


class HomeLayoutAndTopBarTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = _app()

    def test_home_uses_black_background_and_compact_card(self) -> None:
        from ui.ocio_home import OcioHomeView
        from ui.theme import OCIO_BG

        home = OcioHomeView(image_service=None)
        self.addCleanup(home.deleteLater)
        self.assertEqual(OCIO_BG, "#000000")
        self.assertFalse(hasattr(home, "_bg_art"))
        self.assertFalse(hasattr(home, "_paint_hero_fallback"))
        self.assertEqual(home.objectName(), "ocioHomeView")
        self.assertEqual(home.hero.objectName(), "ocioFeaturedCard")
        self.assertEqual(
            (home.hero.art_label.width(), home.hero.art_label.height()),
            (120, 180),
        )
        self.assertTrue(home.hero.isHidden())

    def test_topbar_groups_media_and_library_navigation(self) -> None:
        from PySide6.QtWidgets import QFrame
        from ui.ocio_topbar import OcioTopBar

        bar = OcioTopBar()
        self.addCleanup(bar.deleteLater)
        self.assertEqual(
            bar._buttons["home"].property("navGroup"), "media"
        )
        self.assertEqual(
            bar._buttons["stats"].property("navGroup"), "library"
        )
        self.assertEqual(bar._buttons["history"].property("navGroup"), "library")
        separators = bar.findChildren(QFrame, "topBarSeparator")
        self.assertEqual(len(separators), 1)
        self.assertFalse(bar.search_edit.isHidden())


    def test_rail_nav_buttons_are_labeled_and_visible(self) -> None:
        from ui.rail_widget import RailWidget

        rail = RailWidget(title="Películas", image_service=None)
        self.addCleanup(rail.deleteLater)
        rail.show()
        _pump()
        self.assertIn("Anterior", rail.btn_left.text())
        self.assertIn("Siguiente", rail.btn_right.text())
        self.assertGreaterEqual(rail.btn_left.minimumWidth(), 100)
        self.assertGreaterEqual(rail.btn_right.minimumWidth(), 100)
        self.assertGreaterEqual(rail.btn_left.height(), 30)
        self.assertGreaterEqual(rail.btn_right.height(), 30)
        self.assertEqual(
            rail.btn_left.accessibleName(),
            "Ver elementos anteriores de esta fila",
        )
        self.assertEqual(
            rail.btn_right.accessibleName(),
            "Ver elementos siguientes de esta fila",
        )
        self.assertIn("elementos", rail.btn_left.toolTip())
        self.assertIn("elementos", rail.btn_right.toolTip())
        margins = rail.layout().contentsMargins()
        self.assertGreaterEqual(margins.left(), 12)
        self.assertGreaterEqual(margins.top(), 10)
        self.assertEqual(rail.objectName(), "railWidget")

    def test_rail_more_maps_novedades_and_downloads_pages(self) -> None:
        from ui.ocio_tab import OcioTab

        class _Stack:
            current = ""
            def show_novedades(self):
                self.current = "novedades"
            def show_downloads(self):
                self.current = "downloads"

        class _Bar:
            section = ""
            def set_section(self, section):
                self.section = section

        tab = type("_Tab", (), {})()
        tab._home_stack = _Stack()
        tab._home_topbar = _Bar()
        OcioTab._on_rail_more(tab, "novedades")
        self.assertEqual(tab._home_stack.current, "novedades")
        self.assertEqual(tab._home_topbar.section, "home")
        OcioTab._on_rail_more(tab, "downloads")
        self.assertEqual(tab._home_stack.current, "downloads")

    def test_stack_pages_are_persistent_and_reachable(self) -> None:
        from ui.ocio_home import OcioStack

        stack = OcioStack(image_service=None)
        self.addCleanup(stack.deleteLater)
        stack.show()
        stack.novedades_page.set_model([
            {"id": "n1", "title": "Estreno", "external": True}
        ])
        stack.downloads_page.set_model([
            {"id": "d1", "title": "Descarga", "kind": "movie"}
        ])
        stack.show_novedades()
        self.assertEqual(stack.currentIndex(), stack.NOVEDADES)
        stack.show_downloads()
        self.assertEqual(stack.currentIndex(), stack.DOWNLOADS)
        self.assertEqual(stack.novedades_page.model_size(), 1)
        self.assertEqual(stack.downloads_page.model_size(), 1)


if __name__ == "__main__":
    unittest.main()
