"""Apagado del LED del ratón durante la pantalla completa de Ocio.

Espejo de ``core/idle_inhibit.py``: un governor idempotente y silencioso
(``MouseLedGovernor`` con ``acquire()`` = apagar y ``release()`` =
restaurar) que nunca lanza excepciones. Solo actúa para el Logitech G203
(Prodigy ``046d:c084`` / Lightsync ``046d:c092``); cualquier otro
hardware o la falta de herramientas es no-op.

Sin dependencias externas (cero instalación para el usuario):

- Linux: habla HID directo con el ratón (``hidraw`` + ioctl, solo
  stdlib) usando los paquetes documentados de OpenRGB/g203-led. La
  regla udev necesaria la instala la propia app vía pkexec la primera
  vez que hace falta (ver ``core/mouse_led_hid.py``); el AppImage ya
  la lleva dentro (``assets/udev/``). Si ``ratbagctl`` está presente
  en el sistema se prefiere para capturar el estado exacto previo.
- Windows (10/11, idéntico): habla HID directo vía SetupAPI +
  ``HidD_SetOutputReport`` (ctypes, sin drivers ni servicios; el
  instalador no tiene que hacer nada). Si OpenRGB está instalado se
  usa como respaldo con los perfiles ``devhub-off``/``devhub-on``.

Restauración: estado exacto cuando se pudo capturar (ratbag o
GET_FEATURE del propio ratón); si no, ciclo por defecto de fábrica
(el estado de arranque del G203).

Kill-switch: ``DEVHUB_NO_MOUSE_LED=1`` desactiva todo (útil en tests
o si el usuario no quiere esta función).
"""

from __future__ import annotations

import logging

import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path


logger = logging.getLogger(__name__)
APP_WHO = "DevHub"
ENV_DISABLE = "DEVHUB_NO_MOUSE_LED"
ENV_OPENRGB_EXE = "DEVHUB_OPENRGB_EXE"
ENV_DEBUG = "DEVHUB_MOUSE_LED_DEBUG"
DEBUG_LOG = os.path.join(tempfile.gettempdir(), "devhub-mouse-led.log")

OFF_PROFILE = "devhub-off"
ON_PROFILE = "devhub-on"

# IDs USB del G203. Prodigy = c084 (1 zona), Lightsync = c092/c09d
# (3 zonas físicas, 1 zona lógica en libratbag que las manda a todas).
G203_IDS = ("046d:c084", "046d:c092", "046d:c09d")

_SUBPROCESS_TIMEOUT_S = 5
_OPENRGB_TIMEOUT_S = 30

# TTL de la caché negativa HID (sin ratón en hidraw o sin permiso):
# pasado este tiempo el próximo acquire() reescanea en vez de
# recordar el fallo para siempre. Espejo del backoff de 30 s del
# player (FS_WATCHDOG_RETRY_MS) para que ambos reintentos queden
# alineados: la regla udev instalada a mitad de sesión (con su
# `udevadm trigger`) surte efecto sin tener que salir de FS.
HID_UNAVAILABLE_TTL_S = 30.0


def _env_disabled() -> bool:
    try:
        return str(os.environ.get(ENV_DISABLE) or "").strip() == "1"
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/mouse_led.py:_env_disabled fallo ignorado: %r", exc)
        return False


def dlog(message: str) -> None:
    """Traza de diagnóstico a /tmp si DEVHUB_MOUSE_LED_DEBUG=1."""
    try:
        if str(os.environ.get(ENV_DEBUG) or "").strip() != "1":
            return
        import time as _time

        stamp = _time.strftime("%H:%M:%S")
        # Append endurecido: O_NOFOLLOW (si la plataforma lo ofrece)
        # rechaza un symlink plantado en la ruta fija de /tmp, y el
        # modo 0600 evita que la traza sea legible por otros usuarios
        # en ficheros recién creados. El append normal seguía
        # symlinks con el umask por defecto.
        flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND
        nofollow = getattr(os, "O_NOFOLLOW", 0)
        if nofollow:
            flags |= nofollow
        fd = os.open(DEBUG_LOG, flags, 0o600)
        try:
            os.write(fd, f"[{stamp}] {message}\n".encode("utf-8", "replace"))
        finally:
            os.close(fd)
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/mouse_led.py:dlog fallo ignorado: %r", exc)


def parse_ratbag_list(text: str) -> list[str]:
    """Extrae los slugs de dispositivo de la salida de ``ratbagctl list``.

    Cada línea tiene la forma ``slug:  Nombre legible``. Nunca lanza:
    con salida vacía o ilegible devuelve ``[]``.
    """
    try:
        devices: list[str] = []
        for line in str(text or "").splitlines():
            line = line.strip()
            if not line or ":" not in line:
                continue
            slug = line.split(":", 1)[0].strip()
            if slug:
                devices.append(slug)
        return devices
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/mouse_led.py:parse_ratbag_list fallo ignorado: %r", exc)
        return []


def parse_led_get(text: str) -> dict[str, str]:
    """Interpreta la salida de ``ratbagctl ... led 0 get``.

    Ejemplo típico::
        LED: 0, depth: rgb, mode: cycle, duration: 6000, brightness: 127

    Devuelve solo las claves encontradas (``mode``, ``color``,
    ``brightness``, ``rate``/``duration``). Nunca lanza.
    """
    try:
        out: dict[str, str] = {}
        blob = str(text or "").lower()
        match = re.search(r"mode\s*:\s*([a-z]+)", blob)
        if match:
            out["mode"] = match.group(1)
        match = re.search(r"color\s*:\s*([0-9a-f]{6})", blob)
        if match:
            out["color"] = match.group(1)
        match = re.search(r"brightness\s*:\s*(\d+)", blob)
        if match:
            out["brightness"] = match.group(1)
        # libratbag muestra ``duration`` en el get pero el set usa
        # ``rate`` según el man; se guardan ambos nombres.
        match = re.search(r"duration\s*:\s*(\d+)", blob)
        if match:
            out["duration"] = match.group(1)
            out["rate"] = match.group(1)
        else:
            match = re.search(r"rate\s*:\s*(\d+)", blob)
            if match:
                out["rate"] = match.group(1)
        return out
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/mouse_led.py:parse_led_get fallo ignorado: %r", exc)
        return {}


def _looks_like_g203(info_text: str) -> bool:
    """True si un ``ratbagctl <dev> info`` corresponde al G203."""
    try:
        blob = str(info_text or "").lower()
        for vidpid in G203_IDS:
            if vidpid in blob:
                return True
        # Fallback por nombre (el Model puede variar de formato).
        return "g203" in blob or "g102" in blob or "g103" in blob
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/mouse_led.py:_looks_like_g203 fallo ignorado: %r", exc)
        return False


def find_g203_device(run_fn=None) -> str | None:
    """Localiza el slug del G203 vía ``ratbagctl list`` + ``info``.

    ``run_fn`` permite inyectar el runner en tests; por defecto
    ``subprocess.run``. Nunca lanza; devuelve None si no hay
    ratbagctl o no aparece el ratón.
    """
    try:
        if shutil.which("ratbagctl") is None:
            return None
        runner = run_fn or subprocess.run
        listed = runner(  # noqa: S603 - argv interno fijo
            ["ratbagctl", "list"],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=_SUBPROCESS_TIMEOUT_S,
            check=False,
        )
        try:
            text = bytes(getattr(listed, "stdout", b"") or b"").decode(
                "utf-8", "replace"
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/mouse_led.py:find_g203_device fallo ignorado: %r", exc)
            return None
        for slug in parse_ratbag_list(text):
            try:
                info = runner(  # noqa: S603 - argv interno fijo
                    ["ratbagctl", slug, "info"],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    timeout=_SUBPROCESS_TIMEOUT_S,
                    check=False,
                )
                try:
                    info_text = bytes(
                        getattr(info, "stdout", b"") or b""
                    ).decode("utf-8", "replace")
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("core/mouse_led.py:find_g203_device fallo ignorado: %r", exc)
                    continue
                if _looks_like_g203(info_text):
                    return slug
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("core/mouse_led.py:find_g203_device fallo ignorado: %r", exc)
                continue
        return None
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/mouse_led.py:find_g203_device fallo ignorado: %r", exc)
        return None


def resolve_openrgb_exe() -> str | None:
    """Localiza ``OpenRGB.exe`` en Windows. Nunca lanza."""
    try:
        override = str(os.environ.get(ENV_OPENRGB_EXE) or "").strip().strip('"')
        if override:
            try:
                if Path(override).is_file():
                    return str(Path(override))
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("core/mouse_led.py:resolve_openrgb_exe fallo ignorado: %r", exc)
            found = shutil.which(override)
            if found:
                return found
        for name in ("OpenRGB", "openrgb"):
            try:
                found = shutil.which(name)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("core/mouse_led.py:resolve_openrgb_exe fallo ignorado: %r", exc)
                found = None
            if found:
                return found
        candidates: list[str] = []
        try:
            program_files = os.environ.get("ProgramFiles", r"C:\Program Files")
            program_files_x86 = os.environ.get(
                "ProgramFiles(x86)", r"C:\Program Files (x86)"
            )
            local_app = os.environ.get("LOCALAPPDATA", "")
            candidates = [
                str(Path(program_files) / "OpenRGB" / "OpenRGB.exe"),
                str(Path(program_files_x86) / "OpenRGB" / "OpenRGB.exe"),
                str(
                    Path(program_files_x86)
                    / "OpenRGB Windows 64-bit"
                    / "OpenRGB.exe"
                ),
            ]
            if local_app:
                candidates.append(
                    str(Path(local_app) / "Programs" / "OpenRGB" / "OpenRGB.exe")
                )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/mouse_led.py:resolve_openrgb_exe fallo ignorado: %r", exc)
            candidates = []
        for candidate in candidates:
            try:
                if candidate and Path(candidate).is_file():
                    return candidate
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("core/mouse_led.py:resolve_openrgb_exe fallo ignorado: %r", exc)
                continue
        return None
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/mouse_led.py:resolve_openrgb_exe fallo ignorado: %r", exc)
        return None


class MouseLedGovernor:
    """Guarda de LED. Idempotente y silencioso. Nunca lanza."""

    def __init__(self) -> None:
        self._linux_device: str | None = None
        self._linux_probed: bool = False
        self._linux_saved: dict[str, str] | None = None
        self._openrgb_exe: str | None = None
        self._openrgb_probed: bool = False
        self._led_off: bool = False
        # HID directo (cero dependencias). _backend recuerda con qué
        # se apagó para restaurar por la misma vía.
        self._backend: str | None = None
        self._hid_node: str | None = None
        self._hid_pid: int | None = None
        self._hid_saved: bytes | None = None
        self._hid_get_tried: bool = False
        self._udev_attempted: bool = False
        # Caché negativa HID con TTL: sin G203 en hidraw o sin permiso
        # de escritura no repetir el escaneo en cada acquire() (el poll
        # de FS llama cada 200 ms), pero expira a los
        # HID_UNAVAILABLE_TTL_S para reintentar dentro de la misma
        # sesión de FS (p. ej. tras instalar la regla udev, que ya
        # lleva su propio `udevadm trigger`). release() también la
        # limpia, así cada entrada en FS reintenta al instante.
        self._hid_unavailable_until: float = 0.0

    @property
    def is_active(self) -> bool:
        """True si el LED está actualmente apagado por DevHub."""
        try:
            return bool(self._led_off)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/mouse_led.py:is_active fallo ignorado: %r", exc)
            return False

    def acquire(self, reason: str = "Reproducción en pantalla completa") -> bool:
        """Apaga el LED. Devuelve True si quedó apagado.

        Idempotente: si ya está apagado no reescribe el hardware.
        """
        try:
            if _env_disabled():
                dlog("acquire: desactivado por entorno")
                return False
            if self._led_off:
                dlog("acquire: ya apagado (idempotente)")
                return True
            _reason = str(reason or "")[:200]
            from core.platform_utils import is_windows

            dlog(f"acquire: intento ({_reason})")
            ok = (
                self._acquire_windows()
                if is_windows()
                else self._acquire_linux()
            )
            if ok:
                self._led_off = True
                dlog(f"acquire: OK backend={self._backend}")
                return True
            dlog("acquire: FALLO todos los backends")
            return False
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/mouse_led.py:acquire fallo ignorado: %r", exc)
            dlog(f"acquire: EXCEPCION {exc!r}")
            return False

    def release(self) -> None:
        """Restaura el LED. Nunca lanza."""
        try:
            if not self._led_off:
                # Nunca se adquirió (p. ej. sin G203): aun así la caché
                # negativa HID expira aquí, así el próximo FS reintenta
                # el escaneo una vez en vez de recordarlo para siempre.
                # Y el intento de regla udev se rearme: si el usuario
                # canceló el pkexec una vez, el próximo FS vuelve a
                # preguntar en vez de no intentarlo nunca más.
                self._hid_unavailable_until = 0.0
                self._udev_attempted = False
                return
            from core.platform_utils import is_windows

            try:
                if is_windows():
                    self._release_windows()
                else:
                    self._release_linux()
            finally:
                self._led_off = False
                self._backend = None
                self._linux_saved = None
                self._hid_saved = None
                self._hid_get_tried = False
                # La caché negativa HID no sobrevive a una sesión de
                # cine: el próximo FS reintenta el escaneo al instante.
                self._hid_unavailable_until = 0.0
                self._udev_attempted = False
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/mouse_led.py:release fallo ignorado: %r", exc)
            try:
                self._led_off = False
                self._backend = None
                self._linux_saved = None
                self._hid_saved = None
                self._hid_get_tried = False
                self._hid_unavailable_until = 0.0
                self._udev_attempted = False
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("core/mouse_led.py:release fallo ignorado: %r", exc)

    # -- HID directo (cero dependencias, ambas plataformas) --------
    def _acquire_hid(self) -> bool:
        """Apaga por HID directo. True si el ratón confirmó."""
        try:
            from core import mouse_led_hid as _hid

            from core.platform_utils import is_windows

            if is_windows():
                pid = _hid.windows_find_g203()
                if pid is None:
                    return False
                if _hid.windows_write_mode(int(pid), _hid.build_off_packet(int(pid))):
                    self._backend = "hid"
                    self._hid_pid = int(pid)
                    self._hid_saved = None
                    return True
                return False
            if time.monotonic() < self._hid_unavailable_until:
                return False
            found = _hid.find_g203_hidraw()
            if found is None:
                self._hid_unavailable_until = (
                    time.monotonic() + HID_UNAVAILABLE_TTL_S
                )
                dlog("hid: raton no encontrado en hidraw")
                return False
            node, pid = found
            self._hid_node = node
            self._hid_pid = int(pid)
            if not _hid.hidraw_writable(node):
                # Sin permiso: la app instala su regla udev (pkexec, una
                # vez por sesión) y el siguiente reintento (al expirar
                # el TTL o al salir/entrar en FS) lo reintenta ya con
                # el nodo escribible por el trigger de udev.
                self._hid_unavailable_until = (
                    time.monotonic() + HID_UNAVAILABLE_TTL_S
                )
                if not self._udev_attempted:
                    self._udev_attempted = True
                    try:
                        _hid.install_udev_rules()
                    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                        logger.debug("core/mouse_led.py:_acquire_hid fallo ignorado: %r", exc)
                return False
            if not self._hid_get_tried:
                self._hid_get_tried = True
                try:
                    saved = _hid.linux_get_report(node)
                    if _hid.valid_saved_packet(saved):
                        self._hid_saved = bytes(saved) if saved else None
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("core/mouse_led.py:_acquire_hid fallo ignorado: %r", exc)
            dlog(f"hid: nodo={node} pid={pid:#x} escribible={_hid.hidraw_writable(node)}")
            if _hid.linux_write_mode(node, int(pid), _hid.build_off_packet(int(pid))):
                self._backend = "hid"
                dlog("hid: apagado OK")
                return True
            dlog(
                "hid: escritura FALLO "
                f"errno={_hid.get_last_write_errno()}"
            )
            return False
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/mouse_led.py:_acquire_hid fallo ignorado: %r", exc)
            return False

    def _release_hid(self) -> None:
        """Restaura por HID directo. Nunca lanza."""
        try:
            from core import mouse_led_hid as _hid

            from core.platform_utils import is_windows

            if is_windows():
                pid = self._hid_pid
                if pid is None:
                    pid = _hid.windows_find_g203()
                if pid is None:
                    return
                saved = self._hid_saved
                if saved and _hid.valid_saved_packet(saved):
                    _hid.windows_write_mode(int(pid), bytes(saved))
                else:
                    _hid.windows_write_mode(int(pid), _hid.build_cycle_packet(int(pid)))
                return
            node = self._hid_node
            pid = self._hid_pid
            if not node or pid is None:
                dlog("hid: release sin nodo/pid cacheados; no escribe")
                return
            saved = self._hid_saved
            if saved and _hid.valid_saved_packet(saved):
                restore_pkt = bytes(saved)
            else:
                restore_pkt = _hid.build_cycle_packet(int(pid))
            dlog(f"hid: release escribe nodo={node} pkt={restore_pkt.hex()}")
            _hid.linux_write_mode(node, int(pid), restore_pkt)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/mouse_led.py:_release_hid fallo ignorado: %r", exc)

    # -- Linux: ratbagctl (respaldo si está instalado) --------------
    def _run(self, argv: list[str], timeout: int = _SUBPROCESS_TIMEOUT_S):
        try:
            return subprocess.run(  # noqa: S603 - argv interno fijo
                argv,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=timeout,
                check=False,
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/mouse_led.py:_run fallo ignorado: %r", exc)
            return None

    def _linux_device_get(self) -> str | None:
        try:
            if self._linux_device:
                return self._linux_device
            if self._linux_probed:
                return None
            self._linux_probed = True
            self._linux_device = find_g203_device()
            return self._linux_device
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/mouse_led.py:_linux_device_get fallo ignorado: %r", exc)
            return None

    def _linux_led_get(self, device: str) -> dict[str, str] | None:
        """Lee el estado actual del LED 0 (zona única del G203)."""
        try:
            # Vía directa sobre el perfil activo; fallback con perfil 0.
            for argv in (
                ["ratbagctl", device, "led", "0", "get"],
                ["ratbagctl", device, "profile", "0", "led", "0", "get"],
            ):
                proc = self._run(argv)
                if proc is None or int(getattr(proc, "returncode", 1)) != 0:
                    continue
                try:
                    text = bytes(getattr(proc, "stdout", b"") or b"").decode(
                        "utf-8", "replace"
                    )
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("core/mouse_led.py:_linux_led_get fallo ignorado: %r", exc)
                    continue
                parsed = parse_led_get(text)
                if parsed.get("mode"):
                    return parsed
            return None
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/mouse_led.py:_linux_led_get fallo ignorado: %r", exc)
            return None

    def _linux_led_set(self, device: str, args: list[str]) -> bool:
        try:
            for prefix in (
                ["ratbagctl", device, "led", "0"],
                ["ratbagctl", device, "profile", "0", "led", "0"],
            ):
                proc = self._run(prefix + ["set"] + args)
                if proc is not None and int(getattr(proc, "returncode", 1)) == 0:
                    return True
            return False
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/mouse_led.py:_linux_led_set fallo ignorado: %r", exc)
            return False

    def _acquire_linux(self) -> bool:
        try:
            # Vía principal: HID directo, cero dependencias.
            try:
                if self._acquire_hid():
                    return True
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("core/mouse_led.py:_acquire_linux fallo ignorado: %r", exc)
            # Respaldo: ratbagctl si está instalado (captura exacta).
            if shutil.which("ratbagctl") is None:
                return False
            device = self._linux_device_get()
            if not device:
                return False
            saved = self._linux_led_get(device)
            if not saved:
                return False
            if str(saved.get("mode") or "").lower() == "off":
                # Ya apagado fuera de DevHub: no hay nada que restaurar.
                self._linux_saved = None
                self._backend = "ratbag"
                return True
            if not self._linux_led_set(device, ["mode", "off"]):
                return False
            self._linux_saved = saved
            self._backend = "ratbag"
            return True
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/mouse_led.py:_acquire_linux fallo ignorado: %r", exc)
            return False

    def _release_linux(self) -> None:
        try:
            if self._backend == "hid":
                try:
                    self._release_hid()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("core/mouse_led.py:_release_linux fallo ignorado: %r", exc)
                return
            saved = self._linux_saved
            device = self._linux_device
            if not saved or not device:
                return
            try:
                mode = str(saved.get("mode") or "").strip().lower()
                if mode and mode in ("on", "off", "cycle", "breathing"):
                    self._linux_led_set(device, ["mode", mode])
                color = str(saved.get("color") or "").strip()
                if color and re.fullmatch(r"[0-9a-fA-F]{6}", color):
                    self._linux_led_set(device, ["color", color.lower()])
                brightness = str(saved.get("brightness") or "").strip()
                if brightness.isdigit():
                    value = max(0, min(255, int(brightness)))
                    self._linux_led_set(device, ["brightness", str(value)])
                rate = str(saved.get("rate") or saved.get("duration") or "").strip()
                if rate.isdigit():
                    self._linux_led_set(device, ["rate", rate])
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("core/mouse_led.py:_release_linux fallo ignorado: %r", exc)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/mouse_led.py:_release_linux fallo ignorado: %r", exc)

    # -- Windows: OpenRGB ------------------------------------------
    def _openrgb_exe_get(self) -> str | None:
        try:
            if self._openrgb_exe:
                return self._openrgb_exe
            if self._openrgb_probed:
                return None
            self._openrgb_probed = True
            self._openrgb_exe = resolve_openrgb_exe()
            return self._openrgb_exe
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/mouse_led.py:_openrgb_exe_get fallo ignorado: %r", exc)
            return None

    def _openrgb_apply(self, profile: str) -> bool:
        try:
            exe = self._openrgb_exe_get()
            if not exe:
                return False
            proc = self._run([exe, "--profile", profile], timeout=_OPENRGB_TIMEOUT_S)
            return proc is not None and int(getattr(proc, "returncode", 1)) == 0
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/mouse_led.py:_openrgb_apply fallo ignorado: %r", exc)
            return False

    def _acquire_windows(self) -> bool:
        try:
            # Vía principal: HID directo, cero dependencias.
            try:
                if self._acquire_hid():
                    return True
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("core/mouse_led.py:_acquire_windows fallo ignorado: %r", exc)
            # Respaldo: perfil OpenRGB si está instalado.
            if self._openrgb_apply(OFF_PROFILE):
                self._backend = "openrgb"
                return True
            return False
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/mouse_led.py:_acquire_windows fallo ignorado: %r", exc)
            return False

    def _release_windows(self) -> None:
        try:
            if self._backend == "hid":
                try:
                    self._release_hid()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("core/mouse_led.py:_release_windows fallo ignorado: %r", exc)
                return
            self._openrgb_apply(ON_PROFILE)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/mouse_led.py:_release_windows fallo ignorado: %r", exc)
