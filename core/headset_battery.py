"""Batería de auriculares SteelSeries Arctis Nova 5 (solo lectura).

El dongle USB 2.4GHz (1038:2232) se presenta como audio USB: ni UPower
ni el kernel (hasta 7.0, y el 7.3 solo añade el 5X 1038:2253) exponen
su batería. La vía soportada en Linux es el binario externo opcional
``headsetcontrol`` (GPL-3.0, NO vendorizado: debe estar instalado en
el host, p. ej. ``ppa:sapd/headsetcontrol``).

Orden de fuentes (todas best-effort, nunca lanzan):
1. ``headsetcontrol`` (JSON completo, fallback a texto ``-b``).
2. sysfs del kernel ``/sys/class/power_supply/*`` (``model_name`` con
   Arctis/Nova/SteelSeries + ``capacity``) para futuros kernels.
3. Sin datos -> desconectado/apagado.

Sin Qt, sin hilos: el llamante decide dónde ejecutar (ver
``core/monitor.py`` para la caché con TTL de 30 s).
"""

from __future__ import annotations

import logging

import json
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Callable

#: Texto mostrado cuando falta el binario externo.
logger = logging.getLogger(__name__)

INSTALL_HINT = (
    "Instala HeadsetControl: "
    "sudo add-apt-repository ppa:sapd/headsetcontrol && "
    "sudo apt install headsetcontrol"
)

#: Subcadenas que identifican nuestros auriculares en sysfs/JSON.
_MATCH_TOKENS = ("arctis", "nova", "steelseries")


def _read_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None


def _clamp_percent(value: Any) -> int | None:
    """0-100 redondeado. Negativos (p. ej. level -1 = offline) -> None."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number:  # NaN
        return None
    if number < 0:
        return None
    return max(0, min(100, int(round(number))))


def _looks_like_headset(name: Any) -> bool:
    try:
        lowered = str(name or "").lower()
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/headset_battery.py:_looks_like_headset fallo ignorado: %r", exc)
        return False
    return any(tok in lowered for tok in _MATCH_TOKENS)


def _parse_battery_node(node: Any) -> tuple[int | None, bool | None]:
    """Extrae (percent, charging) de un nodo ``battery`` de HeadsetControl.

    Los estados de indisponibilidad se chequean ANTES que los de
    disponibilidad: ``BATTERY_UNAVAILABLE`` contiene ``AVAILABLE`` como
    subcadena y un chequeo ingenuo invertiría el resultado.
    """
    if not isinstance(node, dict):
        return None, None
    status = str(node.get("status") or "").upper()
    if status and any(
        tok in status
        for tok in ("UNAVAILABLE", "TIMEOUT", "OFFLINE", "NOT_RESPONDING",
                    "NOT RESPONDING", "ERROR", "NOT_FOUND", "NOT FOUND",
                    "NO_DEVICE", "NO DEVICE", "DISCONNECTED")
    ):
        return None, None
    percent: int | None = None
    for key in ("level", "percentage", "percent", "capacity", "value"):
        if node.get(key) is not None:
            percent = _clamp_percent(node.get(key))
            if percent is not None:
                break
    charging: bool | None = None
    if status:
        if "CHARG" in status:
            charging = True
        elif "AVAILABLE" in status or "DISCHARG" in status or "ON" in status:
            charging = False
        elif "FULL" in status:
            charging = False
            if percent is None:
                percent = 100
    for key in ("charging", "is_charging", "charge"):
        raw = node.get(key)
        if isinstance(raw, bool):
            charging = raw
            break
        if isinstance(raw, str) and raw.strip():
            lowered = raw.strip().lower()
            if lowered in {"true", "yes", "1", "charging", "charge"}:
                charging = True
                break
            if lowered in {"false", "no", "0", "discharging"}:
                charging = False
                break
    return percent, charging


def _pick_device(devices: list) -> dict | None:
    """Elige el dispositivo con batería útil (prefiere Arctis/Nova)."""
    if not devices:
        return None
    dicts = [d for d in devices if isinstance(d, dict)]
    if not dicts:
        return None
    scored: list[tuple[int, dict]] = []
    for dev in dicts:
        name = str(dev.get("device") or dev.get("name") or dev.get("model") or "")
        battery = dev.get("battery") if isinstance(dev.get("battery"), dict) else {}
        percent, _ = _parse_battery_node(battery)
        score = 0
        if _looks_like_headset(name):
            score += 10
        if percent is not None:
            score += 5
        status = str((battery or {}).get("status") or "").upper()
        if "TIMEOUT" in status or "UNAVAILABLE" in status or "OFF" in status:
            score -= 5
        # Apagado (HeadsetControl 4.x: status "partial" + errors.battery):
        # nunca debe ganar a una lectura válida.
        try:
            if str(dev.get("status") or "").lower() not in {"", "success"}:
                score -= 10
            errors = dev.get("errors")
            if isinstance(errors, dict) and errors.get("battery"):
                score -= 10
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/headset_battery.py:_pick_device fallo ignorado: %r", exc)
        scored.append((score, dev))
    scored.sort(key=lambda item: item[0], reverse=True)
    return scored[0][1]


def parse_headsetcontrol_json(text: str) -> dict[str, Any] | None:
    """Interpreta la salida JSON de HeadsetControl. Nunca lanza.

    Acepta tanto el volcado completo (``{"devices": [...]}`` o lista)
    como un objeto de un solo dispositivo. Retorna ``None`` si no hay
    batería aprovechable.
    """
    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        return None
    devices: list = []
    if isinstance(data, list):
        devices = data
    elif isinstance(data, dict):
        if isinstance(data.get("devices"), list):
            devices = data["devices"]
        elif "battery" in data or "device" in data:
            devices = [data]
        else:
            return None
    else:
        return None
    chosen = _pick_device(devices)
    if chosen is None:
        return None
    battery = chosen.get("battery")
    percent, charging = _parse_battery_node(battery)
    if percent is None and charging is None:
        status = str((battery or {}).get("status") or "") if isinstance(battery, dict) else ""
        if not status or "TIMEOUT" in status.upper() or "UNAVAILABLE" in status.upper():
            return None
    # Dispositivo en estado parcial (p. ej. apagado: "partial" +
    # errors.battery): sin lectura aprovechable AUNQUE traiga un level
    # residual (transiciones on/off devuelven niveles viejos que no
    # deben tratarse como lectura válida).
    try:
        dev_status = str(chosen.get("status") or "").lower()
        errors = chosen.get("errors")
        if dev_status not in {"", "success"}:
            return None
        if isinstance(errors, dict) and errors.get("battery"):
            return None
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/headset_battery.py:parse_headsetcontrol_json fallo ignorado: %r", exc)
        return None
    name = (
        str(chosen.get("product") or "").strip()
        or str(chosen.get("device") or chosen.get("name") or "Auriculares").strip()
        or "Auriculares"
    )
    return {
        "device": name.strip() or "Auriculares",
        "percent": percent,
        "charging": charging,
        "raw_status": str((battery or {}).get("status") or "") if isinstance(battery, dict) else "",
    }


#: Solo patrones anclados a la etiqueta (Level/Battery): un «N%» suelto
#: en cualquier parte de la salida (errores, volumen…) no es batería.
_PLAIN_PATTERNS = (
    re.compile(r"level\s*[:=]\s*(\d{1,3})\s*%", re.IGNORECASE),
    re.compile(r"battery\s*(?:level|percentage|charge)?\s*[:=]\s*(\d{1,3})\s*%", re.IGNORECASE),
)


def parse_headsetcontrol_plain(text: str) -> dict[str, Any] | None:
    """Interpreta ``headsetcontrol -b`` en texto. Nunca lanza."""
    try:
        body = str(text or "")
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/headset_battery.py:parse_headsetcontrol_plain fallo ignorado: %r", exc)
        return None
    if not body.strip():
        return None
    lowered = body.lower()
    if any(tok in lowered for tok in ("no device", "not found", "timeout", "unavailable", "couldn't", "could not")):
        # Auricular apagado/desconectado: nunca rescatar un % que
        # aparezca en el texto de error como si fuera batería.
        return None
    percent: int | None = None
    for pattern in _PLAIN_PATTERNS:
        match = pattern.search(body)
        if match:
            percent = _clamp_percent(match.group(1))
            break
    if percent is None:
        return None
    charging: bool | None = None
    if "charg" in lowered:
        # "charging" vs "discharging": gana charging solo si no es discharging.
        if "discharg" in lowered and "charg" in lowered:
            # Heurística: si aparece "discharging", no está cargando.
            charging = False if lowered.count("discharg") >= lowered.count("charg") - lowered.count("discharg") else None
            charging = False
        else:
            charging = True
    elif "discharg" in lowered:
        charging = False
    return {"device": "Arctis Nova 5", "percent": percent, "charging": charging, "raw_status": ""}


def _run_headsetcontrol_json(
    run_fn: Callable[..., subprocess.CompletedProcess | None] | None = None,
    timeout: float = 3.0,
) -> dict[str, Any] | None:
    """Ejecuta ``headsetcontrol -o json`` y lo interpreta. Nunca lanza."""
    exe = shutil.which("headsetcontrol")
    if not exe:
        return None
    runner = run_fn or (lambda *a, **k: subprocess.run(*a, **k))  # noqa: E731, S603 - argv fijo headsetcontrol
    for args in (["headsetcontrol", "-o", "json"], ["headsetcontrol", "--output", "json"]):
        try:
            proc = runner(args, capture_output=True, text=True, timeout=timeout, check=False)
        except FileNotFoundError:
            return None
        except subprocess.TimeoutExpired:
            return None
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/headset_battery.py:<módulo> fallo ignorado: %r", exc)
            return None
        if proc is None or getattr(proc, "returncode", 1) != 0:
            continue
        parsed = parse_headsetcontrol_json(getattr(proc, "stdout", "") or "")
        if parsed is not None:
            return parsed
    return None


def _run_headsetcontrol_plain(
    run_fn: Callable[..., subprocess.CompletedProcess | None] | None = None,
    timeout: float = 3.0,
) -> dict[str, Any] | None:
    """Fallback: ``headsetcontrol -b`` en texto. Nunca lanza."""
    exe = shutil.which("headsetcontrol")
    if not exe:
        return None
    runner = run_fn or (lambda *a, **k: subprocess.run(*a, **k))  # noqa: E731, S603 - argv fijo headsetcontrol
    try:
        proc = runner(["headsetcontrol", "-b"], capture_output=True, text=True, timeout=timeout, check=False)
    except FileNotFoundError:
        return None
    except subprocess.TimeoutExpired:
        return None
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/headset_battery.py:<módulo> fallo ignorado: %r", exc)
        return None
    if proc is None or getattr(proc, "returncode", 1) != 0:
        return None
    return parse_headsetcontrol_plain(getattr(proc, "stdout", "") or "")


def query_headsetcontrol(
    run_fn: Callable[..., subprocess.CompletedProcess | None] | None = None,
    timeout: float = 3.0,
    which_fn: Callable[[str], str | None] | None = None,
) -> dict[str, Any]:
    """Consulta HeadsetControl (JSON, fallback texto). Nunca lanza."""
    try:
        finder = which_fn or shutil.which
        if not finder("headsetcontrol"):
            return {"found": False, "snapshot": None, "needs_tool": True}
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/headset_battery.py:<módulo> fallo ignorado: %r", exc)
        return {"found": False, "snapshot": None, "needs_tool": True}
    try:
        parsed = _run_headsetcontrol_json(run_fn=run_fn, timeout=timeout)
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/headset_battery.py:<módulo> fallo ignorado: %r", exc)
        parsed = None
    if parsed is None:
        try:
            parsed = _run_headsetcontrol_plain(run_fn=run_fn, timeout=timeout)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/headset_battery.py:<módulo> fallo ignorado: %r", exc)
            parsed = None
    if parsed is None:
        return {"found": True, "snapshot": None, "needs_tool": False}
    return {"found": True, "snapshot": parsed, "needs_tool": False}


def _read_sysfs_capacity(entry: Path) -> int | None:
    for name in ("capacity", "capacity_level"):
        raw = _read_text(entry / name)
        if raw is None:
            continue
        percent = _clamp_percent(raw)
        if percent is not None:
            return percent
        lowered = raw.lower()
        mapping = {"full": 100, "high": 80, "normal": 50, "low": 20, "critical": 5}
        for key, value in mapping.items():
            if key in lowered:
                return value
    return None


def query_kernel_sysfs(base: str | Path = "/sys/class/power_supply") -> dict[str, Any] | None:
    """Batería vía driver del kernel. Nunca lanza.

    Busca entradas cuyo ``model_name``/``name`` mencione
    Arctis/Nova/SteelSeries y lee ``capacity`` + ``status``.
    """
    try:
        root = Path(base)
        if not root.is_dir():
            return None
        entries = sorted(root.iterdir())
    except OSError:
        return None
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/headset_battery.py:query_kernel_sysfs fallo ignorado: %r", exc)
        return None
    for entry in entries:
        try:
            if not entry.is_dir() and not (entry / "capacity").exists():
                # Algunas entradas son enlaces; se intenta igual si hay model.
                pass
            model = _read_text(entry / "model_name") or _read_text(entry / "model") or _read_text(entry / "name") or ""
            if not _looks_like_headset(model) and not _looks_like_headset(entry.name):
                continue
            percent = _read_sysfs_capacity(entry)
            status = (_read_text(entry / "status") or "").strip().lower()
            charging: bool | None = None
            if status:
                if "charg" in status and "discharg" not in status:
                    charging = True
                elif "discharg" in status:
                    charging = False
                elif status in {"full"}:
                    charging = False
                    percent = 100 if percent is None else percent
            if percent is None and charging is None and not status:
                continue
            return {
                "device": model.strip() or entry.name,
                "percent": percent,
                "charging": charging,
                "raw_status": status,
            }
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/headset_battery.py:query_kernel_sysfs fallo ignorado: %r", exc)
            continue
    return None


def empty_snapshot(reason: str = "off", needs_tool: bool = False) -> dict[str, Any]:
    """Snapshot «sin datos»: apagado/desconectado. Nunca lanza."""
    try:
        needs = bool(needs_tool)
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/headset_battery.py:empty_snapshot fallo ignorado: %r", exc)
        needs = False
    return {
        "available": False,
        "connected": False,
        "percent": None,
        "charging": None,
        "device": "Arctis Nova 5",
        "source": "none",
        "error": None if str(reason or "") in {"off", ""} else str(reason),
        "needs_tool": needs,
        "hint": INSTALL_HINT if needs else None,
        "read_at": time.time(),
    }


def get_headset_snapshot(
    run_fn: Callable[..., subprocess.CompletedProcess | None] | None = None,
    sysfs_base: str | Path = "/sys/class/power_supply",
    timeout: float = 3.0,
    which_fn: Callable[[str], str | None] | None = None,
) -> dict[str, Any]:
    """Snapshot unificado headset. Nunca lanza; no inventa porcentajes."""
    try:
        queried = query_headsetcontrol(run_fn=run_fn, timeout=timeout, which_fn=which_fn)
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/headset_battery.py:<módulo> fallo ignorado: %r", exc)
        queried = {"found": False, "snapshot": None, "needs_tool": False}
    snapshot = queried.get("snapshot") if isinstance(queried, dict) else None
    if isinstance(snapshot, dict) and snapshot.get("percent") is not None:
        return {
            "available": True,
            "connected": True,
            "percent": _clamp_percent(snapshot.get("percent")),
            "charging": snapshot.get("charging") if isinstance(snapshot.get("charging"), bool) else None,
            "device": str(snapshot.get("device") or "Arctis Nova 5"),
            "source": "headsetcontrol",
            "error": None,
            "needs_tool": False,
            "hint": None,
            "read_at": time.time(),
        }
    try:
        kernel = query_kernel_sysfs(sysfs_base)
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/headset_battery.py:<módulo> fallo ignorado: %r", exc)
        kernel = None
    if isinstance(kernel, dict) and (
        kernel.get("percent") is not None or kernel.get("charging") is not None
    ):
        return {
            "available": True,
            "connected": True,
            "percent": _clamp_percent(kernel.get("percent")),
            "charging": kernel.get("charging") if isinstance(kernel.get("charging"), bool) else None,
            "device": str(kernel.get("device") or "Arctis Nova 5"),
            "source": "kernel",
            "error": None,
            "needs_tool": False,
            "hint": None,
            "read_at": time.time(),
        }
    # Sin batería aprovechable: distinguir "falta herramienta" de "apagado".
    try:
        needs_tool = bool(queried.get("needs_tool")) if isinstance(queried, dict) else False
        found_tool = bool(queried.get("found")) if isinstance(queried, dict) else False
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/headset_battery.py:<módulo> fallo ignorado: %r", exc)
        needs_tool, found_tool = False, False
    if needs_tool:
        # Si el kernel tampoco dio nada y no hay headsetcontrol: hint.
        snap = empty_snapshot("off", needs_tool=True)
        return snap
    if found_tool:
        # Herramienta presente pero sin batería -> apagado/desconectado.
        return empty_snapshot("off", needs_tool=False)
    return empty_snapshot("off", needs_tool=False)


def describe(snapshot: dict[str, Any] | None) -> str:
    """Texto corto de estado para la UI. Nunca lanza."""
    try:
        if not isinstance(snapshot, dict) or not snapshot.get("available"):
            if isinstance(snapshot, dict) and snapshot.get("needs_tool"):
                return "HeadsetControl no instalado"
            return "Apagados o desconectados"
        percent = _clamp_percent(snapshot.get("percent"))
        charging = snapshot.get("charging")
        if percent is None:
            return "Encendidos"
        if charging is True:
            return f"{percent}% · Cargando"
        return f"{percent}%"
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/headset_battery.py:describe fallo ignorado: %r", exc)
        return "—"
