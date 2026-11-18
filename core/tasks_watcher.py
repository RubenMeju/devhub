"""Cheap polling watcher for the shared task registry.

``QFileSystemWatcher`` is unreliable when files are replaced atomically, so
the registry is checked through a QTimer using its modification signature.
A small JSON file is cheap enough to poll once per second.
"""

from __future__ import annotations

from PySide6.QtCore import QObject, QTimer, Signal

from core.task_manager import TaskManager


class TasksWatcher(QObject):
    """Emit ``changed(tasks, error)`` whenever ``tasks.json`` changes."""

    changed = Signal(object, object)

    def __init__(
        self,
        manager: TaskManager,
        interval_ms: int = 1000,
        parent: QObject | None = None,
    ):
        super().__init__(parent)
        self.manager = manager
        try:
            interval = max(250, int(interval_ms))
        except (TypeError, ValueError):
            interval = 1000

        self._signature: object = object()
        self._last_error: str | None = None
        self._timer = QTimer(self)
        self._timer.setInterval(interval)
        self._timer.timeout.connect(self.poll)

    def start(self) -> None:
        self.poll(force=True)
        self._timer.start()

    def stop(self) -> None:
        self._timer.stop()

    def refresh(self) -> None:
        self.poll(force=True)

    def poll(self, force: bool = False) -> None:
        signature = self.manager.file_signature()
        tasks, error = self.manager.load_safe()

        if not force and signature == self._signature and error == self._last_error:
            return

        self._signature = signature
        self._last_error = error
        self.changed.emit(tasks, error)
