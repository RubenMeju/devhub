"""Estado de red (Fase C). Sin Qt, sin hilos propios, sin binarios.

- Velocidades: ``psutil.net_io_counters(pernic=True)``. Se suman solo
  interfaces "reales": se excluyen loopback (``lo*``, ``*loopback*``) y
  puentes de contenedores/VM (``docker*``, ``veth*``, ``br-*``,
  ``virbr*``, ``vmnet*``, ``vboxnet*``, ``isatap*``, ``teredo*``), y se
  descartan las que ``psutil.net_if_stats`` marca down. Si las stats no
  informan de una interfaz, se incluye (fail-open documentado).
- Deltas negativos (reinicio/desborde de contador) se tratan como 0.
- Latencia: ``probe_tcp`` abre una conexión TCP (socket, timeout ~1 s)
  contra host:puerto. Sin ``subprocess ping``: multiplataforma y sin
  binarios externos. Es opt-in (ver ``ui.latency_probe``).
"""

from __future__ import annotations

import logging

import socket
from typing import Any

#: Prefijos de interfaz que nunca se suman (minúsculas).
logger = logging.getLogger(__name__)

_IGNORED_PREFIXES = (
    "lo",
    "loopback",
    "docker",
    "veth",
    "br-",
    "virbr",
    "vmnet",
    "vboxnet",
    "isatap",
    "teredo",
)

MAX_HOST_LEN = 253
MIN_PORT = 1
MAX_PORT = 65535


def is_counted_interface(name: Any) -> bool:
    """True si la interfaz suma al total (puro, testeable)."""
    try:
        nic = str(name or "").strip()
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/netstats.py:is_counted_interface fallo ignorado: %r", exc)
        return False
    if not nic:
        return False
    lowered = nic.lower()
    for prefix in _IGNORED_PREFIXES:
        if lowered == prefix or lowered.startswith(prefix):
            return False
    return True


def collect_net_counters() -> dict[str, tuple[int, int]]:
    """{nic: (bytes_recv, bytes_sent)} filtrado. Nunca lanza."""
    try:
        import psutil
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/netstats.py:collect_net_counters fallo ignorado: %r", exc)
        return {}
    try:
        pernic = psutil.net_io_counters(pernic=True)
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/netstats.py:collect_net_counters fallo ignorado: %r", exc)
        return {}
    if not pernic:
        return {}
    try:
        stats = psutil.net_if_stats()
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/netstats.py:collect_net_counters fallo ignorado: %r", exc)
        stats = {}
    counters: dict[str, tuple[int, int]] = {}
    try:
        items = list(pernic.items())
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/netstats.py:collect_net_counters fallo ignorado: %r", exc)
        return {}
    for nic, data in items:
        try:
            if not is_counted_interface(nic):
                continue
            info = stats.get(nic) if isinstance(stats, dict) else None
            isup = getattr(info, "isup", None)
            if isup is False:
                continue
            recv = int(getattr(data, "bytes_recv", 0) or 0)
            sent = int(getattr(data, "bytes_sent", 0) or 0)
            counters[str(nic)] = (max(0, recv), max(0, sent))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/netstats.py:collect_net_counters fallo ignorado: %r", exc)
            continue
    return counters


def collect_net_info() -> dict[str, str]:
    """Interfaz activa e IPv4 local: ``{interface, ipv4}``. Nunca lanza.

    Recorre ``net_if_addrs`` y devuelve la primera interfaz real (filtro
    de :func:`is_counted_interface`) levantada con IPv4 no loopback.
    Si no hay datos devuelve cadenas vacías (la UI muestra «IP: —»).
    """
    empty = {"interface": "", "ipv4": ""}
    try:
        import psutil
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/netstats.py:collect_net_info fallo ignorado: %r", exc)
        return dict(empty)
    try:
        addrs = psutil.net_if_addrs()
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/netstats.py:collect_net_info fallo ignorado: %r", exc)
        return dict(empty)
    if not addrs:
        return dict(empty)
    try:
        stats = psutil.net_if_stats()
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/netstats.py:collect_net_info fallo ignorado: %r", exc)
        stats = {}
    try:
        items = sorted(addrs.items(), key=lambda item: str(item[0]).lower())
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/netstats.py:collect_net_info fallo ignorado: %r", exc)
        return dict(empty)
    for nic, entries in items:
        try:
            if not is_counted_interface(nic):
                continue
            info = stats.get(nic) if isinstance(stats, dict) else None
            if getattr(info, "isup", None) is False:
                continue
            for entry in entries or []:
                try:
                    family = getattr(entry, "family", None)
                    if family != socket.AF_INET:
                        continue
                    addr = str(getattr(entry, "address", "") or "").strip()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("core/netstats.py:collect_net_info fallo ignorado: %r", exc)
                    continue
                if not addr or addr.startswith("127."):
                    continue
                return {"interface": str(nic), "ipv4": addr}
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/netstats.py:collect_net_info fallo ignorado: %r", exc)
            continue
    return dict(empty)


class NetRateTracker:
    """Convierte contadores acumulados en B/s. Puro y testeable."""

    def __init__(self) -> None:
        self._last: dict[str, tuple[int, int]] | None = None
        self._last_t: float | None = None

    def update(
        self,
        counters: dict[str, tuple[int, int]] | None,
        now_s: float,
    ) -> tuple[float, float]:
        """Devuelve ``(down_bps, up_bps)``. Primera muestra: baseline (0, 0)."""
        try:
            now = float(now_s)
        except (TypeError, ValueError):
            return 0.0, 0.0
        current = dict(counters or {})
        last = self._last
        last_t = self._last_t
        self._last = current
        self._last_t = now
        if not last or last_t is None:
            return 0.0, 0.0
        try:
            dt = now - float(last_t)
        except (TypeError, ValueError):
            return 0.0, 0.0
        if dt <= 0:
            return 0.0, 0.0
        down = 0
        up = 0
        for nic, (recv, sent) in current.items():
            try:
                prev = last.get(nic)
                if prev is None:
                    continue
                down += max(0, int(recv) - int(prev[0]))
                up += max(0, int(sent) - int(prev[1]))
            except (TypeError, ValueError):
                continue
        return down / dt, up / dt


def format_rate(bytes_per_s: Any) -> str:
    """``123 -> '123 B/s'``, ``2048 -> '2.0 KB/s'``. Nunca lanza."""
    if bytes_per_s is None:
        return "-"
    try:
        value = max(0.0, float(bytes_per_s))
    except (TypeError, ValueError):
        return "-"
    try:
        if value < 1024.0:
            return f"{int(value)} B/s"
        if value < 1024.0 * 1024.0:
            return f"{value / 1024.0:.1f} KB/s"
        if value < 1024.0 * 1024.0 * 1024.0:
            return f"{value / (1024.0 * 1024.0):.1f} MB/s"
        return f"{value / (1024.0**3):.1f} GB/s"
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/netstats.py:format_rate fallo ignorado: %r", exc)
        return "-"


def validate_ping_target(host: Any, port: Any) -> tuple[str | None, str | None]:
    """Sanea host/puerto. Retorna ``(host, None)`` o ``(None, error)``."""
    try:
        cleaned = str(host or "").strip()
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/netstats.py:validate_ping_target fallo ignorado: %r", exc)
        return None, "Host no válido."
    if not cleaned or len(cleaned) > MAX_HOST_LEN:
        return None, "Host no válido."
    try:
        if any(ord(ch) < 32 or ch.isspace() for ch in cleaned):
            return None, "Host no válido."
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/netstats.py:validate_ping_target fallo ignorado: %r", exc)
        return None, "Host no válido."
    try:
        number = int(port)
    except (TypeError, ValueError):
        return None, "Puerto no válido (1-65535)."
    if number < MIN_PORT or number > MAX_PORT:
        return None, "Puerto no válido (1-65535)."
    return cleaned, None


def probe_tcp(
    host: str,
    port: int,
    timeout_s: float = 1.0,
) -> tuple[float | None, str | None]:
    """Conexión TCP vacía. Retorna ``(ms, None)`` o ``(None, error)``.

    Nunca lanza. El socket se cierra siempre.
    """
    try:
        timeout = min(5.0, max(0.2, float(timeout_s)))
    except (TypeError, ValueError):
        timeout = 1.0
    import time as _time

    start = _time.monotonic()
    sock = None
    try:
        sock = socket.create_connection((host, int(port)), timeout=timeout)
    except socket.gaierror:
        return None, "No se pudo resolver el host."
    except socket.timeout:
        return None, "Sin respuesta (timeout)."
    except OSError as exc:
        return None, f"No alcanzable: {exc.strerror or exc}"
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/netstats.py:<módulo> fallo ignorado: %r", exc)
        return None, f"Fallo de red: {exc}"
    finally:
        try:
            if sock is not None:
                sock.close()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/netstats.py:<módulo> fallo ignorado: %r", exc)
    try:
        ms = (_time.monotonic() - start) * 1000.0
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/netstats.py:<módulo> fallo ignorado: %r", exc)
        return None, "No se pudo medir."
    return max(0.0, ms), None
