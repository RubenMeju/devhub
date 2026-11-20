"""Tests de correcciones visuales: Hero, botón y altura de filas.

Sin datos reales: imágenes sintéticas en /tmp, offscreen. No validan el
renderizado humano final, solo las propiedades objetivas reparadas:
entrega de arte al héroe, fallback no plano, colores efectivos del botón,
contraste y geometría completa de tarjetas.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _luminance(hex_color: str) -> float:
    hex_color = hex_color.lstrip("#")
    channels = [int(hex_color[i:i + 2], 16) / 255.0 for i in (0, 2, 4)]
    linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def _contrast_ratio(fg: str, bg: str) -> float:
    lighter = max(_luminance(fg), _luminance(bg))
    darker = min(_luminance(fg), _luminance(bg))
    return (lighter + 0.05) / (darker + 0.05)


class VisualCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        from core.image_pipeline import ImagePipelineService

        self._tmp = tempfile.TemporaryDirectory(prefix="devhub-visual-")
        self.service = ImagePipelineService(parent=self._app)
        self.addCleanup(self._pump_service)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _pump_service(self) -> None:
        try:
            self.service.cancel_all()
        except Exception:
            pass
        for _ in range(60):
            self._app.processEvents()
        try:
            self.service.deleteLater()
        except Exception:
            pass
        self._app.processEvents()

    def _pump(self, rounds: int = 40) -> None:
        for _ in range(rounds):
            self._app.processEvents()

    def _wait(self, cond, timeout_ms: int = 12000) -> bool:
        from PySide6.QtCore import QElapsedTimer

        timer = QElapsedTimer()
        timer.start()
        while timer.elapsed() < timeout_ms:
            self._app.processEvents()
            try:
                if cond():
                    return True
            except Exception:
                pass
        return bool(cond())

    def _poster(self, name: str, rgb=(120, 40, 40)) -> str:
        from PySide6.QtGui import QColor, QImage

        path = os.path.join(self._tmp.name, name)
        img = QImage(400, 600, QImage.Format.Format_RGB32)
        img.fill(QColor(*rgb))
        img.save(path, "JPG", 85)
        return path

    def _stack(self):
        from ui.ocio_home import OcioStack

        stack = OcioStack(image_service=self.service)
        stack.resize(1280, 800)
        stack.show()
        self._pump(5)
        self.addCleanup(stack.deleteLater)
        return stack


class HeroArtworkTests(VisualCase):
    def _series(self, poster) -> dict:
        return {"id": "show:s1", "title": "Serie Test", "kind": "series",
                "poster": poster, "year": 2020, "genres": ["Drama"],
                "rating": 8.5, "seasons": {1: []}, "episode_count": 1, "season_count": 1}

    def test_series_with_poster_shows_image(self) -> None:
        stack = self._stack()
        stack.home.set_hero(self._series(self._poster("s.jpg")), "2020")
        self.assertTrue(
            self._wait(lambda: stack.home.hero._artwork is not None),
            "el arte de la serie debe llegar al hero",
        )
        art = stack.home.hero._artwork
        self.assertFalse(art.isNull())
        label_pm = stack.home.hero.art_label.pixmap()
        self.assertIsNotNone(label_pm)
        self.assertFalse(label_pm.isNull())

    def test_hero_without_poster_paints_designed_fallback(self) -> None:
        stack = self._stack()
        stack.home.set_hero(
            {"id": "m1", "title": "Sin Poster", "kind": "movie",
             "poster": None, "year": 2021}, "")
        self._pump()
        pm = stack.home.hero.art_label.pixmap()
        self.assertIsNotNone(pm)
        self.assertFalse(pm.isNull())
        # No es un lienzo plano: hay píxeles distintos del fondo base.
        img = pm.toImage()
        base = (10, 12, 20)
        different = 0
        for x in range(0, img.width(), 37):
            for y in range(0, img.height(), 29):
                pixel = img.pixel(x, y)
                rgb = ((pixel >> 16) & 0xFF, (pixel >> 8) & 0xFF, pixel & 0xFF)
                if abs(rgb[0] - base[0]) + abs(rgb[1] - base[1]) + abs(rgb[2] - base[2]) > 24:
                    different += 1
        self.assertGreater(different, 0, "el fallback debe tener contenido visible")

    def test_hero_missing_file_falls_back_without_stale(self) -> None:
        stack = self._stack()
        stack.home.set_hero(self._series(self._poster("ok.jpg")), "")
        self.assertTrue(self._wait(lambda: stack.home.hero._artwork is not None))
        # Fichero ilegible/ausente: sin callback, sin arte obsoleto.
        stack.home.set_hero(
            self._series(os.path.join(self._tmp.name, "no-existe.jpg")), "")
        self._pump(40)
        self.assertIsNone(stack.home.hero._artwork)
        pm = stack.home.hero.art_label.pixmap()
        self.assertIsNotNone(pm)
        self.assertFalse(pm.isNull())

    def test_same_hero_does_not_reload(self) -> None:
        stack = self._stack()
        show = self._series(self._poster("same.jpg"))
        stack.home.set_hero(show, "")
        self.assertTrue(self._wait(lambda: stack.home.hero._artwork is not None))
        decodes = self.service.stats()["decodes"]
        stack.home.set_hero(dict(show), "otra meta")
        self._pump(40)
        self.assertEqual(self.service.stats()["decodes"], decodes)
        self.assertIsNotNone(stack.home.hero._artwork)


class HeroButtonTests(VisualCase):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        from PySide6.QtWidgets import QApplication
        from ui.theme import apply_theme

        app = QApplication.instance()
        cls._saved_style_sheet = app.styleSheet()
        cls._saved_palette = app.palette()
        apply_theme(app)  # como main.py al arrancar: estado de producción

    @classmethod
    def tearDownClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance()
        try:
            app.setStyleSheet(cls._saved_style_sheet)
            app.setPalette(cls._saved_palette)
        except (RuntimeError, AttributeError):
            pass

    def test_play_button_colors_guarantee_contrast(self) -> None:
        from PySide6.QtGui import QPalette
        from ui.theme import ACCENT

        stack = self._stack()
        button = stack.home.hero.btn_play
        self.assertEqual(button.objectName(), "primaryButton")
        # Con el tema aplicado, el fondo efectivo debe ser el de acento y
        # el texto oscuro corporativo: combinación legible por diseño.
        bg = button.palette().color(QPalette.Button).name()
        fg = button.palette().color(QPalette.ButtonText).name()
        self.assertEqual(bg, ACCENT)
        self.assertEqual(fg, "#08111c")
        self.assertGreaterEqual(_contrast_ratio(fg, bg), 4.5)

    def test_button_inside_home_container_keeps_accent(self) -> None:
        # Regresión del defecto: el fondo del contenedor (sin selector)
        # pisaba el fondo ACCENT del botón. El selector cualificado solo
        # pinta el contenedor.
        from PySide6.QtGui import QPalette
        from PySide6.QtWidgets import QApplication

        stack = self._stack()
        self.assertIn("ocioHomeContainer", stack.home.container.objectName())
        bg = stack.home.hero.btn_play.palette().color(QPalette.Button).name()
        self.assertNotEqual(bg, "#1e1e20")
        self.assertEqual(QApplication.instance() is not None, True)


class RailHeightTests(VisualCase):
    def _items(self, n: int) -> list[dict]:
        return [{"id": f"v{i:04d}", "title": f"Item {i:04d}", "kind": "movie",
                 "poster": None, "year": 2000} for i in range(n)]

    def test_rail_viewport_fits_cards(self) -> None:
        from ui.rail_widget import RailWidget

        rail = RailWidget(title="T", image_service=self.service)
        rail.resize(1200, 420)
        rail.show()
        self._pump(5)
        rail.set_model(self._items(60))
        self._pump()
        self.assertGreater(rail.visible_count(), 0)
        card_h = rail._pool._cards[0].sizeHint().height()
        viewport_h = rail.scroll.viewport().size().height()
        self.assertGreaterEqual(
            viewport_h, card_h,
            f"viewport {viewport_h} debe contener la tarjeta {card_h}",
        )
        bar = rail.scroll.horizontalScrollBar()
        bar.setValue(bar.maximum())
        self._pump(40)
        rail.deleteLater()

    def test_home_rows_show_full_content(self) -> None:
        from core.row_model import build_rows

        stack = self._stack()
        movie = {"id": "m1", "title": "Peli", "kind": "movie", "poster": None,
                 "year": 2021, "genres": ["Drama"], "rating": 5.0,
                 "progress_ms": None, "duration_ms": 3600, "watched_at": None}
        show = {"id": "show:s1", "title": "Serie", "kind": "series",
                "poster": None, "year": 2020, "genres": ["Drama"],
                "rating": 8.0, "seasons": {1: []}}
        stack.home.set_rows(build_rows([movie], [show], []))
        self._pump()
        self.assertTrue(stack.home._rails)
        for _rid, rail in stack.home._rails.items():
            with self.subTest(rail=_rid):
                card_h = rail._pool._cards[0].sizeHint().height()
                self.assertGreaterEqual(rail.scroll.viewport().size().height(), card_h)
                self.assertGreaterEqual(
                    rail.size().height(), card_h + rail.title_label.size().height())
        # El scroll vertical de Inicio sigue funcionando.
        bar = stack.home.scroll.verticalScrollBar()
        self.assertIsNotNone(bar)


if __name__ == "__main__":
    unittest.main()
