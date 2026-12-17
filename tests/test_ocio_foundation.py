"""Tests Fase 1 fundación: topbar global, stack con Historial, vacíos, toast.

Datos sintéticos, Qt offscreen. No toca la biblioteca real.
"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.insert(0, str(PROJECT_ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _app():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


class TopBarFoundationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = _app()

    def test_sections_include_history_and_global_search(self) -> None:
        from ui.ocio_topbar import OcioTopBar

        bar = OcioTopBar()
        try:
            bar.show()
            self._app.processEvents()
            self.assertIn("history", OcioTopBar.SECTIONS)
            self.assertIn("history", OcioTopBar.BUTTON_SECTIONS)
            # Buscador global: siempre visible, no atado a una sección.
            self.assertFalse(bar.search_edit.isHidden())
            bar.set_section("movies")
            self.assertFalse(bar.search_edit.isHidden())
            self.assertEqual(bar.search_text(), "")
            bar.set_section("history")
            self.assertEqual(bar.current_section(), "history")
            # Compat: "search" sigue aceptado como modo interno.
            bar.set_section("search")
            self.assertEqual(bar.current_section(), "search")
        finally:
            bar.deleteLater()
            self._app.processEvents()

    def test_history_button_emits_signal(self) -> None:
        from ui.ocio_topbar import OcioTopBar

        bar = OcioTopBar()
        try:
            seen = []
            bar.history_requested.connect(lambda: seen.append(True))
            bar._buttons["history"].click()
            self._app.processEvents()
            self.assertTrue(seen)
        finally:
            bar.deleteLater()
            self._app.processEvents()


class StackFoundationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = _app()

    def test_stack_has_persistent_pages_including_drilldowns(self) -> None:
        from ui.ocio_home import OcioStack

        stack = OcioStack(image_service=None)
        try:
            self.assertEqual(stack.count(), 9)
            self.assertEqual(
                (stack.HOME, stack.MOVIES, stack.SERIES, stack.MUSIC,
                 stack.HISTORY, stack.SEARCH, stack.STATS),
                (0, 1, 2, 3, 4, 5, 6),
            )
            self.assertEqual((stack.NOVEDADES, stack.DOWNLOADS), (7, 8))
            stack.show_history()
            self.assertEqual(stack.currentIndex(), stack.HISTORY)
            stack.show_movies()
            self.assertEqual(stack.currentIndex(), stack.MOVIES)
            stack.show_novedades()
            self.assertEqual(stack.currentIndex(), stack.NOVEDADES)
            stack.show_downloads()
            self.assertEqual(stack.currentIndex(), stack.DOWNLOADS)
        finally:
            stack.deleteLater()
            self._app.processEvents()

    def test_grid_empty_state_with_cta(self) -> None:
        from ui.ocio_home import OcioStack

        stack = OcioStack(image_service=None)
        try:
            stack.show()
            self._app.processEvents()
            page = stack.movies_page
            page.set_model([])
            self.assertFalse(page.empty_state.isHidden())
            self.assertTrue(page.grid.isHidden())
            self.assertEqual(page.count_label.text(), "No hay películas en la biblioteca.")
            page.set_model([{"item_id": "a", "title": "A"}])
            self.assertTrue(page.empty_state.isHidden())
            self.assertFalse(page.grid.isHidden())
        finally:
            stack.deleteLater()
            self._app.processEvents()

    def test_history_page_sync(self) -> None:
        from ui.ocio_home import OcioStack

        stack = OcioStack(image_service=None)
        try:
            self.assertTrue(hasattr(stack.history_page, "set_items"))
            stack.history_page.set_items([])
            self._app.processEvents()
        finally:
            stack.deleteLater()
            self._app.processEvents()


class EmptyStateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = _app()

    def test_empty_state_actions(self) -> None:
        from ui.ocio_empty import OcioEmptyState

        w = OcioEmptyState(
            title="Vacío",
            subtitle="Nada por aquí",
            primary_text="Hacer algo",
        )
        try:
            w.show()
            self._app.processEvents()
            seen = []
            w.primary_clicked.connect(lambda: seen.append(True))
            self.assertFalse(w.primary_button.isHidden())
            self.assertTrue(w.secondary_button.isHidden())
            w.primary_button.click()
            self.assertTrue(seen)
        finally:
            w.deleteLater()
            self._app.processEvents()


if __name__ == "__main__":
    unittest.main()
