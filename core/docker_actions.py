"""Control básico de Docker (Fase D). Lectura en ``core.monitor``.

Solo ``start``/``stop``/``restart`` y ``logs`` puntuales. Sin
``exec``/``rm``/``kill``/``prune``/``-f``. Todo vía ``subprocess.run``
con lista de argumentos (nunca ``shell=True``), multiplataforma.

``DockerActionWorker`` (QThread) ejecuta una acción sin bloquear la UI.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import QThread, Signal

#: Nombres de contenedor aceptados (nombres Docker e IDs cortos).
CONTAINER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]*$")

ACTION_TIMEOUT_S = 30
LOGS_TIMEOUT_S = 15
LOGS_DEFAULT_TAIL = 200
LOGS_MAX_CHARS = 200_000

_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


@dataclass
class ActionResult:
    """Resultado estructurado (mensaje legible, nunca técnico crudo)."""

    ok: bool
    message: str
    output: str = ""


def is_valid_container_name(name: Any) -> bool:
    """Whitelist de nombres/IDs. Puro y testeable."""
    try:
        text = str(name or "")
    except Exception:
        return False
    if not text or len(text) > 128:
        return False
    return CONTAINER_RE.match(text) is not None


def strip_ansi(text: str) -> str:
    """Quita secuencias ANSI. Nunca lanza."""
    try:
        return _ANSI_RE.sub("", str(text))
    except Exception:
        return ""


def _friendly_start_error(stderr: str) -> str:
    lowered = (stderr or "").lower()
    if "permission denied" in lowered or "permissiondenied" in lowered:
        return (
            "Sin permisos para usar Docker. En Linux, añade tu usuario "
            "al grupo «docker» y vuelve a iniciar sesión."
        )
    if "cannot connect to the docker daemon" in lowered or (
        "docker daemon" in lowered and "running" in lowered
    ):
        return "El demonio Docker no está en marcha."
    if "no such container" in lowered:
        return "El contenedor ya no existe."
    if stderr.strip():
        first = stderr.strip().splitlines()[0].strip()
        if len(first) > 300:
            first = first[:297] + "..."
        return f"Docker devolvió un error: {first}"
    return "Docker devolvió un error."


def _run_docker(args: list[str], timeout_s: int) -> ActionResult:
    """Ejecuta ``docker ...``. Nunca lanza; clasifica el fallo."""
    try:
        proc = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
    except FileNotFoundError:
        return ActionResult(ok=False, message="Docker no está instalado.")
    except subprocess.TimeoutExpired:
        return ActionResult(
            ok=False,
            message=f"Docker no respondió a tiempo (timeout {timeout_s} s).",
        )
    except PermissionError:
        return ActionResult(
            ok=False,
            message=(
                "Sin permisos para ejecutar Docker. En Linux, añade tu "
                "usuario al grupo «docker» y vuelve a iniciar sesión."
            ),
        )
    except OSError as exc:
        return ActionResult(ok=False, message=f"No se pudo ejecutar Docker: {exc}")
    except Exception as exc:
        return ActionResult(ok=False, message=f"Fallo inesperado: {exc}")
    if proc.returncode != 0:
        stderr = proc.stderr or ""
        return ActionResult(ok=False, message=_friendly_start_error(stderr))
    return ActionResult(ok=True, message="Hecho.", output=proc.stdout or "")


def _checked(name: Any, known: Any) -> str | None:
    """Valida nombre (+ lista conocida). Retorna error o None si OK."""
    if not is_valid_container_name(name):
        return "Nombre de contenedor no válido."
    if known is not None:
        try:
            if str(name) not in set(known):
                return f"El contenedor «{name}» ya no existe."
        except Exception:
            pass
    return None


def start_container(name: str, known: Any = None) -> ActionResult:
    """``docker start <name>``. Nunca lanza."""
    error = _checked(name, known)
    if error is not None:
        return ActionResult(ok=False, message=error)
    result = _run_docker(["docker", "start", str(name)], ACTION_TIMEOUT_S)
    if result.ok:
        return ActionResult(ok=True, message=f"Contenedor «{name}» iniciado.")
    return result


def stop_container(name: str, known: Any = None) -> ActionResult:
    """``docker stop <name>``. Nunca lanza."""
    error = _checked(name, known)
    if error is not None:
        return ActionResult(ok=False, message=error)
    result = _run_docker(["docker", "stop", str(name)], ACTION_TIMEOUT_S)
    if result.ok:
        return ActionResult(ok=True, message=f"Contenedor «{name}» detenido.")
    return result


def restart_container(name: str, known: Any = None) -> ActionResult:
    """``docker restart <name>``. Nunca lanza."""
    error = _checked(name, known)
    if error is not None:
        return ActionResult(ok=False, message=error)
    result = _run_docker(["docker", "restart", str(name)], ACTION_TIMEOUT_S)
    if result.ok:
        return ActionResult(ok=True, message=f"Contenedor «{name}» reiniciado.")
    return result


def container_logs(
    name: str,
    known: Any = None,
    tail: int = LOGS_DEFAULT_TAIL,
    timestamps: bool = False,
) -> ActionResult:
    """``docker logs --tail N [--timestamps] <name>`` puntual (sin ``-f``).

    Recorta a ``LOGS_MAX_CHARS`` y limpia ANSI. Nunca lanza.
    """
    error = _checked(name, known)
    if error is not None:
        return ActionResult(ok=False, message=error)
    try:
        lines = max(1, min(2000, int(tail)))
    except (TypeError, ValueError):
        lines = LOGS_DEFAULT_TAIL
    args = ["docker", "logs", "--tail", str(lines)]
    if timestamps:
        args.append("--timestamps")
    args.append(str(name))
    result = _run_docker(args, LOGS_TIMEOUT_S)
    if not result.ok:
        return result
    try:
        text = strip_ansi(result.output or "")
        if len(text) > LOGS_MAX_CHARS:
            text = text[-LOGS_MAX_CHARS:]
            cut = text.find("\n")
            text = text[cut + 1 :] if cut != -1 else text
        return ActionResult(ok=True, message="Logs obtenidos.", output=text)
    except Exception:
        return ActionResult(ok=False, message="No se pudieron leer los logs.")


_ACTIONS = {
    "start": start_container,
    "stop": stop_container,
    "restart": restart_container,
}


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
                func = _ACTIONS.get(self._kind)
                if func is None:
                    result = ActionResult(ok=False, message="Acción no válida.")
                else:
                    result = func(self._name, known=self._known)
        except Exception as exc:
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
        except Exception:
            pass
