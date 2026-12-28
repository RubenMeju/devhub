"""Lock compartido para la configuración (Fase 2E.3.3).

Coordina ``save_config`` / ``update_config`` y la migración TMDB, entre
hilos y entre procesos. Sin dependencias nuevas: solo stdlib.

Orden global (nunca inverso)::

    1 config_thread  2 config_proc
    3 TmdbKeyStore._lock  4 VaultManager._persist_gate
    5 VaultManager._generation_lock
    6a backup _dir_lock  6b backup rotation.lock  6c _TMDB_CACHE_LOCK (vía persist)

Reglas anti-inversión (contractuales):

* ``config_lock`` siempre es outermost. ``_persist_gate`` nunca adquiere
  ``config_lock`` (``VaultManager._run_auto_backup`` usa ``load_config``
  sin locks; prohibido migrarlo a ``update_config``).
* ``fn`` pasado a ``run_if_generation_current`` / ``persist_if_fresh``
  nunca toca configuración, bóveda, red ni Qt. Solo puede usar los
  locks de caché TMDB (``_TMDB_CACHE_LOCK`` + ``file_lock``), siempre
  bajo ``_persist_gate`` ya tomado y sin anidar ningún otro bloqueo.
* La acción UI de migrar adquiere ``config_lock`` primero (no bloqueante)
  y libera antes de emitir señales o refrescar.
"""

from __future__ import annotations

import contextlib
import os
import threading
import time
from pathlib import Path
from typing import Iterator

try:  # POSIX
    import fcntl  # type: ignore[import-not-found]
except ImportError:  # Windows u otras plataformas.
    fcntl = None  # type: ignore[assignment]

try:  # Windows stdlib.
    import msvcrt  # type: ignore[import-not-found]
except ImportError:  # POSIX.
    msvcrt = None  # type: ignore[assignment]

__all__ = [
    "ConfigError",
    "ConfigLockTimeout",
    "ConfigMalformedError",
    "ConfigReadError",
    "ConfigUncertainError",
    "ConfigWriteError",
    "SymlinkRefusedError",
    "acquire_config_lock",
    "canonical_key",
    "is_within",
    "resolve_config_path",
]


# ----------------------------------------------------------------------
# Excepciones (definición única; core/config.py las reexporta)
# ----------------------------------------------------------------------
class ConfigError(Exception):
    """Base de errores de configuración (mensajes sin secretos)."""


class ConfigReadError(ConfigError):
    """No se pudo leer la configuración (EACCES/EIO, distinto de malformado)."""


class ConfigMalformedError(ConfigError):
    """La configuración no es un JSON válido o la raíz no es un objeto."""


class ConfigWriteError(ConfigError):
    """No se pudo persistir la configuración (solo NOT_WRITTEN)."""


class ConfigLockTimeout(ConfigWriteError):
    """Contención сверх timeout: no se adquirió el lock compartido."""


class ConfigUncertainError(ConfigWriteError):
    """Resultado indeterminado: no afirmar éxito ni fracaso; re-leer."""

    def __init__(self, message: str, *, needs_verify: bool = True) -> None:
        super().__init__(message)
        self.needs_verify = needs_verify


class SymlinkRefusedError(ConfigError):
    """La ruta de configuración implica un enlace simbólico: se rechaza."""


# ----------------------------------------------------------------------
# Ruta canónica + locks
# ----------------------------------------------------------------------
_process_guard = threading.Lock()
_process_locks: dict[str, threading.Lock] = {}


def canonical_key(path: Path | str) -> str:
    """Clave canónica compartida (misma que la migración histórica)."""
    return os.path.normcase(os.path.realpath(os.path.abspath(str(path))))


def _process_lock_for(path: Path | str) -> threading.Lock:
    key = canonical_key(path)
    with _process_guard:
        lock = _process_locks.get(key)
        if lock is None:
            lock = threading.Lock()
            _process_locks[key] = lock
        return lock


def _lock_file_for(path: Path | str) -> Path:
    p = Path(path)
    return p.parent / (p.name + ".migration.lock")


def is_within(path: Path | str, root: Path | str) -> bool:
    """True si ``path`` resuelto está dentro de ``root`` resuelto (o es igual)."""
    try:
        f = os.path.normcase(os.path.realpath(os.path.abspath(str(path))))
        r = os.path.normcase(os.path.realpath(os.path.abspath(str(root))))
        return f == r or f.startswith(r + os.sep)
    except (OSError, RuntimeError, TypeError, ValueError):
        return False


def resolve_config_path(
    path: Path | str, allowed_dir: Path | str | None = None
) -> tuple[Path, str]:
    """Valida symlinks y devuelve ``(real_file, parent_real)``.

    * Rechaza siempre el componente final symlink (incluido roto).
    * Permite padres enlazados estables; si ``allowed_dir`` se indica, el
      destino real debe estar dentro de ella (rechaza escapes).
    * El llamante debe comparar ``parent_real`` pre/post para detectar
      cambios de destino durante la operación (TOCTOU).
    """
    absolute = os.path.abspath(str(path))
    if os.path.islink(absolute):
        raise SymlinkRefusedError(
            "La ruta de configuración es un enlace simbólico."
        )
    try:
        parent_real = os.path.realpath(os.path.abspath(str(Path(path).parent)))
    except Exception as exc:
        raise SymlinkRefusedError(
            "La ruta de configuración no es válida."
        ) from exc
    real_file = Path(os.path.join(parent_real, os.path.basename(absolute)))
    if allowed_dir is not None and not is_within(real_file, allowed_dir):
        raise SymlinkRefusedError(
            "La ruta de configuración escapa del directorio permitido."
        )
    return real_file, parent_real


def _acquire_interprocess_nb(lock_path: Path) -> int | None:
    """Intento no bloqueante; fd abierto o None si ocupado."""
    try:
        fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
    except OSError:
        return None
    try:
        if fcntl is not None:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                os.close(fd)
                return None
            return fd
        if msvcrt is not None:
            try:
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            except OSError:
                try:
                    os.close(fd)
                except OSError:
                    pass
                return None
            return fd
        return fd
    except Exception:  # noqa: BLE001 - lock: jamás lanzar, se devuelve None
        try:
            os.close(fd)
        except OSError:
            pass
        return None


def _release_interprocess(fd: int) -> None:
    try:
        if fcntl is not None:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
        elif msvcrt is not None:
            try:
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
    finally:
        try:
            os.close(fd)
        except OSError:
            pass


@contextlib.contextmanager
def acquire_config_lock(
    path: Path | str, blocking: bool = True, timeout_s: float = 5.0
) -> Iterator[None]:
    """Adquiere hilo + interproceso, siempre en ese orden, con finally.

    * ``blocking=False``: intento único; si ocupado → ``ConfigLockTimeout``.
    * ``blocking=True``: espera acotada ``timeout_s`` (<=0 = intento único).
    Nunca mantener durante red, diálogos o Qt: solo memoria+disco local.
    """
    thread_lock = _process_lock_for(path)
    if not blocking or timeout_s <= 0:
        if not thread_lock.acquire(blocking=False):
            raise ConfigLockTimeout(
                "Hay otra operación de configuración en curso."
            )
        hold_thread = True
    else:
        deadline = time.monotonic() + max(0.0, float(timeout_s))
        hold_thread = False
        while True:
            if thread_lock.acquire(blocking=False):
                hold_thread = True
                break
            if time.monotonic() >= deadline:
                raise ConfigLockTimeout(
                    "Hay otra operación de configuración en curso."
                )
            time.sleep(0.05)
    try:
        lock_path = _lock_file_for(path)
        try:
            lock_path.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        if not blocking or timeout_s <= 0:
            fd = _acquire_interprocess_nb(lock_path)
            if fd is None:
                raise ConfigLockTimeout(
                    "Hay otra operación de configuración en curso."
                )
            try:
                yield
            finally:
                _release_interprocess(fd)
            return
        deadline = time.monotonic() + max(0.0, float(timeout_s))
        retry_fd: int | None = None
        while retry_fd is None:
            retry_fd = _acquire_interprocess_nb(lock_path)
            if retry_fd is not None:
                break
            if time.monotonic() >= deadline:
                raise ConfigLockTimeout(
                    "Hay otra operación de configuración en curso."
                )
            time.sleep(0.05)
        try:
            yield
        finally:
            if retry_fd is not None:
                _release_interprocess(retry_fd)
    finally:
        if hold_thread:
            try:
                thread_lock.release()
            except RuntimeError:
                pass
