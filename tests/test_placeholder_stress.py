"""Regresión F1 (none_dealloc): generación masiva de placeholders.

El wheel PySide6 cp310 (bundle AppImage, Python 3.10) corrompe el
refcount de ``None`` al combinar ``QColor.setAlpha()/setAlphaF()`` con
``QPainter.setPen`` (~300 llamadas bastan para abortar el proceso).
El código solo puede usar el constructor ``QColor(r, g, b, a)``.

Este test genera cientos de placeholders por las dos rutas reales
(history_card y media_card). Con el bug presente el proceso aborta
(SIGABRT); con la corrección pasa en cualquier entorno.
"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from PySide6.QtCore import QEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from ui import history_card as hc  # noqa: E402
from ui.media_card import MediaCard  # noqa: E402


def _app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


class PlaceholderStressTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        _app()

    def test_history_placeholders_mass_generation(self) -> None:
        for i in range(400):
            pixmap = hc._placeholder_pixmap(f"Peli {i} — Amélie", "movie")
            self.assertFalse(pixmap.isNull())
            pixmap = hc._placeholder_pixmap(f"Serie {i}", "series")
            self.assertFalse(pixmap.isNull())

    def test_media_cards_mass_creation(self) -> None:
        app = _app()
        cards = []
        try:
            for i in range(400):
                card = MediaCard(
                    f"id-{i}", f"Título Ñoño {i} — Éxodo", "movie", None
                )
                cards.append(card)
                if i % 100 == 0:
                    app.processEvents()
        finally:
            for card in cards:
                try:
                    card.deleteLater()
                except RuntimeError:
                    pass
            try:
                from PySide6.QtCore import QCoreApplication

                for card in cards:
                    try:
                        QCoreApplication.sendPostedEvents(
                            card, QEvent.Type.DeferredDelete
                        )
                    except RuntimeError:
                        pass
            except RuntimeError:
                pass


if __name__ == "__main__":
    unittest.main()
