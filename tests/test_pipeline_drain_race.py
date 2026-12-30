"""Carrera de drenaje del ImagePipeline (B2, FASE FINAL).

Causa: ``task_finished`` puede procesarse en el hilo GUI antes de que
el worker salga del pool. En ese momento los contadores ya están a cero
pero ``activeThreadCount() != 0`` y ningún otro slot vuelve a llamar a
``_check_drained``: sin reintento, ``drained`` no se emitiría nunca y el
cierre diferido de la aplicación quedaría esperando indefinidamente.

Corrección: cuando el servicio drena y solo quedan hilos del pool en
salida, se arma un re-chequeo diferido por event loop
(``QTimer.singleShot``, sin bloqueos ni sleeps que oculten trabajo):
``drained`` solo se emite con el predicado único realmente vacío.

Cobertura determinista (sin datos reales, imágenes sintéticas en /tmp):
- tareas pendientes y finalización de una tarea,
- hilo que sigue activo después de ``task_finished`` (simulado),
- último hilo que termina (hilos reales),
- ``begin_drain()`` sin trabajo pendiente,
- cancelación,
- cierre repetido,
- receptor destruido durante el trabajo,
- cierre de Ocio con cargas pendientes,
- cierre de la aplicación (coordinador MainWindow + carrera simulada).
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _make_image(path: str, w: int = 400, h: int = 600, seed: int = 0) -> None:
    from PySide6.QtGui import QImage, QColor

    img = QImage(w, h, QImage.Format.Format_RGB32)
    img.fill(QColor((seed * 37) % 256, (seed * 91) % 256, (seed * 53) % 256))
    assert img.save(path, "JPG", 85)


class DrainRaceCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        from core.image_pipeline import ImagePipelineService

        self._tmp = tempfile.TemporaryDirectory(prefix="devhub-drainrace-")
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
        try:
            return bool(cond())
        except Exception:
            return False

    def _img(self, name: str, seed: int = 0) -> str:
        path = os.path.join(self._tmp.name, name)
        _make_image(path, seed=seed)
        return path

    # --------------------------------------------------------------
    def test_pending_task_finishes_then_drains(self) -> None:
        """Tareas pendientes: begin_drain es False y drained llega al fin."""
        svc = self.service
        drained: list = []
        svc.drained.connect(lambda: drained.append(1))
        path = self._img("pending.jpg", 1)
        token = svc.request(path, 200, 300, item_id="a", callback=lambda p, k: None)
        self.assertTrue(token)
        self.assertFalse(svc.begin_drain())
        self.assertTrue(
            self._wait(lambda: len(drained) == 1), "drained debe emitirse al terminar la tarea"
        )
        self.assertTrue(svc.is_empty)
        # Tras el drenaje se rechazan solicitudes.
        self.assertIsNone(svc.request(path, 200, 300, item_id="z", callback=lambda p, k: None))

    def test_thread_active_after_task_finished_rechecks(self) -> None:
        """Hilo activo tras task_finished: sin drained prematuro y con
        re-chequeo armado; al salir el hilo, drained se emite una vez."""
        svc = self.service
        drained: list = []
        svc.drained.connect(lambda: drained.append(1))
        path = self._img("race.jpg", 2)
        token = svc.request(path, 200, 300, item_id="a", callback=lambda p, k: None)
        self.assertTrue(token)
        req_ids = list(svc._reqs.keys())
        self.assertEqual(len(req_ids), 1)
        self.assertFalse(svc.begin_drain())
        # Simular la carrera: el hilo sigue en el pool cuando se procesa
        # task_finished. Todo lo demás queda a cero con este slot.
        with mock.patch.object(svc._pool, "activeThreadCount", return_value=1):
            svc._on_task_finished(req_ids[0])
            for _ in range(10):
                self._app.processEvents()
            # Contadores vacíos pero hilo activo: ni vacío ni drained.
            self.assertFalse(svc.is_empty)
            self.assertEqual(drained, [])
            self.assertTrue(svc._drain_recheck_armed)
        # El último hilo sale (el worker real termina): el re-chequeo
        # diferido emite drained una sola vez, sin espera bloqueante.
        self.assertTrue(
            self._wait(lambda: len(drained) == 1, timeout_ms=15000),
            "el re-chequeo debe emitir drained al salir el último hilo",
        )
        self.assertTrue(svc.is_empty)
        # Eventos tardíos del worker real no reemiten.
        for _ in range(20):
            self._app.processEvents()
        self.assertEqual(len(drained), 1)

    def test_thread_exit_between_reads_does_not_lose_drain(self) -> None:
        """TOCTOU: el hilo sale entre dos lecturas de activeThreadCount.

        Antes ``_check_drained`` leía ``activeThreadCount`` dos veces
        (``_has_pending_work`` + ``_only_pool_threads_pending``): con la
        secuencia [1, 0] no emitía ni armaba recheck y el drenaje se
        perdía para siempre. Con una sola lectura por chequeo: 1 arma el
        recheck y el siguiente chequeo (0) emite ``drained``.
        """
        svc = self.service
        drained: list = []
        svc.drained.connect(lambda: drained.append(1))
        svc._draining = True
        with mock.patch.object(svc._pool, "activeThreadCount", side_effect=[1, 0, 0, 0]) as active:
            svc._check_drained()
            self.assertEqual(active.call_count, 1)
            self.assertEqual(drained, [])
            self.assertTrue(svc._drain_recheck_armed)
            self.assertTrue(
                self._wait(lambda: len(drained) == 1, timeout_ms=2000),
                "el recheck debe emitir drained al ver 0 hilos",
            )
        self.assertEqual(len(drained), 1)
        self.assertTrue(svc._drained_emitted)

    def test_last_thread_exit_drains_with_real_threads(self) -> None:
        """Último hilo que termina (hilos reales, varias rondas)."""
        for round_ in range(3):
            self._drain_service()
            from core.image_pipeline import ImagePipelineService

            self.service = ImagePipelineService(parent=self._app, max_threads=2)
            svc = self.service
            drained: list = []
            svc.drained.connect(lambda: drained.append(1))
            paths = [self._img(f"real{round_}_{i}.jpg", 10 + i) for i in range(4)]
            for i, path in enumerate(paths):
                self.assertTrue(
                    svc.request(path, 160, 240, item_id=f"r{i}", callback=lambda p, k: None)
                )
            self.assertFalse(svc.begin_drain())
            self.assertTrue(
                self._wait(lambda: len(drained) == 1, timeout_ms=15000),
                f"drained debe emitirse con hilos reales (ronda {round_})",
            )
            self.assertTrue(svc.is_empty)

    def test_begin_drain_empty(self) -> None:
        """begin_drain() sin trabajo pendiente: True + emisión única."""
        svc = self.service
        drained: list = []
        svc.drained.connect(lambda: drained.append(1))
        self.assertTrue(svc.is_empty)
        self.assertTrue(svc.begin_drain())
        self.assertEqual(len(drained), 1)
        for _ in range(10):
            self._app.processEvents()
        self.assertEqual(len(drained), 1)

    def test_cancel_pending_then_drain(self) -> None:
        """Cancelación: el trabajo cancelado no bloquea el drenaje."""
        svc = self.service
        drained: list = []
        svc.drained.connect(lambda: drained.append(1))
        path = self._img("cancel.jpg", 3)
        tokens = [
            svc.request(path, 200, 300, item_id=f"c{i}", callback=lambda p, k: None)
            for i in range(3)
        ]
        self.assertTrue(all(tokens))
        for tok in tokens:
            svc.cancel(tok)
        svc.begin_drain()
        self.assertTrue(self._wait(lambda: len(drained) == 1))

    def test_repeated_begin_drain_single_emit(self) -> None:
        """Cierre repetido: una sola emisión aunque se llame 3 veces."""
        svc = self.service
        drained: list = []
        svc.drained.connect(lambda: drained.append(1))
        path = self._img("repeat.jpg", 4)
        self.assertTrue(svc.request(path, 200, 300, item_id="a", callback=lambda p, k: None))
        self.assertFalse(svc.begin_drain())
        self.assertTrue(svc.begin_drain() in (True, False))
        self.assertTrue(self._wait(lambda: len(drained) == 1))
        self.assertTrue(svc.begin_drain())
        self.assertTrue(svc.begin_drain())
        for _ in range(20):
            self._app.processEvents()
        self.assertEqual(len(drained), 1)

    def test_receiver_destroyed_during_work(self) -> None:
        """Receptor destruido con trabajo en vuelo: drena sin callbacks."""
        from PySide6.QtWidgets import QLabel

        svc = self.service
        drained: list = []
        svc.drained.connect(lambda: drained.append(1))
        label = QLabel()
        self.addCleanup(label.deleteLater)
        path = self._img("recv.jpg", 5)
        got: list = []
        token = svc.request(
            path, 200, 300, item_id="a", receiver=label, callback=lambda p, k: got.append(1)
        )
        self.assertTrue(token)
        rid = id(label)
        svc._receiver_destroyed(rid)
        self.assertFalse(svc._subscriptions)
        svc.begin_drain()
        self.assertTrue(self._wait(lambda: len(drained) == 1))
        self.assertEqual(got, [])

    def test_ocio_close_with_pending_loads(self) -> None:
        """Cierre de Ocio con cargas pendientes: drena y cierra limpio."""
        from core.image_pipeline import ImagePipelineService
        from core.row_model import build_rows
        from ui.ocio_home import OcioStack

        svc = ImagePipelineService(parent=self._app, max_threads=2)
        self.addCleanup(svc.deleteLater)
        posters = [self._img(f"ocio{i}.jpg", 20 + i) for i in range(6)]

        def _items(n, tag):
            return [
                {
                    "id": f"{tag}{i:04d}",
                    "title": f"T {i:04d}",
                    "kind": "movie",
                    "poster": posters[i % len(posters)],
                    "year": 2000,
                }
                for i in range(n)
            ]

        movies = _items(24, "m")
        shows = [
            {
                "id": f"s{i:04d}",
                "title": f"S {i:04d}",
                "kind": "series",
                "poster": posters[i % len(posters)],
                "year": 2001,
                "seasons": {1: []},
            }
            for i in range(8)
        ]
        rows = build_rows(movies, shows, [])
        stack = OcioStack(image_service=svc)
        try:
            stack.resize(1280, 800)
            stack.show()
            stack.home.set_rows(rows)
            for _ in range(3):
                self._app.processEvents()
            drained: list = []
            svc.drained.connect(lambda: drained.append(1))
            # Cierre de la vista con trabajo en vuelo + drenaje.
            from ui.ocio_home import cancel_stack_subscriptions

            cancel_stack_subscriptions(stack, svc)
            stack.close()
            stack.deleteLater()
            for _ in range(10):
                self._app.processEvents()
            svc.begin_drain()
            self.assertTrue(self._wait(lambda: len(drained) == 1, timeout_ms=15000))
            self.assertTrue(svc.is_empty)
        finally:
            try:
                stack.deleteLater()
            except Exception:
                pass
            self._app.processEvents()

    def test_app_close_coordinator_survives_race(self) -> None:
        """Cierre de la aplicación: el quit diferido completa incluso si
        la última señal llega con el hilo aún activo en el pool."""
        import shutil
        import tempfile as _tf
        from unittest import mock as _mock

        from core.vault_manager import VaultManager

        tmp = _tf.mkdtemp(prefix="devhub-drainrace-app-")
        try:
            from ui import vault_tab as vault_mod
            from ui.main_window import MainWindow

            patches = [
                _mock.patch.object(vault_mod.VaultTab, "_startup", lambda self: None),
                _mock.patch("ui.main_window.MonitorThread.start", lambda self: None),
                _mock.patch("ui.tasks_tab.TasksTab.start", lambda self: None),
            ]
            for p in patches:
                p.start()
            try:
                vault = VaultManager(str(Path(tmp) / "vault.enc"))
                vault.create("cerrado-ctest-drainrace")
                window = MainWindow(config={"close_to_tray": False, "window": {}}, vault=vault)
                try:
                    window.show()
                    # Servicio propio de la ventana (OcioTab lo crea con
                    # padre QApplication y lo adjunta una sola vez): es el
                    # camino real de producción (un solo servicio por app;
                    # adjuntar un segundo servicio sustituiría al que drena
                    # y falsearía el test).
                    svc = window.ocio_tab._image_service
                    self.assertIsNotNone(svc)
                    for _ in range(10):
                        self._app.processEvents()
                    self.assertIs(window._image_pipeline, svc)
                    path = self._img("app.jpg", 6)
                    self.assertTrue(
                        svc.request(path, 200, 300, item_id="a", callback=lambda p, k: None)
                    )
                    req_ids = list(svc._reqs.keys())
                    self.assertEqual(len(req_ids), 1)
                    # Carrera simulada durante el quit diferido.
                    with mock.patch.object(svc._pool, "activeThreadCount", return_value=1):
                        with _mock.patch.object(type(self._app), "quit") as quit_spy:
                            window.request_quit()
                            for _ in range(10):
                                self._app.processEvents()
                            # Drenaje en curso: el quit aún no llega.
                            quit_spy.assert_not_called()
                            # Termina la tarea con el hilo aún "activo".
                            svc._on_task_finished(req_ids[0])
                            for _ in range(10):
                                self._app.processEvents()
                            quit_spy.assert_not_called()
                    # El último hilo sale: re-chequeo -> drained -> quit.
                    with _mock.patch.object(type(self._app), "quit") as quit_spy2:
                        for _ in range(30):
                            self._app.processEvents()
                        self.assertTrue(
                            self._wait(lambda: quit_spy2.call_count > 0, timeout_ms=8000),
                            "el quit diferido debe completarse tras la carrera de drenaje",
                        )
                finally:
                    try:
                        window.shutdown()
                    except Exception:
                        pass
                    try:
                        window.deleteLater()
                    except Exception:
                        pass
                    self._app.processEvents()
            finally:
                for p in patches:
                    try:
                        p.stop()
                    except Exception:
                        pass
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
