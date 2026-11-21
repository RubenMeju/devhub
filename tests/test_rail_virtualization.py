"""Tests de virtualización real de rails y parrillas (Fase 1). Sin datos reales."""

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


def _wait_deleted(app, obj, timeout_ms: int = 3000) -> None:
    """Bombea eventos hasta que el C++ de ``obj`` se destruye o timeout.

    Predicado (señal ``destroyed``), no bucle ciego: evita dejar widgets
    vivos hasta ``Py_Finalize`` (teardown nativo).
    """
    try:
        import shiboken6
    except Exception:
        shiboken6 = None  # type: ignore[assignment]
    if obj is None:
        return
    try:
        if shiboken6 is not None and not shiboken6.isValid(obj):
            return
    except Exception:
        return
    done: dict[str, bool] = {}
    try:
        obj.destroyed.connect(lambda _o=None: done.__setitem__("ok", True))
    except Exception:
        pass
    try:
        from PySide6.QtCore import QElapsedTimer, QEvent, QCoreApplication

        timer = QElapsedTimer()
        timer.start()
        while not done.get("ok"):
            try:
                if shiboken6 is not None and not shiboken6.isValid(obj):
                    break
            except Exception:
                break
            # Sin event-loop en marcha, processEvents() solo no entrega
            # DeferredDelete (comprobado: millones de iteraciones sin
            # destruir ni un QWidget). Forzar la entrega primero.
            try:
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            except Exception:
                pass
            try:
                app.processEvents()
            except Exception:
                break
            if timer.hasExpired(int(timeout_ms)):
                break
    except Exception:
        try:
            app.processEvents()
        except Exception:
            pass


def _teardown_rail_widget(widget, service, app, timeout_ms: int = 3000) -> None:
    """Limpieza determinista de RailWidget/VirtualCardGrid (idempotente)."""
    if widget is None:
        return
    try:
        cards = list(getattr(getattr(widget, "_pool", None), "_cards", []) or [])
    except Exception:
        cards = []
    for card in cards:
        try:
            card.unbind()
        except Exception:
            pass
    if service is not None and cards:
        try:
            service.cancel_for_receivers(cards)
        except Exception:
            pass
    try:
        widget.hide()
    except Exception:
        pass
    try:
        widget.deleteLater()
    except Exception:
        return
    _wait_deleted(app, widget, timeout_ms)


def _items(n: int, posters: dict[int, str] | None = None) -> list[dict]:
    items = []
    for i in range(n):
        poster = (posters or {}).get(i)
        items.append(
            {
                "id": f"v{i:04d}",
                "title": f"Item {i:04d}",
                "kind": "movie",
                "poster": poster,
                "year": 2000,
            }
        )
    return items


class RailCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        from core.image_pipeline import ImagePipelineService

        self._tmp = tempfile.TemporaryDirectory(prefix="devhub-rail-")
        self.service = ImagePipelineService(parent=self._app)
        self.addCleanup(self._pump_service)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _pump_service(self) -> None:
        try:
            self.service.cancel_all()
        except Exception:
            pass
        # Drenar por predicado (servicio vacío + pool parado), no por
        # conteo ciego: evita dejar tareas/señales encoladas al teardown.
        # sendPostedEvents: sin event-loop, processEvents() solo no
        # entrega DeferredDelete.
        try:
            from PySide6.QtCore import QElapsedTimer, QEvent, QCoreApplication

            timer = QElapsedTimer()
            timer.start()
            while timer.hasExpired(3000) is False:
                try:
                    empty = bool(self.service.is_empty)
                except Exception:
                    empty = True
                try:
                    active = int(self.service._pool.activeThreadCount())
                except Exception:
                    active = 0
                if empty and active == 0:
                    break
                try:
                    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                except Exception:
                    pass
                try:
                    self._app.processEvents()
                except Exception:
                    break
        except Exception:
            for _ in range(100):
                try:
                    self._app.processEvents()
                except Exception:
                    break
        try:
            self.service.deleteLater()
        except Exception:
            pass
        _wait_deleted(self._app, self.service)

    def _img(self, name: str) -> str:
        from PySide6.QtGui import QColor, QImage

        path = os.path.join(self._tmp.name, name)
        img = QImage(120, 180, QImage.Format.Format_RGB32)
        img.fill(QColor(30, 60, 90))
        img.save(path, "JPG", 80)
        return path

    def _pump(self, rounds: int = 60) -> None:
        for _ in range(rounds):
            self._app.processEvents()


class RailVirtualizationTests(RailCase):
    def test_1000_items_no_1000_widgets(self) -> None:
        from ui.rail_widget import RailWidget

        rail = RailWidget(title="T", image_service=self.service)
        self.addCleanup(_teardown_rail_widget, rail, self.service, self._app)
        rail.resize(1200, 420)
        rail.show()
        self._pump(5)
        rail.set_model(_items(1000))
        self._pump()
        self.assertEqual(rail.model_size(), 1000)
        self.assertLessEqual(rail.alive_widgets(), 48)
        self.assertLess(rail.alive_widgets(), 100)
        self.assertGreater(rail.visible_count(), 0)

    def test_scroll_recycles_and_reaches_tail(self) -> None:
        from ui.rail_widget import RailWidget

        rail = RailWidget(title="T", image_service=self.service)
        self.addCleanup(_teardown_rail_widget, rail, self.service, self._app)
        rail.resize(1200, 420)
        rail.show()
        self._pump(5)
        rail.set_model(_items(1000))
        self._pump()
        before = rail.alive_widgets()
        bar = rail.scroll.horizontalScrollBar()
        bar.setValue(bar.maximum())
        self._pump(80)
        self.assertLessEqual(rail.alive_widgets(), 48)
        self.assertLessEqual(rail.alive_widgets(), before + 8)
        bound_ids = [it["id"] for it in rail._bound_items]
        self.assertIn("v0999", bound_ids)

    def test_search_over_full_model_without_1000_widgets(self) -> None:
        from ui.rail_widget import RailWidget

        rail = RailWidget(title="T", image_service=self.service)
        self.addCleanup(_teardown_rail_widget, rail, self.service, self._app)
        rail.resize(1200, 420)
        rail.show()
        self._pump(5)
        full = _items(1000)
        term = "item 0999"
        filtered = [it for it in full if term in it["title"].lower()]
        self.assertEqual(len(filtered), 1)
        rail.set_model(filtered)
        self._pump()
        self.assertEqual(rail.model_size(), 1)
        self.assertLessEqual(rail.alive_widgets(), 4)
        self.assertEqual(rail._bound_items[0]["id"], "v0999")

    def test_stale_results_never_paint_recycled_card(self) -> None:
        from ui.media_card import MediaCard
        from ui.rail_widget import RailWidget

        posters = {0: self._img("a.jpg"), 1: self._img("b.jpg")}
        rail = RailWidget(title="T", image_service=self.service)
        self.addCleanup(_teardown_rail_widget, rail, self.service, self._app)
        rail.resize(1200, 420)
        rail.show()
        self._pump(5)
        rail.set_model(_items(50, posters))
        self._pump(120)
        # Reciclar deprisa hacia la cola: ninguna tarjeta conserva el
        # contenido de otro elemento tras el re-bind.
        bar = rail.scroll.horizontalScrollBar()
        bar.setValue(bar.maximum())
        self._pump(120)
        for card, item in zip(rail._pool._cards, rail._bound_items):
            self.assertIsInstance(card, MediaCard)
            self.assertEqual(card._bound_item_id, item["id"])


class GridVirtualizationTests(RailCase):
    def test_grid_1000_bounded(self) -> None:
        from ui.rail_widget import VirtualCardGrid

        grid = VirtualCardGrid(image_service=self.service)
        self.addCleanup(_teardown_rail_widget, grid, self.service, self._app)
        grid.resize(1200, 800)
        grid.show()
        self._pump(5)
        grid.set_model(_items(1000))
        self._pump()
        self.assertEqual(grid.model_size(), 1000)
        self.assertLess(grid.alive_widgets(), 200)
        self.assertGreater(grid.visible_count(), 0)
        bar = grid.scroll.verticalScrollBar()
        bar.setValue(bar.maximum())
        self._pump(80)
        self.assertLess(grid.alive_widgets(), 200)
        bound_ids = [it["id"] for it in grid._bound_items]
        self.assertIn("v0999", bound_ids)


if __name__ == "__main__":
    unittest.main()
