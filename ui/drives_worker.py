"""Recogida asíncrona de unidades con caché TTL (sin bloquear la GUI).

``DrivesFetchThread`` ejecuta ``collect_drives()`` una sola vez en un
hilo Qt y entrega dicts serializables vía señales. ``DrivesCache``
vive en el hilo GUI (propiedad de ``MainWindow``): decide si servir
caché, si pedir un fetch y evita duplicados mientras hay uno en
curso. No toca el ciclo de 1,5 s del ``MonitorThread``.

Fase 2 (auditoría 2026-12): movido desde ``core/drives_worker.py`` —
es un wrapper Qt/QObject puro sobre ``core.drives_info`` (patrón
``stats``/``stats_view``); ``core/`` queda libre de Qt en este módulo.
"""

from __future__ import annotations

import time

from PySide6.QtCore import QObject, QThread, Signal


DRIVES_CACHE_TTL_S = 20.0


class DrivesFetchThread(QThread):
    """One-shot: recoge unidades una vez y termina."""

    finished_ok = Signal(list)
    failed = Signal(str)

    def run(self) -> None:  # noqa: D401 - QThread entry point
        try:
            from core.drives_info import collect_drives

            drives = collect_drives()
            payload = [d.to_dict() for d in drives]
        except Exception as exc:  # noqa: BLE001 - worker: todo fallo va por failed, nunca crashea el hilo
            try:
                self.failed.emit(f"No se pudieron leer las unidades: {exc}")
            except RuntimeError:
                pass
            return
        try:
            self.finished_ok.emit(payload)
        except RuntimeError:
            pass


class DrivesCache(QObject):
    """Caché TTL + guarda anti-duplicados para unidades.

    Emite ``drives_ready(list[dict])`` tanto desde caché como desde
    el worker, y ``drives_failed(str)`` ante fallo global. El
    consumidor (``MainWindow``) conecta estas señales una vez.
    """

    drives_ready = Signal(list)
    drives_failed = Signal(str)

    def __init__(self, ttl_s: float = DRIVES_CACHE_TTL_S, parent=None):
        super().__init__(parent)
        self._ttl = max(1.0, float(ttl_s))
        self._cached: list | None = None
        self._cached_at = 0.0
        self._fetching = False
        self._thread: DrivesFetchThread | None = None

    @property
    def is_fetching(self) -> bool:
        return self._fetching

    def cached(self) -> list | None:
        """Caché válida o ``None`` si caducó/vacía."""
        if self._cached is None:
            return None
        if time.monotonic() - self._cached_at > self._ttl:
            return None
        return list(self._cached)

    def request(self, force: bool = False) -> None:
        """Pide unidades: sirve caché o lanza un fetch (sin duplicar)."""
        if self._fetching:
            return
        if not force:
            hit = self.cached()
            if hit is not None:
                try:
                    self.drives_ready.emit(hit)
                except RuntimeError:
                    pass
                return
        self._start_fetch()

    def _start_fetch(self) -> None:
        if self._fetching:
            return
        thread = DrivesFetchThread(self)
        try:
            thread.finished_ok.connect(self._on_ok)
            thread.failed.connect(self._on_failed)
            thread.finished.connect(self._on_finished)
        except (RuntimeError, TypeError):
            pass
        self._thread = thread
        self._fetching = True
        thread.start()

    def _on_ok(self, payload: list) -> None:
        try:
            data = list(payload) if isinstance(payload, list) else []
        except (TypeError, ValueError):
            data = []
        self._cached = data
        self._cached_at = time.monotonic()
        try:
            self.drives_ready.emit(list(data))
        except RuntimeError:
            pass

    def _on_failed(self, message: str) -> None:
        try:
            self.drives_failed.emit(str(message))
        except RuntimeError:
            pass

    def _on_finished(self) -> None:
        self._fetching = False
        thread, self._thread = self._thread, None
        if thread is not None:
            try:
                thread.deleteLater()
            except RuntimeError:
                pass

    def shutdown(self, timeout_ms: int = 5000) -> None:
        """Espera al fetch en curso (llamar desde MainWindow.shutdown).

        Si el hilo no termina en ``timeout_ms`` NO se suelta la
        referencia: sigue siendo hijo de la caché y su señal
        ``finished`` liberará el objeto vía ``_on_finished`` al
        terminar de verdad (sin ``deleteLater`` perdido ni emisiones
        tardías: los resultados se desconectan).
        """
        thread = self._thread
        if thread is None:
            self._fetching = False
            return
        stopped = True
        try:
            stopped = not thread.isRunning() or bool(thread.wait(timeout_ms))
        except RuntimeError:
            stopped = True  # ya destruido
        if stopped:
            self._fetching = False
            self._thread = None
            try:
                thread.deleteLater()
            except RuntimeError:
                pass
            return
        for signal in (thread.finished_ok, thread.failed):
            try:
                signal.disconnect()
            except (RuntimeError, TypeError):
                pass
