"""Detección de unidades de almacenamiento del sistema (solo lectura).

Pure Python salvo ``psutil`` (ya dependencia del proyecto). Sin Qt,
sin red, sin hilos: el llamante decide dónde ejecutar la recogida
(ver ``ui/drives_worker.py`` para la versión asíncrona con caché).

No inventa etiquetas ni capacidades: lo desconocido es ``None`` y la
interfaz lo muestra como «—» / «No disponible» vía
``core.storage_info.format_bytes``.
"""

from __future__ import annotations

import logging

import os
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Iterable

logger = logging.getLogger(__name__)


@dataclass
class DriveInfo:
    """Una unidad de almacenamiento detectada."""

    device: str
    mount: str
    fstype: str
    label: str | None = None
    total: int | None = None
    used: int | None = None
    free: int | None = None
    percent: float | None = None
    available: bool = True
    removable: bool | None = None
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @staticmethod
    def from_dict(data: dict[str, Any]) -> "DriveInfo":
        fstype_raw = data.get("fstype")
        info = DriveInfo(
            device=str(data.get("device") or ""),
            mount=str(data.get("mount") or ""),
            fstype=str(fstype_raw) if fstype_raw is not None else "",
        )
        for field in ("label", "error"):
            value = data.get(field)
            setattr(info, field, str(value) if value is not None else None)
        for field in ("total", "used", "free"):
            value = data.get(field)
            try:
                setattr(info, field, int(value) if value is not None else None)
            except (TypeError, ValueError):
                setattr(info, field, None)
        try:
            percent = data.get("percent")
            info.percent = (
                max(0.0, min(100.0, float(percent)))
                if percent is not None
                else None
            )
        except (TypeError, ValueError):
            info.percent = None
        info.available = bool(data.get("available", True))
        removable = data.get("removable")
        info.removable = (
            bool(removable) if removable is not None else None
        )
        return info


#: Sistemas de archivos virtuales/temporales que nunca son unidades
#: de usuario. Lista de denegación (no blanca): todo lo demás se
#: conserva para no ocultar discos reales con fstype poco común.
EXCLUDED_FSTYPES: frozenset[str] = frozenset({
    "proc",
    "sysfs",
    "tmpfs",
    "devtmpfs",
    "devpts",
    "securityfs",
    "cgroup",
    "cgroup2",
    "pstore",
    "bpf",
    "tracefs",
    "debugfs",
    "configfs",
    "fusectl",
    "hugetlbfs",
    "mqueue",
    "squashfs",
    "overlay",
    "aufs",
    "autofs",
    "efivarfs",
    "nsfs",
})

#: Prefijos de montaje irrelevantes en Linux (entornos snap,
#: contenedores, pseudo-sistemas). Solo prefijos exactos de sistema.
EXCLUDED_MOUNT_PREFIXES: tuple[str, ...] = (
    "/proc",
    "/sys",
    "/dev",
    "/run",
    "/snap",
    "/var/lib/snapd",
    "/var/lib/docker",
)

#: Prefijos de montaje legítimos documentados (informativo; no se
#: usan como lista blanca: sirven para marcar extraíbles).
REMOVABLE_MOUNT_PREFIXES: tuple[str, ...] = (
    "/media/",
    "/mnt/",
    "/run/media/",
)


def _is_windows() -> bool:
    try:
        from core.platform_utils import is_windows

        return bool(is_windows())
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/drives_info.py:_is_windows fallo ignorado: %r", exc)
        return os.name == "nt"


def _read_linux_label(device: str) -> str | None:
    """Etiqueta de volumen en Linux vía /dev/disk/by-label (best-effort)."""
    try:
        by_label = Path("/dev/disk/by-label")
        if not by_label.is_dir():
            return None
        try:
            target_real = Path(device).resolve()
        except OSError:
            return None
        for entry in by_label.iterdir():
            try:
                if entry.resolve() == target_real:
                    name = entry.name
                    return name if name else None
            except OSError:
                continue
    except OSError:
        pass
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/drives_info.py:_read_linux_label fallo ignorado: %r", exc)
    return None


def _read_windows_label(mount: str) -> str | None:
    """Etiqueta de volumen en Windows vía GetVolumeInformationW."""
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        volume_name = ctypes.create_unicode_buffer(256)
        root = mount
        if not root.endswith(("\\", "/")):
            root = root + "\\"
        ok = kernel32.GetVolumeInformationW(
            ctypes.c_wchar_p(root),
            volume_name,
            256,
            None,
            None,
            None,
            None,
            0,
        )
        if ok:
            name = volume_name.value.strip()
            return name or None
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/drives_info.py:_read_windows_label fallo ignorado: %r", exc)
    return None


def _default_label_fn(device: str, mount: str) -> str | None:
    if _is_windows():
        return _read_windows_label(mount)
    return _read_linux_label(device)


def _is_excluded(partition: Any, windows: bool) -> bool:
    try:
        fstype = str(getattr(partition, "fstype", "") or "").lower()
        mount = str(getattr(partition, "mountpoint", "") or "")
        opts = str(getattr(partition, "opts", "") or "").lower()
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/drives_info.py:_is_excluded fallo ignorado: %r", exc)
        return True
    if fstype in EXCLUDED_FSTYPES:
        return True
    if not windows:
        if not fstype:
            # fstype vacío en Linux suele ser pseudo-montaje.
            return True
        for prefix in EXCLUDED_MOUNT_PREFIXES:
            if mount == prefix or mount.startswith(prefix + "/"):
                return True
        return False
    # Windows: solo se excluye aquí lo claramente virtual; las
    # ópticas vacías se deciden tras probar disk_usage (ver abajo).
    if fstype in {"", "cdfs"} and "cdrom" in opts and not mount:
        return True
    return False


def _looks_removable(partition: Any, windows: bool) -> bool | None:
    try:
        mount = str(getattr(partition, "mountpoint", "") or "")
        opts = str(getattr(partition, "opts", "") or "").lower()
        fstype = str(getattr(partition, "fstype", "") or "").lower()
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/drives_info.py:_looks_removable fallo ignorado: %r", exc)
        return None
    if windows:
        if "removable" in opts:
            return True
        if mount:
            try:
                import ctypes

                drive_type = ctypes.windll.kernel32.GetDriveTypeW(  # type: ignore[attr-defined]
                    ctypes.c_wchar_p(mount)
                )
                # 2 = removable, 4 = remote, 5 = cdrom.
                if drive_type == 2:
                    return True
                if drive_type in (3, 6):
                    return False
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("core/drives_info.py:_looks_removable fallo ignorado: %r", exc)
        return None
    for prefix in REMOVABLE_MOUNT_PREFIXES:
        if mount.startswith(prefix):
            return True
    if fstype in {"vfat", "exfat", "ntfs", "msdos"} and (
        mount.startswith("/media/") or mount.startswith("/mnt/")
    ):
        return True
    if mount in ("/", "/home", "/boot", "/boot/efi"):
        return False
    return None


def collect_drives(
    partitions_fn: Callable[[bool], Iterable[Any]] | None = None,
    usage_fn: Callable[[str], Any] | None = None,
    label_fn: Callable[[str, str], str | None] | None = None,
) -> list[DriveInfo]:
    """Detecta las unidades de almacenamiento relevantes (solo lectura).

    Cada unidad con error de permisos o desaparecida se devuelve con
    ``available=False`` (salvo ópticas vacías en Windows, que se
    omiten). Nunca lanza por una unidad concreta; ante un fallo
    global de ``disk_partitions`` devuelve ``[]``.
    """
    try:
        import psutil
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/drives_info.py:<módulo> fallo ignorado: %r", exc)
        return []
    windows = _is_windows()
    if partitions_fn is None:
        partitions_fn = psutil.disk_partitions
    if usage_fn is None:
        usage_fn = psutil.disk_usage
    if label_fn is None:
        label_fn = _default_label_fn
    try:
        partitions = list(partitions_fn(all=False))  # type: ignore[call-arg]
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/drives_info.py:<módulo> fallo ignorado: %r", exc)
        return []
    drives: list[DriveInfo] = []
    for part in partitions:
        try:
            device = str(getattr(part, "device", "") or "")
            mount = str(getattr(part, "mountpoint", "") or "")
            fstype = str(getattr(part, "fstype", "") or "")
            opts = str(getattr(part, "opts", "") or "")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/drives_info.py:<módulo> fallo ignorado: %r", exc)
            continue
        if not device or not mount:
            continue
        if _is_excluded(part, windows):
            continue
        info = DriveInfo(
            device=device,
            mount=mount,
            fstype=fstype,
            removable=_looks_removable(part, windows),
        )
        try:
            usage = usage_fn(mount)
        except (PermissionError, OSError) as exc:
            # Óptica vacía en Windows: no es una unidad utilizable,
            # se omite en lugar de mostrarse como no disponible.
            if windows and "cdrom" in opts.lower():
                continue
            info.available = False
            info.error = str(exc) if str(exc) else "No accesible"
            drives.append(info)
            continue
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/drives_info.py:<módulo> fallo ignorado: %r", exc)
            if windows and "cdrom" in opts.lower():
                continue
            info.available = False
            info.error = str(exc) if str(exc) else "No accesible"
            drives.append(info)
            continue
        try:
            total = int(usage.total)
            used = int(usage.used)
            free = int(usage.free)
        except (TypeError, ValueError, AttributeError):
            info.available = False
            info.error = "No accesible"
            drives.append(info)
            continue
        if total <= 0:
            info.available = False
            info.error = "No accesible"
            drives.append(info)
            continue
        info.total = total
        info.used = max(0, used)
        info.free = max(0, free)
        try:
            percent = float(used) / float(total) * 100.0
        except (ArithmeticError, ValueError):
            percent = None
        if percent is not None:
            try:
                info.percent = max(0.0, min(100.0, float(percent)))
            except (TypeError, ValueError):
                info.percent = None
        try:
            label = label_fn(device, mount)
            info.label = str(label) if label else None
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/drives_info.py:<módulo> fallo ignorado: %r", exc)
            info.label = None
        drives.append(info)
    drives.sort(key=lambda d: d.mount.lower())
    return drives


def display_name(drive: DriveInfo) -> str:
    """Nombre visible: etiqueta real si existe, si no el dispositivo."""
    if drive.label:
        return drive.label
    return drive.device or drive.mount


def usage_text(drive: DriveInfo) -> str:
    """Texto «ocupado / total (pct%)» o «—» si se desconoce."""
    try:
        from core.storage_info import format_bytes
    except Exception as exc:  # pragma: no cover - degradado sin import  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/drives_info.py:usage_text fallo ignorado: %r", exc)
        def format_bytes(num: Any) -> str:  # type: ignore[no-redef,misc]
            return "—" if num is None else str(num)

    if not drive.available or drive.total is None or drive.used is None:
        return "—"
    pct = f" ({drive.percent:.0f}%)" if drive.percent is not None else ""
    return f"{format_bytes(drive.used)} / {format_bytes(drive.total)}{pct}"
