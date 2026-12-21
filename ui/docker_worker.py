"""Worker QThread de acciones Docker (Fase 2, auditoría 2026-12, oleada 4).

Extraído de ``core.docker_actions`` tal cual: la validación de nombres
y la ejecución subprocess acotada quedan en ``core`` (lógica pura,
sin Qt); aquí solo el harness de hilo + señal.
"""

from __future__ import annotations

import logging

from typing import Any

from PySide6.QtCore import QThread, Signal

from core.docker_actions import (
    ACTIONS,
    LOGS_DEFAULT_TAIL,
    ActionResult,
    container_logs,
)


logger = logging.getLogger(__name__)
class DockerActionWorker(QThread):
    """Ejecuta una acción Docker (o logs) sin bloquear la UI."""

    action_finished = Signal(dict)

    def __init__(
        self,
        kind: str,
        name: str,
        known: Any = None,
        parent=None,
        tail: int = LOGS_DEFAULT_TAIL,
        timestamps: bool = False,
    ) -> None:
        super().__init__(parent)
        self._kind = str(kind)
        self._name = str(name)
        self._known = set(known) if known is not None else None
        self._tail = tail
        self._timestamps = bool(timestamps)

    def run(self) -> None:  # noqa: N802 - Qt API
        try:
            if self._kind == "logs":
                result = container_logs(
                    self._name,
                    known=self._known,
                    tail=self._tail,
                    timestamps=self._timestamps,
                )
            else:
                func = ACTIONS.get(self._kind)
                if func is None:
                    result = ActionResult(ok=False, message="Acción no válida.")
                else:
                    result = func(self._name, known=self._known)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/docker_worker.py:run fallo ignorado: %r", exc)
            result = ActionResult(ok=False, message=f"Fallo inesperado: {exc}")
        try:
            self.action_finished.emit(
                {
                    "kind": self._kind,
                    "name": self._name,
                    "ok": bool(result.ok),
                    "message": str(result.message),
                    "output": str(result.output or ""),
                }
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/docker_worker.py:run fallo ignorado: %r", exc)
