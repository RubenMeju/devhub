"""Tests de estabilización Fase 1.1 (P2/P3/P4). Sin datos reales."""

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


class Lifecycle11Case(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        from core.image_pipeline import ImagePipelineService

        self._tmp = tempfile.TemporaryDirectory(prefix="devhub-life11-")
        self.service = ImagePipelineService(
            parent=self._app, cache_budget_bytes=50 * 1024 * 1024, max_threads=2
        )
        self.addCleanup(self._drain_service)

    def tearDown(self) -> None:
        self._tmp.cleanup()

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
        except Exception:
            pass
        try:
            svc.deleteLater()
        except Exception:
            pass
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


class EmptyContractTests(Lifecycle11Case):
    """P2: is_empty y _check_drained comparten predicado."""

    def test_unified_predicate_covers_inflight_and_pending(self) -> None:
        svc = self.service
        # Simular señales encoladas sin workers: contadores > 0 => no vacío.
        svc._inflight = 1
        self.assertFalse(svc.is_empty)
        svc._inflight = 0
        svc._pending_results = 1
        self.assertFalse(svc.is_empty)
        svc._pending_results = 0
        self.assertTrue(svc.is_empty)
        # Sin depender solo del pool: req registrada => no vacío.
        svc._reqs["x"] = {"key": "k", "tokens": set()}
        self.assertFalse(svc.is_empty)
        svc._reqs.clear()
        self.assertTrue(svc.is_empty)

    def test_result_before_task_finished_never_reports_empty(self) -> None:
        # Orden: result_ready procesado (req retirada) pero task_finished
        # aún encolado (_inflight=1). is_empty debe seguir False.
        svc = self.service
        svc._inflight = 1
        self.assertFalse(svc.is_empty)
        self.assertFalse(svc.is_empty and not svc._has_pending_work())
        svc._on_task_finished("missing-req")
        self.assertEqual(svc._inflight, 0)
        self.assertTrue(svc.is_empty)

    def test_task_finished_before_result_keeps_pending(self) -> None:
        # Orden inverso: si task_finished se procesa antes que result, el
        # slot retira la req; el worker sigue vivo (pool activo) y su
        # resultado tardío debe descartarse sin entregar. Al final, vacío.
        svc = self.service
        path = self._img("ord.jpg", 1)
        got: list = []
        token = svc.request(path, 200, 300, item_id="a", callback=lambda p, k: got.append(1))
        self.assertTrue(token)
        req_ids = list(svc._reqs.keys())
        self.assertEqual(len(req_ids), 1)
        # Forzar task_finished antes que result: el hilo sigue en vuelo,
        # así que el predicado unificado aún ve trabajo pendiente.
        svc._on_task_finished(req_ids[0])
        self.assertFalse(svc.is_empty)
        # Tras completarse el worker, el resultado huérfano se descarta.
        self.assertTrue(self._wait(lambda: svc.is_empty))
        self.assertEqual(got, [])

    def test_drain_emits_once_across_orders(self) -> None:
        svc = self.service
        path = self._img("emit.jpg", 2)
        svc.request(path, 200, 300, item_id="a", callback=lambda p, k: None)
        drained: list = []
        svc.drained.connect(lambda: drained.append(1))
        svc.begin_drain()
        self.assertTrue(self._wait(lambda: len(drained) == 1))
        # Reintentos y eventos tardíos no reemiten.
        svc.begin_drain()
        svc._check_drained()
        svc._on_task_finished("ghost")
        for _ in range(20):
            self._app.processEvents()
        self.assertEqual(len(drained), 1)


class ReceiverConnectionTests(Lifecycle11Case):
    """P3: una conexión por receptor, sin fuertes, sin duplicados."""

    def test_single_connection_for_many_tokens(self) -> None:
        from PySide6.QtWidgets import QLabel

        svc = self.service
        label = QLabel()
        self.addCleanup(label.deleteLater)
        path = self._img("one.jpg", 3)
        tokens = [
            svc.request(path, 200, 300, item_id=f"i{i}", receiver=label,
                        callback=lambda p, k: None)
            for i in range(10)
        ]
        self.assertTrue(all(tokens))
        self.assertEqual(len(svc._receiver_slots), 1)
        self.assertEqual(len(svc._receiver_tokens.get(id(label), set())), 10)
        # Cancelar 9: la conexión persiste (queda 1 token).
        for tok in tokens[:9]:
            svc.cancel(tok)
        self.assertEqual(len(svc._receiver_slots), 1)
        # Cancelar el último: se desconecta.
        svc.cancel(tokens[9])
        self.assertNotIn(id(label), svc._receiver_slots)
        self.assertNotIn(id(label), svc._receiver_refs)

    def test_many_subscribe_cancel_cycles_then_destroy(self) -> None:
        from PySide6.QtWidgets import QLabel

        svc = self.service
        label = QLabel()
        path = self._img("cyc.jpg", 4)
        for _ in range(30):
            tok = svc.request(path, 200, 300, item_id="x", receiver=label,
                              callback=lambda p, k: None)
            svc.cancel(tok)
        self.assertNotIn(id(label), svc._receiver_slots)
        # Nueva suscripción + destrucción: sin duplicados, sin otros.
        other = QLabel()
        self.addCleanup(other.deleteLater)
        path2 = self._img("cyc2.jpg", 5)
        got: list = []
        svc.request(path2, 200, 300, item_id="mine", receiver=label,
                    callback=lambda p, k: got.append("mine"))
        svc.request(path2, 200, 300, item_id="other", receiver=other,
                    callback=lambda p, k: got.append("other"))
        svc._receiver_destroyed(id(label))
        self.assertTrue(self._wait(lambda: got == ["other"]))
        # Destrucción real posterior: no-op, sin callbacks extra.
        rid = id(label)
        label.deleteLater()
        del label
        self._app.processEvents()
        svc._receiver_destroyed(rid)
        self.assertEqual(got, ["other"])

    def test_no_strong_ref_to_receiver(self) -> None:
        # El servicio no retiene fuerte al receptor: solo guarda un
        # weakref (verificación directa) y una sola conexión destroyed.
        # La destrucción real emite destroyed y limpia sin duplicados.
        import weakref

        from PySide6.QtWidgets import QLabel

        svc = self.service
        label = QLabel()
        self.addCleanup(label.deleteLater)
        rid = id(label)
        path = self._img("weak.jpg", 6)
        svc.request(path, 200, 300, item_id="w", receiver=label,
                    callback=lambda p, k: None)
        self.assertIn(rid, svc._receiver_slots)
        stored = svc._receiver_refs.get(rid)
        self.assertIsInstance(stored, weakref.ReferenceType)
        self.assertIs(stored(), label)
        # Vía real de destrucción: sin callbacks duplicados ni crash.
        svc._receiver_destroyed(rid)
        svc._receiver_destroyed(rid)
        self.assertNotIn(rid, svc._receiver_slots)
        self.assertNotIn(rid, svc._receiver_refs)
        self.assertEqual(svc.stats()["subscriptions"], 0)
        # El servicio sigue operativo tras la destrucción del receptor.
        path2 = self._img("weak2.jpg", 61)
        got: list = []
        tok = svc.request(path2, 200, 300, item_id="z",
                          callback=lambda p, k: got.append(1))
        self.assertTrue(tok)
        self.assertTrue(self._wait(lambda: len(got) == 1))


class BeginDrainTests(Lifecycle11Case):
    """P4: begin_drain cierra la admisión incluso en vacío."""

    def test_begin_drain_empty_sets_draining_and_rejects(self) -> None:
        svc = self.service
        self.assertTrue(svc.is_empty)
        self.assertTrue(svc.begin_drain())
        self.assertTrue(svc._draining)
        path = self._img("rej.jpg", 7)
        self.assertIsNone(
            svc.request(path, 200, 300, item_id="z", callback=lambda p, k: None)
        )

    def test_double_begin_drain_idempotent_single_emit(self) -> None:
        svc = self.service
        drained: list = []
        svc.drained.connect(lambda: drained.append(1))
        self.assertTrue(svc.begin_drain())
        self.assertTrue(svc.begin_drain())
        for _ in range(20):
            self._app.processEvents()
        self.assertEqual(len(drained), 1)

    def test_shared_load_drain_and_post_reject(self) -> None:
        svc = self.service
        path = self._img("sh.jpg", 8)
        got: list = []
        svc.request(path, 200, 300, item_id="a", callback=lambda p, k: got.append("a"))
        svc.request(path, 200, 300, item_id="b", callback=lambda p, k: got.append("b"))
        drained: list = []
        svc.drained.connect(lambda: drained.append(1))
        self.assertFalse(svc.begin_drain())
        self.assertTrue(self._wait(lambda: len(drained) == 1))
        self.assertEqual(got, [])
        path2 = self._img("sh2.jpg", 9)
        self.assertIsNone(
            svc.request(path2, 200, 300, item_id="c", callback=lambda p, k: None)
        )

    def test_request_racing_drain_start_is_rejected(self) -> None:
        # Misma secuencia GUI: begin_drain fija _draining antes de volver
        # al loop; toda request posterior en el mismo hilo se rechaza.
        svc = self.service
        path = self._img("race.jpg", 10)
        self.assertTrue(svc.begin_drain())
        for _ in range(5):
            self.assertIsNone(
                svc.request(path, 200, 300, item_id="r", callback=lambda p, k: None)
            )
            self._app.processEvents()
        self.assertTrue(svc.is_empty)


if __name__ == "__main__":
    unittest.main()
