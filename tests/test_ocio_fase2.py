"""Tests Fase 2: héroe único legible + tarjetas + filas.

Sin datos reales, Qt offscreen. Cubre: prioridad del héroe (local
primero), spotlight con sinopsis/progreso, fallback diseñado, tarjetas
con overlay/%/teclado y rails con ver-todo/flechas.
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


class PickHeroTests(unittest.TestCase):
    def test_local_in_progress_beats_novedades(self) -> None:
        import tempfile

        from PySide6.QtGui import QColor, QImage

        from core.row_model import pick_hero

        tmp = tempfile.NamedTemporaryFile(suffix=".jpg", delete=False)
        try:
            img = QImage(100, 150, QImage.Format.Format_RGB32)
            img.fill(QColor(120, 40, 40))
            img.save(tmp.name, "JPG", 85)
            local = {
                "id": "m1", "title": "Local", "kind": "movie",
                "poster": tmp.name, "progress_ms": 60000,
                "duration_ms": 3600000, "watched_at": "2026-01-01",
            }
            nov = {
                "id": "n1", "title": "Estreno", "external": True,
                "poster": None, "release_date": "2026-12-01",
            }
            self.assertEqual(pick_hero([local], [], [nov])["id"], "m1")
        finally:
            try:
                tmp.close()
            except OSError:
                pass
            try:
                os.unlink(tmp.name)
            except OSError:
                pass

    def test_novedades_only_without_local_hero(self) -> None:
        from core.row_model import pick_hero

        old = {"id": "n1", "title": "Viejo", "external": True,
               "release_date": "2026-01-01"}
        new = {"id": "n2", "title": "Nuevo", "external": True,
               "release_date": "2026-12-01"}
        hero = pick_hero([], [], [old, new])
        self.assertEqual(hero["id"], "n2")

    def test_none_without_anything(self) -> None:
        from core.row_model import pick_hero

        self.assertIsNone(pick_hero([], [], []))
        # Local sin imagen no vale: cae a novedades.
        noimg = {"id": "m1", "title": "Sin img", "kind": "movie", "poster": None}
        nov = {"id": "n1", "title": "E", "external": True, "release_date": "2026-01-01"}
        self.assertEqual(pick_hero([noimg], [], [nov])["id"], "n1")


class SpotlightTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = _app()

    def test_overview_truncated_and_progress_shown(self) -> None:
        from ui.ocio_home import OcioHomeView

        home = OcioHomeView(image_service=None)
        try:
            home.show()
            self._app.processEvents()
            item = {
                "id": "m1", "title": "Peli Larga", "kind": "movie",
                "poster": None, "overview": "x" * 300,
                "progress_ms": 1800000, "duration_ms": 3600000,
            }
            home.spotlight.set_candidate(item, "2024  ·  ★ 7.5")
            self.assertTrue(home.spotlight.overview_label.isVisible())
            self.assertLessEqual(len(home.spotlight.overview_label.text()), 220)
            self.assertTrue(home.spotlight.overview_label.text().endswith("…"))
            self.assertEqual(home.spotlight.btn_play.text(), "▶ Reanudar")
            self.assertTrue(home.spotlight.progress_bar.isVisible())
            self.assertIn("50%", home.spotlight.progress_label.text())
            self.assertIn("te quedan", home.spotlight.progress_label.text())
        finally:
            home.deleteLater()
            self._app.processEvents()

    def test_external_kicker_unified_and_no_play(self) -> None:
        from ui.ocio_home import OcioHomeView

        home = OcioHomeView(image_service=None)
        try:
            home.spotlight.set_candidate(
                {"id": "n1", "title": "Estreno", "external": True}, "Estreno 01/12/2026"
            )
            self.assertEqual(
                home.spotlight.kicker_label.text(), "ESTRENO DE CINE · TMDB"
            )
            self.assertTrue(home.spotlight.btn_play.isHidden())
            self.assertTrue(home.spotlight.progress_bar.isHidden())
        finally:
            home.deleteLater()
            self._app.processEvents()

    def test_empty_candidate_hides_card_and_actions(self) -> None:
        from ui.ocio_home import OcioHomeView

        home = OcioHomeView(image_service=None)
        try:
            home.show()
            home.set_hero(None)
            self._app.processEvents()
            self.assertTrue(home.spotlight.isHidden())
            self.assertEqual(home.spotlight.title_label.text(), "")
            self.assertTrue(home.spotlight.btn_play.isHidden())
            self.assertTrue(home.spotlight.btn_info.isHidden())
        finally:
            home.deleteLater()
            self._app.processEvents()

    def test_home_uses_black_background_without_full_art(self) -> None:
        from ui.ocio_home import OcioHomeView
        from ui.theme import OCIO_BG

        home = OcioHomeView(image_service=None)
        try:
            home.show()
            self._app.processEvents()
            home.set_hero(
                {"id": "m1", "title": "Zeta", "kind": "movie", "poster": None}, ""
            )
            self._app.processEvents()
            self.assertEqual(OCIO_BG, "#000000")
            self.assertFalse(hasattr(home, "_bg_art"))
            self.assertFalse(hasattr(home, "_paint_hero_fallback"))
            self.assertFalse(home.hero.isHidden())
            self.assertEqual(home.hero.art_label.width(), 120)
            self.assertEqual(home.hero.art_label.height(), 180)
            # La miniatura sin póster sigue teniendo un fallback visible.
            pm = home.hero.art_label.pixmap()
            self.assertIsNotNone(pm)
            self.assertFalse(pm.isNull())
        finally:
            home.deleteLater()
            self._app.processEvents()


class MediaCardFase2Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = _app()

    def test_tooltip_progress_and_keyboard(self) -> None:
        from PySide6.QtCore import Qt
        from ui.media_card import MediaCard

        card = MediaCard("a", "Título largo de prueba", "movie", None)
        try:
            # Recién creada: overlay oculto.
            self.assertTrue(card.play_overlay.isHidden())
            card.show()
            self._app.processEvents()
            # Al mostrarse recibe el foco (StrongFocus): el overlay
            # de foco aparece, igual que con hover.
            self.assertFalse(card.play_overlay.isHidden())
            card.clearFocus()
            self._app.processEvents()
            self.assertEqual(card.toolTip(), "Título largo de prueba")
            self.assertIn("Título largo", card.accessibleName())
            self.assertEqual(card.focusPolicy(), Qt.FocusPolicy.StrongFocus)
            # Progreso con porcentaje visible.
            card.set_progress(40)
            self.assertFalse(card._progress_row.isHidden())
            self.assertEqual(card._progress_pct.text(), "40%")
            card.set_progress(None)
            self.assertTrue(card._progress_row.isHidden())
            # Overlay: existe y sin robar clics; se oculta al perder
            # foco/hover (simula salida del ratón sin foco).
            from PySide6.QtCore import QEvent

            card.clearFocus()
            card.leaveEvent(QEvent(QEvent.Type.Leave))
            self._app.processEvents()
            self.assertTrue(card.play_overlay.isHidden())
            self.assertTrue(
                card.play_overlay.testAttribute(
                    Qt.WidgetAttribute.WA_TransparentForMouseEvents
                )
            )
            # Teclado: Enter = clic, Ctrl+Enter = doble clic.
            seen: list[str] = []
            card.clicked.connect(lambda _id: seen.append(f"c:{_id}"))
            card.double_clicked.connect(lambda _id: seen.append(f"d:{_id}"))
            from PySide6.QtGui import QKeyEvent

            card.keyPressEvent(QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier))
            card.keyPressEvent(QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier))
            self.assertEqual(seen, ["c:a", "d:a"])
        finally:
            card.deleteLater()
            self._app.processEvents()

    def test_placeholder_uses_instance_size(self) -> None:
        from ui.media_card import MediaCard

        card = MediaCard("b", "T", "movie", None, card_width=160)
        try:
            pm = card._poster_pixmap
            self.assertIsNotNone(pm)
            self.assertEqual(pm.width(), 160)
            self.assertEqual(pm.height(), 240)
        finally:
            card.deleteLater()
            self._app.processEvents()


class RailFase2Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = _app()

    def _items(self, n: int) -> list[dict]:
        return [{"id": f"v{i:04d}", "title": f"Item {i}", "kind": "movie",
                 "poster": None} for i in range(n)]

    def test_see_all_and_arrows(self) -> None:
        from ui.rail_widget import RailWidget

        rail = RailWidget(title="Películas", image_service=None)
        try:
            rail.show()
            self._app.processEvents()
            rail.set_row_id("movies")
            rail.set_count(3)
            self.assertFalse(rail.count_label.isHidden())
            self.assertEqual(rail.count_label.text(), "3")
            rail.set_see_all(True)
            self.assertFalse(rail.btn_more.isHidden())
            seen: list[str] = []
            rail.more_requested.connect(lambda rid: seen.append(rid))
            rail.btn_more.click()
            self.assertEqual(seen, ["movies"])
            # Sin elementos: flechas deshabilitadas.
            rail.set_model([])
            self._app.processEvents()
            self.assertFalse(rail.btn_left.isEnabled())
            self.assertFalse(rail.btn_right.isEnabled())
        finally:
            rail.deleteLater()
            self._app.processEvents()


if __name__ == "__main__":
    unittest.main()
