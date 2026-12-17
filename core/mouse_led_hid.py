"""Control HID directo del LED del Logitech G203 (sin dependencias).

Habla con el ratón sin ratbagctl ni OpenRGB, solo con la biblioteca
estándar de Python:

- Linux: ``hidraw`` + ``ioctl``/``write`` (stdlib ``os``/``fcntl``).
  Necesita permiso de escritura en el nodo hidraw del interfaz de
  control (interfaz USB 1,.vendor-specific); la regla udev la instala
  la propia app (ver ``ensure_udev_rules``).
- Windows: SetupAPI + ``HidD_SetOutputReport`` vía ``ctypes``
  (lo mismo que hace hidapi por dentro). Sin drivers ni servicios.

Protocolo (OpenRGB/g203-led + probado en un G203 Lightsync real):
report de SALIDA de 20 bytes con ID ``0x11`` dirigido al interfaz
USB 1 (``wIndex=0x01``). Cabeceras:

- Lightsync (``c092``/``c09d``): apagado con ``11 FF 0E 1B``
  (formato g203-led; el ``0x10`` de OpenRGB lo ignoran algunos
  firmwares), restauración con ciclo ``11 FF 0E 10``. Modo en
  byte 5 (``0x00`` = apagado).
- Prodigy (``c084``): ``11 FF 0E 3C``, modo en byte 5.

El ratón no persiste el estado (siempre arranca en ciclo) y no ofrece
lectura garantizada del modo actual: al restaurar sin estado previo
se reaplica el ciclo por defecto de fábrica. Todo best-effort y sin
lanzar excepciones nunca.
"""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
from pathlib import Path


VID_LOGITECH = 0x046D

# PID -> variante. 0xC09D es la segunda revisión del Lightsync
# (registrada en OpenRGB como LOGITECH_G203_LIGHTSYNC_PID_2).
G203_PIDS: dict[int, str] = {
    0xC084: "prodigy",
    0xC092: "lightsync",
    0xC09D: "lightsync",
}

REPORT_ID = 0x11
REPORT_LEN = 20

# Interfaz USB con el control LED (vendor-specific, no el ratón boot).
CONTROL_INTERFACE = 1

RULES_NAME = "60-devhub-g203.rules"

# Cabeceras aceptadas al validar una lectura (no escribir basura).
_KNOWN_HEADERS = (
    (0xFF, 0x0E, 0x10),  # Lightsync (OpenRGB)
    (0xFF, 0x0E, 0x1B),  # Lightsync (g203-led)
    (0xFF, 0x0E, 0x3C),  # Prodigy (wiki)
    (0xFF, 0x0E, 0x3B),  # Prodigy (g203-led)
    (0xFF, 0x0E, 0x3A),  # Prodigy (OpenRGB 1zone)
)


# -- Paquetes ------------------------------------------------------
def build_enable_packet() -> bytes:
    """Activa el control por software (OpenRGB lo envía al abrir).

    Sin este paquete previo el ratón ignora los cambios de modo.
    """
    buf = bytearray(REPORT_LEN)
    buf[0] = REPORT_ID
    buf[1] = 0xFF
    buf[2] = 0x0E
    buf[3] = 0x50
    buf[4] = 0x01
    buf[5] = 0x03
    buf[6] = 0x07
    return bytes(buf)


def build_off_packet(pid: int) -> bytes:
    """Paquete de 20 bytes que apaga el LED según la variante."""
    buf = bytearray(REPORT_LEN)
    buf[0] = REPORT_ID
    buf[1] = 0xFF
    buf[2] = 0x0E
    variant = G203_PIDS.get(int(pid), "lightsync")
    if variant == "prodigy":
        buf[3] = 0x3C
        # Modo 0x00 en byte 5, resto a cero (documentado en la wiki).
    else:
        # Lightsync: formato 0x1b de g203-led, probado en hardware real
        # (el 0x10 de OpenRGB lo ignoran algunos firmwares). Modo 0x00
        # en byte 5, resto a cero.
        buf[3] = 0x1B
    return bytes(buf)


def build_cycle_packet(
    pid: int, speed_ms: int = 5000, brightness_pct: int = 100
) -> bytes:
    """Ciclo por defecto de fábrica (restauración sin estado previo)."""
    try:
        speed = max(1000, min(65535, int(speed_ms)))
    except (TypeError, ValueError):
        speed = 5000
    try:
        brightness = max(1, min(100, int(brightness_pct)))
    except (TypeError, ValueError):
        brightness = 100
    buf = bytearray(REPORT_LEN)
    buf[0] = REPORT_ID
    buf[1] = 0xFF
    buf[2] = 0x0E
    variant = G203_PIDS.get(int(pid), "lightsync")
    if variant == "prodigy":
        buf[3] = 0x3C
        buf[5] = 0x02
        buf[11] = (speed >> 8) & 0xFF
        buf[12] = speed & 0xFF
        buf[13] = brightness
    else:
        buf[3] = 0x10
        buf[5] = 0x02
        buf[11] = (speed >> 8) & 0xFF
        buf[12] = speed & 0xFF
        buf[13] = brightness
        buf[16] = 0x01
    return bytes(buf)


def valid_saved_packet(packet: bytes | bytearray | None) -> bool:
    """True si un paquete leído parece un estado real (no basura)."""
    try:
        if packet is None or len(bytes(packet)) != REPORT_LEN:
            return False
        raw = bytes(packet)
        return bool(
            raw[0] == REPORT_ID
            and (raw[1], raw[2], raw[3]) in _KNOWN_HEADERS
        )
    except Exception:
        return False


# -- Descubrimiento (Linux) ----------------------------------------
def _parse_hid_id(text: str) -> tuple[int, int, int] | None:
    """Interpreta ``HID_ID=0003:0000046D:0000C092`` -> (bus, vid, pid)."""
    try:
        for line in str(text or "").splitlines():
            line = line.strip()
            if not line.startswith("HID_ID="):
                continue
            parts = line.split("=", 1)[1].split(":")
            if len(parts) != 3:
                return None
            return int(parts[0], 16), int(parts[1], 16), int(parts[2], 16)
        return None
    except Exception:
        return None


def _read_int_file(path: str) -> int | None:
    # sysfs imprime estos atributos en hexadecimal ("00", "01", ...).
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            return int(handle.read().strip(), 16)
    except Exception:
        return None


def find_g203_hidraw(
    sysfs_base: str = "/sys/class/hidraw",
    dev_base: str = "/dev",
) -> tuple[str, int] | None:
    """Localiza el nodo hidraw del interfaz de control del G203.

    Devuelve ``(ruta, pid)`` o None. Prefiere el interfaz
    vendor-specific (subclase/protocolo 0); nunca elige a ciegas el
    interfaz del ratón boot. Nunca lanza.
    """
    try:
        try:
            entries = sorted(os.listdir(sysfs_base))
        except OSError:
            return None
        fallback: tuple[str, int] | None = None
        for entry in entries:
            if not entry.startswith("hidraw"):
                continue
            uevent = os.path.join(sysfs_base, entry, "device", "uevent")
            try:
                with open(uevent, "r", encoding="utf-8", errors="replace") as fh:
                    parsed = _parse_hid_id(fh.read())
            except OSError:
                continue
            if parsed is None:
                continue
            _bus, vid, pid = parsed
            if vid != VID_LOGITECH or pid not in G203_PIDS:
                continue
            node = os.path.join(dev_base, entry)
            try:
                real = os.path.realpath(os.path.join(sysfs_base, entry, "device"))
                iface_dir = os.path.dirname(real)
                ifnum = _read_int_file(os.path.join(iface_dir, "bInterfaceNumber"))
                sub = _read_int_file(os.path.join(iface_dir, "bInterfaceSubClass"))
                proto = _read_int_file(os.path.join(iface_dir, "bInterfaceProtocol"))
            except Exception:
                ifnum, sub, proto = None, None, None
            if sub == 0 and proto == 0:
                return node, pid
            if ifnum == CONTROL_INTERFACE and fallback is None:
                fallback = (node, pid)
            elif fallback is None:
                fallback = (node, pid)
        return fallback
    except Exception:
        return None


def hidraw_writable(node: str) -> bool:
    """True si se puede abrir el nodo para escritura. Nunca lanza."""
    try:
        return bool(node) and os.access(node, os.W_OK)
    except Exception:
        return False


# -- E/S hidraw (Linux) --------------------------------------------
def _hid_ioc(direction: int, number: int, length: int) -> int:
    return (
        (int(direction) << 30)
        | (int(length) << 16)
        | (ord("H") << 8)
        | int(number)
    )


def hid_iocs_feature(length: int = REPORT_LEN) -> int:
    """Número ioctl HIDIOCSFEATURE(len)."""
    return _hid_ioc(3, 0x06, length)


def hid_iocg_feature(length: int = REPORT_LEN) -> int:
    """Número ioctl HIDIOCGFEATURE(len)."""
    return _hid_ioc(2, 0x07, length)


def _needs_enable(pid: int) -> bool:
    try:
        return G203_PIDS.get(int(pid)) == "lightsync"
    except Exception:
        return True


def linux_write_mode(node: str, pid: int, packet: bytes) -> bool:
    """Escribe un cambio de modo (con preámbulo si toca). Nunca lanza."""
    try:
        if _needs_enable(pid):
            # El resultado del preámbulo no decide: es best-effort.
            linux_write_report(node, build_enable_packet())
        return linux_write_report(node, packet)
    except Exception:
        return False


def linux_write_report(node: str, packet: bytes) -> bool:
    """Escribe un report de salida de 20 bytes. Nunca lanza."""
    fd = None
    try:
        raw = bytes(packet or b"")
        if len(raw) != REPORT_LEN or raw[0] != REPORT_ID:
            return False
        fd = os.open(node, os.O_WRONLY)
        try:
            view = memoryview(raw)
            total = 0
            while total < len(raw):
                written = os.write(fd, view[total:])
                if not written:
                    return False
                total += written
        finally:
            try:
                os.close(fd)
            except OSError:
                pass
            fd = None
        return True
    except OSError:
        return False
    except Exception:
        return False
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except Exception:
                pass


def linux_get_report(
    node: str, report_id: int = REPORT_ID, length: int = REPORT_LEN
) -> bytes | None:
    """Lee un feature report (GET). None si no soportado. Nunca lanza."""
    try:
        import fcntl  # noqa: PLC0415 - solo existe en POSIX

        fd = None
        try:
            fd = os.open(node, os.O_RDONLY)
        except OSError:
            return None
        try:
            buf = bytes([int(report_id)] + [0] * (int(length) - 1))
            out = fcntl.ioctl(fd, hid_iocg_feature(int(length)), buf, True)
            raw = bytes(out)
            if len(raw) != int(length) or not raw or raw[0] != int(report_id):
                return None
            return raw
        except OSError:
            return None
        finally:
            try:
                os.close(fd)
            except Exception:
                pass
    except Exception:
        return None


# -- Windows (ctypes, sin dependencias) ------------------------------
def _windows_g203_paths() -> list[tuple[str, int]]:
    """Enumera ``(ruta, pid)`` del interfaz 1 de cada G203. Nunca lanza."""
    try:
        if os.name != "nt":
            return []
        import ctypes  # noqa: PLC0415 - WinDLL solo existe en Windows
        from ctypes import wintypes

        setupapi = ctypes.WinDLL("setupapi")
        hid = ctypes.WinDLL("hid")

        guid = ctypes.create_string_buffer(16)
        if not hid.HidD_GetHidGuid(guid):
            return []

        DIGCF_PRESENT = 0x02
        DIGCF_DEVICEINTERFACE = 0x10

        class _IfaceData(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.DWORD),
                ("InterfaceClassGuid", ctypes.c_byte * 16),
                ("Flags", wintypes.DWORD),
                ("Reserved", ctypes.c_void_p),
            ]

        devs = setupapi.SetupDiGetClassDevsA(
            guid, None, None, DIGCF_PRESENT | DIGCF_DEVICEINTERFACE
        )
        if int(devs) == -1:
            return []
        found: list[tuple[str, int]] = []
        try:
            index = 0
            while True:
                data = _IfaceData()
                data.cbSize = ctypes.sizeof(_IfaceData)
                ok = setupapi.SetupDiEnumDeviceInterfaces(
                    devs, None, guid, index, ctypes.byref(data)
                )
                index += 1
                if not ok:
                    break
                needed = wintypes.DWORD(0)
                setupapi.SetupDiGetDeviceInterfaceDetailA(
                    devs, ctypes.byref(data), None, 0, ctypes.byref(needed), None
                )
                if not needed.value:
                    continue
                detail = ctypes.create_string_buffer(needed.value)
                # cbSize: 8 en x64 (DWORD + primer WCHAR alineado).
                detail_cb = 8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 6
                ctypes.c_uint32.from_buffer(detail, 0).value = detail_cb
                ok = setupapi.SetupDiGetDeviceInterfaceDetailA(
                    devs,
                    ctypes.byref(data),
                    detail,
                    needed.value,
                    None,
                    None,
                )
                if not ok:
                    continue
                path = ctypes.string_at(
                    ctypes.addressof(detail) + 4
                ).decode("utf-8", "replace")
                lowered = path.lower()
                if "vid_046d" not in lowered or "mi_01" not in lowered:
                    continue
                for pid in G203_PIDS:
                    if f"pid_{pid:04x}" in lowered:
                        found.append((path, pid))
                        break
            return found
        finally:
            try:
                setupapi.SetupDiDestroyDeviceInfoList(devs)
            except Exception:
                pass
    except Exception:
        return []


def windows_find_g203() -> int | None:
    """PID del primer G203 (interfaz 1) o None. Nunca lanza."""
    try:
        paths = _windows_g203_paths()
        if not paths:
            return None
        return int(paths[0][1])
    except Exception:
        return None


def windows_write_mode(pid: int, packet: bytes) -> bool:
    """Envía un cambio de modo (con preámbulo si toca). Nunca lanza."""
    try:
        if _needs_enable(pid):
            # El resultado del preámbulo no decide: es best-effort.
            windows_write_report(build_enable_packet())
        return windows_write_report(packet)
    except Exception:
        return False


def windows_write_report(packet: bytes) -> bool:
    """Envía el report de salida vía HidD_SetOutputReport. Nunca lanza.

    Equivalente a lo que hace hidapi por dentro (SET_REPORT Output por
    el endpoint de control): funciona sin drivers ni servicios, con el
    ratón en uso. Solo elige el interfaz 1 (``MI_01``).
    """
    try:
        raw = bytes(packet or b"")
        if len(raw) != REPORT_LEN or raw[0] != REPORT_ID:
            return False
        if os.name != "nt":
            return False
        import ctypes  # noqa: PLC0415 - WinDLL solo existe en Windows

        hid = ctypes.WinDLL("hid")
        for path, _pid in _windows_g203_paths():
            try:
                handle = ctypes.windll.kernel32.CreateFileW(
                    path,
                    0x40000000,  # GENERIC_WRITE
                    0x00000001 | 0x00000002,  # SHARE READ|WRITE
                    None,
                    3,  # OPEN_EXISTING
                    0,
                    None,
                )
            except Exception:
                continue
            if int(handle) == -1:
                continue
            try:
                buf = ctypes.create_string_buffer(raw, len(raw))
                if hid.HidD_SetOutputReport(handle, buf, len(raw)):
                    return True
            except Exception:
                continue
            finally:
                try:
                    ctypes.windll.kernel32.CloseHandle(handle)
                except Exception:
                    pass
        return False
    except Exception:
        return False


# -- Regla udev (Linux): la instala la propia app --------------------
def rules_body() -> str:
    """Contenido de la regla udev empaquetada. Nunca lanza."""
    try:
        lines = [
            "# DevHub: permite a la sesion del usuario hablar con el control LED del",
            "# Logitech G203 (Prodigy c084 / Lightsync c092 y c09d) sin ser root.",
            "# La instala la propia aplicacion (pkexec) la primera vez que hace falta;",
            "# este fichero viaja dentro del AppImage (assets/udev/).",
        ]
        for pid in sorted(G203_PIDS):
            lines.append(
                f'SUBSYSTEM=="hidraw", ATTRS{{idVendor}}=="046d", '
                f'ATTRS{{idProduct}}=="{pid:04x}", '
                f'TAG+="uaccess", GROUP="plugdev", MODE="0660"'
            )
        return "\n".join(lines) + "\n"
    except Exception:
        return ""


def bundled_rules_path() -> Path | None:
    """Ruta de la regla dentro del paquete (repo o AppImage)."""
    try:
        candidate = (
            Path(__file__).resolve().parent.parent / "assets" / "udev" / RULES_NAME
        )
        if candidate.is_file():
            return candidate
        return None
    except Exception:
        return None


def system_rules_path() -> Path:
    """Destino del sistema (requiere root; lo pone pkexec)."""
    return Path("/etc/udev/rules.d") / RULES_NAME


def udev_rules_ok() -> bool:
    """True si la regla del sistema ya coincide. Nunca lanza."""
    try:
        target = system_rules_path()
        if not target.is_file():
            return False
        try:
            current = target.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return False
        return current == rules_body()
    except Exception:
        return False


def install_udev_rules(run_fn=None) -> bool:
    """Instala la regla vía pkexec (no bloquea) o informa que ya está.

    Devuelve True si no hay nada que hacer o el instalador se lanzó;
    False si no se pudo (sin pkexec, sin regla empaquetada, ...).
    Pensado para llamarse una sola vez por sesión: si el usuario
    cancela la autenticación, el LED simplemente no se apaga esta vez.
    Nunca lanza.
    """
    try:
        if udev_rules_ok():
            return True
        src = bundled_rules_path()
        if src is None:
            return False
        if shutil.which("pkexec") is None:
            return False
        script = (
            f"cp -f {shlex.quote(str(src))} {shlex.quote(str(system_rules_path()))}"
            f" && chmod 0644 {shlex.quote(str(system_rules_path()))}"
            " && (udevadm control --reload-rules || /sbin/udevadm control --reload-rules)"
            " && (udevadm trigger --subsystem-match=hidraw --action=change"
            " || /sbin/udevadm trigger --subsystem-match=hidraw --action=change)"
        )
        launcher = run_fn or subprocess.Popen
        launcher(  # noqa: S603 - argv fijo, rutas entrecomilladas
            ["pkexec", "sh", "-c", script],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            start_new_session=True,
        )
        return True
    except Exception:
        return False
