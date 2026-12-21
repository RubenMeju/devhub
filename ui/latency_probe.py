"""Sonda de latencia TCP en hilo propio (Fase C, opt-in).

``LatencyProbe`` vive fuera de ``MetricsCollector.collect()`` para que
un timeout nunca retrase CPU/RAM (~1,5 s). Emite ``latency_ready(ms)``
con ``float`` o ``None`` (sin respuesta). Cancelación limpia con
:meth:`stop` (llamar desde ``MainWindow.shutdown``).

Fase 2 (auditoría 2026-12): movido desde ``core/net_latency.py`` —
es un wrapper QThread puro (la lógica de sonda sigue en
``core.netstats.probe_tcp``), patrón ``core/stats`` + ``ui/stats_view``.
"""

from __future__ import annotations

import logging

import threading

from PySide6.QtCore import QThread, Signal

logger = logging.getLogger(__name__)
PROBE_INTERVAL_S = 5.0
PROBE_TIMEOUT_S = 1.0


class LatencyProbe(QThread):
    """Bucle de sonda TCP cada ~5 s. Nunca bloquea la UI."""

    latency_ready = Signal(object)
    latency_failed = Signal(str)

    def __init__(
        self,
        host: str,
        port: int,
        interval_s: float = PROBE_INTERVAL_S,
        timeout_s: float = PROBE_TIMEOUT_S,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._host = str(host or "")
        self._port = int(port)
        try:
            self._interval = max(1.0, float(interval_s))
        except (TypeError, ValueError):
            self._interval = PROBE_INTERVAL_S
        try:
            self._timeout = float(timeout_s)
        except (TypeError, ValueError):
            self._timeout = PROBE_TIMEOUT_S
        self._stop_event = threading.Event()
        # Modo cine: sondeo suspendido sin destruir el hilo (se reanuda
        # al salir de pantalla completa). False por defecto.
        self._paused = False

    def pause(self) -> None:
        """Suspende el sondeo (modo cine) sin parar el hilo. Nunca lanza."""
        try:
            self._paused = True
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/latency_probe.py:pause fallo ignorado: %r", exc)

    def resume(self) -> None:
        """Reanuda el sondeo tras una pausa. Nunca lanza."""
        try:
            self._paused = False
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/latency_probe.py:resume fallo ignorado: %r", exc)

    @property
    def is_paused(self) -> bool:
        try:
            return bool(self._paused)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/latency_probe.py:is_paused fallo ignorado: %r", exc)
            return False

    def stop(self) -> None:
        """Pide parada y espera como máximo ~3 s. Nunca lanza."""
        try:
            self._stop_event.set()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/latency_probe.py:stop fallo ignorado: %r", exc)
        try:
            self.wait(3000)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/latency_probe.py:stop fallo ignorado: %r", exc)

    def run(self) -> None:  # noqa: N802 - Qt API
        try:
            from core.netstats import probe_tcp
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/latency_probe.py:run fallo ignorado: %r", exc)
            try:
                self.latency_failed.emit("Sonda no disponible.")
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/latency_probe.py:run fallo ignorado: %r", exc)
            return
        while not self._stop_event.is_set():
            if self._paused:
                # Modo cine: no sondear ni emitir hasta reanudar
                # (sondeo barato de la bandera cada 250 ms).
                if self._stop_event.wait(0.25):
                    break
                continue
            try:
                ms, _error = probe_tcp(self._host, self._port, self._timeout)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/latency_probe.py:run fallo ignorado: %r", exc)
                ms = None
            try:
                self.latency_ready.emit(ms)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/latency_probe.py:run fallo ignorado: %r", exc)
            try:
                if self._stop_event.wait(self._interval):
                    break
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/latency_probe.py:run fallo ignorado: %r", exc)
                break
