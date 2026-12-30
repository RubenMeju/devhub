"""Ganancia de stream >100 % vía PulseAudio/PipeWire (solo Linux).

Qt limita ``QAudioOutput.setVolume()`` a [0, 1]: el reproductor no
puede amplificar por encima del 100 % (VLC/mpv sí, en software). En
Linux el servidor PulseAudio/PipeWire sí acepta volumen por stream
>100 % (verificado en spike: ``pactl set-sink-input-volume`` 125 %/
200 % sobre el stream de Qt). Este módulo busca los sink-inputs de
*este* proceso (sink-input → cliente → ``application.process.id``)
y les aplica el porcentaje pedido. Fuera de Linux o sin ``pactl``
es un no-op: Qt sigue mandando con su tope del 100 %.

Nunca lanza. El runner es inyectable para tests.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import sys
import threading
from typing import Any, Callable

logger = logging.getLogger(__name__)

# Estado del worker asíncrono (coalescing de peticiones).
_async_lock = threading.Lock()
_async_busy = False
_async_target: int | None = None
# True si la última ganancia aplicada fue >100 % (hay que revertirla si
# el usuario baja el volumen a <=100 mientras el worker estaba en vuelo).
_async_boost_active = False

# Cabeceras de bloque: el runner fuerza LC_ALL=C (inglés); el español
# se acepta como extra por si el servidor responde en otro locale.
_SINK_INPUT_RE = re.compile(r"(?:Sink Input|Entrada del destino) #(\d+)")
_CLIENT_RE = re.compile(r"(?:Client|Cliente) #(\d+)")
_CLIENT_OF_RE = re.compile(r"(?:Client|Cliente):\s*(\d+)")
_PROCESS_ID_RE = re.compile(r"application\.process\.id\s*=\s*\"(\d+)\"")

RunFn = Callable[..., Any]


def _default_runner(cmd: list[str]) -> Any:
    try:
        env = dict(os.environ)
        env["LC_ALL"] = "C"
        env["LANG"] = "C"
        return subprocess.run(  # noqa: S603 - argv pactl construido aqui, sin shell
            cmd, capture_output=True, text=True, timeout=5, check=False, env=env
        )
    except Exception:  # noqa: BLE001 - sin runner si falla el spawn
        return None


def parse_sink_input_clients(text: str) -> dict[int, int]:
    """``{sink_input_id: client_id}`` desde ``pactl list sink-inputs``."""
    result: dict[int, int] = {}
    parts = _SINK_INPUT_RE.split(text or "")
    # split con grupo: [pre, id1, bloque1, id2, bloque2, ...]
    for i in range(1, len(parts) - 1, 2):
        try:
            sink_id = int(parts[i])
        except (TypeError, ValueError):
            continue
        m = _CLIENT_OF_RE.search(parts[i + 1])
        if m:
            result[sink_id] = int(m.group(1))
    return result


def parse_client_pids(text: str) -> dict[int, int]:
    """``{client_id: pid}`` desde ``pactl list clients``."""
    result: dict[int, int] = {}
    parts = _CLIENT_RE.split(text or "")
    for i in range(1, len(parts) - 1, 2):
        try:
            client_id = int(parts[i])
        except (TypeError, ValueError):
            continue
        m = _PROCESS_ID_RE.search(parts[i + 1])
        if m:
            result[client_id] = int(m.group(1))
    return result


def stream_ids_for_pid(sink_inputs_text: str, clients_text: str, pid: int) -> list[int]:
    """Ids de sink-input cuyo cliente pertenece a ``pid``."""
    clients = parse_sink_input_clients(sink_inputs_text)
    pids = parse_client_pids(clients_text)
    return [sink_id for sink_id, client_id in sorted(clients.items()) if pids.get(client_id) == pid]


def _apply_stream_percent(
    percent: int,
    *,
    pid: int | None = None,
    runner: RunFn | None = None,
    which: Callable[[str], Any] = shutil.which,
) -> bool:
    """Aplica ``percent`` (0-200) a los sink-inputs propios vía pactl.

    Uso interno: ``apply_stream_gain`` restringe a >100; el worker
    asíncrono también lo usa para revertir una ganancia previa cuando
    el usuario baja el volumen a <=100. Nunca lanza.
    """
    try:
        pct = int(percent)
    except (TypeError, ValueError, OverflowError):
        return False
    if pct < 0 or pct > 200 or not sys.platform.startswith("linux"):
        return False
    pactl = which("pactl")
    if not pactl:
        return False
    run = runner or _default_runner
    own_pid = pid if pid is not None else _own_pid()
    try:
        sinks = run([str(pactl), "list", "sink-inputs"])
        clients = run([str(pactl), "list", "clients"])
        if sinks is None or clients is None:
            return False
        ids = stream_ids_for_pid(
            str(getattr(sinks, "stdout", "") or ""),
            str(getattr(clients, "stdout", "") or ""),
            own_pid,
        )
        ok = False
        for sink_id in ids:
            res = run([str(pactl), "set-sink-input-volume", str(sink_id), f"{pct}%"])
            if res is not None and getattr(res, "returncode", 1) == 0:
                ok = True
        return ok
    except Exception as exc:  # noqa: BLE001 - ganancia best-effort
        logger.debug("core/stream_gain.py:_apply_stream_percent fallo ignorado: %r", exc)
        return False


def apply_stream_gain(
    percent: int,
    *,
    pid: int | None = None,
    runner: RunFn | None = None,
    which: Callable[[str], Any] = shutil.which,
) -> bool:
    """Aplica ``percent`` (>100) a los streams de este proceso.

    Devuelve True si al menos un stream aceptó el cambio. Con
    ``percent <= 100`` no toca nada (Qt ya aplica ese rango) y
    devuelve False. Nunca lanza.
    """
    try:
        pct = int(percent)
    except (TypeError, ValueError, OverflowError):
        return False
    if pct <= 100:
        return False
    return _apply_stream_percent(pct, pid=pid, runner=runner, which=which)


def _own_pid() -> int:
    return os.getpid()


def _async_loop() -> None:
    """Hilo daemon: aplica siempre el último porcentaje pedido.

    Mientras ``pactl`` responde, las peticiones nuevas solo actualizan
    ``_async_target``; al terminar se aplica el último valor y se sale
    cuando no queda nada pendiente. Así nunca se acumulan hilos aunque
    el servidor de audio tarde o se cuelgue. Si la última ganancia fue
    >100 y el último pedido es <=100, se revierte el stream vía pactl
    (evita que un 150 % en vuelo pise el 80 % que acaba de fijar Qt).
    """
    global _async_busy, _async_target, _async_boost_active
    try:
        while True:
            with _async_lock:
                target = _async_target
                _async_target = None
            if target is not None:
                _apply_stream_percent(target)
                with _async_lock:
                    _async_boost_active = target > 100
            with _async_lock:
                if _async_target is None:
                    _async_busy = False
                    return
    except BaseException as exc:  # noqa: BLE001 - nunca lanza en hilo daemon
        logger.debug("core/stream_gain.py:_async_loop fallo ignorado: %r", exc)
        with _async_lock:
            _async_busy = False


def apply_stream_gain_async(percent: int) -> None:
    """Como :func:`apply_stream_gain` pero en un hilo daemon.

    No bloquea al hilo llamante (que en la app es el de UI): ``pactl``
    corre en segundo plano. Si ya hay un worker en vuelo, solo se
    guarda el último porcentaje y se aplica al terminar el actual.
    Con <=100 % solo hace algo si había una ganancia >100 activa o en
    vuelo (para revertirla); si no, es no-op. Fuera de Linux, no-op.
    Nunca lanza.
    """
    global _async_busy, _async_target
    try:
        pct = int(percent)
    except (TypeError, ValueError, OverflowError):
        return
    if pct < 0 or pct > 200 or not sys.platform.startswith("linux"):
        return
    with _async_lock:
        if pct <= 100 and not _async_boost_active and not _async_busy:
            return
        _async_target = pct
        if _async_busy:
            return
        _async_busy = True
    try:
        threading.Thread(target=_async_loop, name="devhub-stream-gain", daemon=True).start()
    except Exception as exc:  # noqa: BLE001 - sin hilo: no-op best-effort
        logger.debug("core/stream_gain.py:apply_stream_gain_async fallo ignorado: %r", exc)
        with _async_lock:
            _async_busy = False


__all__ = [
    "apply_stream_gain",
    "apply_stream_gain_async",
    "parse_client_pids",
    "parse_sink_input_clients",
    "stream_ids_for_pid",
]
