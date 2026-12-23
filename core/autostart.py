"""Inicio automático multiplataforma (solo usuario, sin administrador).

- Linux: ``~/.config/autostart/devhub.desktop`` con ``Exec=<exe> --minimized``.
  No depende de la ubicación del AppImage: se resuelve el ejecutable real
  (``sys.executable`` + script, o AppImage vía ``APPIMAGE``/``argv[0]``).
- Windows: ``HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run``
  valor ``DevHub`` = ``"<exe>" --minimized`` (comillas para rutas con
  espacios). Solo stdlib (``winreg``).

Nunca toca datos personales: solo crea/elimina su propia entrada.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

from core.platform_utils import _os_name

APP_ID = "DevHub"
DESKTOP_FILENAME = "devhub.desktop"
MINIMIZED_FLAG = "--minimized"


def _linux_autostart_file() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "autostart" / DESKTOP_FILENAME


def _resolve_executable() -> str:
    """Ejecutable real a registrar (AppImage-aware en Linux)."""
    appimage = os.environ.get("APPIMAGE", "").strip()
    if appimage:
        # APPIMAGE es entorno del proceso: solo se confía si es un
        # fichero .AppImage existente (mismo criterio que el updater).
        candidate = Path(appimage)
        try:
            if candidate.is_file() and candidate.name.lower().endswith(".appimage"):
                return appimage
        except OSError:
            pass
    argv0 = sys.argv[0] if sys.argv else ""
    # Congelado (PyInstaller/AppImage empaquetado): argv[0] es el binario.
    if getattr(sys, "frozen", False) and argv0:
        return os.path.abspath(argv0)
    # Desarrollo: python + main.py
    project_root = Path(__file__).resolve().parents[1]
    main_py = project_root / "main.py"
    if main_py.is_file():
        return f"{sys.executable} {main_py}"
    return sys.executable or argv0


def _windows_run_key():  # type: ignore[no-untyped-def]
    import winreg

    return winreg.ConnectRegistry(None, winreg.HKEY_CURRENT_USER), (
        r"Software\Microsoft\Windows\CurrentVersion\Run"
    )


def is_enabled(executable: str | None = None) -> bool:
    """True si el inicio automático de DevHub está activado."""
    if _os_name() == "nt":
        try:
            import winreg
        except ImportError:
            return False
        try:
            root, subkey = _windows_run_key()
            with root:
                with winreg.OpenKey(root, subkey, 0, winreg.KEY_READ) as key:  # type: ignore[attr-defined]
                    value, _ = winreg.QueryValueEx(key, APP_ID)  # type: ignore[attr-defined]
        except OSError:
            return False
        if executable is None:
            return bool(str(value).strip())
        return _quote_executable(executable) in str(value)
    return _linux_autostart_file().is_file()


def set_enabled(enabled: bool, executable: str | None = None) -> bool:
    """Activa/desactiva el inicio automático. Retorna éxito."""
    target = executable or _resolve_executable()
    if _os_name() == "nt":
        try:
            import winreg
        except ImportError:
            return False
        try:
            root, subkey = _windows_run_key()
            with root:
                if enabled:
                    with winreg.OpenKey(  # type: ignore[attr-defined]
                        root, subkey, 0, winreg.KEY_SET_VALUE  # type: ignore[attr-defined]
                    ) as key:
                        winreg.SetValueEx(  # type: ignore[attr-defined]
                            key, APP_ID, 0, winreg.REG_SZ,  # type: ignore[attr-defined]
                            f"{_quote_executable(target)} {MINIMIZED_FLAG}",
                        )
                else:
                    try:
                        with winreg.OpenKey(  # type: ignore[attr-defined]
                            root, subkey, 0, winreg.KEY_SET_VALUE  # type: ignore[attr-defined]
                        ) as key:
                            winreg.DeleteValue(key, APP_ID)  # type: ignore[attr-defined]
                    except FileNotFoundError:
                        pass
            return True
        except OSError:
            return False
    desktop_file = _linux_autostart_file()
    if enabled:
        try:
            # Atómico vía helper canónico (mkstemp O_EXCL en el mismo
            # directorio): el write_text directo seguía un symlink
            # plantado en ~/.config/autostart/devhub.desktop.
            from core.atomic_write import atomic_write_bytes

            atomic_write_bytes(
                desktop_file,
                _desktop_entry(target).encode("utf-8"),
                mode=0o644,
            )
            return True
        except OSError:
            return False
    try:
        desktop_file.unlink(missing_ok=True)
    except OSError:
        return False
    return True


def get_status() -> dict[str, Any]:
    """Estado legible para la UI (sin lanzar excepciones)."""
    try:
        enabled = is_enabled()
    except Exception:  # noqa: BLE001 - contrato "sin lanzar": degradar a False
        enabled = False
    return {
        "enabled": enabled,
        "method": (
            r"HKCU\Software\Microsoft\Windows\CurrentVersion\Run"
            if _os_name() == "nt"
            else "~/.config/autostart/devhub.desktop"
        ),
        "executable": _resolve_executable(),
    }


def _quote_executable(executable: str) -> str:
    executable = executable.strip().strip('"')
    if " " in executable and not (
        executable.startswith('"') and executable.endswith('"')
    ):
        return f'"{executable}"'
    return executable


def _quote_desktop_exec(value: str) -> str:
    """Quoting para ``Exec=`` según la Desktop Entry Specification.

    ``%`` siempre se duplica (``%%``) para no formar códigos de campo;
    si el valor va entrecomillado, ``"``, ````` `` ```` ``\\`` y ``$`` se
    escapan con backslash en el interior de las comillas.
    """
    text = str(value or "").strip().replace("%", "%%")
    needs_quotes = any(ch.isspace() for ch in text) or any(
        ch in text for ch in "\"'`$\\;&|*?~#()[]^!{}<>"
    )
    if not needs_quotes:
        return text
    escaped = (
        text.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("`", "\\`")
        .replace("$", "\\$")
    )
    return f'"{escaped}"'


def _desktop_entry(target: str) -> str:
    quoted = _quote_desktop_exec(target)
    return (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=DevHub\n"
        "Comment=Developer Hub (inicio automatico)\n"
        f"Exec={quoted} {MINIMIZED_FLAG}\n"
        "Icon=devhub\n"
        "Terminal=false\n"
        "Categories=Development;Utility;\n"
        "X-GNOME-Autostart-enabled=true\n"
    )
