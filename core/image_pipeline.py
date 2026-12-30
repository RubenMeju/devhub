"""Infraestructura común de carga de imágenes para Ocio (Fase 1 + 1.1).

Diseño aprobado:

- ``QThreadPool`` dedicado (nunca el global). Los workers (``QRunnable``)
  solo decodifican a ``QImage``; la conversión a ``QPixmap`` ocurre
  exclusivamente en el hilo GUI.
- Deduplicación por clave de imagen; suscripciones independientes por
  token/receptor; cancelación individual; una decodificación compartida
  vive mientras tenga suscriptores y se cancela cooperativamente al
  quedarse sin ellos.
- Protección contra pintado cruzado: ``token`` + ``item_id`` + generación
  de tarjeta + generación de fichero + receptor válido.
- LRU limitada por bytes (coste ``bytesPerLine × height`` con DPR).
- Cierre seguro sin ``terminate()`` ni ``waitForDone()`` bloqueante en GUI:
  el servicio vive con padre ``QApplication`` y emite ``drained`` una sola
  vez cuando no quedan workers, tareas ni resultados pendientes.

Fase 1.1 (P2): contrato único de vacío. El servicio está vacío cuando, a la
vez, no hay peticiones registradas (``_reqs``), ni tareas vivas (``_tasks``),
ni contadores de vuelo/pendientes (``_inflight``/``_pending_results``), ni
suscripciones activas (``_subscriptions``), ni conjuntos de tokens por
receptor (``_receiver_tokens``), ni hilos del pool en ejecución. No se
declara vacío mientras pueda quedar una señal ``result_ready`` /
``task_finished`` encolada: por eso ``_inflight`` y ``_pending_results`` se
decrementan en los slots GUI (no al terminar el worker) y forman parte del
predicado junto con ``activeThreadCount`` (este último solo como señal
adicional, nunca como condición única).
"""

from __future__ import annotations

import logging

import os
import threading
import uuid
from collections import OrderedDict
from typing import Any, Callable
from weakref import WeakMethod

from PySide6.QtCore import QObject, QRunnable, QThreadPool, QTimer, Signal
from PySide6.QtGui import QImage

logger = logging.getLogger(__name__)
DEFAULT_CACHE_BUDGET_BYTES = 120 * 1024 * 1024

# Tope de decodificación por imagen (MB) vía QImageReader (ver
# _LoadTask.run): sin él, un fichero "imagen" con dimensiones
# descomunales (bomba de descompresión) se decodifica entero en RAM
# antes de escalar. 256 MB sobra para cualquier póster legítimo.
# Ojo: setAllocationLimit es método de QImageReader, no de QImage
# (un intento anterior sobre QImage era un no-op silencioso y además
# rompía el gate mypy en CI).
MAX_IMAGE_ALLOCATION_MB = 256


def normalize_path(path: str) -> str:
    """Ruta normalizada para comparación exacta (sin prefijos ambiguos)."""
    return os.path.normcase(os.path.abspath(os.path.expanduser(path)))


def image_key(path: str, mtime_ns: int, width: int, height: int, dpr: float) -> str:
    return f"{normalize_path(path)}|{mtime_ns}|{width}x{height}|{dpr:.2f}"


class _LoadTask(QRunnable):
    """Decodifica y recorta una imagen fuera del hilo GUI.

    Nunca toca QWidget, QPixmap ni callbacks. Solo devuelve el ``QImage``
    al servicio mediante señales (entrega encolada al hilo GUI).
    """

    def __init__(
        self,
        service_ref,
        req_id: str,
        path: str,
        width: int,
        height: int,
        generation: int,
    ) -> None:
        super().__init__()
        # autoDelete=False, liberación explícita en el hilo GUI: el
        # servicio conserva el wrapper en _tasks hasta recibir
        # task_finished/result_ready y lo suelta entonces. Motivo: con
        # autoDelete=True el pool destruye el C++ y el GC posterior del
        # wrapper toca un objeto ya destruido; en PySide6 6.12.0 / 3.10
        # ese doble-destrucción drena el refcount de True (~-1.5 por
        # tarea) hasta SIGABRT. Con retención explícita el C++ se destruye
        # una sola vez, en el hilo GUI, tras terminar run().
        self.setAutoDelete(False)
        self._service_ref = service_ref
        self._req_id = req_id
        self._path = path
        self._width = max(1, int(width))
        self._height = max(1, int(height))
        self._generation = int(generation)

    def run(self) -> None:  # noqa: D102 - Qt API (hilo worker)
        # Emite exactamente una señal task_finished (en finally) y como
        # máximo una señal result_ready (solo en éxito).
        service = self._service_ref()
        if service is None:
            return
        try:
            if service._is_req_dead(self._req_id):
                return
            from PySide6.QtCore import Qt
            from PySide6.QtGui import QImageReader

            reader = QImageReader(self._path)
            # Tope anti bomba de descompresión por imagen (MB): si la
            # decodificación lo supera, read() devuelve QImage nula y
            # la tarjeta se queda en placeholder, sin agotar la RAM.
            try:
                reader.setAllocationLimit(MAX_IMAGE_ALLOCATION_MB)
            except (RuntimeError, AttributeError, TypeError, ValueError):
                pass
            image = reader.read()
            if image.isNull():
                return
            target = image.scaled(
                self._width,
                self._height,
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.FastTransformation,
            )
            x = max(0, (target.width() - self._width) // 2)
            y = max(0, (target.height() - self._height) // 2)
            cropped = target.copy(x, y, self._width, self._height)
            if cropped.isNull():
                return
            if service._is_req_dead(self._req_id):
                return
            cost = int(cropped.bytesPerLine()) * int(cropped.height())
            service._emit_result(self._req_id, self._path, self._generation, cropped, cost)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/image_pipeline.py:run fallo ignorado: %r", exc)
        finally:
            try:
                service._emit_task_finished(self._req_id)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("core/image_pipeline.py:run fallo ignorado: %r", exc)


class ImagePipelineService(QObject):
    """Servicio de imágenes con vida de aplicación (padre: QApplication).

    Contrato para el coordinador de cierre de ``MainWindow``:
    - ``is_empty`` veraz (sin trabajo pendiente).
    - ``begin_drain()`` rechaza nuevas solicitudes e inicia cancelación.
    - ``drained`` se emite una sola vez sin workers/tareas/resultados.
    """

    drained = Signal()
    result_ready = Signal(str, str, str, int, QImage, int)
    task_finished = Signal(str)

    def __init__(
        self,
        parent: QObject | None = None,
        cache_budget_bytes: int = DEFAULT_CACHE_BUDGET_BYTES,
        max_threads: int = 4,
    ) -> None:
        super().__init__(parent)
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(max(1, min(8, int(max_threads))))
        self._budget = max(1, int(cache_budget_bytes))
        self._lock = threading.Lock()
        # Solo hilo GUI: peticiones vivas, suscripciones, caché.
        self._reqs: dict[str, dict[str, Any]] = {}
        self._subscriptions: dict[str, dict[str, Any]] = {}
        self._receiver_tokens: dict[int, set[str]] = {}
        # Fase 1.1 (P3): una sola conexión ``destroyed`` por receptor vivo
        # con suscripciones. Sin referencias fuertes: el servicio conserva
        # solo un weakref y el handle de conexión. IMPORTANTE (SIGABRT en
        # Ocio, PySide6 6.12.0 / CPython 3.10): jamás llamar a
        # ``destroyed.disconnect(callable)``: resta 1 al refcount del
        # singleton True por llamada hasta ``free(_Py_TrueStruct)``. Las
        # desconexiones usan el handle QMetaObject.Connection, vía
        # ``QObject.disconnect(handle)``, que no presenta el defecto.
        # Qt además retira las conexiones al destruirse el objeto.
        self._receiver_slots: dict[int, Any] = {}
        self._receiver_refs: dict[int, Any] = {}
        self._cache: OrderedDict[str, Any] = OrderedDict()
        self._cache_bytes = 0
        self._peak_bytes = 0
        self._file_generation: dict[str, int] = {}
        self._tasks: dict[str, _LoadTask] = {}
        self._dead_reqs: set[str] = set()
        self._inflight = 0
        self._pending_results = 0
        self._draining = False
        self._drained_emitted = False
        self._drain_recheck_armed = False
        self._stats = {
            "requests": 0,
            "cache_hits": 0,
            "dedup_hits": 0,
            "decodes": 0,
            "cancelled": 0,
            "dropped_stale": 0,
            "evictions": 0,
        }
        self.result_ready.connect(self._on_result)
        self.task_finished.connect(self._on_task_finished)

    # ------------------------------------------------------------------
    # API pública (solo hilo GUI)
    # ------------------------------------------------------------------
    def request(
        self,
        path: str,
        width: int,
        height: int,
        dpr: float = 1.0,
        item_id: str = "",
        generation: int = 0,
        receiver: QObject | None = None,
        callback: Callable[[Any, str], None] | None = None,
    ) -> str | None:
        """Solicita una imagen. Devuelve ``token`` o ``None`` si se rechaza.

        Con caché caliente el ``callback`` se invoca de forma síncrona.
        ``callback`` recibe ``(pixmap, key)``. ``generation`` es la
        generación de la tarjeta que pide (no la del fichero).
        """
        if self._draining:
            return None
        if callback is None:
            return None
        try:
            norm = normalize_path(path)
            mtime_ns = os.stat(norm).st_mtime_ns
        except OSError:
            return None
        target_w = max(1, int(round(width * dpr)))
        target_h = max(1, int(round(height * dpr)))
        key = image_key(norm, mtime_ns, target_w, target_h, float(dpr))
        file_gen = self._file_generation.get(norm, 0)
        self._stats["requests"] += 1

        token = uuid.uuid4().hex
        try:
            weak_cb = WeakMethod(callback)  # type: ignore[arg-type]
            callback_ref: Any = ("weak", weak_cb)
            # Prueba inmediata de validez del weakref.
            if weak_cb() is None:
                callback_ref = ("strong", callback)
        except TypeError:
            callback_ref = ("strong", callback)
        receiver_id = id(receiver) if receiver is not None else None
        self._subscriptions[token] = {
            "key": key,
            "path": norm,
            "item_id": str(item_id),
            "generation": int(generation),
            "file_generation": int(file_gen),
            "callback": callback_ref,
            "receiver_id": receiver_id,
        }
        if receiver_id is not None:
            self._track_receiver_token(receiver, receiver_id, token)

        cached = self._cache.get(key)
        if cached is not None:
            self._cache.move_to_end(key)
            self._stats["cache_hits"] += 1
            # La LRU guarda {"pixmap": QPixmap, "cost": int}: entregar el
            # pixmap, no la entrada. Pasar el dict rompía el slot
            # (AttributeError silenciado -> dropped_stale) y dejaba la
            # tarjeta en placeholder para siempre: era el "desaparecen
            # las carátulas al hacer scroll" (todo rebind tras el primer
            # pintado es cache-hit).
            pixmap = cached.get("pixmap", cached) if isinstance(cached, dict) else cached
            self._deliver(token, pixmap, key)
            return token

        existing_id, existing = self._find_req_by_key(key)
        if existing is not None:
            with self._lock:
                existing_dead = existing_id in self._dead_reqs
            if existing_dead:
                # No unirse a una decodificación condenada: retirar el
                # registro (sus suscriptores se descartan aquí; si siguen
                # vigentes volverán a pedir) y crear una petición fresca.
                if existing_id is not None:
                    self._reqs.pop(existing_id, None)
                self._drop_req_tokens(existing)
                with self._lock:
                    self._dead_reqs.discard(existing_id)
                existing = None
            else:
                existing["tokens"].add(token)
                self._stats["dedup_hits"] += 1
                return token

        req_id = uuid.uuid4().hex
        self._reqs[req_id] = {
            "key": key,
            "path": norm,
            "width": target_w,
            "height": target_h,
            "generation": int(file_gen),
            "tokens": {token},
        }
        self._stats["decodes"] += 1
        self._inflight += 1
        self._pending_results += 1
        import weakref as _weakref

        task = _LoadTask(_weakref.ref(self), req_id, norm, target_w, target_h, int(file_gen))
        self._tasks[req_id] = task
        self._pool.start(task)
        return token

    def cancel(self, token: str | None) -> None:
        """Elimina una suscripción. La decodificación compartida solo se
        cancela cooperativamente cuando ya no quedan suscriptores."""
        if not token:
            return
        sub = self._subscriptions.pop(token, None)
        if sub is None:
            return
        self._stats["cancelled"] += 1
        receiver_id = sub.get("receiver_id")
        if receiver_id is not None:
            self._untrack_receiver_token(receiver_id, token)
        self._retire_empty_reqs()
        self._check_drained()

    def cancel_for_receiver(self, receiver: QObject | None) -> None:
        """Cancela las suscripciones de un receptor (idempotente).

        Solo toca sus propios tokens; las decodificaciones compartidas
        continúan mientras tengan otros suscriptores válidos. No bloquea
        y nunca destruye el servicio ni su pool.
        """
        if receiver is None:
            return
        try:
            rid = id(receiver)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/image_pipeline.py:cancel_for_receiver fallo ignorado: %r", exc)
            return
        self._receiver_destroyed(rid)

    def cancel_for_receivers(self, receivers: Any) -> None:
        """Cancela las suscripciones de varios receptores (idempotente).

        Útil para cerrar una vista (p. ej. Ocio) sin drenar el servicio
        compartido: cada receptor pierde sus tokens y las cargas
        compartidas sobreviven si otro receptor sigue suscrito.
        """
        try:
            items = list(receivers or [])
        except TypeError:
            return
        seen: set[int] = set()
        for receiver in items:
            if receiver is None:
                continue
            try:
                rid = id(receiver)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("core/image_pipeline.py:cancel_for_receivers fallo ignorado: %r", exc)
                continue
            if rid in seen:
                continue
            seen.add(rid)
            self._receiver_destroyed(rid)
        self._check_drained()

    def has_token(self, token: str | None) -> bool:
        """True si el token sigue suscrito (solo hilo GUI).

        Las tarjetas lo usan para detectar suscripciones huérfanas: un
        token que ya no está aquí nunca recibirá callback (se descartó
        con su petición). Sin esta comprobación la tarjeta se queda con
        el placeholder para siempre tras un scroll rápido.
        """
        if not token:
            return False
        try:
            return token in self._subscriptions
        except (RuntimeError, AttributeError, TypeError):
            return False

    def invalidate(self, path: str) -> None:
        """Invalida una ruta exacta normalizada (sin prefijos ambiguos).

        Incrementa ``file_generation``, expulsa sus entradas LRU y marca
        muertas sus decodificaciones en vuelo. Los resultados antiguos se
        descartan aunque tamaño y mtime coincidan. No toca otras imágenes.
        """
        try:
            norm = normalize_path(path)
        except (OSError, ValueError):
            return
        with self._lock:
            self._file_generation[norm] = self._file_generation.get(norm, 0) + 1
        for key in [k for k in self._cache if k.split("|", 1)[0] == norm]:
            self._evict_key(key)
        with self._lock:
            for req_id, req in self._reqs.items():
                if req.get("path") == norm:
                    self._dead_reqs.add(req_id)

    def clear_cache(self) -> None:
        self._cache.clear()
        self._cache_bytes = 0

    def _own_state_empty(self) -> bool:
        """True si el estado propio del servicio no tiene trabajo pendiente."""
        if self._reqs or self._tasks:
            return False
        if self._inflight > 0 or self._pending_results > 0:
            return False
        if self._subscriptions or self._receiver_tokens:
            return False
        return True

    def _pool_threads_active(self) -> bool:
        """True si el pool tiene hilos activos (una sola lectura segura)."""
        try:
            return self._pool.activeThreadCount() != 0
        except RuntimeError:
            return False

    def _has_pending_work(self) -> bool:
        """Predicado único de trabajo pendiente (solo hilo GUI).

        Hay trabajo pendiente si existe cualquiera de: peticiones
        registradas, tareas vivas, contadores de vuelo o de resultados
        pendientes (cubren señales encoladas aunque el worker ya haya
        terminado), suscripciones activas, conjuntos de tokens por
        receptor o hilos del pool en ejecución. ``activeThreadCount``
        es solo una señal adicional, nunca la condición única.
        """
        return (not self._own_state_empty()) or self._pool_threads_active()

    @property
    def is_empty(self) -> bool:
        """True cuando no queda ningún trabajo pendiente ni entregable.

        Comparte predicado con ``_check_drained`` (ver
        ``_has_pending_work``): peticiones, tareas, vuelo, resultados
        pendientes, suscripciones, tokens por receptor e hilos del pool.
        """
        return not self._has_pending_work()

    @property
    def isEmpty(self) -> bool:  # compatibilidad duck-typed
        return self.is_empty

    def begin_drain(self) -> bool:
        """Cierra la admisión y drena cooperativamente (idempotente).

        La primera llamada fija ``_draining=True`` siempre, incluso en
        vacío, de modo que ninguna solicitud posterior pueda colarse;
        después cancela cooperativamente y emite ``drained`` una sola vez
        cuando el predicado único queda vacío. Las llamadas repetidas no
        reemiten. No bloquea el hilo GUI.
        """
        if self._drained_emitted:
            return True
        # Cerrar la admisión antes de cualquier otra cosa: request() se
        # ejecuta en el mismo hilo GUI, así que ninguna solicitud posterior
        # a este punto puede ser aceptada.
        self._draining = True
        self.cancel_all()
        self._check_drained()
        return self._drained_emitted

    def cancel_all(self) -> None:
        with self._lock:
            self._dead_reqs.update(self._reqs.keys())
        tokens = list(self._subscriptions.keys())
        self._subscriptions.clear()
        self._receiver_tokens.clear()
        # Desconexiones por handle (seguras: ver _track_receiver_token).
        # El receptor puede estar ya destruido (Qt ya retiró su conexión):
        # disconnect(handle) en ese caso es un no-op seguro.
        conns = list(self._receiver_slots.values())
        self._receiver_slots.clear()
        self._receiver_refs.clear()
        for conn in conns:
            self._disconnect_handle(conn)
        self._stats["cancelled"] += len(tokens)

    def stats(self) -> dict[str, Any]:
        data = dict(self._stats)
        data.update(
            {
                "current_bytes": self._cache_bytes,
                "peak_bytes": self._peak_bytes,
                "budget_bytes": self._budget,
                "inflight": self._inflight,
                "pending_results": self._pending_results,
                "subscriptions": len(self._subscriptions),
            }
        )
        return data

    # ------------------------------------------------------------------
    # Internos: workers (hilos) -> servicio
    # ------------------------------------------------------------------
    def _is_req_dead(self, req_id: str) -> bool:
        with self._lock:
            return req_id in self._dead_reqs

    def _emit_result(
        self, req_id: str, path: str, generation: int, image: QImage, cost: int
    ) -> None:
        try:
            self.result_ready.emit(req_id, self._req_key(req_id), path, generation, image, cost)
        except (RuntimeError, TypeError):
            # El finally del worker emite task_finished; aquí no se duplica.
            pass

    def _req_key(self, req_id: str) -> str:
        try:
            with self._lock:
                req = self._reqs.get(req_id)
                if req is None:
                    return ""
                return str(req.get("key", ""))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/image_pipeline.py:_req_key fallo ignorado: %r", exc)
            return ""

    def _emit_task_finished(self, req_id: str) -> None:
        try:
            self.task_finished.emit(req_id)
        except (RuntimeError, TypeError):
            pass

    # ------------------------------------------------------------------
    # Internos: solo hilo GUI (slots)
    # ------------------------------------------------------------------
    def _on_result(
        self, req_id: str, key: str, path: str, generation: int, image: QImage, cost: int
    ) -> None:
        self._pending_results = max(0, self._pending_results - 1)
        req = self._reqs.pop(req_id, None)
        task = self._tasks.pop(req_id, None)
        with self._lock:
            self._dead_reqs.discard(req_id)
        if task is not None:
            # autoDelete=False: el wrapper retenido en _tasks mantiene vivo
            # el C++ durante run(); al soltarlo aquí (run ya terminó: la
            # señal se emitió en su finally) el C++ se destruye una sola
            # vez, en el hilo GUI, sin doble-destrucción del pool.
            _ = task
        if (
            req is None
            or image is None
            or image.isNull()
            or self._draining
            or generation != self._file_generation.get(path, 0)
        ):
            self._stats["dropped_stale"] += 1 if req is not None else 0
            self._drop_req_tokens(req)
            self._check_drained()
            return
        from PySide6.QtGui import QPixmap

        try:
            pixmap = QPixmap.fromImage(image)
        except (RuntimeError, ValueError):
            self._stats["dropped_stale"] += 1
            self._drop_req_tokens(req)
            self._check_drained()
            return
        if pixmap.isNull():
            self._stats["dropped_stale"] += 1
            self._drop_req_tokens(req)
            self._check_drained()
            return
        self._store(key, pixmap, int(cost))
        tokens = list(req.get("tokens", ()))
        for token in tokens:
            self._deliver(token, pixmap, key)
        self._check_drained()

    def _on_task_finished(self, req_id: str) -> None:
        self._inflight = max(0, self._inflight - 1)
        task = self._tasks.pop(req_id, None)
        if task is not None:
            _ = task
        # Si la petición sigue registrada, su resultado nunca llegará
        # (fallo de lectura o cancelación): retirar y descartar.
        req = self._reqs.pop(req_id, None)
        with self._lock:
            self._dead_reqs.discard(req_id)
        if req is not None:
            self._pending_results = max(0, self._pending_results - 1)
            self._drop_req_tokens(req)
        self._check_drained()

    # ------------------------------------------------------------------
    # Entrega, caché y drenaje (solo hilo GUI)
    # ------------------------------------------------------------------
    def _track_receiver_token(self, receiver: QObject | None, receiver_id: int, token: str) -> None:
        """Registra un token y garantiza una sola conexión destroyed.

        La conexión se guarda como handle (QMetaObject.Connection) y se
        desconecta por handle cuando ya no quedan tokens. Motivo: en
        PySide6 6.12.0 con CPython 3.10, ``destroyed.disconnect(callable)``
        resta 1 al refcount del singleton ``True``; repetirlo por cada
        bind/unbind drena ese refcount hasta ``free(_Py_TrueStruct)`` y
        SIGABRT. ``QObject.disconnect(handle)`` no presenta el defecto
        (verificado empíricamente). El número de conexiones queda acotado
        por receptores vivos, no por operaciones acumuladas.
        """
        tokens = self._receiver_tokens.get(receiver_id)
        if tokens is None:
            tokens = set()
            self._receiver_tokens[receiver_id] = tokens
        tokens.add(token)
        if receiver_id in self._receiver_slots:
            return
        try:
            import weakref as _weakref

            self._receiver_refs[receiver_id] = _weakref.ref(receiver)
        except (TypeError, AttributeError):
            self._receiver_refs[receiver_id] = None
        try:
            slot = lambda _=None, _rid=receiver_id: self._receiver_destroyed(_rid)  # noqa: E731
            conn = receiver.destroyed.connect(slot)  # type: ignore[union-attr]
            # Retener el slot además del handle: si PySide no retiene el
            # callable, el GC lo liberaría y ``destroyed`` dejaría de
            # limpiar tokens (fuga + ``drained`` que nunca llega).
            self._receiver_slots[receiver_id] = (conn, slot)
        except (RuntimeError, TypeError, AttributeError):
            self._receiver_slots.pop(receiver_id, None)
            self._receiver_refs.pop(receiver_id, None)

    @staticmethod
    def _disconnect_handle(conn: Any) -> None:
        """Desconecta por handle, nunca por callable (ver arriba)."""
        try:
            handle = conn[0] if isinstance(conn, tuple) else conn
            QObject.disconnect(handle)  # type: ignore[arg-type]
        except (RuntimeError, TypeError, AttributeError):
            pass

    def _untrack_receiver_token(self, receiver_id: int, token: str) -> None:
        """Olvida un token y desconecta por handle si ya no quedan."""
        tokens = self._receiver_tokens.get(receiver_id)
        if tokens is None:
            return
        tokens.discard(token)
        if tokens:
            return
        self._receiver_tokens.pop(receiver_id, None)
        conn = self._receiver_slots.pop(receiver_id, None)
        self._receiver_refs.pop(receiver_id, None)
        if conn is not None:
            self._disconnect_handle(conn)

    def _deliver(self, token: str, pixmap: Any, key: str) -> None:
        sub = self._subscriptions.pop(token, None)
        if sub is None:
            self._stats["dropped_stale"] += 1
            return
        receiver_id = sub.get("receiver_id")
        if receiver_id is not None:
            self._untrack_receiver_token(receiver_id, token)
        callback_ref = sub.get("callback")
        callback = None
        if isinstance(callback_ref, tuple) and callback_ref[0] == "weak":
            try:
                callback = callback_ref[1]()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("core/image_pipeline.py:_deliver fallo ignorado: %r", exc)
                callback = None
            if callback is None:
                self._stats["dropped_stale"] += 1
                return
        else:
            callback = callback_ref[1] if isinstance(callback_ref, tuple) else callback_ref
        if callback is None:
            self._stats["dropped_stale"] += 1
            return
        try:
            callback(pixmap, key)
        except RuntimeError:
            # Receptor destruido entre la comprobación y la llamada.
            self._stats["dropped_stale"] += 1
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/image_pipeline.py:_deliver fallo ignorado: %r", exc)
            self._stats["dropped_stale"] += 1

    def _drop_req_tokens(self, req: dict[str, Any] | None) -> None:
        if not req:
            return
        for token in list(req.get("tokens", ())):
            sub = self._subscriptions.pop(token, None)
            if sub is None:
                continue
            self._stats["dropped_stale"] += 1
            receiver_id = sub.get("receiver_id")
            if receiver_id is not None:
                self._untrack_receiver_token(receiver_id, token)

    def _retire_empty_reqs(self) -> None:
        live_tokens: set[str] = set(self._subscriptions.keys())
        for req_id, req in list(self._reqs.items()):
            tokens = set(req.get("tokens", ())) & live_tokens
            req["tokens"] = tokens
            if not tokens:
                with self._lock:
                    self._dead_reqs.add(req_id)
                # La tarea encolada pero aún sin arrancar solo quemaría
                # un hilo del pool decodificando una imagen que nadie
                # espera (scroll rápido = cientos de estas). Se retira
                # de la cola y se liquidan sus contadores aquí mismo,
                # porque al no ejecutarse jamás emitirá task_finished.
                task = self._tasks.get(req_id)
                if task is not None:
                    try:
                        taken = self._pool.tryTake(task)
                    except (RuntimeError, TypeError, AttributeError):
                        taken = False
                    if taken:
                        self._tasks.pop(req_id, None)
                        self._reqs.pop(req_id, None)
                        with self._lock:
                            self._dead_reqs.discard(req_id)
                        self._inflight = max(0, self._inflight - 1)
                        self._pending_results = max(0, self._pending_results - 1)

    def _find_req_by_key(self, key: str) -> tuple[str | None, dict[str, Any] | None]:
        for req_id, req in self._reqs.items():
            if req.get("key") == key:
                return req_id, req
        return None, None

    def _receiver_destroyed(self, receiver_id: int) -> None:
        # Idempotente: la segunda llamada (p. ej. cancel_for_receiver tras
        # destroyed, o destroyed tras vaciado) es no-op. Nunca toca tokens
        # de otros receptores; las cargas compartidas sobreviven si les
        # quedan suscriptores y se marcan muertas si se quedan sin ellos.
        tokens = self._receiver_tokens.pop(receiver_id, None)
        self._receiver_slots.pop(receiver_id, None)
        self._receiver_refs.pop(receiver_id, None)
        if not tokens:
            self._check_drained()
            return
        for token in list(tokens):
            self._subscriptions.pop(token, None)
            self._stats["cancelled"] += 1
        self._retire_empty_reqs()
        self._check_drained()

    def _store(self, key: str, pixmap: Any, cost: int) -> None:
        old = self._cache.pop(key, None)
        if old is not None:
            try:
                self._cache_bytes -= int(old.get("cost", 0))
            except (TypeError, ValueError):
                pass
        self._cache[key] = {"pixmap": pixmap, "cost": max(0, int(cost))}
        self._cache_bytes += max(0, int(cost))
        if self._cache_bytes > self._peak_bytes:
            self._peak_bytes = self._cache_bytes
        while self._cache_bytes > self._budget and self._cache:
            oldest = next(iter(self._cache))
            self._evict_key(oldest)

    def _evict_key(self, key: str) -> None:
        entry = self._cache.pop(key, None)
        if entry is not None:
            try:
                self._cache_bytes -= int(entry.get("cost", 0))
            except (TypeError, ValueError):
                pass
            self._cache_bytes = max(0, self._cache_bytes)
            self._stats["evictions"] += 1

    def _only_pool_threads_pending(self) -> bool:
        """True si todo el estado propio está vacío y solo quedan hilos.

        Carrera conocida (B2): ``task_finished`` puede procesarse en el
        hilo GUI antes de que el worker salga del pool. En ese momento
        los contadores ya están a cero pero ``activeThreadCount() != 0``
        y ningún otro slot volverá a llamar a ``_check_drained``: sin
        reintento, ``drained`` no se emitiría nunca.
        """
        try:
            return self._own_state_empty() and self._pool_threads_active()
        except (RuntimeError, AttributeError):
            return False

    def _arm_drain_recheck(self) -> None:
        """Programa un re-chequeo diferido del drenaje (solo drenando).

        No es un sleep arbitrario ni oculta trabajo: ``drained`` solo se
        emite cuando el predicado único queda realmente vacío; el timer
        de un solo disparo (30 ms) simplemente vuelve a evaluar el
        predicado en el event loop, después de que los hilos en salida
        hayan tenido oportunidad de terminar. Sin llamadas bloqueantes
        en el hilo GUI y sin espera indefinida: los workers siempre
        terminan (``run()`` emite ``task_finished`` en ``finally``).
        """
        if self._drain_recheck_armed or self._drained_emitted:
            return
        if not self._draining:
            return
        self._drain_recheck_armed = True
        try:
            QTimer.singleShot(30, self._drain_recheck)
        except (RuntimeError, TypeError, AttributeError):
            self._drain_recheck_armed = False

    def _drain_recheck(self) -> None:
        """Slot del timer de re-chequeo: reevalúa y rearma si procede."""
        self._drain_recheck_armed = False
        try:
            self._check_drained()
        except (RuntimeError, AttributeError):
            pass

    def _check_drained(self) -> None:
        if not self._draining or self._drained_emitted:
            return
        if not self._own_state_empty():
            return
        # Una sola lectura de activeThreadCount por chequeo: si se leyera
        # dos veces (has_pending_work + only_pool_threads), un hilo que
        # sale del pool entre ambas dejaría has_pending=True y
        # only_pool=False, sin emitir drained ni armar recheck (TOCTOU).
        # Con una sola lectura, o se ve el hilo (se arma recheck) o no se
        # ve (se emite).
        if not self._pool_threads_active():
            self._emit_drained()
            return
        # Solo quedan hilos en salida: reevaluar en el event loop para
        # no perder el drenaje cuando ya no llegue otra señal.
        self._arm_drain_recheck()

    def _emit_drained(self) -> None:
        if self._drained_emitted:
            return
        self._drained_emitted = True
        self._drain_recheck_armed = False
        try:
            self.drained.emit()
        except RuntimeError:
            pass
