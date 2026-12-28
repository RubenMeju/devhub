"""Registro de QThreads TMDB activos y apagado diferido (Fase 2C, C3).

(Fase 2, auditoría 2026-12, oleada 4: movido desde
``core/tmdb_worker_registry.py`` — QObject puro sin lógica de negocio.)

El registro es propiedad de la aplicación (padre: ``QApplication``),
no de ``MainWindow`` ni de las pestañas: sobrevive a su destrucción y
vive hasta que el último trabajador termina. Garantiza que
``QApplication.quit()`` solo se pida con el registro vacío, de modo
que ningún QThread se destruye en marcha y ningún ``deleteLater()``
queda pendiente sin event loop.

Protocolo:
- Cada hilo TMDB se registra al arrancar y se da de baja en ``finished``.
- Al solicitar la salida (``request_quit``), si el registro no está
  vacío, la ventana se oculta y se espera de forma asíncrona (sin
  bloquear la GUI, sin ``terminate()``, sin esperas indefinidas).
- Al vaciarse emite ``drained`` una sola vez; el dueño conecta esa
  señal al ``quit()`` definitivo (con un turno de loop intermedio para
  que los ``deleteLater`` se entreguen).
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

from PySide6.QtCore import QObject, Qt, QThread, Signal, QTimer, qWarning


class TmdbWorkerRegistry(QObject):
    """Propietario de aplicación para los QThreads TMDB activos."""

    drained = Signal()

    # Rondas del failsafe: tras la última, el registro sigue esperando
    # las señales reales ``finished`` sin forzar nada (H-2C-01).
    FAILSAFE_MAX_ROUNDS = 2

    def __init__(
        self,
        parent: QObject | None = None,
        failsafe_timeout_s: float = 30.0,
    ):
        super().__init__(parent)
        self._threads: set[QThread] = set()
        self._draining = False
        self._drained_emitted = False
        self._failsafe_timeout_s = max(0.0, float(failsafe_timeout_s))
        self._failsafe_timer: QTimer | None = None
        self._failsafe_rounds = 0
        # Registro observable del failsafe (solo conteos y nombres de
        # clase: jamás claves, tokens ni rutas). Útil para diagnóstico
        # y pruebas sin depender de quejas de Qt.
        self._failsafe_log: list[str] = []

    # ------------------------------------------------------------------
    # Estado
    # ------------------------------------------------------------------
    @property
    def is_empty(self) -> bool:
        return not self._threads

    @property
    def is_draining(self) -> bool:
        return self._draining

    @property
    def active_count(self) -> int:
        return len(self._threads)

    @property
    def failsafe_tripped(self) -> bool:
        """True si el failsafe se ha disparado al menos una vez."""
        return self._failsafe_rounds > 0

    @property
    def failsafe_rounds(self) -> int:
        return self._failsafe_rounds

    @property
    def failsafe_log(self) -> list[str]:
        return list(self._failsafe_log)

    # ------------------------------------------------------------------
    # Registro
    # ------------------------------------------------------------------
    def track(self, thread: QThread) -> bool:
        """Registra un hilo en marcha; lo da de baja en ``finished``.

        Usa bound methods (no lambdas) para que ``UniqueConnection``
        funcione; doble ``track()`` no duplica conexiones ni refs.

        Fase H-2C-03: si el registro está drenando, rechaza el worker
        (devuelve False) sin registrarlo ni conectar nada. Los llamantes
        NO deben iniciar un hilo rechazado.
        """
        if self._draining:
            return False
        if thread in self._threads:
            return True
        self._threads.add(thread)
        try:
            thread.finished.connect(
                self._on_thread_finished,
                Qt.ConnectionType.UniqueConnection,
            )
        except (RuntimeError, TypeError):
            try:
                thread.finished.connect(self._on_thread_finished)
            except RuntimeError:
                self._threads.discard(thread)
                return False
        try:
            thread.finished.connect(
                thread.deleteLater,
                Qt.ConnectionType.UniqueConnection,
            )
        except (RuntimeError, TypeError):
            try:
                thread.finished.connect(thread.deleteLater)
            except RuntimeError:
                pass
        return True

    def _on_thread_finished(self) -> None:
        thread = self.sender()
        if isinstance(thread, QThread):
            self.untrack(thread)

    def untrack(self, thread: QThread) -> None:
        """Da de baja un hilo; emite ``drained`` al vaciarse en drenaje."""
        self._threads.discard(thread)
        if self._draining and not self._threads and not self._drained_emitted:
            self._drained_emitted = True
            try:
                if self._failsafe_timer is not None:
                    self._failsafe_timer.stop()
            except RuntimeError:
                pass
            self.drained.emit()

    # ------------------------------------------------------------------
    # Drenaje
    # ------------------------------------------------------------------
    def cancel_all(self) -> None:
        """Pide cancelación cooperativa a todos (idempotente, no espera)."""
        for thread in list(self._threads):
            cancel = getattr(thread, "cancel", None)
            if callable(cancel):
                try:
                    cancel()
                except Exception as exc:  # noqa: BLE001 - cancelación best-effort en apagado
                    logger.debug("ui/tmdb_worker_registry.py: fallo ignorado %r", exc)
            abort = getattr(thread, "abort", None)
            if callable(abort):
                try:
                    abort()
                except Exception as exc:  # noqa: BLE001 - cancelación best-effort en apagado
                    logger.debug("ui/tmdb_worker_registry.py: fallo ignorado %r", exc)
            if isinstance(thread, QThread):
                try:
                    thread.requestInterruption()
                except RuntimeError:
                    pass  # hilo ya destruido

    def begin_drain(self) -> bool:
        """Inicia el drenaje: cancela todo. Devuelve True si ya está vacío.

        No espera: el vaciado se comunica vía ``drained``. Como red de
        seguridad ante un bloqueo patológico (p. ej. socket colgado más
        allá de su timeout), un temporizador actúa como alarma durante
        ``FAILSAFE_MAX_ROUNDS`` rondas: registra el evento, reintenta
        ``cancel_all()`` y sigue esperando los ``finished`` reales.

        Invariante (H-2C-01): ``drained`` solo se emite con el registro
        vacío. El failsafe jamás provoca un cierre con workers activos,
        jamás usa ``terminate()`` y jamás destruye hilos.
        """
        self._draining = True
        self.cancel_all()
        if not self._threads and not self._drained_emitted:
            self._drained_emitted = True
            return True
        if self._failsafe_timeout_s > 0 and not self._drained_emitted:
            try:
                timer = QTimer(self)
                timer.setSingleShot(True)
                timer.timeout.connect(self._on_failsafe_timeout)
                timer.start(int(self._failsafe_timeout_s * 1000))
                self._failsafe_timer = timer
            except RuntimeError:
                pass
        return False

    def _pending_description(self) -> str:
        """Nombres de clase de los workers pendientes (sin secretos)."""
        try:
            names = sorted(type(t).__name__ for t in self._threads)
        except RuntimeError:
            names = ["?"]
        return ",".join(names) if names else "-"

    def _note_failsafe(self, message: str) -> None:
        self._failsafe_log.append(message)
        try:
            qWarning(f"devhub: {message}")
        except RuntimeError:
            pass

    def _on_failsafe_timeout(self) -> None:
        """Alarma + recuperación, nunca cierre forzado (H-2C-01).

        Si quedan workers: registra el evento, reintenta la cancelación
        y rearma (hasta FAILSAFE_MAX_ROUNDS). Agotadas las rondas, deja
        de rearmar y sigue esperando los ``finished`` reales: la app
        permanece oculta hasta el vaciado. Nunca emite ``drained`` con
        hilos activos.
        """
        if self._drained_emitted or not self._threads:
            return
        self._failsafe_rounds += 1
        pending = self._pending_description()
        self._note_failsafe(
            f"drain failsafe ronda {self._failsafe_rounds}/"
            f"{self.FAILSAFE_MAX_ROUNDS}: {len(self._threads)} "
            f"worker(s) pendiente(s) [{pending}]"
        )
        self.cancel_all()
        if self._failsafe_rounds < self.FAILSAFE_MAX_ROUNDS:
            try:
                timer = self._failsafe_timer
                if timer is None:
                    timer = QTimer(self)
                    timer.setSingleShot(True)
                    timer.timeout.connect(self._on_failsafe_timeout)
                    self._failsafe_timer = timer
                timer.start(int(self._failsafe_timeout_s * 1000))
            except RuntimeError:
                pass
