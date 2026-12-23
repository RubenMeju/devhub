"""Escritura atómica compartida para ficheros de datos del usuario.

Este módulo es (Fase 4) la implementación canónica del patrón que
``config``, ``vault_manager`` y ``task_manager`` ya aplicaban por su
cuenta: escribir a un temporal en el MISMO directorio que el destino
(``tempfile.mkstemp``, que crea con ``O_EXCL``: nombre imposible de
predecir ni de secuestrar con un symlink), ``fsync`` del fichero,
modo privado aplicado al descriptor, ``os.replace`` con reintentos
ante bloqueos transitorios de Windows (AV/lectores → WinError 5) y
``fsync`` del directorio padre. Una interrupción a mitad de escritura
deja intacto el destino anterior y el temporal se limpia: nunca
queda un destino truncado a medias.

Las rutas históricas más sensibles (bóveda, config, tareas) conservan
por ahora su implementación propia ya endurecida; se migran a este
helper una por commit. La migración legacy (``core/migration.py``) es
la primera ruta migrada.
"""

from __future__ import annotations

import os
import shutil
import tempfile
import time
from pathlib import Path
from typing import BinaryIO, Callable

from core.filelock import fdopen_owning, fsync_parent_dir

_COPY_CHUNK_BYTES = 65536


def _is_windows() -> bool:
    return os.name == "nt"


def _replace_with_retry(source: Path, destination: Path) -> None:
    """``os.replace`` con reintentos ante bloqueos transitorios.

    Misma semántica que las copias de ``vault_manager``/``task_manager``:
    10 intentos ante ``PermissionError`` con pausa de 50 ms.
    """
    for attempt in range(10):
        try:
            os.replace(source, destination)
            return
        except PermissionError:
            if attempt == 9:
                raise
            time.sleep(0.05)


def ensure_private_parent(path: Path) -> Path:
    """Devuelve el padre de ``path`` creándolo con ``0700`` si falta.

    Si el directorio ya existe se refuerza su modo a ``0700`` en
    POSIX (best-effort), igual que el guardado de la bóveda.
    """
    parent = path.parent
    parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if not _is_windows():
        try:
            parent.chmod(0o700)
        except OSError:
            pass
    return parent


def _write_to_temp(
    parent: Path,
    write_fn: Callable[[BinaryIO], object],
    mode: int,
) -> Path:
    """Escribe vía ``write_fn`` en un temporal del directorio y lo
    devuelve listo para ``os.replace``. Ante cualquier fallo el
    temporal se borra y el destino queda intacto."""
    fd, temp_name = tempfile.mkstemp(
        prefix=".atomic-", suffix=".tmp", dir=str(parent)
    )
    temp_path = Path(temp_name)
    try:
        with fdopen_owning(fd, "wb") as handle:
            write_fn(handle)
            if not _is_windows():
                try:
                    os.fchmod(handle.fileno(), mode)
                except (OSError, AttributeError):
                    pass
            handle.flush()
            os.fsync(handle.fileno())
    except BaseException:
        try:
            temp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return temp_path


def _finish_replace(temp_path: Path, dest: Path, parent: Path) -> Path:
    try:
        _replace_with_retry(temp_path, dest)
    except BaseException:
        try:
            temp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    fsync_parent_dir(parent)
    return dest


def atomic_write_bytes(
    dest: Path | str, data: bytes, *, mode: int = 0o600
) -> Path:
    """Escribe ``data`` en ``dest`` de forma atómica (ver módulo)."""
    dest = Path(dest)
    parent = ensure_private_parent(dest)
    temp_path = _write_to_temp(parent, lambda fh: fh.write(data), mode)
    return _finish_replace(temp_path, dest, parent)


def atomic_copy_file_no_overwrite(
    src: Path | str, dest: Path | str, *, mode: int = 0o600
) -> Path:
    """Como ``atomic_copy_file`` pero FALLA si ``dest`` ya existe.

    El temporal se publica con ``os.link`` (mismo directorio): crear
    el enlace es atómico y falla con ``FileExistsError`` si el destino
    apareció mientras se copiaba, así que "nunca sobrescribir" se
    cumple también ante carreras, no solo con un ``exists()`` previo.
    """
    src = Path(src)
    dest = Path(dest)
    parent = ensure_private_parent(dest)
    try:
        src_stat = src.stat()
    except OSError:
        src_stat = None

    def _copy(handle: BinaryIO) -> None:
        with open(src, "rb") as source_handle:
            shutil.copyfileobj(
                source_handle, handle, _COPY_CHUNK_BYTES  # type: ignore[arg-type]
            )

    temp_path = _write_to_temp(parent, _copy, mode)
    try:
        os.link(temp_path, dest)
    except BaseException:
        try:
            temp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    try:
        temp_path.unlink(missing_ok=True)
    except OSError:
        pass
    fsync_parent_dir(parent)
    if src_stat is not None:
        try:
            os.utime(dest, (src_stat.st_atime, src_stat.st_mtime))
        except OSError:
            pass
    return dest


def atomic_copy_file(
    src: Path | str, dest: Path | str, *, mode: int = 0o600
) -> Path:
    """Copia ``src`` a ``dest`` de forma atómica, por streaming.

    El contenido nunca se carga entero en memoria. Conserva los
    tiempos (atime/mtime) del origen como hacía ``shutil.copy2``,
    best-effort; el modo destino es el privado ``mode`` (no el del
    origen), deliberadamente: estos ficheros son datos personales.
    """
    src = Path(src)
    dest = Path(dest)
    parent = ensure_private_parent(dest)
    try:
        src_stat = src.stat()
    except OSError:
        src_stat = None

    def _copy(handle: BinaryIO) -> None:
        with open(src, "rb") as source_handle:
            shutil.copyfileobj(
                source_handle, handle, _COPY_CHUNK_BYTES  # type: ignore[arg-type]
            )

    temp_path = _write_to_temp(parent, _copy, mode)
    result = _finish_replace(temp_path, dest, parent)
    if src_stat is not None:
        try:
            os.utime(
                dest,
                (src_stat.st_atime, src_stat.st_mtime),
            )
        except OSError:
            pass
    return result
