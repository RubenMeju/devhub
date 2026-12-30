"""Worker QThread y controlador de acciones sobre procesos.

La lógica pura vive en ``core.process_actions``; aquí solo el harness
de hilo (``ProcessActionWorker``) y el flujo común de UI
(``ProcessActionController``): confirmación, bloqueo de botones
mientras actúa, oferta de «Forzar cierre» si el proceso no responde y
aviso de errores. Lo comparten el panel del Dashboard y el
Administrador de procesos.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from typing import Any

from PySide6.QtCore import QObject, QThread, Signal
from PySide6.QtWidgets import QMessageBox, QWidget

from core.process_actions import (
    ProcessActionResult,
    coerce_pid,
    protected_reason,
    terminate_process,
)
from ui.worker_detach import detach_running_worker

logger = logging.getLogger(__name__)


def _normalize_targets(targets: Sequence[Any] | None) -> list[dict[str, Any]]:
    """Normaliza las filas seleccionadas a ``{pid, name, create_time}``."""
    clean: list[dict[str, Any]] = []
    if not targets:
        return clean
    seen: set[int] = set()
    try:
        iterator = list(targets)
    except TypeError:
        return clean
    for target in iterator:
        if not isinstance(target, dict):
            continue
        pid = coerce_pid(target.get("pid"))
        if pid is None or pid in seen:
            continue
        seen.add(pid)
        create_time: float | None
        try:
            raw_ct = target.get("create_time")
            create_time = float(raw_ct) if raw_ct is not None else None
        except (TypeError, ValueError):
            create_time = None
        clean.append(
            {
                "pid": pid,
                "name": str(target.get("name") or "").strip(),
                "create_time": create_time,
            }
        )
    return clean


def _describe_targets(targets: list[dict[str, Any]]) -> str:
    if len(targets) == 1:
        item = targets[0]
        name = item.get("name") or "PID"
        return f"«{name}» (PID {item.get('pid')})"
    names = [f"{item.get('name') or 'PID'} ({item.get('pid')})" for item in targets[:3]]
    text = ", ".join(names)
    if len(targets) > 3:
        text += f" y {len(targets) - 3} más"
    return f"{len(targets)} procesos: {text}"


class ProcessActionWorker(QThread):
    """Termina (o fuerza el cierre de) uno o varios procesos fuera del hilo UI."""

    action_finished = Signal(dict)

    def __init__(
        self,
        targets: Sequence[dict[str, Any]],
        force: bool = False,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._targets = _normalize_targets(targets)
        self._force = bool(force)

    def run(self) -> None:  # noqa: N802 - Qt API
        results: list[dict[str, Any]] = []
        for target in self._targets:
            pid = target.get("pid")
            name = str(target.get("name") or "")
            create_time = target.get("create_time")
            try:
                result = terminate_process(
                    pid,
                    expected_name=name or None,
                    expected_create_time=create_time,
                    force=self._force,
                )
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/process_worker.py:run fallo ignorado: %r", exc)
                result = ProcessActionResult(False, f"Fallo inesperado: {exc}")
            results.append(
                {
                    "pid": pid,
                    "name": name,
                    "create_time": create_time,
                    "ok": bool(result.ok),
                    "message": str(result.message),
                    "still_running": bool(result.still_running),
                }
            )
        payload = {
            "force": self._force,
            "results": results,
            "ok": all(bool(item.get("ok")) for item in results),
        }
        try:
            self.action_finished.emit(payload)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/process_worker.py:run fallo ignorado: %r", exc)


class ProcessActionController(QObject):
    """Confirmación + worker + reintento «forzar cierre» para un host UI."""

    busy_changed = Signal(bool)
    finished = Signal()

    def __init__(
        self,
        widget: QWidget,
        refresh: Callable[[], None] | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent if parent is not None else widget)
        self._widget = widget
        self._refresh = refresh
        self._workers: set[ProcessActionWorker] = set()
        self._busy = False

    @property
    def busy(self) -> bool:
        return self._busy

    def request(self, targets: Sequence[Any] | None, force: bool = False) -> bool:
        """Pide confirmación y lanza la acción. True si arrancó el worker."""
        try:
            if self._busy:
                return False
            clean = _normalize_targets(targets)
            if not clean:
                return False
            for item in clean:
                reason = protected_reason(item.get("pid"))
                if reason is not None:
                    self._warn("Procesos", reason)
                    return False
            if not self._confirm(clean, force):
                return False
            self._start(clean, force)
            return True
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/process_worker.py:request fallo ignorado: %r", exc)
            return False

    def shutdown(self) -> None:
        """Desvincula workers en marcha (cierre del diálogo / app). Nunca lanza."""
        try:
            for worker in list(self._workers):
                detach_running_worker(worker, worker.action_finished)
            self._workers.clear()
            self._set_busy(False)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/process_worker.py:shutdown fallo ignorado: %r", exc)

    # ------------------------------------------------------------------
    # Internos
    # ------------------------------------------------------------------
    def _confirm(self, targets: list[dict[str, Any]], force: bool) -> bool:
        try:
            verb = "Forzar el cierre de" if force else "Terminar"
            title = "Forzar cierre" if force else "Terminar proceso"
            extra = "\n\nSe perderán los datos no guardados." if force else ""
            answer = QMessageBox.question(
                self._widget,
                title,
                f"¿{verb} {_describe_targets(targets)}?{extra}",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            return answer == QMessageBox.StandardButton.Yes
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/process_worker.py:_confirm fallo ignorado: %r", exc)
            return False

    def _confirm_force(self, results: list[dict[str, Any]]) -> bool:
        try:
            targets = [
                {
                    "pid": item.get("pid"),
                    "name": item.get("name"),
                    "create_time": item.get("create_time"),
                }
                for item in results
            ]
            answer = QMessageBox.question(
                self._widget,
                "Forzar cierre",
                "¿Forzar el cierre de "
                f"{_describe_targets(targets)}?\n\n"
                "No respondió al cierre ordenado. Se perderán los datos "
                "no guardados.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            return answer == QMessageBox.StandardButton.Yes
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/process_worker.py:_confirm_force fallo ignorado: %r", exc)
            return False

    def _warn(self, title: str, text: str) -> None:
        try:
            QMessageBox.warning(self._widget, title, text)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/process_worker.py:_warn fallo ignorado: %r", exc)

    def _start(self, targets: list[dict[str, Any]], force: bool) -> None:
        self._set_busy(True)
        worker = ProcessActionWorker(targets, force=force)
        self._workers.add(worker)
        worker.action_finished.connect(self._on_action_finished)
        worker.finished.connect(worker.deleteLater)
        worker.finished.connect(lambda w=worker: self._forget_worker(w))
        worker.start()

    def _forget_worker(self, worker: ProcessActionWorker) -> None:
        try:
            self._workers.discard(worker)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/process_worker.py:_forget_worker fallo ignorado: %r", exc)

    def _set_busy(self, busy: bool) -> None:
        if busy == self._busy:
            return
        self._busy = busy
        try:
            self.busy_changed.emit(busy)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/process_worker.py:_set_busy fallo ignorado: %r", exc)

    def _notify_refresh(self) -> None:
        if self._refresh is None:
            return
        try:
            self._refresh()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/process_worker.py:_notify_refresh fallo ignorado: %r", exc)

    def _on_action_finished(self, payload: Any) -> None:
        try:
            data = dict(payload) if isinstance(payload, dict) else {}
            force = bool(data.get("force"))
            raw_results = data.get("results")
            results = [
                dict(item)
                for item in (raw_results if isinstance(raw_results, list) else [])
                if isinstance(item, dict)
            ]
            self._set_busy(False)

            still = [
                item
                for item in results
                if bool(item.get("still_running")) and not bool(item.get("ok"))
            ]
            if still and not force and self._confirm_force(still):
                self._start(
                    [
                        {
                            "pid": item.get("pid"),
                            "name": item.get("name"),
                            "create_time": item.get("create_time"),
                        }
                        for item in still
                    ],
                    force=True,
                )
                self._notify_refresh()
                return

            if still and not force:
                errors = [
                    item
                    for item in results
                    if not bool(item.get("ok")) and not bool(item.get("still_running"))
                ]
            else:
                errors = [item for item in results if not bool(item.get("ok"))]
            if errors:
                lines = []
                for item in errors:
                    name = str(item.get("name") or "Proceso")
                    pid = item.get("pid")
                    message = str(item.get("message") or "No se pudo terminar.")
                    lines.append(f"• {name} (PID {pid}): {message}")
                self._warn("Procesos", "\n".join(lines))

            self._notify_refresh()
            try:
                self.finished.emit()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/process_worker.py:_on_action_finished fallo ignorado: %r", exc)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/process_worker.py:_on_action_finished fallo ignorado: %r", exc)
            self._set_busy(False)
