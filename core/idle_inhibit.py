"""Inhibición del bloqueo/suspensión durante la reproducción.

Solo se usa en pantalla completa con vídeo presente (``PlayerWidget``
la mantiene en FS + Playing/Paused y la suelta con una gracia de
segundos al parar, terminar, fallar o salir de FS, y al instante al
apagar la app). Best-effort: si el sistema no ofrece ningún
mecanismo, no hace nada y nunca lanza.

Linux (se adquieren TODOS los disponibles, no solo el primero):
  1. ``systemd-inhibit --what=idle:sleep --mode=block sleep infinity``
     como hijo directo (muere con DevHub y logind libera solo).
     Esto frena el ``IdleAction`` de logind, pero en GNOME/KDE/Cinnamon
     NO basta para evitar el salvapantallas/bloqueo de sesión (el
     bloqueo lo dispara el salvapantallas de la sesión, no logind).
  2. ``org.freedesktop.ScreenSaver Inhibit/UnInhibit`` (lo implementan
     cinnamon-screensaver, GNOME Shell, KDE, etc. y es lo que realmente
     evita que la sesión se marque idle y pida contraseña).
  3. ``org.gnome.SessionManager Inhibit/UnInhibit`` (flags 4|8 =
     suspender + idle): cobertura extra en GNOME/Cinnamon, que es
     quien bloquea aunque exista el inhibitor de systemd.

  IMPORTANTE (bug histórico): los mecanismos 2 y 3 ligan la cookie a
  la conexión D-Bus del solicitante. Pedirlos con ``dbus-send`` (un
  proceso efímero que recoge la cookie y muere) hacía que la sesión
  liberara la inhibición al instante al desconectarse el sender: el
  bloqueo por inactividad saltaba igual en pantalla completa. Por eso
  se usan vía QtDBus en-proceso (``QDBusConnection.sessionBus()``), con
  la conexión viva mientras vive la app; ``dbus-send`` queda solo
  como fallback si QtDBus no está disponible.

Windows: ``SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED
| ES_DISPLAY_REQUIRED)`` vía ctypes (ya usado en platform_utils).
"""

from __future__ import annotations

import logging

import os
import shutil
import subprocess
import sys
import threading


logger = logging.getLogger(__name__)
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
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/idle_inhibit.py:_pdeathsig_preexec fallo ignorado: %r", exc)


def _env_disabled() -> bool:
    try:
        return str(os.environ.get("DEVHUB_NO_IDLE_INHIBIT") or "").strip() == "1"
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/idle_inhibit.py:_env_disabled fallo ignorado: %r", exc)
        return False


# -- QtDBus en-proceso (conexión persistente) --------------------------
# La sesión asocia cada cookie de inhibición a la conexión del bus que
# la pidió y la libera cuando esa conexión cae. Por eso el bus debe
# ser el de la propia app (QDBusConnection.sessionBus), NO un proceso
# efímero tipo dbus-send. Devuelve None si no hay QtDBus o no hay bus
# de sesión conectado (entonces se cae al fallback dbus-send).

def _qdbus_interface(service: str, path: str, iface: str):
    """Interfaz D-Bus de sesión vía QtDBus, o None. Parcheable en tests."""
    try:
        from PySide6.QtDBus import QDBusConnection, QDBusInterface

        bus = QDBusConnection.sessionBus()
        if not bus.isConnected():
            return None
        iface_obj = QDBusInterface(service, path, iface, bus)
        try:
            iface_obj.setTimeout(5000)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/idle_inhibit.py:_qdbus_interface fallo ignorado: %r", exc)
        return iface_obj
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/idle_inhibit.py:_qdbus_interface fallo ignorado: %r", exc)
        return None


def _qdbus_is_error(reply) -> bool:
    """True si el reply QDBusMessage es de error (type() en PySide6)."""
    try:
        from PySide6.QtDBus import QDBusMessage

        return reply.type() == QDBusMessage.MessageType.ErrorMessage
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/idle_inhibit.py:_qdbus_is_error fallo ignorado: %r", exc)
        try:
            is_error = getattr(reply, "isError", None)
            return bool(callable(is_error) and is_error())
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/idle_inhibit.py:_qdbus_is_error fallo ignorado: %r", exc)
            return False


def _qdbus_call_cookie(iface, method: str, *args) -> int | None:
    """Llamada QDBus que devuelve un uint32 (cookie) o None si falla."""
    try:
        reply = iface.call(method, *args)
        if _qdbus_is_error(reply):
            return None
        values = reply.arguments()
        if not values:
            return None
        return int(values[0])
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/idle_inhibit.py:_qdbus_call_cookie fallo ignorado: %r", exc)
        return None


def _qdbus_call_void(iface, method: str, *args) -> bool:
    """Llamada QDBus sin retorno útil. True si no fue error."""
    try:
        return not _qdbus_is_error(iface.call(method, *args))
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/idle_inhibit.py:_qdbus_call_void fallo ignorado: %r", exc)
        return False


class IdleInhibitor:
    """Guarda de inhibición. Idempotente y silencioso. Nunca lanza."""

    def __init__(self) -> None:
        self._proc: subprocess.Popen | None = None
        self._dbus_cookie: int | None = None
        self._gnome_cookie: int | None = None
        # Canal que produjo cada cookie (QDBus persistente o dbus-send):
        # UnInhibit debe salir por la misma conexión que Inhibit.
        self._dbus_via_qdbus: bool = False
        self._gnome_via_qdbus: bool = False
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
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("core/idle_inhibit.py:is_active fallo ignorado: %r", exc)
                    return True
            if self._dbus_cookie is not None:
                return True
            if self._gnome_cookie is not None:
                return True
            if self._windows_held:
                return True
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/idle_inhibit.py:is_active fallo ignorado: %r", exc)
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
                    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                        logger.debug("core/idle_inhibit.py:_acquire_locked fallo ignorado: %r", exc)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("core/idle_inhibit.py:_acquire_locked fallo ignorado: %r", exc)
            try:
                if self._dbus_cookie is None:
                    self._acquire_dbus(reason)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("core/idle_inhibit.py:_acquire_locked fallo ignorado: %r", exc)
            try:
                if self._gnome_cookie is None:
                    self._acquire_gnome(reason)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("core/idle_inhibit.py:_acquire_locked fallo ignorado: %r", exc)
            return self.is_active
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/idle_inhibit.py:_acquire_locked fallo ignorado: %r", exc)
            return False

    def release(self) -> None:
        with self._lock:
            self._release_locked()

    @staticmethod
    def _reap(proc: subprocess.Popen) -> None:
        """Termina un hijo y lo COSECHA siempre (sin zombies).

        terminate → wait(2 s) → kill → wait(2 s): tras el kill hay que
        esperar de nuevo o el hijo queda zombie hasta que el padre
        muere. Nunca lanza.
        """
        try:
            proc.terminate()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/idle_inhibit.py:_reap fallo ignorado: %r", exc)
        try:
            proc.wait(timeout=2)
            return
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/idle_inhibit.py:_reap fallo ignorado: %r", exc)
        try:
            proc.kill()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/idle_inhibit.py:_reap fallo ignorado: %r", exc)
        try:
            proc.wait(timeout=2)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/idle_inhibit.py:_reap fallo ignorado: %r", exc)

    def _release_locked(self) -> None:
        """Libera la inhibición. Nunca lanza."""
        try:
            if self._proc is not None:
                proc, self._proc = self._proc, None
                self._reap(proc)
            if self._dbus_cookie is not None:
                cookie, self._dbus_cookie = self._dbus_cookie, None
                try:
                    self._release_dbus(cookie)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("core/idle_inhibit.py:_release_locked fallo ignorado: %r", exc)
                finally:
                    self._dbus_via_qdbus = False
            if self._gnome_cookie is not None:
                cookie, self._gnome_cookie = self._gnome_cookie, None
                try:
                    self._release_gnome(cookie)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("core/idle_inhibit.py:_release_locked fallo ignorado: %r", exc)
                finally:
                    self._gnome_via_qdbus = False
            if self._windows_held:
                self._windows_held = False
                try:
                    self._release_windows()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("core/idle_inhibit.py:_release_locked fallo ignorado: %r", exc)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/idle_inhibit.py:_release_locked fallo ignorado: %r", exc)

    # -- Linux: systemd-inhibit --------------------------------------
    def _acquire_systemd(self, reason: str) -> bool:
        try:
            if shutil.which("systemd-inhibit") is None:
                return False
            _kwargs: dict = {}
            if sys.platform.startswith("linux"):
                # Muere con DevHub aunque sea por crash/kill -9 (Fase 1).
                _kwargs["preexec_fn"] = _pdeathsig_preexec
            proc = subprocess.Popen(  # noqa: S603, S607 - argv interno fijo sin shell (lista)
                [  # noqa: S607 - argv interno fijo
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
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("core/idle_inhibit.py:_acquire_systemd fallo ignorado: %r", exc)
            self._proc = proc
            return True
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/idle_inhibit.py:_acquire_systemd fallo ignorado: %r", exc)
            self._proc = None
            return False

    # -- Linux: org.freedesktop.ScreenSaver (QtDBus persistente) -------
    def _acquire_dbus(self, reason: str) -> bool:
        iface = _qdbus_interface(
            "org.freedesktop.ScreenSaver",
            "/org/freedesktop/ScreenSaver",
            "org.freedesktop.ScreenSaver",
        )
        if iface is not None:
            cookie = _qdbus_call_cookie(iface, "Inhibit", APP_WHO, reason)
            if cookie is not None:
                self._dbus_cookie = cookie
                self._dbus_via_qdbus = True
                return True
        self._dbus_via_qdbus = False
        return self._acquire_dbus_send(reason)

    def _acquire_dbus_send(self, reason: str) -> bool:
        # Fallback sin QtDBus: one-shot (la cookie puede evaporarse al
        # morir dbus-send en algunas sesiones; mejor que nada).
        try:
            if shutil.which("dbus-send") is None:
                return False
            out = subprocess.run(  # noqa: S603, S607 - argv interno fijo sin shell (lista)
                [  # noqa: S607 - argv interno fijo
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
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("core/idle_inhibit.py:_acquire_dbus_send fallo ignorado: %r", exc)
                return False
            import re as _re

            match = _re.search(r"uint32\s+(\d+)", text)
            if not match:
                return False
            self._dbus_cookie = int(match.group(1))
            return True
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/idle_inhibit.py:_acquire_dbus_send fallo ignorado: %r", exc)
            self._dbus_cookie = None
            return False

    def _release_dbus(self, cookie: int) -> None:
        if self._dbus_via_qdbus:
            iface = _qdbus_interface(
                "org.freedesktop.ScreenSaver",
                "/org/freedesktop/ScreenSaver",
                "org.freedesktop.ScreenSaver",
            )
            if iface is not None:
                _qdbus_call_void(iface, "UnInhibit", int(cookie))
                return
        self._release_dbus_send(cookie)

    def _release_dbus_send(self, cookie: int) -> None:
        try:
            subprocess.run(  # noqa: S603, S607 - argv interno fijo sin shell (lista)
                [  # noqa: S607 - argv interno fijo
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
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/idle_inhibit.py:_release_dbus_send fallo ignorado: %r", exc)

    # -- Linux: org.gnome.SessionManager vía dbus-send -----------------
    # Flags: 1=log out, 2=switch user, 4=suspend, 8=idle. Vídeo -> 4|8.
    _GNOME_INHIBIT_FLAGS = 12

    def _acquire_gnome(self, reason: str) -> bool:
        # OJO: PySide6 marshala los int de Python como int32 ('i') y
        # SessionManager exige uint32 ('susu'): verificado en vivo, la
        # llamada QDBus vuelve error de tipos. Se intenta igualmente
        # (recibiría cookie si una versión futura lo soporta) y si
        # falla se cae al fallback dbus-send de abajo.
        iface = _qdbus_interface(
            "org.gnome.SessionManager",
            "/org/gnome/SessionManager",
            "org.gnome.SessionManager",
        )
        if iface is not None:
            cookie = _qdbus_call_cookie(
                iface, "Inhibit", APP_WHO, 0, reason, self._GNOME_INHIBIT_FLAGS
            )
            if cookie is not None:
                self._gnome_cookie = cookie
                self._gnome_via_qdbus = True
                return True
        self._gnome_via_qdbus = False
        return self._acquire_gnome_send(reason)

    def _acquire_gnome_send(self, reason: str) -> bool:
        # Fallback sin QtDBus: one-shot (misma salvedad que en ScreenSaver).
        try:
            if shutil.which("dbus-send") is None:
                return False
            out = subprocess.run(  # noqa: S603, S607 - argv interno fijo sin shell (lista)
                [  # noqa: S607 - argv interno fijo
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
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("core/idle_inhibit.py:_acquire_gnome_send fallo ignorado: %r", exc)
                return False
            import re as _re

            match = _re.search(r"uint32\s+(\d+)", text)
            if not match:
                return False
            self._gnome_cookie = int(match.group(1))
            return True
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/idle_inhibit.py:_acquire_gnome_send fallo ignorado: %r", exc)
            self._gnome_cookie = None
            return False

    def _release_gnome(self, cookie: int) -> None:
        if self._gnome_via_qdbus:
            iface = _qdbus_interface(
                "org.gnome.SessionManager",
                "/org/gnome/SessionManager",
                "org.gnome.SessionManager",
            )
            if iface is not None:
                _qdbus_call_void(iface, "UnInhibit", int(cookie))
                return
        self._release_gnome_send(cookie)

    def _release_gnome_send(self, cookie: int) -> None:
        try:
            subprocess.run(  # noqa: S603, S607 - argv interno fijo sin shell (lista)
                [  # noqa: S607 - argv interno fijo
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
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/idle_inhibit.py:_release_gnome_send fallo ignorado: %r", exc)

    # -- Windows ------------------------------------------------------
    def _acquire_windows(self) -> bool:
        try:
            import ctypes

            ES_CONTINUOUS = 0x80000000
            ES_SYSTEM_REQUIRED = 0x00000001
            ES_DISPLAY_REQUIRED = 0x00000002
            ctypes.windll.kernel32.SetThreadExecutionState(  # type: ignore[attr-defined]
                ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED
            )
            self._windows_held = True
            return True
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/idle_inhibit.py:_acquire_windows fallo ignorado: %r", exc)
            self._windows_held = False
            return False

    def _release_windows(self) -> None:
        try:
            import ctypes

            ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)  # type: ignore[attr-defined]
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/idle_inhibit.py:_release_windows fallo ignorado: %r", exc)
