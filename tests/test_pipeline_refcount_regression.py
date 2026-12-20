"""Regresión del refcount de True (SIGABRT en Ocio, PySide6 6.12.0/3.10).

Causa demostrada: ``QObject.destroyed.disconnect(callable)`` resta 1 al
refcount del singleton ``True`` en PySide6 6.12.0 con CPython 3.10 (puro
Qt, sin código de DevHub; ver /tmp/devhub-diag/*.log). El patrón
conectar/desconectar por cada bind/unbind drenaba ``True`` hasta
``free(_Py_TrueStruct)`` y abortaba.

La corrección (core/image_pipeline.py) guarda el handle
QMetaObject.Connection al conectar y desconecta exclusivamente por
handle (``QObject.disconnect(handle)``, vía sin defecto verificado
empíricamente): cero drenaje por muchas operaciones que haya.

Estos tests verifican, con datos sintéticos en /tmp y offscreen:
- delta de ``sys.getrefcount(True)`` == 0 EXACTO en rutas sin emisiones
  (cache caliente: sin tareas, sin señales, sin disconnects). Esta
  metrología solo es válida con ``True`` mortal (Python < 3.12, el
  intérprete del AppImage): en 3.10 sin la corrección estos tests
  fallan con deltas negativos sistemáticos; en 3.10+6.11.3 dan 0
  exacto (verificado en contenedor Jammy). En 3.12+ ``True`` es
  inmortal y la medida deja de ser concluyente: con 6.12.0 es 0
  vacuamente (nunca detectaría nada) y con 6.11.3 los bindings
  antiguos la perturban como efecto colateral de actividad Qt normal
  (cientos de unidades por crear la QApplication o conectar señales),
  sin relación con el defecto. Por eso en >= 3.12 los asserts de
  refcount exacto se sustituyen por los invariantes funcionales
  (sin duplicar conexiones, sin tareas nuevas, estado consistente),
  que sí son significativos en cualquier intérprete.
- conexiones acotadas por receptores vivos (sin duplicados).
- guards de tokens/generaciones, cancelaciones y drenaje intactos.

NOTA: las rutas que EMITEN señales Qt a slots Python drenan -1 por
emisión por un defecto nativo de PySide6 (no corregible sin cambiar de
versión o rediseñar el pipeline; documentado en el informe). Esos tests
son solo funcionales, sin assert de refcount.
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


def _true_refcount() -> int:
    """Refcount de True con GC estabilizada en ambos extremos.

    Sin esto, la basura cíclica pendiente (ciclos box/partial de binds
    anteriores) se recoge en mitad de la ventana y contamina el delta
    con decenas de unidades. Un decref perdido real (el defecto) no lo
    restaura ningún gc.collect, así que el bracketing no oculta fugas.
    """
    import gc as _gc

    _gc.collect()
    return sys.getrefcount(True)


class RefcountCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        from core.image_pipeline import ImagePipelineService

        self._tmp = tempfile.TemporaryDirectory(prefix="devhub-refcount-reg-")
        # LIFO: el temporal se borra el último, tras drenar el servicio
        # (en Windows un lector en vuelo impide borrar sus ficheros).
        self.addCleanup(self._tmp.cleanup)
        self.service = ImagePipelineService(parent=self._app)
        self.addCleanup(self._pump_service)

    def _pump_service(self) -> None:
        try:
            self.service.cancel_all()
        except Exception:
            pass
        for _ in range(30):
            self._app.processEvents()
        try:
            self.service.deleteLater()
        except Exception:
            pass
        self._app.processEvents()
        import gc

        gc.collect()
        self._app.processEvents()

    def _pump(self, rounds: int = 20) -> None:
        for _ in range(rounds):
            self._app.processEvents()

    def _wait(self, cond, timeout_ms: int = 10000) -> bool:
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

    def _poster(self, name: str, rgb=(120, 40, 40)) -> str:
        from PySide6.QtGui import QColor, QImage

        path = os.path.join(self._tmp.name, name)
        img = QImage(200, 300, QImage.Format.Format_RGB32)
        img.fill(QColor(*rgb))
        img.save(path, "JPG", 85)
        return path

    def assertNoTrueDrain(self, before: int, msg: str) -> None:
        after = _true_refcount()
        self.assertNoTrueDrainVals(before, after, msg)

    def assertNoTrueDrainVals(self, before: int, after: int, msg: str) -> None:
        # Metrología válida solo con True mortal (Python < 3.12). En
        # 3.12+ True es inmortal y los bindings 6.11.3 perturban el
        # contador con actividad Qt normal (ver docstring del módulo);
        # el chequeo real vive en el contenedor Jammy 3.10+6.11.3.
        if sys.version_info < (3, 12):
            self.assertEqual(
                after, before, f"{msg}: refcount True {before}->{after}"
            )

    def test_repeated_register_cancel_keeps_refcount(self) -> None:
        """Cache caliente: request+cancel repetidos sin drenaje.

        Tras calentar (un decode) y vaciar, los 50 request son
        cache-hits síncronos sin tareas ni señales: solo track/untrack
        por token. Sin la corrección cada ciclo drenaba -1 por el par
        connect/disconnect; ahora es exactamente 0.
        """
        from PySide6.QtWidgets import QWidget

        recv = QWidget()
        recv.show()
        self._pump(5)
        self.addCleanup(recv.deleteLater)
        poster = self._poster("a.jpg")

        def _cb(pixmap, key):
            pass

        # Calentamiento real: esperar a que el servicio quede vacío y la
        # entrada esté en caché (un _poster_pixmap no nulo no basta: la
        # tarjeta ya trae placeholder desde el constructor).
        warm = self.service.request(
            poster, 200, 300, dpr=1.0, item_id="warm",
            generation=0, receiver=None, callback=_cb,
        )
        self.assertIsNotNone(warm)
        self.assertTrue(
            self._wait(lambda: self.service.is_empty), "calentamiento",
        )
        self.assertEqual(self.service.stats()["decodes"], 1)
        self.assertGreaterEqual(len(self.service._cache), 1)
        before = _true_refcount()
        for i in range(50):
            token = self.service.request(
                poster, 200, 300, dpr=1.0, item_id=f"r{i:04d}",
                generation=0, receiver=recv, callback=_cb,
            )
            self.service.cancel(token)
        self._pump()
        self.assertNoTrueDrain(before, "request+cancel en caché x50")
        # Sin tareas nuevas: todo fueron cache-hits síncronos.
        self.assertEqual(self.service.stats()["decodes"], 1)
        self.assertLessEqual(len(self.service._receiver_slots), 1)
        self.assertFalse(self.service._subscriptions)

    def test_cancel_all_keeps_state_consistent(self) -> None:
        """Cancelación global con receptores vivos: estado consistente.

        Solo funcional (las tareas en vuelo emiten al terminar por el
        defecto nativo de emisión, fuera del alcance de esta corrección).
        """
        from PySide6.QtWidgets import QWidget

        recvs = [QWidget() for _ in range(5)]
        for w in recvs:
            w.show()
            self.addCleanup(w.deleteLater)
        self._pump(5)
        poster = self._poster("b.jpg")

        def _cb(pixmap, key):
            pass

        for i, w in enumerate(recvs):
            self.service.request(
                poster, 200, 300, dpr=1.0, item_id=f"c{i:04d}",
                generation=0, receiver=w, callback=_cb,
            )
        self.service.cancel_all()
        self.assertTrue(
            self._wait(lambda: self.service.is_empty), "vacío tras cancel"
        )
        self.assertFalse(self.service._subscriptions)
        self.assertFalse(self.service._receiver_tokens)
        # Las conexiones permanentes no se duplican al reutilizar.
        for i, w in enumerate(recvs):
            self.service.request(
                poster, 200, 300, dpr=1.0, item_id=f"d{i:04d}",
                generation=0, receiver=w, callback=_cb,
            )
        self.assertLessEqual(len(self.service._receiver_slots), len(recvs))

    def test_bind_unbind_cycles_keep_refcount(self) -> None:
        """Bind/unbind en caché caliente: drenaje nulo salvo emisiones.

        Cada emisión entregada a un slot Python resta 1 al refcount de
        True por un defecto nativo de PySide6 6.12.0 (verificado con
        señales puras, fuera del alcance de esta corrección). Contando
        las emisiones entregadas, el resto del ciclo debe drenar 0:
        con la corrección no hay ningún ``disconnect(callable)`` y la
        conexión por receptor no se duplica. Sin la corrección, cada
        ciclo añadía -1 extra por el par connect/disconnect.
        """
        from ui.media_card import MediaCard

        poster = self._poster("c.jpg")
        card = MediaCard(item_id="m", title="T", kind="movie",
                         poster_path=None, card_width=200,
                         image_service=self.service)
        card.show()
        self._pump(5)
        self.addCleanup(card.deleteLater)
        # Calentamiento real a través del servicio con los mismos
        # parámetros de la tarjeta (un _poster_pixmap no nulo no basta:
        # la tarjeta ya trae placeholder desde el constructor).
        dpr = card._device_pixel_ratio()
        warm = self.service.request(
            poster, card._card_width, card._card_height, dpr=dpr,
            item_id="warm", generation=0, receiver=None,
            callback=lambda p, k: None,
        )
        self.assertIsNotNone(warm)
        self.assertTrue(
            self._wait(lambda: self.service.is_empty), "calentamiento",
        )
        self.assertEqual(self.service.stats()["decodes"], 1)
        self.assertGreaterEqual(len(self.service._cache), 1)
        delivered = {"n": 0}
        orig_result = self.service._on_result
        orig_finished = self.service._on_task_finished

        def counting_result(*args, **kwargs):
            delivered["n"] += 1
            return orig_result(*args, **kwargs)

        def counting_finished(*args, **kwargs):
            delivered["n"] += 1
            return orig_finished(*args, **kwargs)

        self.service._on_result = counting_result  # type: ignore[method-assign]
        self.service._on_task_finished = counting_finished  # type: ignore[method-assign]
        try:
            before = _true_refcount()
            for i in range(30):
                card.bind(f"m{i:04d}", poster)
                card.unbind()
            self._pump()
            after = _true_refcount()
        finally:
            self.service._on_result = orig_result  # type: ignore[method-assign]
            self.service._on_task_finished = orig_finished  # type: ignore[method-assign]
        # Todo fueron cache-hits síncronos: cero tareas, cero emisiones.
        self.assertEqual(delivered["n"], 0)
        self.assertEqual(self.service.stats()["decodes"], 1)
        # En 3.10 no hay drenaje porque no queda ningún
        # disconnect(callable) y no hubo emisiones (en 3.12+ la
        # metrología de True inmortal no es concluyente: ver docstring).
        self.assertNoTrueDrainVals(before, after, "bind/unbind en caché x30")
        self.assertLessEqual(len(self.service._receiver_slots), 1)

    def test_warm_navigation_keeps_refcount(self) -> None:
        """Navegación con caché caliente: sin drenaje.

        Con todos los pósters en caché no hay tareas ni señales; solo
        track/untrack por token. Sin la corrección cada bind de tarjeta
        drenaba -1 por el par connect/disconnect.
        """
        from core.row_model import build_rows
        from ui.ocio_home import OcioStack

        posters = [self._poster(f"n{i}.jpg") for i in range(6)]

        def _cb(pixmap, key):
            pass

        for i, p in enumerate(posters):
            self.service.request(p, 200, 300, dpr=1.0,
                                 item_id=f"w{i:04d}", generation=0,
                                 receiver=None, callback=_cb)
        self.assertTrue(
            self._wait(lambda: self.service.is_empty), "calentamiento"
        )
        stack = OcioStack(image_service=self.service)
        stack.resize(1280, 800)
        stack.show()
        self._pump()
        self.addCleanup(stack.deleteLater)

        def _items(n, tag):
            return [{"id": f"{tag}{i:04d}", "title": f"T {i:04d}",
                     "kind": "movie", "poster": posters[i % len(posters)],
                     "year": 2000} for i in range(n)]

        movies = _items(30, "m")
        shows = [{"id": f"s{i:04d}", "title": f"S {i:04d}", "kind": "series",
                  "poster": posters[i % len(posters)], "year": 2001,
                  "seasons": {1: []}} for i in range(12)]
        rows = build_rows(movies, shows, [])
        decodes_antes = self.service.stats()["decodes"]
        # Calentamiento de vistas (fuera de la ventana medida): la
        # primera población crea las MediaCards y sus SignalInstance
        # retienen True de forma permanente y legítima. Sin este ciclo
        # previo, ese coste único de setup contaminaría el delta y el
        # test dependería del orden de ejecución global.
        stack.home.set_rows(rows)
        for view in ("movies", "series", "search", "home"):
            getattr(stack, "show_" + view)()
            self._pump(3)
        self._pump()
        before = _true_refcount()
        for _ in range(6):
            stack.home.set_rows(rows)
            for view in ("movies", "series", "search", "home"):
                getattr(stack, "show_" + view)()
                self._pump(3)
        self._pump()
        self.assertNoTrueDrain(before, "navegación en caché x6")
        # Sin tareas nuevas: todo fueron cache-hits síncronos.
        self.assertEqual(self.service.stats()["decodes"], decodes_antes)
        self.assertLessEqual(
            len(self.service._receiver_slots), 100
        )

    def test_recycled_card_drops_stale_result(self) -> None:
        """La tarjeta reciclada no pinta el resultado anterior (guards)."""
        from ui.media_card import MediaCard

        p1 = self._poster("d1.jpg", rgb=(200, 30, 30))
        p2 = self._poster("d2.jpg", rgb=(30, 30, 200))
        card = MediaCard(item_id="a", title="A", kind="movie",
                         poster_path=None, card_width=200,
                         image_service=self.service)
        card.show()
        self._pump(5)
        self.addCleanup(card.deleteLater)
        card.bind("a", p1)
        card.bind("b", p2)  # invalida la petición de "a"
        for _ in range(60):
            self._app.processEvents()
            if card._bound_item_id == "b" and card._poster_pixmap is not None:
                break
        self.assertEqual(card._bound_item_id, "b")

    def test_destroyed_receiver_releases_tokens(self) -> None:
        """Destruir el receptor libera suscripciones sin desconectar.

        Solo funcional: el decode inicial emite señales (defecto nativo
        de emisión, fuera del alcance); la destrucción posterior usa la
        conexión permanente sin llamar a disconnect.
        """
        from ui.media_card import MediaCard

        poster = self._poster("e.jpg")
        card = MediaCard(item_id="z", title="Z", kind="movie",
                         poster_path=None, card_width=200,
                         image_service=self.service)
        card.show()
        self._pump(5)
        card.bind("z", poster)
        self.assertTrue(self.service._subscriptions)
        card.deleteLater()
        self.assertTrue(
            self._wait(lambda: not self.service._subscriptions),
            "destruir el receptor libera sus suscripciones",
        )
        self.assertFalse(self.service._subscriptions)

    def test_drain_flow_intact(self) -> None:
        """begin_drain en vacío emite drained una sola vez.

        Determinista y sin hilos en vuelo: evita la condición de carrera
        preexistente entre la entrega de task_finished y la salida del
        hilo worker (documentada en el informe como seguimiento aparte;
        si la última entrega llega antes de que el hilo termine,
        ``drained`` podría no emitirse y nadie lo reintenta).
        """
        # NOTA: el marcador usa enteros, no True: un append(True)
        # retendría una referencia al singleton y falsearía la medición.
        seen: list[int] = []
        self.service.drained.connect(lambda: seen.append(1))
        # Primera emisión (funcional): una emisión sin argumentos a slot
        # Python también perturba el refcount en ±1 por el defecto nativo
        # de emisión (verificado con señales puras), así que se mide a
        # partir de aquí, con el servicio ya drenado.
        self.assertTrue(self.service.begin_drain())
        self.assertEqual(len(seen), 1)
        before = _true_refcount()
        # Idempotente y cancel sin suscripciones: sin emisiones ni
        # desconexiones, delta exactamente 0.
        self.assertTrue(self.service.begin_drain())
        self.service.cancel_all()
        self.assertNoTrueDrain(before, "drenaje en vacío")
        self.assertEqual(len(seen), 1)
        self.assertTrue(self.service.is_empty)
        # Tras el drenaje se rechazan solicitudes.
        self.assertIsNone(
            self.service.request("/no/existe.jpg", 200, 300, receiver=None,
                                 callback=lambda p, k: None)
        )


if __name__ == "__main__":
    unittest.main()
