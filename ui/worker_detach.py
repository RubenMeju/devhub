"""Desvinculado seguro de workers QThread al cerrar su dueño (Fase 2).

Un único helper para lo que antes eran tres implementaciones
(ocio_workers, settings_dialog, docker_logs_dialog): al cerrar un
diálogo/pestaña con un worker en marcha, hay que desconectar sus
señales de resultado, quitarle el padre y conservar una referencia
fuerte hasta que ``finished`` llegue — si no, Qt destruye el
``QThread`` en ejecución («Destroyed while running»). Si el hilo
ya terminó antes de conectar ``finished``, se libera en el acto
(la señal ya emitida no volvería a dispararse).
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QThread

#: Referencias fuertes a workers desvinculados en marcha.
_DETACHED_WORKERS: set[QThread] = set()


def detach_running_worker(worker: QThread, *signals: Any) -> None:
    """Desconecta ``signals``, desparenta y libera al terminar.

    Nunca lanza: cualquier fallo de Qt (hilo ya destruido) se ignora.
    """
    _DETACHED_WORKERS.add(worker)
    for signal in signals:
        try:
            signal.disconnect()
        except (RuntimeError, TypeError):
            pass

    def _release(_ref: QThread = worker) -> None:
        _DETACHED_WORKERS.discard(_ref)
        try:
            _ref.deleteLater()
        except RuntimeError:
            pass

    try:
        worker.finished.connect(_release)
    except (RuntimeError, TypeError):
        pass
    try:
        worker.setParent(None)
    except RuntimeError:
        pass
    try:
        if not worker.isRunning():
            _release()
    except RuntimeError:
        pass
