"""Bloqueo de archivos multiplataforma (fcntl en POSIX, msvcrt en Windows).

Sustituye el uso directo de ``import fcntl`` en task_manager y
media_manager, que impedía arrancar DevHub en Windows con
``ModuleNotFoundError: No module named 'fcntl'``.

Contrato: exclusión mutua entre procesos para ciclos
read-modify-write sobre JSON pequeños. El lock intra-proceso por hilos
sigue gestionado por cada manager (threading.Lock por ruta).
"""

from __future__ import annotations

import contextlib
import os
from pathlib import Path
from typing import Iterator

try:  # POSIX
    import fcntl  # type: ignore[import-not-found]
except ImportError:  # Windows
    fcntl = None  # type: ignore[assignment]

try:  # Windows stdlib
    import msvcrt  # type: ignore[import-not-found]
except ImportError:  # POSIX
    msvcrt = None  # type: ignore[assignment]


def _lock_fd(descriptor: int) -> None:
    """Bloqueo exclusivo bloqueante sobre un descriptor abierto."""
    if fcntl is not None:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        return
    if msvcrt is not None:
        # msvcrt.locking opera sobre el principio del fichero; fijamos 1 byte.
        os.lseek(descriptor, 0, os.SEEK_SET)
        # LK_LOCK es bloqueante. Reintento defensivo ante error transitorio.
        msvcrt.locking(descriptor, msvcrt.LK_LOCK, 1)
        return
    # Sin backend (plataforma exótica): no-op. La protección por hilos del
    # manager sigue evitando carreras dentro del mismo proceso.


def _unlock_fd(descriptor: int) -> None:
    """Libera el bloqueo adquirido con _lock_fd (best-effort)."""
    try:
        if fcntl is not None:
            fcntl.flock(descriptor, fcntl.LOCK_UN)
            return
        if msvcrt is not None:
            try:
                os.lseek(descriptor, 0, os.SEEK_SET)
                msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
    except OSError:
        pass


@contextlib.contextmanager
def file_lock(lock_path: Path | str) -> Iterator[int]:
    """Abre (creando) ``lock_path`` y mantiene bloqueo exclusivo.

    Yields el descriptor abierto. El llamante NO debe cerrarlo; el
    context manager lo desbloquea y cierra.
    """
    lock = Path(lock_path)
    lock.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(str(lock), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        _lock_fd(descriptor)
        yield descriptor
    finally:
        try:
            _unlock_fd(descriptor)
        finally:
            os.close(descriptor)
