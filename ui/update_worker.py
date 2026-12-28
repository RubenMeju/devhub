"""Comprobación de actualizaciones en segundo plano (solo informativa).

El trabajo de red corre en un QThread dedicado para no bloquear la GUI
ni la bóveda. Nunca descarga, ejecuta ni modifica nada: solo produce
:class:`UpdateInfo` que la interfaz decide mostrar o no.

Fase 2 (auditoría 2026-12, oleada 4): movido desde
``core/update_worker.py`` — controlador QObject/QTimer puro sobre
``core.update_check``/``core.updater``.
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

from datetime import datetime, timezone
from typing import Any

from PySide6.QtCore import QObject, QThread, QTimer, Signal, Slot

from core.update_check import UpdateInfo, check_for_updates
from core.version import __version__

AUTO_CHECK_DELAY_MS = 8000
DEFAULT_INTERVAL_HOURS = 24
STOP_WAIT_MS = 3000


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class UpdateWorker(QObject):
    """Ejecuta ``check_for_updates`` en el hilo del controlador."""

    finished = Signal(object)  # UpdateInfo

    def __init__(self, current: str = __version__) -> None:
        super().__init__()
        self._current = current

    @Slot()
    def check(self) -> None:
        try:
            info = check_for_updates(current=self._current)
        except Exception as exc:  # noqa: BLE001 - nunca debe romper el hilo
            info = UpdateInfo(self._current, None, False, None, str(exc))
        self.finished.emit(info)


class UpdateController(QObject):
    """Orquesta comprobaciones automáticas y manuales.

    - Automática: una vez por arranque (con retardo), solo si está
      habilitada en la configuración y venció el intervalo de caché.
    - Manual: siempre consulta la red e informa del resultado.
    - Nunca muestra ventanas por falta de conexión en arranque.
    - ``stop()`` cancela la espera; callbacks tardíos se ignoran.
    """

    update_available = Signal(object)  # UpdateInfo con available=True
    manual_result = Signal(object)  # UpdateInfo (cualquier resultado)

    def __init__(
        self,
        parent: QObject | None = None,
        current: str = __version__,
        auto_delay_ms: int = AUTO_CHECK_DELAY_MS,
    ) -> None:
        super().__init__(parent)
        self._current = current
        self._auto_delay_ms = max(0, int(auto_delay_ms))
        self._thread: QThread | None = None
        self._worker: UpdateWorker | None = None
        self._active = True
        self._checking = False
        self._shown_this_session: set[str] = set()

    # -- ciclo de vida -------------------------------------------------
    def start_delayed(self) -> None:
        """Programa la comprobación automática tras el retardo."""
        QTimer.singleShot(self._auto_delay_ms, self.maybe_auto_check)

    def stop(self) -> None:
        """Cancela la espera; ignora callbacks tardíos. Idempotente."""
        self._active = False
        thread, self._thread = self._thread, None
        self._worker = None
        self._checking = False
        if thread is not None:
            try:
                thread.quit()
                thread.wait(STOP_WAIT_MS)
            except RuntimeError:
                pass

    # -- comprobaciones --------------------------------------------------
    def maybe_auto_check(self) -> None:
        """Automática: respeta habilitado, caché y silencio ante errores."""
        if not self._active or self._checking:
            return
        try:
            from core.config import load_config as _load

            cfg = _load()
        except Exception:  # noqa: BLE001 - sin red ni aviso
            return
        section = cfg.get("update_check")
        if not isinstance(section, dict):
            section = {}
        if not section.get("auto_check_enabled", True):
            return
        if not self._cache_expired(section):
            return
        self._launch(manual=False)

    def check_manual(self) -> None:
        """Manual: siempre consulta; el resultado llega por señales."""
        if not self._active or self._checking:
            return
        self._launch(manual=True)

    def _cache_expired(self, section: dict[str, Any]) -> bool:
        try:
            interval_h = float(section.get("check_interval_hours", DEFAULT_INTERVAL_HOURS))
        except (TypeError, ValueError):
            interval_h = DEFAULT_INTERVAL_HOURS
        if interval_h <= 0:
            return True
        last = str(section.get("last_check_iso") or "")
        if not last:
            return True
        try:
            last_dt = datetime.fromisoformat(last)
        except ValueError:
            return True
        if last_dt.tzinfo is None:
            last_dt = last_dt.replace(tzinfo=timezone.utc)
        delta = datetime.now(timezone.utc) - last_dt
        return delta.total_seconds() >= interval_h * 3600

    def _launch(self, manual: bool) -> None:
        self._checking = True
        thread = QThread(self)
        worker = UpdateWorker(self._current)
        worker.moveToThread(thread)
        thread.started.connect(worker.check)
        worker.finished.connect(
            lambda info: self._on_finished(info, manual=manual)
        )
        worker.finished.connect(thread.quit)
        thread.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        self._thread = thread
        self._worker = worker
        thread.start()

    def _on_finished(self, info: UpdateInfo, manual: bool) -> None:
        self._checking = False
        self._persist_last_check()
        if not self._active:
            return
        if manual:
            self.manual_result.emit(info)
            return
        if info.error is not None or not info.available or not info.latest:
            return
        if info.latest in self._shown_this_session:
            return
        if self._was_skipped(info.latest):
            return
        self._shown_this_session.add(info.latest)
        self.update_available.emit(info)

    # -- persistencia ----------------------------------------------------
    def _persist_last_check(self) -> None:
        try:
            from core.config import update_config as _update

            _update(lambda c: self._stamp(c))
        except Exception as exc:  # noqa: BLE001 - la caché es best-effort
            logger.debug("ui/update_worker.py: fallo ignorado %r", exc)

    @staticmethod
    def _stamp(config: dict[str, Any]) -> None:
        section = config.get("update_check")
        if not isinstance(section, dict):
            section = {}
            config["update_check"] = section
        section["last_check_iso"] = _now_iso()

    @staticmethod
    def _was_skipped(latest: str) -> bool:
        try:
            from core.config import load_config as _load

            section = _load().get("update_check")
            return isinstance(section, dict) and section.get("skipped_version") == latest
        except Exception:  # noqa: BLE001
            return False

    @staticmethod
    def mark_skipped(version: str) -> bool:
        """Persiste una versión omitida. Retorna False si falló."""
        try:
            from core.config import update_config as _update

            def _mut(config: dict[str, Any]) -> None:
                section = config.get("update_check")
                if not isinstance(section, dict):
                    section = {}
                    config["update_check"] = section
                section["skipped_version"] = str(version)

            _update(_mut)
            return True
        except Exception:  # noqa: BLE001
            return False
