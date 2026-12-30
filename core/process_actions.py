"""Acciones seguras sobre procesos del sistema (terminar / forzar cierre).

Lógica pura sin Qt (testeable), al estilo de ``core.docker_actions``:
valida el PID, bloquea procesos protegidos (DevHub, su árbol de
lanzadores y los del sistema), comprueba la identidad (``create_time``
y nombre) para no matar otro proceso si el PID fue reutilizado y
ejecuta ``terminate``/``kill`` con espera acotada. El ``QThread`` que
lo invoca vive en ``ui/process_worker.py``.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Any

import psutil

from core.platform_utils import is_windows

_logger = logging.getLogger(__name__)

#: Espera por defecto tras pedir el cierre ordenado (segundos).
TERMINATE_WAIT_S = 3.0
#: Tolerancia al comparar ``create_time`` (evita falsos positivos por
#: redondeo de la plataforma; una reutilización real de PID difiere más).
CREATE_TIME_TOLERANCE_S = 1.0

_PERMISSION_MESSAGE = (
    "Sin permisos para terminar este proceso. Puede requerir permisos de administrador/root."
)


@dataclass
class ProcessActionResult:
    """Resultado estructurado (mensaje legible, nunca técnico crudo)."""

    ok: bool
    message: str
    #: True si el proceso sigue vivo tras el intento (ofrecer forzar).
    still_running: bool = False


_ANCESTOR_PIDS_CACHE: frozenset[int] | None = None


def coerce_pid(value: Any) -> int | None:
    """Convierte un PID a entero positivo; ``None`` si no es válido."""
    if isinstance(value, bool):
        return None
    try:
        pid = int(value)
    except (TypeError, ValueError):
        return None
    return pid if pid > 0 else None


def _ancestor_pids() -> frozenset[int]:
    """PID de DevHub y de toda su cadena de lanzadores (se cachea)."""
    global _ANCESTOR_PIDS_CACHE
    if _ANCESTOR_PIDS_CACHE is not None:
        return _ANCESTOR_PIDS_CACHE
    pids: set[int] = {os.getpid()}
    try:
        pids.add(os.getppid())
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        _logger.debug("core/process_actions.py:_ancestor_pids fallo ignorado: %r", exc)
    try:
        for parent in psutil.Process().parents():
            pids.add(int(parent.pid))
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        _logger.debug("core/process_actions.py:_ancestor_pids fallo ignorado: %r", exc)
    _ANCESTOR_PIDS_CACHE = frozenset(pid for pid in pids if pid > 0)
    return _ANCESTOR_PIDS_CACHE


def _system_pids() -> frozenset[int]:
    """PIDs del sistema que nunca deben terminarse."""
    if is_windows():
        return frozenset({0, 4})
    return frozenset({1})


def protected_pids() -> frozenset[int]:
    """Conjunto de PIDs protegidos (DevHub, lanzadores y sistema)."""
    return _ancestor_pids() | _system_pids()


def protected_reason(pid: Any) -> str | None:
    """Motivo legible si el PID no se puede terminar; ``None`` si es apto."""
    parsed = coerce_pid(pid)
    if parsed is None:
        return "PID no válido."
    if parsed == os.getpid():
        return "No se puede terminar el propio DevHub."
    if parsed in _ancestor_pids():
        return "No se puede terminar un proceso del que depende DevHub."
    if parsed in _system_pids():
        return "Proceso del sistema protegido."
    return None


def _identity_problem(
    proc: Any,
    expected_name: str | None,
    expected_create_time: float | None,
) -> ProcessActionResult | None:
    """Valida que el PID siga siendo el mismo proceso que vio la UI."""
    if expected_create_time is not None:
        try:
            expected_ct = float(expected_create_time)
        except (TypeError, ValueError):
            expected_ct = None
        if expected_ct is not None:
            try:
                actual_ct = float(proc.create_time())
            except psutil.NoSuchProcess:
                return ProcessActionResult(True, "El proceso ya no existe.")
            except (psutil.Error, OSError, TypeError, ValueError):
                actual_ct = None
            if actual_ct is not None and abs(actual_ct - expected_ct) > CREATE_TIME_TOLERANCE_S:
                return ProcessActionResult(False, "El PID fue reutilizado por otro proceso.")
    if expected_name:
        try:
            actual_name = str(proc.name() or "")
        except psutil.NoSuchProcess:
            return ProcessActionResult(True, "El proceso ya no existe.")
        except (psutil.Error, OSError):
            actual_name = ""
        if actual_name and actual_name != str(expected_name):
            return ProcessActionResult(False, "El PID fue reutilizado por otro proceso.")
    return None


def _still_running(proc: Any) -> bool:
    """True si el proceso sigue vivo (no zombi). Nunca lanza."""
    try:
        if not proc.is_running():
            return False
        return proc.status() != psutil.STATUS_ZOMBIE
    except (psutil.NoSuchProcess, psutil.ZombieProcess):
        return False
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        _logger.debug("core/process_actions.py:_still_running fallo ignorado: %r", exc)
        return True


def terminate_process(
    pid: Any,
    *,
    expected_name: str | None = None,
    expected_create_time: float | None = None,
    force: bool = False,
    wait_s: float = TERMINATE_WAIT_S,
) -> ProcessActionResult:
    """Termina un proceso (ordenado por defecto, ``force=True`` = kill).

    Nunca lanza: devuelve ``ok``/``message`` y ``still_running`` cuando
    el proceso no responde (el llamante decide ofrecer «Forzar cierre»).
    """
    parsed = coerce_pid(pid)
    if parsed is None:
        return ProcessActionResult(False, "PID no válido.")
    reason = protected_reason(parsed)
    if reason is not None:
        return ProcessActionResult(False, reason)

    try:
        proc = psutil.Process(parsed)
    except psutil.NoSuchProcess:
        return ProcessActionResult(True, "El proceso ya no existe.")
    except psutil.AccessDenied:
        return ProcessActionResult(False, _PERMISSION_MESSAGE)
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        _logger.debug("core/process_actions.py:terminate_process fallo ignorado: %r", exc)
        return ProcessActionResult(False, f"No se pudo acceder al proceso: {exc}")

    problem = _identity_problem(proc, expected_name, expected_create_time)
    if problem is not None:
        return problem

    try:
        if force:
            proc.kill()
        else:
            proc.terminate()
    except psutil.NoSuchProcess:
        return ProcessActionResult(True, "El proceso ya no existe.")
    except psutil.AccessDenied:
        return ProcessActionResult(False, _PERMISSION_MESSAGE)
    except psutil.ZombieProcess:
        return ProcessActionResult(True, "El proceso ya había terminado.")
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        _logger.debug("core/process_actions.py:terminate_process fallo ignorado: %r", exc)
        action = "forzar el cierre de" if force else "terminar"
        return ProcessActionResult(False, f"No se pudo {action} el proceso: {exc}")

    try:
        timeout = max(0.0, float(wait_s))
    except (TypeError, ValueError):
        timeout = TERMINATE_WAIT_S
    if timeout > 0:
        try:
            proc.wait(timeout=timeout)
        except psutil.TimeoutExpired:
            if _still_running(proc):
                if force:
                    return ProcessActionResult(
                        False,
                        "El proceso sigue en ejecución tras forzar el cierre.",
                        still_running=True,
                    )
                return ProcessActionResult(
                    False,
                    "El proceso no respondió al cierre ordenado.",
                    still_running=True,
                )
            return ProcessActionResult(True, "Proceso terminado.")
        except psutil.NoSuchProcess:
            return ProcessActionResult(True, "El proceso ya no existe.")
        except psutil.AccessDenied:
            # En algunas plataformas wait() no puede observar el hijo;
            # se comprueba si sigue vivo antes de darlo por terminado.
            if _still_running(proc):
                return ProcessActionResult(
                    False,
                    "No se pudo confirmar el cierre del proceso.",
                    still_running=True,
                )
            return ProcessActionResult(True, "Proceso terminado.")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            _logger.debug("core/process_actions.py:terminate_process fallo ignorado: %r", exc)
            if _still_running(proc):
                return ProcessActionResult(
                    False,
                    "No se pudo confirmar el cierre del proceso.",
                    still_running=True,
                )
            return ProcessActionResult(True, "Proceso terminado.")

    if _still_running(proc):
        if force:
            return ProcessActionResult(
                False,
                "El proceso sigue en ejecución tras forzar el cierre.",
                still_running=True,
            )
        return ProcessActionResult(
            False,
            "El proceso no respondió al cierre ordenado.",
            still_running=True,
        )
    return ProcessActionResult(
        True,
        "Proceso cerrado a la fuerza." if force else "Proceso terminado.",
    )


def force_terminate(
    pid: Any,
    *,
    expected_name: str | None = None,
    expected_create_time: float | None = None,
    wait_s: float = TERMINATE_WAIT_S,
) -> ProcessActionResult:
    """Atajo de ``terminate_process(..., force=True)``."""
    return terminate_process(
        pid,
        expected_name=expected_name,
        expected_create_time=expected_create_time,
        force=True,
        wait_s=wait_s,
    )
