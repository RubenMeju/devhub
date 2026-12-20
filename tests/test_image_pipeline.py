"""Tests de ImagePipelineService (Fase 1 Ocio Home). Sin datos reales."""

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


def _make_image(path: str, w: int = 400, h: int = 600, seed: int = 0) -> None:
    from PySide6.QtGui import QImage, QColor

    img = QImage(w, h, QImage.Format.Format_RGB32)
    img.fill(QColor((seed * 37) % 256, (seed * 91) % 256, (seed * 53) % 256))
    assert img.save(path, "JPG", 85)


class PipelineCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        from core.image_pipeline import ImagePipelineService

        self._tmp = tempfile.TemporaryDirectory(prefix="devhub-pipe-")
        # Orden LIFO de addCleanup: el temporal se borra el ÚLTIMO,
        # tras drenar el servicio (en Windows un fichero aún abierto
        # por un lector en vuelo impide borrar el directorio).
        self.addCleanup(self._tmp.cleanup)
        self.service = ImagePipelineService(
            parent=self._app, cache_budget_bytes=50 * 1024 * 1024, max_threads=2
        )
        self.addCleanup(self._drain_service)

    def _drain_service(self) -> None:
        svc = getattr(self, "service", None)
        if svc is None:
            return
        try:
            svc.cancel_all()
            try:
                svc.begin_drain()
            except Exception:
                pass
            for _ in range(200):
                self._app.processEvents()
                try:
                    if svc.is_empty:
                        break
                except Exception:
                    break
        except Exception:
            pass
        try:
            svc.deleteLater()
        except Exception:
            pass
        self._app.processEvents()
        # Soltar referencias residuales (p. ej. QImageReader de un job
        # cancelado) antes de que corra el cleanup del temporal.
        import gc

        gc.collect()
        self._app.processEvents()

    def _wait(self, cond, timeout_ms: int = 8000) -> bool:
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

    def _img(self, name: str, seed: int = 0) -> str:
        path = os.path.join(self._tmp.name, name)
        _make_image(path, seed=seed)
        return path


class BasicTests(PipelineCase):
    def test_request_delivers_pixmap_in_gui(self) -> None:
        from PySide6.QtCore import QThread

        path = self._img("a.jpg", 1)
        got: list = []
        gui_thread = QThread.currentThread()

        def cb(pixmap, key):
            got.append((QThread.currentThread() is gui_thread, pixmap.isNull(), key))

        token = self.service.request(path, 200, 300, item_id="x", callback=cb)
        self.assertTrue(token)
        self.assertTrue(self._wait(lambda: len(got) == 1))
        self.assertEqual(got[0][0], True)
        self.assertEqual(got[0][1], False)
        self.assertIn("200x300", got[0][2])

    def test_missing_file_returns_none(self) -> None:
        token = self.service.request(
            os.path.join(self._tmp.name, "nope.jpg"), 200, 300, callback=lambda p, k: None
        )
        self.assertIsNone(token)

    def test_dedup_single_decode(self) -> None:
        path = self._img("b.jpg", 2)
        got: list = []
        t1 = self.service.request(path, 200, 300, item_id="a", callback=lambda p, k: got.append("a"))
        t2 = self.service.request(path, 200, 300, item_id="b", callback=lambda p, k: got.append("b"))
        self.assertTrue(t1 and t2 and t1 != t2)
        self.assertTrue(self._wait(lambda: len(got) == 2))
        stats = self.service.stats()
        self.assertEqual(stats["decodes"], 1)
        self.assertEqual(stats["dedup_hits"], 1)

    def test_cancel_one_keeps_other(self) -> None:
        path = self._img("c.jpg", 3)
        got: list = []
        t1 = self.service.request(path, 200, 300, item_id="a", callback=lambda p, k: got.append("a"))
        t2 = self.service.request(path, 200, 300, item_id="b", callback=lambda p, k: got.append("b"))
        self.service.cancel(t1)
        self.assertTrue(self._wait(lambda: len(got) == 1))
        self.assertEqual(got, ["b"])

    def test_request_after_cancel_starts_fresh_decode(self) -> None:
        # Cancelar y volver a pedir la misma imagen no se une a la
        # decodificación muerta: el nuevo suscriptor recibe su imagen.
        path = self._img("rec.jpg", 8)
        got: list = []
        t1 = self.service.request(path, 200, 300, item_id="a", callback=lambda p, k: got.append("old"))
        self.service.cancel(t1)
        t2 = self.service.request(path, 200, 300, item_id="a", callback=lambda p, k: got.append("new"))
        self.assertTrue(t2 and t2 != t1)
        self.assertTrue(self._wait(lambda: len(got) == 1))
        self.assertEqual(got, ["new"])

    def test_cancel_all_drops(self) -> None:
        path = self._img("d.jpg", 4)
        got: list = []
        self.service.request(path, 200, 300, item_id="a", callback=lambda p, k: got.append(1))
        self.service.request(path, 200, 300, item_id="b", callback=lambda p, k: got.append(2))
        self.service.cancel_all()
        # Esperar al drenaje real (worker + señales encoladas): bombear
        # un número fijo de rondas instantáneas dejaba is_empty a False
        # en runners cargados (flake CI). Al estar vacío, cualquier
        # entrega indebida ya habría llegado: got debe seguir vacío.
        self.assertTrue(self._wait(lambda: self.service.is_empty))
        self.assertEqual(got, [])

    def test_stale_token_never_paints(self) -> None:
        # Dos tarjetas piden la misma imagen; la primera se recicla y
        # cancela: solo la segunda recibe el pixmap.
        path = self._img("e.jpg", 5)
        got: list = []
        t1 = self.service.request(path, 200, 300, item_id="cardA", callback=lambda p, k: got.append("A"))
        t2 = self.service.request(path, 200, 300, item_id="cardB", callback=lambda p, k: got.append("B"))
        self.service.cancel(t1)
        self.assertTrue(self._wait(lambda: len(got) == 1))
        self.assertEqual(got, ["B"])


class InvalidateTests(PipelineCase):
    def test_invalidate_exact_path_only(self) -> None:
        p1 = self._img("pelis.jpg", 1)
        subdir = os.path.join(self._tmp.name, "pelis-antiguas")
        os.makedirs(subdir, exist_ok=True)
        p2 = os.path.join(subdir, "x.jpg")
        _make_image(p2, seed=9)
        got: list = []
        self.service.request(p1, 120, 180, item_id="a", callback=lambda p, k: got.append(("a", p.width())))
        self.service.request(p2, 120, 180, item_id="b", callback=lambda p, k: got.append(("b", p.width())))
        self.assertTrue(self._wait(lambda: len(got) == 2))
        self.service.invalidate(p1)
        stats = self.service.stats()
        # La otra ruta sigue en caché: hit inmediato sin nueva decodificación.
        decodes = stats["decodes"]
        got2: list = []
        self.service.request(p2, 120, 180, item_id="b2", callback=lambda p, k: got2.append(1))
        for _ in range(50):
            self._app.processEvents()
        self.assertEqual(got2, [1])
        self.assertEqual(self.service.stats()["decodes"], decodes)

    def test_replace_same_size_mtime_old_dropped(self) -> None:
        import time

        path = self._img("same.jpg", 1)
        st = os.stat(path)
        first: list = []
        self.service.request(path, 120, 180, item_id="a", callback=lambda p, k: first.append(p.copy()))
        self.assertTrue(self._wait(lambda: len(first) == 1))
        # Sustituir conservando tamaño y mtime_ns.
        _make_image(path, seed=200)
        os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
        self.service.invalidate(path)
        second: list = []
        self.service.request(path, 120, 180, item_id="a", callback=lambda p, k: second.append(p.copy()))
        self.assertTrue(self._wait(lambda: len(second) == 1))
        # El píxel debe diferir: no se sirvió la imagen antigua.
        self.assertNotEqual(first[0].toImage().pixel(5, 5), second[0].toImage().pixel(5, 5))

    def test_same_mtime_without_invalidate_serves_cache(self) -> None:
        # Sin invalidate, la caché responde (comportamiento documentado).
        path = self._img("cached.jpg", 1)
        got: list = []
        self.service.request(path, 120, 180, item_id="a", callback=lambda p, k: got.append(1))
        self.assertTrue(self._wait(lambda: len(got) == 1))
        decodes = self.service.stats()["decodes"]
        self.service.request(path, 120, 180, item_id="b", callback=lambda p, k: got.append(2))
        for _ in range(50):
            self._app.processEvents()
        self.assertEqual(self.service.stats()["decodes"], decodes)
        self.assertEqual(self.service.stats()["cache_hits"], 1)


class CacheHitRegressionTests(PipelineCase):
    """Regresión: el cache-hit entregaba la entrada LRU (dict) en vez del
    QPixmap, así que el slot fallaba (AttributeError silenciado) y la
    tarjeta se quedaba en placeholder para siempre. En la UI se veía
    como "las carátulas desaparecen al hacer scroll": el primer pintado
    (miss) iba bien y todo rebind posterior (hit) fallaba."""

    def test_cache_hit_delivers_usable_pixmap(self) -> None:
        path = self._img("hit.jpg", 11)
        first: list = []
        self.service.request(path, 200, 300, item_id="a", callback=lambda p, k: first.append(p))
        self.assertTrue(self._wait(lambda: len(first) == 1))
        self.assertFalse(first[0].isNull())
        second: list = []
        token = self.service.request(path, 200, 300, item_id="b", callback=lambda p, k: second.append(p))
        self.assertTrue(token)
        for _ in range(50):
            self._app.processEvents()
        self.assertEqual(len(second), 1)
        # Antes del fix esto era un dict {"pixmap":..., "cost":...}.
        self.assertFalse(isinstance(second[0], dict))
        self.assertFalse(second[0].isNull())
        self.assertEqual(second[0].width(), 200)
        self.assertEqual(self.service.stats()["dropped_stale"], 0)

    def test_card_rebind_same_poster_keeps_image(self) -> None:
        from ui.media_card import MediaCard

        path = self._img("card.jpg", 12)
        card = MediaCard(item_id="", title="T", kind="movie", poster_path=None,
                         image_service=self.service)
        self.addCleanup(card.deleteLater)
        card.set_content("Peli", "movie", "x")
        card.bind("m1", path)
        self.assertTrue(self._wait(lambda: card._image_token is not None and not card._poster_pixmap.isNull()))
        # Rebind del mismo elemento (ventanas solapadas al hacer scroll):
        # debe seguir mostrando imagen real, sin placeholders eternos.
        card.bind("m1", path)
        for _ in range(50):
            self._app.processEvents()
        delivered = card._poster_pixmap
        self.assertIsNotNone(delivered)
        self.assertFalse(delivered.isNull())
        self.assertEqual(self.service.stats()["dropped_stale"], 0)


class LifecycleTests(PipelineCase):
    def test_begin_drain_empty_true(self) -> None:
        self.assertTrue(self.service.is_empty)
        self.assertTrue(self.service.begin_drain())

    def test_drain_waits_pending_then_emits_once(self) -> None:
        path = self._img("f.jpg", 6)
        got: list = []
        self.service.request(path, 400, 600, item_id="a", callback=lambda p, k: got.append(1))
        drained: list = []
        self.service.drained.connect(lambda: drained.append(1))
        self.assertFalse(self.service.begin_drain())
        self.assertTrue(self._wait(lambda: len(drained) == 1))
        # Una sola vez aunque se reintente.
        self.service.begin_drain()
        for _ in range(20):
            self._app.processEvents()
        self.assertEqual(len(drained), 1)
        # Nuevas solicitudes rechazadas en drenaje.
        token = self.service.request(path, 200, 300, item_id="z", callback=lambda p, k: None)
        self.assertIsNone(token)
        self.assertEqual(self.service.stats()["requests"], 1)

    def test_destroyed_receiver_auto_cancels(self) -> None:
        from PySide6.QtWidgets import QLabel

        path = self._img("g.jpg", 7)
        label = QLabel()
        got: list = []
        self.service.request(path, 400, 600, item_id="a", receiver=label,
                             callback=lambda p, k: got.append(1))
        # Vía determinista del cancelado por destrucción: la suscripción
        # desaparece y el resultado tardío nunca se entrega.
        self.service._receiver_destroyed(id(label))
        self.assertEqual(self.service.stats()["subscriptions"], 0)
        for _ in range(50):
            self._app.processEvents()
        self.assertEqual(got, [])
        # Destrucción real del widget: sin crash en ningún orden.
        label.deleteLater()
        del label
        self.assertTrue(
            self._wait(lambda: self.service.stats()["subscriptions"] == 0),
        )

    def test_lru_byte_budget(self) -> None:
        from core.image_pipeline import ImagePipelineService

        # 200x300 RGB32 ≈ 240 KB por imagen: caben ~2 en 600 KB.
        svc = ImagePipelineService(parent=self._app, cache_budget_bytes=600000, max_threads=2)
        self.addCleanup(svc.deleteLater)
        paths = [self._img(f"l{i}.jpg", i) for i in range(6)]
        got: list = []
        for i, path in enumerate(paths):
            svc.request(path, 200, 300, item_id=str(i), callback=lambda p, k: got.append(1))
        self.assertTrue(self._wait(lambda: len(got) == 6), "deben entregarse las 6")
        stats = svc.stats()
        self.assertLessEqual(stats["current_bytes"], 600000)
        self.assertGreaterEqual(stats["evictions"], 1)
        self.assertGreater(stats["peak_bytes"], 0)


if __name__ == "__main__":
    unittest.main()
