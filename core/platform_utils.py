"""Plataforma: detección de SO, rutas, shell y terminal.

Este módulo es la única fuente de verdad sobre diferencias Linux/Windows.
El resto del código debe preguntar aquí en lugar de dispersar
``os.name`` / rutas hardcodeadas.

Fase 1: solo utilidades + filelock. La migración de datos (%APPDATA%)
se implementa en una etapa posterior y documentada aparte.
"""

from __future__ import annotations

import logging

import os
import shutil
import subprocess
from pathlib import Path

logger = logging.getLogger(__name__)
APP_NAME = "devhub"
WIN_APP_DIR_NAME = "DevHub"

_ENV_CONFIG_OVERRIDE = "DEVHUB_CONFIG_DIR"
_ENV_DATA_OVERRIDE = "DEVHUB_DATA_DIR"


def _os_name() -> str:
    """Nombre del SO (indirección para poder simular Windows en tests).

    No parchear ``os.name`` directamente: pathlib elige el flavour de
    Path según ``os.name`` real y rompería en Linux.
    """
    return os.name


def is_windows() -> bool:
    """Return True on Windows (os.name == 'nt')."""
    return _os_name() == "nt"


def is_linux() -> bool:
    """Return True on Linux."""
    return not is_windows()


def config_dir() -> Path:
    """Directorio de configuración según SO.

    - Windows: %APPDATA%\\DevHub (override DEVHUB_CONFIG_DIR para tests).
    - Linux: $XDG_CONFIG_HOME/devhub o ~/.config/devhub (sin cambios).
    """
    override = os.environ.get(_ENV_CONFIG_OVERRIDE)
    if override:
        return Path(override).expanduser()
    if is_windows():
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / WIN_APP_DIR_NAME
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / APP_NAME


def data_dir() -> Path:
    """Directorio de datos según SO.

    - Windows: %LOCALAPPDATA%\\DevHub (override DEVHUB_DATA_DIR para tests).
    - Linux: $XDG_DATA_HOME/devhub o ~/.local/share/devhub (sin cambios).
    """
    override = os.environ.get(_ENV_DATA_OVERRIDE)
    if override:
        return Path(override).expanduser()
    if is_windows():
        base = os.environ.get("LOCALAPPDATA") or str(
            Path.home() / "AppData" / "Local"
        )
        return Path(base) / WIN_APP_DIR_NAME
    base = os.environ.get("XDG_DATA_HOME") or str(
        Path.home() / ".local" / "share"
    )
    return Path(base) / APP_NAME


def legacy_linux_data_dir() -> Path:
    """Ruta de datos usada históricamente en Linux (origen de migración)."""
    base = os.environ.get("XDG_DATA_HOME") or str(
        Path.home() / ".local" / "share"
    )
    return Path(base) / APP_NAME


def legacy_linux_config_dir() -> Path:
    """Ruta de config usada históricamente en Linux (origen de migración)."""
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / APP_NAME


def ensure_private_dir(path: Path) -> None:
    """Crea un directorio con permisos privados (best-effort en Windows)."""
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        if not is_windows():
            path.chmod(0o700)
    except OSError:
        pass


def chmod_private(path: Path) -> None:
    """Aplica 0o600 en POSIX; en Windows no-op (la ACL real va aparte)."""
    try:
        if not is_windows():
            path.chmod(0o600)
    except OSError:
        pass


def default_shell_command(command_text: str, prefer: str = "auto") -> list[str]:
    """Construye el comando shell según SO.

    - Linux: siempre ``["bash", "-lc", command_text]``.
    - Windows: ``powershell -NoProfile -Command`` por defecto,
      ``cmd /c`` si ``prefer == "cmd"``.
    """
    if not is_windows():
        return ["bash", "-lc", command_text]
    if prefer == "cmd":
        return ["cmd", "/c", command_text]
    return [
        "powershell",
        "-NoProfile",
        "-NonInteractive",
        "-Command",
        command_text,
    ]


def find_terminal() -> str | None:
    """Localiza una terminal disponible según SO."""
    if is_windows():
        # Orden aprobado: Windows Terminal -> CMD -> PowerShell.
        for candidate in ("wt.exe", "cmd.exe", "powershell.exe"):
            found = shutil.which(candidate)
            if found:
                return found
        return None
    for candidate in ("x-terminal-emulator", "gnome-terminal"):
        found = shutil.which(candidate)
        if found:
            return found
    return None


def build_terminal_command(
    terminal: str, launcher: str, args: list[str]
) -> list[str]:
    """Construye el argv para abrir una terminal nueva con un comando."""
    name = Path(terminal).name.lower()
    if is_windows():
        if name in {"wt.exe", "wt"}:
            # `wt -w 0 new-tab -- <cmd>` abre pestaña nueva sin asumir perfil.
            return [terminal, "-w", "0", "new-tab", "--"] + [launcher] + args
        if name in {"powershell.exe", "powershell"}:
            joined = " ".join(f'"{a}"' if " " in a else a for a in [launcher, *args])
            return [terminal, "-NoExit", "-Command", joined]
        # cmd.exe (y fallback genérico Windows): `start "title" cmd...`.
        joined = " ".join(f'"{a}"' if " " in a else a for a in [launcher, *args])
        return [terminal, "/c", "start", '"devhub"', joined]
    # Linux: gnome-terminal / x-terminal-emulator usan `-e`.
    return [terminal, "-e", launcher, *args]


def launch_detached(argv: list[str], cwd: str | None = None) -> None:
    """Lanza un proceso separado sin bloquear ni heredar consola."""
    kwargs: dict = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": False if is_windows() else True,
    }
    if cwd:
        kwargs["cwd"] = cwd
    if is_windows():
        # DETACHED_PROCESS evita heredar la consola del padre.
        kwargs["creationflags"] = getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
    else:
        kwargs["start_new_session"] = True
    subprocess.Popen(argv, **kwargs)  # noqa: S603 - argv interno controlado


def open_path_in_explorer(path: Path | str) -> bool:
    """Abre una ruta local en el explorador predeterminado (no bloquea).

    Vía principal ``QDesktopServices.openUrl(QUrl.fromLocalFile(...))``
    (válida en Linux y Windows); si Qt devuelve ``False``, fallback a
    ``os.startfile`` (Windows) o ``xdg-open`` detached (Linux).

    No crea directorios ni modifica nada: si la ruta no existe
    devuelve ``False``. Nunca lanza excepción.
    """
    try:
        raw = str(path or "").strip()
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/platform_utils.py:open_path_in_explorer fallo ignorado: %r", exc)
        return False
    if not raw:
        return False
    try:
        target = str(Path(raw).expanduser())
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/platform_utils.py:open_path_in_explorer fallo ignorado: %r", exc)
        return False
    try:
        if not Path(target).exists():
            return False
    except OSError:
        return False
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/platform_utils.py:open_path_in_explorer fallo ignorado: %r", exc)
        return False
    try:
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices

        if bool(QDesktopServices.openUrl(QUrl.fromLocalFile(target))):
            return True
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/platform_utils.py:open_path_in_explorer fallo ignorado: %r", exc)
    try:
        if is_windows():
            import os as _os

            _os.startfile(target)  # noqa: S606 - ruta local verificada  # type: ignore[attr-defined]
            return True
        launch_detached(["xdg-open", target])
        return True
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/platform_utils.py:open_path_in_explorer fallo ignorado: %r", exc)
        return False


def set_windows_app_id(app_id: str = "devhub.devhub") -> None:
    """Fija AppUserModelID en Windows para agrupar la taskbar.

    No-op en Linux. Nunca lanza excepción.
    """
    if not is_windows():
        return
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)  # type: ignore[attr-defined]
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/platform_utils.py:set_windows_app_id fallo ignorado: %r", exc)


def secure_vault_file(path: Path) -> tuple[bool, str]:
    """Restringe ``vault.enc`` al usuario actual.

    - Linux: ``chmod 0o600`` (comportamiento histórico).
    - Windows: ACL NTFS solo-usuario vía ctypes/Advapi32 (sin pywin32).

    Returns (protegido, mensaje). Si Windows falla, protegido=False y el
    llamante DEBE mostrar advertencia visible (decisión aprobada).
    """
    if not is_windows():
        try:
            path.chmod(0o600)
            return True, "chmod 0600 aplicado"
        except OSError as exc:
            return False, f"No se pudo aplicar chmod 0600: {exc}"
    return _secure_file_windows_acl(path)


def _secure_file_windows_acl(path: Path) -> tuple[bool, str]:
    """Aplica ACL NTFS: DACL protegida solo con el usuario actual.

    Sin herencia (PROTECTED_DACL) ni entradas SYSTEM/Administradores:
    más estricto que el chmod 0600 clásico; el propietario conserva en
    todo caso la capacidad implícita de reajustar la DACL.
    """
    try:
        import ctypes
        from ctypes import wintypes
    except Exception as exc:  # pragma: no cover - import siempre existe en Win  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/platform_utils.py:_secure_file_windows_acl fallo ignorado: %r", exc)
        return False, f"ctypes no disponible: {exc}"

    try:
        advapi32 = ctypes.windll.advapi32  # type: ignore[attr-defined]

        # --- SID del usuario actual: proceso -> token -> GetTokenInformation.
        GetCurrentProcess = ctypes.windll.kernel32.GetCurrentProcess  # type: ignore[attr-defined]
        GetCurrentProcess.restype = wintypes.HANDLE
        OpenProcessToken = ctypes.windll.advapi32.OpenProcessToken  # type: ignore[attr-defined]
        OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD,
                                     ctypes.POINTER(wintypes.HANDLE)]
        OpenProcessToken.restype = wintypes.BOOL

        TOKEN_QUERY = 0x0008
        TokenUser = 1

        token = wintypes.HANDLE()
        if not OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY,
                                ctypes.byref(token)):
            return False, "No se pudo abrir el token del proceso"

        try:
            # 1ª llamada: tamaño necesario.
            needed = wintypes.DWORD(0)
            advapi32.GetTokenInformation(token, TokenUser, None, 0,
                                         ctypes.byref(needed))
            buf = ctypes.create_string_buffer(needed.value or 512)
            if not advapi32.GetTokenInformation(token, TokenUser, buf,
                                               needed, ctypes.byref(needed)):
                return False, "GetTokenInformation falló"
            # TOKEN_USER = { SID_AND_ATTRIBUTES User }, y en
            # SID_AND_ATTRIBUTES el puntero Sid es el PRIMER campo:
            # se lee en el offset 0 del buffer. (Leer tras el primer
            # puntero daría Attributes basura y la ACL siempre fallaba.)
            user_sid = ctypes.cast(
                ctypes.addressof(buf),
                ctypes.POINTER(ctypes.c_void_p),
            ).contents
            # user_sid es PVOID al SID; lo usamos tal cual.
            user_sid_ptr = ctypes.c_void_p(user_sid.value)

            # --- EXPLICIT_ACCESS para el usuario: GENERIC_ALL, GRANT.
            # Structs tipados: la alineación natural de ctypes reproduce
            # el layout MSVC x64 (Trustee en offset 16, TRUSTEE de 32 B).
            # Con el Trustee como bytes sueltos quedaba desplazado 4 B y
            # SetEntriesInAclA siempre fallaba.
            class TRUSTEE(ctypes.Structure):
                _fields_ = [
                    ("pMultipleTrustee", ctypes.c_void_p),
                    ("MultipleTrusteeOperation", wintypes.DWORD),
                    ("TrusteeForm", wintypes.DWORD),
                    ("TrusteeType", wintypes.DWORD),
                    ("ptstrName", ctypes.c_void_p),
                ]

            class EXPLICIT_ACCESS(ctypes.Structure):
                _fields_ = [
                    ("grfAccessPermissions", wintypes.DWORD),
                    ("grfAccessMode", ctypes.c_int),  # 1 = GRANT_ACCESS
                    ("grfInheritance", wintypes.DWORD),  # 0 = sin herencia
                    ("Trustee", TRUSTEE),
                ]

            ea = EXPLICIT_ACCESS()
            ea.grfAccessPermissions = 0x10000000  # GENERIC_ALL
            ea.grfAccessMode = 1  # GRANT_ACCESS
            ea.grfInheritance = 0
            ea.Trustee.pMultipleTrustee = None
            ea.Trustee.MultipleTrusteeOperation = 0  # NO_MULTIPLE_TRUSTEE
            ea.Trustee.TrusteeForm = 0  # TRUSTEE_IS_SID
            ea.Trustee.TrusteeType = 1  # TRUSTEE_IS_USER
            ea.Trustee.ptstrName = user_sid_ptr

            new_dacl = ctypes.c_void_p()
            res = advapi32.SetEntriesInAclA(
                1, ctypes.byref(ea), None, ctypes.byref(new_dacl)
            )
            if res != 0:
                return False, f"SetEntriesInAclA falló (código {res})"

            try:
                SE_FILE_OBJECT = 1
                DACL_SECURITY_INFORMATION = 0x00000004
                PROTECTED_DACL = 0x80000000
                # Variante W: la ruta viaja como wchar_t* nativa, sin
                # depender de la codepage ANSI del proceso.
                res = advapi32.SetNamedSecurityInfoW(
                    str(path),
                    SE_FILE_OBJECT,
                    DACL_SECURITY_INFORMATION | PROTECTED_DACL,
                    None,
                    None,
                    new_dacl,
                    None,
                )
            finally:
                try:
                    ctypes.windll.kernel32.LocalFree(new_dacl)  # type: ignore[attr-defined]
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("core/platform_utils.py:_secure_file_windows_acl fallo ignorado: %r", exc)
            if res != 0:
                return False, f"SetNamedSecurityInfoW falló (código {res})"
            return True, "ACL NTFS aplicada (solo usuario actual)"
        finally:
            try:
                ctypes.windll.kernel32.CloseHandle(token)  # type: ignore[attr-defined]
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("core/platform_utils.py:_secure_file_windows_acl fallo ignorado: %r", exc)
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/platform_utils.py:_secure_file_windows_acl fallo ignorado: %r", exc)
        return False, f"No se pudo aplicar ACL NTFS: {exc}"
