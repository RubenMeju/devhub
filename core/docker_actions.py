"""Control básico de Docker (Fase D). Lectura en ``core.monitor``.

Solo ``start``/``stop``/``restart`` y ``logs`` puntuales. Sin
``exec``/``rm``/``kill``/``prune``/``-f``. Todo vía ``subprocess.run``
con lista de argumentos (nunca ``shell=True``), multiplataforma.

El QThread que ejecuta acciones sin bloquear la UI vive en
``ui.docker_worker`` (Fase 2, auditoría 2026-12, oleada 4); aquí
queda la lógica pura (validación + subprocess acotado).
"""

from __future__ import annotations

import logging

import re
import subprocess
from dataclasses import dataclass
from typing import Any

#: Nombres de contenedor aceptados (nombres Docker e IDs cortos).
logger = logging.getLogger(__name__)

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
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/docker_actions.py:is_valid_container_name fallo ignorado: %r", exc)
        return False
    if not text or len(text) > 128:
        return False
    return CONTAINER_RE.match(text) is not None


def strip_ansi(text: str) -> str:
    """Quita secuencias ANSI. Nunca lanza."""
    try:
        return _ANSI_RE.sub("", str(text))
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/docker_actions.py:strip_ansi fallo ignorado: %r", exc)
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
        proc = subprocess.run(  # noqa: S603 - argv lista construida aqui, sin shell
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
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/docker_actions.py:_run_docker fallo ignorado: %r", exc)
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
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/docker_actions.py:_checked fallo ignorado: %r", exc)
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


LOGS_TAIL_KEEP_BYTES = 1_048_576
LOGS_STDERR_KEEP_BYTES = 65_536


def _run_docker_bounded(args: list[str], timeout_s: int) -> ActionResult:
    """Como ``_run_docker`` pero la salida nunca se acumula entera.

    ``docker logs`` puede emitir líneas enormes: se lee stdout por
    chunks conservando solo la cola (``LOGS_TAIL_KEEP_BYTES``) y
    stderr hasta ``LOGS_STDERR_KEEP_BYTES``. Antes se capturaba todo
    en memoria y se recortaba después. Nunca lanza.
    """
    import threading

    try:
        proc = subprocess.Popen(  # noqa: S603 - argv lista construida aqui, sin shell
            args,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
    except FileNotFoundError:
        return ActionResult(ok=False, message="Docker no está instalado.")
    except PermissionError:
        return ActionResult(
            ok=False,
            message=(
                "Sin permisos para ejecutar Docker. En Linux, añade tu "
                "usuario al grupo «docker» y vuelve a iniciar sesión."
            ),
        )
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/docker_actions.py:_run_docker_bounded fallo ignorado: %r", exc)
        return ActionResult(ok=False, message=f"Fallo inesperado: {exc}")

    out_tail = bytearray()
    err_head = bytearray()

    def _drain(stream, sink: bytearray, *, keep_tail: bool, cap: int) -> None:
        try:
            while True:
                chunk = stream.read(65_536)
                if not chunk:
                    break
                sink += chunk
                if keep_tail and len(sink) > cap:
                    del sink[: len(sink) - cap]
                elif not keep_tail and len(sink) > cap:
                    del sink[cap:]
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/docker_actions.py:_drain fallo ignorado: %r", exc)

    threads = [
        threading.Thread(
            target=_drain,
            args=(proc.stdout, out_tail),
            kwargs={"keep_tail": True, "cap": LOGS_TAIL_KEEP_BYTES},
            daemon=True,
        ),
        threading.Thread(
            target=_drain,
            args=(proc.stderr, err_head),
            kwargs={"keep_tail": False, "cap": LOGS_STDERR_KEEP_BYTES},
            daemon=True,
        ),
    ]
    for thread in threads:
        thread.start()
    try:
        returncode = proc.wait(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        try:
            proc.kill()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/docker_actions.py:_run_docker_bounded fallo ignorado: %r", exc)
        try:
            proc.wait(timeout=5)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/docker_actions.py:_run_docker_bounded fallo ignorado: %r", exc)
        return ActionResult(
            ok=False,
            message=f"Docker no respondió a tiempo (timeout {timeout_s} s).",
        )
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/docker_actions.py:_run_docker_bounded fallo ignorado: %r", exc)
        return ActionResult(ok=False, message=f"Fallo inesperado: {exc}")
    for thread in threads:
        thread.join(timeout=5)
    if returncode != 0:
        stderr = bytes(err_head).decode("utf-8", "replace")
        return ActionResult(ok=False, message=_friendly_start_error(stderr))
    output = bytes(out_tail).decode("utf-8", "replace")
    return ActionResult(ok=True, message="Hecho.", output=output)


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
    result = _run_docker_bounded(args, LOGS_TIMEOUT_S)
    if not result.ok:
        return result
    try:
        text = strip_ansi(result.output or "")
        if len(text) > LOGS_MAX_CHARS:
            text = text[-LOGS_MAX_CHARS:]
            cut = text.find("\n")
            text = text[cut + 1 :] if cut != -1 else text
        return ActionResult(ok=True, message="Logs obtenidos.", output=text)
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/docker_actions.py:<módulo> fallo ignorado: %r", exc)
        return ActionResult(ok=False, message="No se pudieron leer los logs.")


ACTIONS = {
    "start": start_container,
    "stop": stop_container,
    "restart": restart_container,
}

