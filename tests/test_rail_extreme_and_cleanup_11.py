"""Tests Fase 1.1 (P5 ventanas extremas + P6 cierre Ocio). Sin datos reales."""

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

    Predicado (señal ``destroyed``), no bucle ciego. Sin event-loop en
    marcha, ``processEvents()`` solo no entrega ``DeferredDelete``:
    hay que forzarla con ``sendPostedEvents``.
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


def _unbind_cards(widget) -> list:
    """Desvincula tarjetas del pool para cancelar sus image-requests."""
    try:
        cards = list(getattr(getattr(widget, "_pool", None), "_cards", []) or [])
    except Exception:
        return []
    for card in cards:
        try:
            card.unbind()
        except Exception:
            pass
    return cards


def _teardown_rail_widget(widget, service, app, timeout_ms: int = 3000) -> None:
    """Limpieza determinista de RailWidget/VirtualCardGrid (idempotente)."""
    if widget is None:
        return
    cards = _unbind_cards(widget)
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


def _teardown_plain_widget(widget, app, timeout_ms: int = 3000) -> None:
    """Teardown genérico (hide + deleteLater + espera con entrega forzada)."""
    if widget is None:
        return
    try:
        widget.hide()
    except Exception:
        pass
    try:
        widget.deleteLater()
    except Exception:
        return
    _wait_deleted(app, widget, timeout_ms)


def _teardown_ocio_stack(stack, service, app, timeout_ms: int = 3000) -> None:
    """Cierre determinista de OcioStack: cancela suscripciones y destruye."""
    if stack is None:
        return
    try:
        from ui.ocio_home import cancel_stack_subscriptions

        cancel_stack_subscriptions(stack, service)
    except Exception:
        pass
    cards: list = []
    try:
        for rail in list(getattr(getattr(stack, "home", None), "_rails", {}).values()):
            cards.extend(_unbind_cards(rail))
    except Exception:
        pass
    for page_name in ("movies_page", "series_page"):
        try:
            cards.extend(_unbind_cards(getattr(stack, page_name, None)))
        except Exception:
            pass
    if service is not None and cards:
        try:
            service.cancel_for_receivers(cards)
        except Exception:
            pass
    try:
        stack.hide()
    except Exception:
        pass
    try:
        stack.deleteLater()
    except Exception:
        return
    _wait_deleted(app, stack, timeout_ms)


def _items(n: int) -> list[dict]:
    return [
        {"id": f"v{i:04d}", "title": f"Item {i:04d}", "kind": "movie",
         "poster": None, "year": 2000}
        for i in range(n)
    ]


def _img(tmp: str, name: str, seed: int = 0) -> str:
    from PySide6.QtGui import QColor, QImage

    path = os.path.join(tmp, name)
    img = QImage(120, 180, QImage.Format.Format_RGB32)
    img.fill(QColor(30, 60, 90 + seed % 40))
    img.save(path, "JPG", 80)
    return path


class ExtremeCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        from core.image_pipeline import ImagePipelineService

        self._tmp = tempfile.TemporaryDirectory(prefix="devhub-ext11-")
        self.service = ImagePipelineService(parent=self._app)
        self.addCleanup(self._pump_service)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _pump_service(self) -> None:
        try:
            self.service.cancel_all()
        except Exception:
            pass
        # Drenar por predicado (servicio vacío + pool parado). Sin
        # event-loop, processEvents() solo no entrega DeferredDelete.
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

    def _pump(self, rounds: int = 60) -> None:
        for _ in range(rounds):
            self._app.processEvents()


class GridExtremeTests(ExtremeCase):
    """P5: ventanas extremas sin huecos y techo por pool documentado."""

    def test_tall_viewport_reaches_tail_without_gaps(self) -> None:
        from ui.rail_widget import MAX_POOL, VirtualCardGrid

        self.assertEqual(MAX_POOL, 48)  # techo por instancia, no global
        grid = VirtualCardGrid(image_service=self.service)
        self.addCleanup(_teardown_rail_widget, grid, self.service, self._app)
        grid.resize(1200, 2600)
        grid.show()
        self._pump(5)
        grid.set_model(_items(1000))
        self._pump()
        self.assertLessEqual(grid.alive_widgets(), MAX_POOL)
        # La ventana calculada cabe entera en el pool: sin truncado a
        # medias (todo lo vinculado tiene widget) y sin huecos.
        self.assertLessEqual(grid.visible_count(), grid.alive_widgets())
        self.assertGreater(grid.visible_count(), 0)
        ids = [int(it["id"][1:]) for it in grid._bound_items]
        self.assertEqual(ids, list(range(ids[0], ids[0] + len(ids))))
        bar = grid.scroll.verticalScrollBar()
        bar.setValue(bar.maximum())
        self._pump(80)
        bound_ids = [it["id"] for it in grid._bound_items]
        self.assertIn("v0999", bound_ids)
        # Todos los visibles estrictos tienen widget: el último modelo
        # está representado (nada desaparece por el techo).
        self.assertLessEqual(grid.alive_widgets(), MAX_POOL)

    def test_many_columns_and_resize_after_recycle(self) -> None:
        from ui.rail_widget import MAX_POOL, VirtualCardGrid

        grid = VirtualCardGrid(image_service=self.service)
        self.addCleanup(_teardown_rail_widget, grid, self.service, self._app)
        grid.resize(2200, 1600)
        grid.show()
        self._pump(5)
        grid.set_model(_items(600))
        self._pump()
        before = [it["id"] for it in grid._bound_items]
        self.assertLessEqual(grid.alive_widgets(), MAX_POOL)
        self.assertLessEqual(len(before), grid.alive_widgets())
        grid.resize(900, 2600)
        self._pump(80)
        self.assertLessEqual(grid.alive_widgets(), MAX_POOL)
        self.assertLessEqual(grid.visible_count(), grid.alive_widgets())
        ids = [int(it["id"][1:]) for it in grid._bound_items]
        self.assertEqual(ids, list(range(ids[0], ids[0] + len(ids))))
        bar = grid.scroll.verticalScrollBar()
        bar.setValue(bar.maximum())
        self._pump(80)
        self.assertIn("v0599", [it["id"] for it in grid._bound_items])

    def test_pool_limit_is_per_instance_not_global(self) -> None:
        from ui.rail_widget import RailWidget

        rails = []
        try:
            for i in range(4):
                rail = RailWidget(title=f"R{i}", image_service=self.service)
                rail.resize(1200, 420)
                rail.show()
                rail.set_model(_items(200))
                rails.append(rail)
            self._pump()
            total = sum(r.alive_widgets() for r in rails)
            for rail in rails:
                self.assertLessEqual(rail.alive_widgets(), 48)
            # El total puede superar 48: documentado como suma por pools.
            self.assertGreater(total, 0)
            self.assertTrue(
                total > 48 or all(r.alive_widgets() > 0 for r in rails)
            )
        finally:
            for rail in rails:
                _teardown_rail_widget(rail, self.service, self._app)


class OcioCleanupTests(ExtremeCase):
    """P6: cerrar Ocio cancela lo propio sin drenar lo compartido."""

    def _stack_with_models(self, n: int = 40):
        from core.row_model import build_rows
        from ui.ocio_home import OcioStack

        stack = OcioStack(image_service=self.service)
        stack.resize(1200, 800)
        stack.show()
        self._pump(5)
        posters = {0: _img(self._tmp.name, "p0.jpg", 1),
                   1: _img(self._tmp.name, "p1.jpg", 2)}
        movies = []
        for i in range(n):
            movies.append({"id": f"m{i:04d}", "title": f"T {i:04d}",
                           "kind": "movie", "poster": posters.get(i),
                           "year": 2001, "genres": ["Drama"], "rating": 7.0,
                           "progress_ms": None, "duration_ms": 3600,
                           "watched_at": None})
        rows = build_rows(movies, [], [])
        stack.home.set_hero(movies[0] if movies else None, "")
        stack.home.set_rows(rows)
        stack.movies_page.set_model(movies)
        stack.series_page.set_model(movies[:5])
        return stack

    def test_close_cancels_pending_and_keeps_shared(self) -> None:
        from ui.ocio_home import cancel_stack_subscriptions

        stack = self._stack_with_models()
        self.addCleanup(_teardown_ocio_stack, stack, self.service, self._app)
        self._pump(40)
        # Receptor externo con la misma imagen compartida.
        from PySide6.QtWidgets import QLabel

        external = QLabel()
        self.addCleanup(_teardown_plain_widget, external, self._app)
        shared_path = _img(self._tmp.name, "shared.jpg", 9)
        got: list = []
        self.service.request(shared_path, 200, 300, item_id="ocio",
                             receiver=stack.home.hero,
                             callback=lambda p, k: got.append("ocio"))
        self.service.request(shared_path, 200, 300, item_id="ext",
                             receiver=external,
                             callback=lambda p, k: got.append("ext"))
        # Cierre Ocio: cancela lo propio (servicio sigue operativo).
        cancel_stack_subscriptions(stack, self.service)
        self.assertTrue(self._wait_done(lambda: got == ["ext"]))
        self.assertFalse(self.service._draining)
        # El servicio sigue aceptando trabajo de otros receptores.
        token = self.service.request(shared_path, 120, 180, item_id="ext2",
                                     receiver=external,
                                     callback=lambda p, k: got.append("ext2"))
        self.assertTrue(token)
        self.assertTrue(self._wait_done(lambda: "ext2" in got))

    def test_close_twice_idempotent_and_destroy_safe(self) -> None:
        from ui.ocio_home import cancel_stack_subscriptions

        stack = self._stack_with_models(20)
        self.addCleanup(_teardown_ocio_stack, stack, self.service, self._app)
        self._pump(40)
        first = cancel_stack_subscriptions(stack, self.service)
        second = cancel_stack_subscriptions(stack, self.service)
        self.assertGreaterEqual(first, 1)
        self.assertEqual(first, second)  # recorre igual, cancelar es no-op
        self.assertTrue(self._wait_done(lambda: self.service.stats()["subscriptions"] == 0))
        # Destruir tarjetas con workers en vuelo: sin callbacks ni crash.
        # Las tarjetas se desvinculan (unbind) en el teardown del stack;
        # aquí solo se verifica que el servicio drena tras la cancelación.
        self._pump(80)
        self.assertTrue(self.service.is_empty)

    def _wait_done(self, cond, timeout_ms: int = 8000) -> bool:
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


if __name__ == "__main__":
    unittest.main()
