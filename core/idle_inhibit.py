"""Inhibición del bloqueo/suspensión durante la reproducción.

Solo se usa en pantalla completa con vídeo presente (``PlayerWidget``
la mantiene en FS + Playing/Paused y la suelta con una gracia de
segundos al parar, terminar, fallar o salir de FS, y al instante al
apagar la app). Best-effort: si el sistema no ofrece ningún
mecanismo, no hace nada y nunca lanza.

Linux (se adquieren TODOS los disponibles, no solo el primero):
  1. ``systemd-inhibit --what=idle:sleep --mode=block sleep infinity``
     como hijo directo (muere con DevHub y logind libera solo).
     Esto frena el ``IdleAction`` de logind, pero en GNOME/KDE NO basta
     para evitar el salvapantallas/bloqueo de sesión.
  2. ``org.freedesktop.ScreenSaver Inhibit/UnInhibit`` vía ``dbus-send``
     (lo implementan GNOME Shell, KDE, etc. y es lo que realmente
     evita que la sesión se marque idle y pida contraseña).
  3. ``org.gnome.SessionManager Inhibit/UnInhibit`` (flags 4|8 =
     suspender + idle) vía ``dbus-send``: cobertura extra en GNOME,
     que es quien bloquea aunque exista el inhibitor de systemd.

Windows: ``SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED
| ES_DISPLAY_REQUIRED)`` vía ctypes (ya usado en platform_utils).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading


APP_WHO = "DevHub"
DEFAULT_REASON = "Reproducción en pantalla completa"


def _pdeathsig_preexec() -> None:  # noqa: D401 - solo en el hijo tras fork
    """``PR_SET_PDEATHSIG(SIGNAL=SIGTERM)`` en el hijo recién creado.

    Sin esto, si DevHub muere por crash/kill -9, el ``systemd-inhibit``
    (con ``sleep infinity``) queda huérfano y el lock de logind no se
    libera nunca. Best-effort: cualquier fallo se ignora y el hijo
    sigue con el comportamiento anterior. La guarda ``getppid()==1``
    cubre la carrera de morir entre el fork y el prctl.
    """
    try:
        import ctypes

        libc = ctypes.CDLL("libc.so.6", use_errno=True)
        libc.prctl(1, 15, 0, 0, 0)  # PR_SET_PDEATHSIG, SIGTERM
        if os.getppid() == 1:
            os._exit(1)
    except Exception:
        pass


def _env_disabled() -> bool:
    try:
        return str(os.environ.get("DEVHUB_NO_IDLE_INHIBIT") or "").strip() == "1"
    except Exception:
        return False


class IdleInhibitor:
    """Guarda de inhibición. Idempotente y silencioso. Nunca lanza."""

    def __init__(self) -> None:
        self._proc: subprocess.Popen | None = None
        self._dbus_cookie: int | None = None
        self._gnome_cookie: int | None = None
        self._windows_held: bool = False
        # Serializa acquire/release entre hilos (Fase 1): el watchdog de
        # FS y los cambios de estado pueden coincidir.
        self._lock = threading.RLock()

    @property
    def is_active(self) -> bool:
        try:
            if self._proc is not None:
                try:
                    if self._proc.poll() is None:
                        return True
                except Exception:
                    return True
            if self._dbus_cookie is not None:
                return True
            if self._gnome_cookie is not None:
                return True
            if self._windows_held:
                return True
        except Exception:
            pass
        return False

    def acquire(self, reason: str = DEFAULT_REASON) -> bool:
        with self._lock:
            return self._acquire_locked(reason)

    def _acquire_locked(self, reason: str = DEFAULT_REASON) -> bool:
        """Adquiere la inhibición. Devuelve True si quedó activa.

        Intenta TODOS los mecanismos disponibles (systemd + ScreenSaver
        + SessionManager) porque cada uno cubre una capa distinta del
        bloqueo: systemd solo no evita el salvapantallas de GNOME/KDE.
        """
        try:
            if _env_disabled():
                return False
            reason = str(reason or DEFAULT_REASON)[:200]
            from core.platform_utils import is_windows

            if is_windows():
                return self._acquire_windows()
            # Adquirir todo lo que falte (idempotente por mecanismo).
            try:
                if self._proc is None:
                    self._acquire_systemd(reason)
                else:
                    try:
                        if self._proc.poll() is not None:
                            self._proc = None
                            self._acquire_systemd(reason)
                    except Exception:
                        pass
            except Exception:
                pass
            try:
                if self._dbus_cookie is None:
                    self._acquire_dbus(reason)
            except Exception:
                pass
            try:
                if self._gnome_cookie is None:
                    self._acquire_gnome(reason)
            except Exception:
                pass
            return self.is_active
        except Exception:
            return False

    def release(self) -> None:
        with self._lock:
            self._release_locked()

    def _release_locked(self) -> None:
        """Libera la inhibición. Nunca lanza."""
        try:
            if self._proc is not None:
                proc, self._proc = self._proc, None
                try:
                    proc.terminate()
                except Exception:
                    pass
                try:
                    proc.wait(timeout=2)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
            if self._dbus_cookie is not None:
                cookie, self._dbus_cookie = self._dbus_cookie, None
                try:
                    self._release_dbus(cookie)
                except Exception:
                    pass
            if self._gnome_cookie is not None:
                cookie, self._gnome_cookie = self._gnome_cookie, None
                try:
                    self._release_gnome(cookie)
                except Exception:
                    pass
            if self._windows_held:
                self._windows_held = False
                try:
                    self._release_windows()
                except Exception:
                    pass
        except Exception:
            pass

    # -- Linux: systemd-inhibit --------------------------------------
    def _acquire_systemd(self, reason: str) -> bool:
        try:
            if shutil.which("systemd-inhibit") is None:
                return False
            _kwargs: dict = {}
            if sys.platform.startswith("linux"):
                # Muere con DevHub aunque sea por crash/kill -9 (Fase 1).
                _kwargs["preexec_fn"] = _pdeathsig_preexec
            proc = subprocess.Popen(  # noqa: S603 - argv interno fijo
                [
                    "systemd-inhibit",
                    "--what=idle:sleep",
                    f"--who={APP_WHO}",
                    f"--why={reason}",
                    "--mode=block",
                    "sleep",
                    "infinity",
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                start_new_session=True,
                **_kwargs,
            )
            try:
                if proc.poll() is not None:
                    return False
            except Exception:
                pass
            self._proc = proc
            return True
        except Exception:
            self._proc = None
            return False

    # -- Linux fallback: org.freedesktop.ScreenSaver vía dbus-send ---
    def _acquire_dbus(self, reason: str) -> bool:
        try:
            if shutil.which("dbus-send") is None:
                return False
            out = subprocess.run(  # noqa: S603 - argv interno fijo
                [
                    "dbus-send",
                    "--session",
                    "--print-reply",
                    "--dest=org.freedesktop.ScreenSaver",
                    "/org/freedesktop/ScreenSaver",
                    "org.freedesktop.ScreenSaver.Inhibit",
                    f"string:{APP_WHO}",
                    f"string:{reason}",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=5,
                check=False,
            )
            try:
                text = bytes(out.stdout or b"").decode("utf-8", "replace")
            except Exception:
                return False
            import re as _re

            match = _re.search(r"uint32\s+(\d+)", text)
            if not match:
                return False
            self._dbus_cookie = int(match.group(1))
            return True
        except Exception:
            self._dbus_cookie = None
            return False

    def _release_dbus(self, cookie: int) -> None:
        try:
            subprocess.run(  # noqa: S603 - argv interno fijo
                [
                    "dbus-send",
                    "--session",
                    "--type=method_call",
                    "--dest=org.freedesktop.ScreenSaver",
                    "/org/freedesktop/ScreenSaver",
                    "org.freedesktop.ScreenSaver.UnInhibit",
                    f"uint32:{int(cookie)}",
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                check=False,
            )
        except Exception:
            pass

    # -- Linux: org.gnome.SessionManager vía dbus-send -----------------
    # Flags: 1=log out, 2=switch user, 4=suspend, 8=idle. Vídeo -> 4|8.
    _GNOME_INHIBIT_FLAGS = 12

    def _acquire_gnome(self, reason: str) -> bool:
        try:
            if shutil.which("dbus-send") is None:
                return False
            out = subprocess.run(  # noqa: S603 - argv interno fijo
                [
                    "dbus-send",
                    "--session",
                    "--print-reply",
                    "--dest=org.gnome.SessionManager",
                    "/org/gnome/SessionManager",
                    "org.gnome.SessionManager.Inhibit",
                    f"string:{APP_WHO}",
                    "uint32:0",
                    f"string:{reason}",
                    f"uint32:{self._GNOME_INHIBIT_FLAGS}",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=5,
                check=False,
            )
            try:
                text = bytes(out.stdout or b"").decode("utf-8", "replace")
            except Exception:
                return False
            import re as _re

            match = _re.search(r"uint32\s+(\d+)", text)
            if not match:
                return False
            self._gnome_cookie = int(match.group(1))
            return True
        except Exception:
            self._gnome_cookie = None
            return False

    def _release_gnome(self, cookie: int) -> None:
        try:
            subprocess.run(  # noqa: S603 - argv interno fijo
                [
                    "dbus-send",
                    "--session",
                    "--type=method_call",
                    "--dest=org.gnome.SessionManager",
                    "/org/gnome/SessionManager",
                    "org.gnome.SessionManager.UnInhibit",
                    f"uint32:{int(cookie)}",
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                check=False,
            )
        except Exception:
            pass

    # -- Windows ------------------------------------------------------
    def _acquire_windows(self) -> bool:
        try:
            import ctypes

            ES_CONTINUOUS = 0x80000000
            ES_SYSTEM_REQUIRED = 0x00000001
            ES_DISPLAY_REQUIRED = 0x00000002
            ctypes.windll.kernel32.SetThreadExecutionState(
                ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED
            )
            self._windows_held = True
            return True
        except Exception:
            self._windows_held = False
            return False

    def _release_windows(self) -> None:
        try:
            import ctypes

            ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)
        except Exception:
            pass
