"""Migración voluntaria de la clave TMDB antigua hacia la bóveda cifrada.

Fase 2E.2.1: servicio aislado con las correcciones de la auditoría
independiente, sin dependencias de PySide6 ni de red.

Origen:  ``config.json`` → ``media.tmdb_api_key`` (texto en claro, inerte).
Destino: ``vault.enc`` → ``app_data.tmdb.api_key`` (cifrado, vía ``TmdbKeyStore``).

Contrato
--------
* La confirmación explícita del usuario la pide la futura capa de interfaz
  (``VaultTab``) **antes** de invocar a :func:`migrate_legacy_key`. Este
  módulo no muestra diálogos ni importa nada gráfico.
* Regla fundamental: nunca se elimina el origen antes de tener un backup
  válido de ``config.json`` **y** la clave verificada en la bóveda.
* Ningún resultado, excepción, mensaje o log incluye jamás el valor de
  la clave. La detección informa presencia/ausencia sin exponerla.
* Idempotente: si el proceso se interrumpe después de guardar en la
  bóveda, una segunda ejecución solo continúa la limpieza del origen
  (tras validar backup e igualdad interna); nunca reescribe la bóveda
  ni hace rollback destructivo de ella.

Integración 2E.3 (MEDIO-4 resuelto)
------------------------------------
* El servicio adquiere primero ``core.config_lock.acquire_config_lock``
  (hilo + interproceso, no bloqueante): el mismo lock que ``save_config``
  y ``update_config``. ``config_lock`` es siempre outermost.
* ``save_config``/``update_config`` sanitizan L1 (eliminan siempre
  ``media.tmdb_api_key``), por lo que un dict obsoleto ya no resucita.
* Tras ``COMPLETED`` la UI purga la referencia compartida en memoria
  (``purge_legacy_key_from_memory``); L1 protege los diccionarios
  bifurcados aunque la purga se omita.

Limitaciones de plataforma
--------------------------
* Linux: backup y reescritura con ``0600`` verificado por ``stat`` +
  ``fsync`` de fichero y de directorio. El directorio de configuración
  **no** se modifica (puede ser compartido o preexistente).
* Windows: la protección se delega en ``secure_vault_file`` (ACL NTFS
  solo-usuario) y su resultado real decide: si la ACL no puede aplicarse,
  la operación se aborta con ``BACKUP_ERROR``. El ``fsync`` de directorio
  no está disponible en Windows y se omite expresamente (sin él no puede
  garantizarse la misma durabilidad del nombre de fichero que en POSIX).
"""

from __future__ import annotations

import logging

import hashlib
import hmac
import json
import os
import stat
import threading
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any

from core import platform_utils as _platform
from core.config_lock import ConfigLockTimeout as _ConfigLockTimeout
from core.config_lock import acquire_config_lock as _acquire_config_lock
from core.tmdb_key_store import MAX_KEY_LENGTH as _TMDB_MAX_LENGTH
from core.tmdb_key_store import TmdbKeyNotFoundError, TmdbKeyStore
from core.vault_manager import VaultError, VaultLockedError, VaultManager

try:  # POSIX, para el bloqueo no bloqueante entre procesos.
    import fcntl  # type: ignore[import-not-found]
except ImportError:  # Windows u otras plataformas.
    fcntl = None  # type: ignore[assignment]

try:  # Windows stdlib.
    import msvcrt  # type: ignore[import-not-found]
except ImportError:  # POSIX.
    msvcrt = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)
__all__ = [
    "BackupError",
    "ConcurrentChangeError",
    "ConfigWriteError",
    "DetectionStatus",
    "FsyncError",
    "LegacyDetection",
    "MalformedConfigError",
    "MigrationError",
    "MigrationResult",
    "MigrationStatus",
    "ReadError",
    "SymlinkRefusedError",
    "create_config_backup",
    "detect_legacy_key",
    "migrate_legacy_key",
]

_BACKUP_INFIX = ".pre-migration-"
_BACKUP_SUFFIX = ".bak"
_LOCK_SUFFIX = ".migration.lock"
_TMP_SUFFIX = ".migration.tmp"
_MAX_BACKUP_ATTEMPTS = 100


# ----------------------------------------------------------------------
# Resultados tipados (nunca contienen la clave)
# ----------------------------------------------------------------------
class DetectionStatus(Enum):
    """Resultado de :func:`detect_legacy_key`.

    ``READ_ERROR`` distingue un fallo de lectura (p. ej. EACCES) de una
    configuración malformada: en ambos casos no se modifica nada.
    """

    FOUND = "found"
    NOT_FOUND = "not_found"
    MALFORMED = "malformed"
    READ_ERROR = "read_error"


class MigrationStatus(Enum):
    """Resultado de :func:`migrate_legacy_key`.

    ``CANCELLED`` está reservado para la futura capa de interfaz (el
    usuario cancela antes de invocar al servicio); este módulo nunca lo
    devuelve. ``SYMLINK_REFUSED`` indica rechazo conservador de rutas con
    enlaces simbólicos, antes de cualquier escritura. ``READ_ERROR``
    indica que el fichero no pudo leerse (distinto de malformado).
    """

    COMPLETED = "completed"
    NO_LEGACY = "no_legacy"
    VAULT_LOCKED = "vault_locked"
    ALREADY_IN_VAULT = "already_in_vault"
    BACKUP_ERROR = "backup_error"
    VAULT_WRITE_ERROR = "vault_write_error"
    VERIFY_ERROR = "verify_error"
    CONFIG_WRITE_ERROR = "config_write_error"
    MALFORMED_CONFIG = "malformed_config"
    CONCURRENCY_CONFLICT = "concurrency_conflict"
    SYMLINK_REFUSED = "symlink_refused"
    READ_ERROR = "read_error"
    CANCELLED = "cancelled"


@dataclass(frozen=True)
class LegacyDetection:
    """Presencia de clave antigua, sin exponer su contenido."""

    status: DetectionStatus
    found: bool
    reason: str


@dataclass(frozen=True)
class MigrationResult:
    """Resultado de la migración. ``message`` nunca incluye la clave.

    ``protection_warning`` es ``None`` cuando la protección del backup se
    verificó correctamente (solo backup/ACL, nunca durabilidad).
    ``durability_warning`` comunica ``REPLACED_UNCONFIRMED`` de la limpieza
    de ``config.json``: contenido nuevo verificado pero durabilidad del
    directorio no confirmada. Nunca se usa para justificar la continuación
    de una operación insegura: si la protección mínima no puede
    garantizarse, la operación se aborta con ``BACKUP_ERROR``.
    """

    status: MigrationStatus
    message: str
    backup_path: Path | None = None
    resumed: bool = False
    protection_warning: str | None = None
    durability_warning: str | None = None


class MigrationError(Exception):
    """Error base del servicio de migración (mensajes sin secretos)."""


class BackupError(MigrationError):
    """No se pudo crear o verificar la copia de ``config.json``."""

    def __init__(self, message: str, protection_warning: str | None = None) -> None:
        super().__init__(message)
        self.protection_warning = protection_warning


class MalformedConfigError(MigrationError):
    """``config.json`` tiene un formato no válido para migrar."""


class ReadError(MigrationError):
    """El archivo de configuración no pudo leerse (distinto de malformado)."""


class FsyncError(MigrationError):
    """No se pudo sincronizar un fichero o directorio con el disco."""


# B-4: subclases múltiples para captura cruzada con core.config_lock
# (compat: siguen siendo MigrationError y se capturan como antes, y además
# pueden capturarse con las excepciones de core.config/config_lock).
from core.config_lock import (
    ConfigWriteError as _SharedConfigWriteError,
)
from core.config_lock import (
    SymlinkRefusedError as _SharedSymlinkRefusedError,
)


class SymlinkRefusedError(_SharedSymlinkRefusedError, MigrationError):
    """La ruta de configuración implica un enlace simbólico: se rechaza."""


class ConcurrentChangeError(MigrationError):
    """La configuración cambió durante la migración."""


class ConfigWriteError(_SharedConfigWriteError, MigrationError):
    """No se pudo actualizar la configuración activa."""


class DurabilityUnconfirmed(MigrationError):
    """Limpieza verificada en lectura pero durabilidad no confirmada."""


# ----------------------------------------------------------------------
# Bloqueo de concurrencia (2E.3: lock compartido con core/config_lock)
# ----------------------------------------------------------------------
# Nota: el fichero ``<config>.migration.lock`` (vacío, sin secretos)
# puede quedar como residuo inocuo junto a la configuración; solo sirve
# para el bloqueo entre procesos y nunca contiene la clave.
# ``config_lock`` es siempre outermost y compartido con save/update.
from core import config_lock as _cfg_lock


def _process_lock_for(config_path: Path) -> threading.Lock:
    """Delegado al lock compartido (misma identidad canónica).

    Mantiene el nombre histórico para compatibilidad con tests; la
    identidad del candado es la de ``core.config_lock``.
    """
    return _cfg_lock._process_lock_for(config_path)  # noqa: SLF001


def _acquire_interprocess_lock(lock_path: Path) -> int | None:
    """Intenta un bloqueo exclusivo **no bloqueante** entre procesos.

    Devuelve el descriptor abierto (el llamante debe cerrarlo) o ``None``
    si otro proceso está migrando la misma configuración. Sin backend de
    bloqueo disponible se devuelve el descriptor sin bloquear (la
    protección por hilos sigue vigente).
    """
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
    except Exception:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/tmdb_legacy_migration.py:_acquire_interprocess_lock fallo ignorado")
        try:
            os.close(fd)
        except OSError:
            pass
        return None


def _release_interprocess_lock(fd: int) -> None:
    """Libera y cierra el descriptor del bloqueo entre procesos."""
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


# ----------------------------------------------------------------------
# Utilidades internas (todas sin exponer la clave)
# ----------------------------------------------------------------------
def _migration_allowed_root(path: Path | str) -> Path | None:
    """Directorio permitido para la migración o ``None`` si no aplica."""
    try:
        root = os.path.realpath(
            os.path.abspath(str(_platform.config_dir()))
        )
        ap = os.path.normcase(os.path.abspath(str(path)))
        rq = os.path.normcase(root)
        if ap == rq or ap.startswith(rq + os.sep):
            return Path(root)
    except Exception:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/tmdb_legacy_migration.py:_migration_allowed_root fallo ignorado")
    return None


def _refuse_symlinks(path: Path) -> None:
    """Rechaza el symlink final (incluido roto); permite padres estables.

    Política H-1 coherente con guardados normales: el destino real debe
    estar dentro del directorio de configuración permitido y los cambios
    de destino durante la operación se rechazan (padre pre/post + huella).
    Lanza :class:`SymlinkRefusedError` sin tocar nada.

    Nota TOCTOU: la revalidación pre/post mitiga pero no elimina la
    ventana hasta ``os.replace``; la verificación del documento completo
    tras el reemplazo impide declarar un éxito falso.
    """
    from core.config_lock import (
        SymlinkRefusedError as _SharedRefused,
    )
    from core.config_lock import resolve_config_path as _resolve

    try:
        _resolve(path, allowed_dir=_migration_allowed_root(path))
    except _SharedRefused as exc:
        raise SymlinkRefusedError(str(exc)) from exc


def _read_bytes(path: Path) -> bytes | None:
    """Lee el fichero completo o ``None`` si no existe.

    Lanza :class:`ReadError` ante cualquier otro fallo de E/S para
    distinguirlo de un JSON malformado.
    """
    try:
        return Path(path).read_bytes()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise ReadError(
            "No se pudo leer el archivo de configuración."
        ) from exc


def _parse_config(raw: bytes) -> Any:
    """Interpreta JSON o lanza ``MalformedConfigError`` (sin secretos)."""
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise MalformedConfigError(
            "La configuración no es un JSON válido."
        )


def _extract_legacy(data: Any) -> str | None:
    """Devuelve la clave antigua validada o ``None`` si no hay.

    Lanza ``MalformedConfigError`` ante tipos inesperados. La cadena
    devuelta solo se usa en memoria dentro de este módulo. No se restringe
    el alfabeto: cualquier ``str`` no vacío (tras ``strip``) dentro del
    límite de ``TmdbKeyStore`` es aceptable, incluido Unicode.
    """
    if not isinstance(data, dict):
        raise MalformedConfigError(
            "La configuración raíz tiene un formato no válido."
        )
    if "media" not in data:
        return None
    media = data["media"]
    if not isinstance(media, dict):
        raise MalformedConfigError(
            "La sección 'media' tiene un formato no válido."
        )
    if "tmdb_api_key" not in media:
        return None
    raw_key = media["tmdb_api_key"]
    if raw_key is None:
        return None
    if isinstance(raw_key, bool) or not isinstance(raw_key, str):
        raise MalformedConfigError(
            "La clave antigua tiene un tipo no válido."
        )
    cleaned = raw_key.strip()
    if not cleaned:
        return None
    if len(cleaned) > _TMDB_MAX_LENGTH:
        raise MalformedConfigError(
            "La clave antigua excede la longitud máxima admitida."
        )
    return cleaned


def _same_secret(left: str, right: str) -> bool:
    """Comparación interna de claves en tiempo constante, sin exponerlas.

    Compara representaciones UTF-8 en bytes (``compare_digest`` no admite
    ``str`` no ASCII). Ante cualquier error inesperado devuelve ``False``
    (dirección fail-closed: backup inválido, conflicto u otra clave).
    """
    try:
        return hmac.compare_digest(
            left.encode("utf-8"), right.encode("utf-8")
        )
    except Exception:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/tmdb_legacy_migration.py:_same_secret fallo ignorado")
        return False


def _fingerprint(raw: bytes) -> str:
    """Huella pública del contenido (para comparar sin mostrar nada)."""
    return hashlib.sha256(raw).hexdigest()


def _fsync_file(fd: int) -> None:
    """Sincroniza un fichero; cualquier error aborta con ``FsyncError``."""
    try:
        os.fsync(fd)
    except OSError as exc:
        raise FsyncError(
            "No se pudo sincronizar el archivo con el disco."
        ) from exc


def _write_all(fd: int, payload: bytes) -> None:
    """Escribe todo el buffer (nunca asume escritura total de os.write)."""
    view = memoryview(payload)
    total = len(view)
    done = 0
    attempts = 0
    while done < total:
        attempts += 1
        if attempts > 1_000_000:
            raise ConfigWriteError("No se pudo actualizar la configuración.")
        try:
            n = os.write(fd, view[done:])
        except BlockingIOError:
            continue
        except OSError as exc:
            raise ConfigWriteError(
                "No se pudo actualizar la configuración."
            ) from exc
        if n is None:
            continue
        if n == 0:
            raise ConfigWriteError("No se pudo actualizar la configuración.")
        done += n


def _fsync_directory(directory: Path) -> None:
    """Sincroniza el directorio; en POSIX los fallos abortan.

    En Windows no existe sincronización de directorios y se omite
    expresamente (limitación documentada: sin ella no puede garantizarse
    la misma durabilidad del nombre de fichero que en POSIX).
    """
    if _platform.is_windows():
        return
    try:
        fd = os.open(str(directory), os.O_RDONLY)
    except OSError as exc:
        raise FsyncError(
            "No se pudo sincronizar el directorio con el disco."
        ) from exc
    try:
        try:
            os.fsync(fd)
        except OSError as exc:
            raise FsyncError(
                "No se pudo sincronizar el directorio con el disco."
            ) from exc
    finally:
        try:
            os.close(fd)
        except OSError:
            pass


def _protect_file(path: Path) -> tuple[bool, str | None]:
    """Restringe el fichero al usuario actual, con verificación real.

    Devuelve ``(protegida, advertencia)``. En Linux aplica ``0600`` y lo
    verifica con ``stat`` (mecanismo verificable). En Windows comprueba
    el resultado real de ``secure_vault_file`` (ACL NTFS). Si la
    protección mínima no puede garantizarse, devuelve ``False`` y el
    llamante debe abortar: nunca se declara éxito sin verificación.
    Nunca lanza y nunca incluye secretos en la advertencia.
    """
    try:
        if not _platform.is_windows():
            try:
                path.chmod(0o600)
            except OSError:
                return (
                    False,
                    "No se pudo restringir el acceso al archivo de copia.",
                )
            try:
                mode = stat.S_IMODE(os.stat(str(path)).st_mode)
            except OSError:
                return (
                    False,
                    "No se pudo verificar la protección del archivo de copia.",
                )
            if mode & 0o077:
                return (
                    False,
                    "El archivo de copia no conserva permisos privados (0600).",
                )
            return True, None
        try:
            ok, message = _platform.secure_vault_file(path)
        except Exception:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/tmdb_legacy_migration.py:_protect_file fallo ignorado")
            return (
                False,
                "No se pudo aplicar la protección del archivo de copia.",
            )
        if not ok:
            return False, message or (
                "No se pudo aplicar la protección del archivo de copia."
            )
        return True, None
    except Exception:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/tmdb_legacy_migration.py:_protect_file fallo ignorado")
        return (
            False,
            "No se pudo proteger el archivo de copia.",
        )


def _backup_file_protected(path: Path) -> bool:
    """Indica si un backup previo está verificado como protegido.

    En POSIX verifica el modo ``0600`` por ``stat``. En Windows no existe
    verificación fiable de la ACL actual sin efectos laterales: por
    política conservadora (MEDIO-W1) se considera no reutilizable y se
    devuelve ``False``, forzando la creación de una copia nueva cuya ACL
    sí se exige en el momento de crearla. Nunca se declara protección
    satisfactoria sin verificación.
    """
    if _platform.is_windows():
        return False
    try:
        return stat.S_IMODE(os.stat(str(path)).st_mode) & 0o077 == 0
    except OSError:
        return False


def _backup_candidates(config_path: Path) -> list[Path]:
    """Backups previos ``*.pre-migration-*.bak`` ordenados (recientes primero)."""
    directory = config_path.parent
    try:
        entries = list(directory.iterdir())
    except OSError:
        return []
    prefix = config_path.name + _BACKUP_INFIX
    found = [
        p for p in entries
        if p.is_file() and p.name.startswith(prefix) and p.name.endswith(_BACKUP_SUFFIX)
    ]

    def _sort_key(p: Path) -> tuple[int, str]:
        try:
            return (p.stat().st_mtime_ns, p.name)
        except OSError:
            return (-1, p.name)

    found.sort(key=_sort_key, reverse=True)
    return found


def _is_valid_backup(backup_raw: bytes, original_raw: bytes, legacy: str) -> bool:
    """Comprueba que la copia conserva íntegramente el original."""
    if backup_raw != original_raw:
        return False
    try:
        stored = _extract_legacy(_parse_config(backup_raw))
    except MalformedConfigError:
        return False
    if stored is None:
        return False
    return _same_secret(stored, legacy)


# ----------------------------------------------------------------------
# API pública
# ----------------------------------------------------------------------
def detect_legacy_key(config_path: Path | str) -> LegacyDetection:
    """Detecta si existe clave antigua, sin exponer su contenido.

    Lee **solo** el fichero indicado (sin rutas globales ni
    ``load_config()``, cuyo fallback a valores predeterminados
    ocultaría una configuración malformada). La lectura es
    estrictamente de observación: nunca modifica nada.
    """
    path = Path(config_path)
    try:
        raw = _read_bytes(path)
    except ReadError:
        return LegacyDetection(
            status=DetectionStatus.READ_ERROR,
            found=False,
            reason="No se pudo leer el archivo de configuración.",
        )
    if raw is None:
        return LegacyDetection(
            status=DetectionStatus.NOT_FOUND,
            found=False,
            reason="No existe archivo de configuración.",
        )
    try:
        legacy = _extract_legacy(_parse_config(raw))
    except MalformedConfigError as exc:
        return LegacyDetection(
            status=DetectionStatus.MALFORMED,
            found=False,
            reason=str(exc),
        )
    if legacy is None:
        return LegacyDetection(
            status=DetectionStatus.NOT_FOUND,
            found=False,
            reason="No existe clave antigua en la configuración.",
        )
    return LegacyDetection(
        status=DetectionStatus.FOUND,
        found=True,
        reason="Existe una clave antigua pendiente de migrar.",
    )


def create_config_backup(config_path: Path | str) -> Path:
    """Crea una copia protegida de ``config.json`` y la verifica.

    Nombre ``config.json.pre-migration-<UTC>-<N>.bak``, sin sobrescribir
    copias previas (reintento con siguiente sufijo ante ``EEXIST``),
    permisos privados desde la creación y verificados, ``flush`` +
    ``fsync`` y sincronización del directorio. Relee la copia y comprueba
    que es JSON válido idéntico al original y que conserva la clave
    antigua (comparación interna, sin mostrarla). Rechaza symlinks.

    Lanza :class:`BackupError`, :class:`MalformedConfigError` o
    :class:`SymlinkRefusedError` sin modificar la bóveda ni el original;
    cualquier copia recién creada que no pueda verificarse se elimina.
    """
    path = Path(config_path)
    _refuse_symlinks(path)
    try:
        original = _read_bytes(path)
    except ReadError as exc:
        raise BackupError(str(exc))
    if original is None:
        raise BackupError("No existe archivo de configuración del que copiar.")
    try:
        legacy = _extract_legacy(_parse_config(original))
    except MalformedConfigError as exc:
        raise MalformedConfigError(str(exc))
    if legacy is None:
        raise BackupError("No existe clave antigua que respaldar.")

    directory = path.parent
    if not directory.is_dir():
        raise BackupError("No se pudo crear la copia de seguridad.")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    base = f"{path.name}{_BACKUP_INFIX}{stamp}"
    candidate = directory / f"{base}{_BACKUP_SUFFIX}"
    counter = 0
    while candidate.exists():
        counter += 1
        candidate = directory / f"{base}-{counter}{_BACKUP_SUFFIX}"

    attempts = 0
    fd = None
    while fd is None:
        try:
            # O_BINARY: sin él Windows traduce \n a \r\n al escribir y la
            # copia deja de ser byte-idéntica al original (verificación).
            fd = os.open(str(candidate),
                         os.O_CREAT | os.O_EXCL | os.O_WRONLY
                         | getattr(os, "O_BINARY", 0), 0o600)
        except FileExistsError:
            # Carrera con el mismo segundo: siguiente sufijo, sin sobrescribir.
            attempts += 1
            if attempts >= _MAX_BACKUP_ATTEMPTS:
                raise BackupError("No se pudo crear la copia de seguridad.")
            counter += 1
            candidate = directory / f"{base}-{counter}{_BACKUP_SUFFIX}"
        except OSError:
            raise BackupError("No se pudo crear la copia de seguridad.")

    def _discard() -> None:
        try:
            candidate.unlink()
        except OSError:
            pass

    try:
        try:
            os.write(fd, original)
            _fsync_file(fd)
        finally:
            os.close(fd)
    except (OSError, FsyncError):
        _discard()
        raise BackupError("No se pudo crear la copia de seguridad.")
    protected, warning = _protect_file(candidate)
    if not protected:
        _discard()
        raise BackupError(
            "No se pudo crear la copia de seguridad.",
            protection_warning=warning,
        )
    try:
        _fsync_directory(directory)
    except FsyncError:
        _discard()
        raise BackupError("No se pudo crear la copia de seguridad.")

    try:
        stored = candidate.read_bytes()
    except OSError:
        _discard()
        raise BackupError("No se pudo verificar la copia de seguridad.")
    if not _is_valid_backup(stored, original, legacy):
        # No acumular copias sin verificar (el fichero es nuestro:
        # creado con O_EXCL en esta misma llamada).
        _discard()
        raise BackupError("No se pudo verificar la copia de seguridad.")
    return candidate


def _atomic_rewrite_without_legacy(
    config_path: Path, original_raw: bytes, legacy: str
) -> None:
    """Reescribe ``config.json`` sin ``media.tmdb_api_key``, atómicamente.

    Preserva todos los demás campos (incluidos desconocidos). Usa archivo
    temporal en el mismo directorio, ``flush`` + ``fsync``,
    ``os.replace`` y sincronización del directorio, con permisos
    verificados. Verifica releyendo el archivo activo. Lanza
    :class:`ConcurrentChangeError` si el contenido cambió,
    :class:`ConfigWriteError` ante fallos de E/S (la bóveda ya contiene
    la clave en ese punto: no se revierte, se conservan ambas fuentes).
    """
    try:
        data = _parse_config(original_raw)
    except MalformedConfigError as exc:
        raise ConcurrentChangeError(str(exc))
    if not isinstance(data, dict):
        raise ConcurrentChangeError("La configuración raíz tiene un formato no válido.")
    media = data.get("media")
    if not isinstance(media, dict):
        raise ConcurrentChangeError("La sección 'media' tiene un formato no válido.")
    stored = media.get("tmdb_api_key")
    if (
        stored is None
        or (isinstance(stored, str) and not stored.strip())
    ):
        raise ConcurrentChangeError("La clave antigua ya no está presente.")
    if not isinstance(stored, str) or not _same_secret(stored.strip(), legacy):
        raise ConcurrentChangeError(
            "La configuración cambió durante la migración."
        )

    media.pop("tmdb_api_key", None)
    payload = (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8")

    try:
        parent_before = os.path.realpath(
            os.path.abspath(str(config_path.parent))
        )
    except Exception:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/tmdb_legacy_migration.py:<módulo> fallo ignorado")
        parent_before = ""
    directory = config_path.parent
    tmp_name = f"{config_path.name}{_TMP_SUFFIX}-{os.getpid()}"
    tmp_path = directory / tmp_name
    try:
        try:
            tmp_path.unlink()
        except OSError:
            pass
        try:
            fd = os.open(str(tmp_path),
                         os.O_CREAT | os.O_EXCL | os.O_WRONLY
                         | getattr(os, "O_BINARY", 0), 0o600)
        except OSError as exc:
            raise ConfigWriteError("No se pudo actualizar la configuración.") from exc
        try:
            try:
                _write_all(fd, payload)
                _fsync_file(fd)
            finally:
                os.close(fd)
        except (OSError, FsyncError) as exc:
            try:
                tmp_path.unlink()
            except OSError:
                pass
            raise ConfigWriteError("No se pudo actualizar la configuración.") from exc
        protected, _warning = _protect_file(tmp_path)
        if not protected:
            try:
                tmp_path.unlink()
            except OSError:
                pass
            raise ConfigWriteError(
                "No se pudo actualizar la configuración."
                + (f" {_warning}" if _warning else "")
            )
        # H-1/M-3: revalidar symlink, padre y contenido justo antes de
        # reemplazar para no enterrar cambios concurrentes.
        try:
            _refuse_symlinks(config_path)
        except SymlinkRefusedError:
            try:
                tmp_path.unlink()
            except OSError:
                pass
            raise
        try:
            parent_after = os.path.realpath(
                os.path.abspath(str(config_path.parent))
            )
        except Exception:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/tmdb_legacy_migration.py:<módulo> fallo ignorado")
            parent_after = ""
        if parent_before and parent_after and parent_before != parent_after:
            try:
                tmp_path.unlink()
            except OSError:
                pass
            raise ConcurrentChangeError(
                "La configuración cambió durante la migración."
            )
        try:
            pre_replace = _read_bytes(config_path)
        except ReadError as exc:
            try:
                tmp_path.unlink()
            except OSError:
                pass
            raise ConcurrentChangeError(
                "La configuración cambió durante la migración."
            ) from exc
        if pre_replace is None or _fingerprint(pre_replace) != _fingerprint(
            original_raw
        ):
            try:
                tmp_path.unlink()
            except OSError:
                pass
            raise ConcurrentChangeError(
                "La configuración cambió durante la migración."
            )
        try:
            os.replace(str(tmp_path), str(config_path))
        except OSError as exc:
            try:
                tmp_path.unlink()
            except OSError:
                pass
            # No asumir original intacto: clasificar por relectura.
            try:
                cur = _read_bytes(config_path)
            except ReadError:
                raise ConfigWriteError(
                    "No se pudo actualizar la configuración."
                ) from exc
            if cur is not None:
                try:
                    cur_data = _parse_config(cur)
                    if _extract_legacy(cur_data) is None and (
                        isinstance(cur_data, dict) and cur_data == data
                    ):
                        pass  # el reemplazo sí se instaló pese a la excepción
                    else:
                        raise ConfigWriteError(
                            "No se pudo actualizar la configuración."
                        ) from exc
                except MalformedConfigError:
                    raise ConfigWriteError(
                        "No se pudo actualizar la configuración."
                    ) from exc
            else:
                raise ConfigWriteError(
                    "No se pudo actualizar la configuración."
                ) from exc
        try:
            parent_after = os.path.realpath(
                os.path.abspath(str(config_path.parent))
            )
        except Exception:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/tmdb_legacy_migration.py:<módulo> fallo ignorado")
            parent_after = ""
        if parent_before and parent_after and parent_before != parent_after:
            raise ConfigWriteError(
                "La ruta de configuración cambió durante la migración."
            )
        try:
            _fsync_directory(directory)
        except FsyncError:
            # Reemplazo instalado; verificar contenido antes de decidir.
            try:
                cur = _read_bytes(config_path)
            except ReadError as exc:
                raise ConfigWriteError(
                    "No se pudo verificar la configuración."
                ) from exc
            if cur is None:
                raise ConfigWriteError(
                    "No se pudo verificar la configuración."
                )
            try:
                cur_data = _parse_config(cur)
                ok = _extract_legacy(cur_data) is None and (
                    isinstance(cur_data, dict) and cur_data == data
                )
            except MalformedConfigError:
                ok = False
            if ok:
                raise DurabilityUnconfirmed(
                    "Configuración verificada pero durabilidad no confirmada."
                )
            raise ConfigWriteError("No se pudo actualizar la configuración.")
    except (ConcurrentChangeError, ConfigWriteError, DurabilityUnconfirmed):
        raise
    except FsyncError as exc:
        raise ConfigWriteError("No se pudo actualizar la configuración.") from exc
    except OSError as exc:
        raise ConfigWriteError("No se pudo actualizar la configuración.") from exc

    try:
        final = _read_bytes(config_path)
    except ReadError as exc:
        raise ConfigWriteError("No se pudo verificar la configuración.") from exc
    if final is None:
        raise ConfigWriteError("No se pudo verificar la configuración.")
    if _fingerprint(final) == _fingerprint(original_raw):
        raise ConfigWriteError("No se pudo actualizar la configuración.")
    try:
        final_data = _parse_config(final)
        if _extract_legacy(final_data) is not None:
            raise ConfigWriteError("No se pudo actualizar la configuración.")
        # M-3: comparar el documento completo, no solo `media`: detecta
        # cambios concurrentes de preferencias ajenas tras el reemplazo.
        if not isinstance(final_data, dict) or final_data != data:
            raise ConfigWriteError("No se pudo verificar la configuración.")
    except MalformedConfigError as exc:
        raise ConfigWriteError("No se pudo verificar la configuración.") from exc


def migrate_legacy_key(
    vault: VaultManager, store: TmdbKeyStore, config_path: Path | str
) -> MigrationResult:
    """Migra la clave antigua a la bóveda de forma segura e idempotente.

    Secuencia: rechazar symlinks → comprobar bóveda desbloqueada →
    detectar clave antigua → comprobar bóveda sin clave → backup
    protegido → ``TmdbKeyStore`` → verificación del destino → limpieza
    atómica del origen. Toda escritura está precedida de revalidación
    bajo bloqueo no bloqueante (hilos + procesos); si hay contienda se
    devuelve ``CONCURRENCY_CONFLICT`` sin modificar nada irreversible.
    """
    path = Path(config_path)
    if vault is None or store is None:
        return MigrationResult(
            status=MigrationStatus.VAULT_LOCKED,
            message="La bóveda no está disponible.",
        )

    # 0. Rechazo conservador de symlinks, antes de cualquier escritura o
    # modificación de la bóveda.
    try:
        _refuse_symlinks(path)
    except SymlinkRefusedError as exc:
        return MigrationResult(
            status=MigrationStatus.SYMLINK_REFUSED,
            message=f"{exc} No se ha modificado nada.",
        )

    # 1. La bóveda debe estar desbloqueada (antes de cualquier escritura).
    try:
        unlocked = bool(vault.is_unlocked)
    except Exception:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/tmdb_legacy_migration.py:<módulo> fallo ignorado")
        unlocked = False
    if not unlocked:
        return MigrationResult(
            status=MigrationStatus.VAULT_LOCKED,
            message="La bóveda está bloqueada. Desbloquéala e inténtalo de nuevo.",
        )

    # 2. Debe existir una clave antigua válida.
    detection = detect_legacy_key(path)
    if detection.status is DetectionStatus.MALFORMED:
        return MigrationResult(
            status=MigrationStatus.MALFORMED_CONFIG,
            message="La configuración tiene un formato no válido. "
            "No se ha modificado nada.",
        )
    if detection.status is DetectionStatus.READ_ERROR:
        return MigrationResult(
            status=MigrationStatus.READ_ERROR,
            message="No se pudo leer la configuración. No se ha modificado nada.",
        )
    if not detection.found:
        return MigrationResult(
            status=MigrationStatus.NO_LEGACY,
            message="No existe clave antigua en la configuración.",
        )

    # 3-6. Sección crítica: revalidar y escribir bajo el lock compartido
    # (config_lock outermost, no bloqueante para migración). B-1: `with`
    # seguro: garantiza cierre/liberación incluso si falla la adquisición.
    try:
        with _acquire_config_lock(path, blocking=False):
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
            except OSError:
                pass

            # Revalidar bajo el bloqueo: la bóveda y el fichero pueden haber
            # cambiado desde la detección inicial.
            try:
                unlocked = bool(vault.is_unlocked)
            except Exception:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("core/tmdb_legacy_migration.py:<módulo> fallo ignorado")
                unlocked = False
            if not unlocked:
                return MigrationResult(
                    status=MigrationStatus.VAULT_LOCKED,
                    message="La bóveda está bloqueada. Desbloquéala e inténtalo de nuevo.",
                )
            try:
                original_raw = _read_bytes(path)
            except ReadError:
                return MigrationResult(
                    status=MigrationStatus.READ_ERROR,
                    message="No se pudo leer la configuración. No se ha modificado nada.",
                )
            if original_raw is None:
                return MigrationResult(
                    status=MigrationStatus.NO_LEGACY,
                    message="No existe clave antigua en la configuración.",
                )
            try:
                legacy = _extract_legacy(_parse_config(original_raw))
            except MalformedConfigError as exc:
                return MigrationResult(
                    status=MigrationStatus.MALFORMED_CONFIG,
                    message=f"{exc} No se ha modificado nada.",
                )
            if legacy is None:
                return MigrationResult(
                    status=MigrationStatus.NO_LEGACY,
                    message="No existe clave antigua en la configuración.",
                )
            original_fp = _fingerprint(original_raw)

            # 3. Si la bóveda ya tiene clave: nunca sobrescribirla. La lectura
            # usa la API pública de ``TmdbKeyStore`` (con su lock interno).
            try:
                already = bool(store.has_key())
            except VaultLockedError:
                return MigrationResult(
                    status=MigrationStatus.VAULT_LOCKED,
                    message="La bóveda está bloqueada. Desbloquéala e inténtalo de nuevo.",
                )
            except Exception:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("core/tmdb_legacy_migration.py:<módulo> fallo ignorado")
                return MigrationResult(
                    status=MigrationStatus.VERIFY_ERROR,
                    message="No se pudo consultar la bóveda. No se ha modificado nada.",
                )
            if already:
                try:
                    current = store.get_key()
                except VaultLockedError:
                    return MigrationResult(
                        status=MigrationStatus.VAULT_LOCKED,
                        message="La bóveda está bloqueada. Desbloquéala e inténtalo de nuevo.",
                    )
                except TmdbKeyNotFoundError:
                    return MigrationResult(
                        status=MigrationStatus.VERIFY_ERROR,
                        message="No se pudo verificar la bóveda. No se ha modificado nada.",
                    )
                except Exception:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("core/tmdb_legacy_migration.py:<módulo> fallo ignorado")
                    return MigrationResult(
                        status=MigrationStatus.VERIFY_ERROR,
                        message="No se pudo verificar la bóveda. No se ha modificado nada.",
                    )
                if not _same_secret(current, legacy):
                    return MigrationResult(
                        status=MigrationStatus.ALREADY_IN_VAULT,
                        message="Ya existe una clave TMDB en la bóveda. "
                        "No se ha modificado nada.",
                    )
                # Idempotencia: la bóveda ya contiene la misma clave (p. ej.
                # interrupción anterior tras guardar). Solo continuar la
                # limpieza del origen con un backup válido, sin reescribir.
                try:
                    backup_path = _find_or_create_valid_backup(path, original_raw, legacy)
                except SymlinkRefusedError as exc:
                    return MigrationResult(
                        status=MigrationStatus.SYMLINK_REFUSED,
                        message=f"{exc} No se ha modificado nada.",
                    )
                except BackupError as exc:
                    return MigrationResult(
                        status=MigrationStatus.BACKUP_ERROR,
                        message="No se pudo crear o verificar la copia de seguridad. "
                        "No se ha modificado nada.",
                        protection_warning=exc.protection_warning,
                    )
                if backup_path is None:
                    return MigrationResult(
                        status=MigrationStatus.BACKUP_ERROR,
                        message="No se pudo crear o verificar la copia de seguridad. "
                        "No se ha modificado nada.",
                    )
                cleanup = _cleanup_origin(path, original_fp, original_raw, legacy)
                if cleanup is not None:
                    # BAJO-6: el backup válido acompaña también a los errores
                    # de la rama idempotente para poder reintentar.
                    return replace(cleanup, backup_path=backup_path)
                return MigrationResult(
                    status=MigrationStatus.COMPLETED,
                    message="Clave antigua migrada a la bóveda. "
                    "Copia de seguridad conservada.",
                    backup_path=backup_path,
                    resumed=True,
                )

            # 4. Backup protegido ANTES de guardar nada en la bóveda.
            try:
                backup_path = create_config_backup(path)
            except SymlinkRefusedError as exc:
                return MigrationResult(
                    status=MigrationStatus.SYMLINK_REFUSED,
                    message=f"{exc} No se ha modificado nada.",
                )
            except BackupError as exc:
                return MigrationResult(
                    status=MigrationStatus.BACKUP_ERROR,
                    message="No se pudo crear o verificar la copia de seguridad. "
                    "No se ha modificado nada.",
                    protection_warning=exc.protection_warning,
                )
            except (MalformedConfigError, MigrationError):
                return MigrationResult(
                    status=MigrationStatus.BACKUP_ERROR,
                    message="No se pudo crear o verificar la copia de seguridad. "
                    "No se ha modificado nada.",
                )

            # 5. Escritura exclusiva vía TmdbKeyStore (verifica por relectura).
            try:
                store.set_key(legacy)
            except VaultLockedError:
                return MigrationResult(
                    status=MigrationStatus.VAULT_LOCKED,
                    message="La bóveda está bloqueada. Desbloquéala e inténtalo de nuevo.",
                    backup_path=backup_path,
                )
            except Exception:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("core/tmdb_legacy_migration.py:<módulo> fallo ignorado")
                return MigrationResult(
                    status=MigrationStatus.VAULT_WRITE_ERROR,
                    message="No se pudo guardar la clave en la bóveda. "
                    "Se conserva la clave anterior.",
                    backup_path=backup_path,
                )

            # 6. Verificación del destino (solo booleanos públicos + la
            # verificación interna que ya hizo set_key).
            try:
                if not bool(store.has_key()):
                    raise VaultError("verificación")
            except VaultLockedError:
                return MigrationResult(
                    status=MigrationStatus.VAULT_LOCKED,
                    message="La bóveda está bloqueada. Desbloquéala e inténtalo de nuevo.",
                    backup_path=backup_path,
                )
            except Exception:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("core/tmdb_legacy_migration.py:<módulo> fallo ignorado")
                return MigrationResult(
                    status=MigrationStatus.VERIFY_ERROR,
                    message="No se pudo verificar la clave en la bóveda. "
                    "Se conserva la clave anterior.",
                    backup_path=backup_path,
                )

            # 7. Limpieza del origen solo tras destino verificado.
            # Nunca se revierte la bóveda: ante fallo se conservan ambas fuentes.
            try:
                cleanup = _cleanup_origin(path, original_fp, original_raw, legacy)
            except DurabilityUnconfirmed as exc:
                return MigrationResult(
                    status=MigrationStatus.COMPLETED,
                    message="Clave antigua migrada a la bóveda. "
                    "Copia de seguridad conservada.",
                    backup_path=backup_path,
                    durability_warning=str(exc),
                )
            if cleanup is not None:
                if cleanup.status is MigrationStatus.COMPLETED:
                    # Verificada pero durabilidad no confirmada: éxito con aviso.
                    return replace(cleanup, backup_path=backup_path)
                if cleanup.status is MigrationStatus.CONCURRENCY_CONFLICT:
                    return MigrationResult(
                        status=MigrationStatus.CONCURRENCY_CONFLICT,
                        message="La clave ya está en la bóveda, pero la configuración "
                        "cambió durante la migración. Se conservan ambas fuentes.",
                        backup_path=backup_path,
                    )
                if cleanup.status is MigrationStatus.READ_ERROR:
                    return MigrationResult(
                        status=MigrationStatus.READ_ERROR,
                        message="La clave ya está en la bóveda, pero no se pudo "
                        "verificar la configuración. Se conserva la copia de "
                        "seguridad; reintenta la limpieza.",
                        backup_path=backup_path,
                    )
                return MigrationResult(
                    status=cleanup.status,
                    message="La clave ya está en la bóveda, pero no se pudo "
                    "actualizar la configuración. Se conserva la copia de "
                    "seguridad; reintenta la limpieza.",
                    backup_path=backup_path,
                )
            return MigrationResult(
                status=MigrationStatus.COMPLETED,
                message="Clave antigua migrada a la bóveda. "
                "Copia de seguridad conservada.",
                backup_path=backup_path,
            )
    except _ConfigLockTimeout:
        return MigrationResult(
            status=MigrationStatus.CONCURRENCY_CONFLICT,
            message="Hay otra migración en curso. No se ha modificado nada.",
        )


def _find_or_create_valid_backup(
    path: Path, original_raw: bytes, legacy: str
) -> Path | None:
    """Reutiliza un backup válido existente o crea uno nuevo.

    Los candidatos que sean symlinks o cuya protección no pueda
    verificarse se ignoran sin borrarlos: nunca se usa una copia cuya
    integridad o privacidad sea dudosa. En Windows la protección de
    copias previas no es verificable de forma fiable, por lo que nunca
    se reutilizan (MEDIO-W1): siempre se crea una copia nueva con la ACL
    exigida en el momento.
    """
    for candidate in _backup_candidates(path):
        try:
            if candidate.is_symlink():
                continue
            stored = candidate.read_bytes()
        except OSError:
            continue
        if not _is_valid_backup(stored, original_raw, legacy):
            continue
        if not _backup_file_protected(candidate):
            continue
        return candidate
    try:
        return create_config_backup(path)
    except SymlinkRefusedError:
        # La ruta mutó a un enlace a mitad de operación: se propaga para
        # que el llamante devuelva SYMLINK_REFUSED sin modificar nada.
        raise
    except BackupError:
        # Se propaga para que el llamante conserve el motivo y el aviso
        # de protección: un fallo de protección nunca se convierte en
        # éxito ni pierde su explicación.
        raise
    except MigrationError:
        # Incluye MalformedConfigError: solo se informa ausencia de
        # backup válido.
        return None


def _cleanup_origin(
    path: Path, original_fp: str, original_raw: bytes, legacy: str
) -> MigrationResult | None:
    """Limpia el origen si sigue intacto; ``None`` si éxito.

    Devuelve un ``MigrationResult`` de error tipado si el fichero cambió
    (``CONCURRENCY_CONFLICT``), no puede leerse (``READ_ERROR``) o si la
    reescritura/verificación falló (``CONFIG_WRITE_ERROR``). Nunca
    revierte la bóveda: ante un fallo posterior se conservan ambas
    fuentes. Sin subcadenas: la clasificación es por tipo de excepción.
    """
    try:
        current_raw = _read_bytes(path)
    except ReadError:
        return MigrationResult(
            status=MigrationStatus.READ_ERROR,
            message="No se pudo leer la configuración.",
        )
    if current_raw is None or _fingerprint(current_raw) != original_fp:
        return MigrationResult(
            status=MigrationStatus.CONCURRENCY_CONFLICT,
            message="La configuración cambió durante la migración.",
        )
    try:
        current_legacy = _extract_legacy(_parse_config(current_raw))
    except MalformedConfigError:
        return MigrationResult(
            status=MigrationStatus.CONCURRENCY_CONFLICT,
            message="La configuración cambió durante la migración.",
        )
    if current_legacy is None or not _same_secret(current_legacy, legacy):
        return MigrationResult(
            status=MigrationStatus.CONCURRENCY_CONFLICT,
            message="La configuración cambió durante la migración.",
        )
    try:
        _atomic_rewrite_without_legacy(path, current_raw, legacy)
    except ConcurrentChangeError:
        return MigrationResult(
            status=MigrationStatus.CONCURRENCY_CONFLICT,
            message="La configuración cambió durante la migración.",
        )
    except DurabilityUnconfirmed as exc:
        # Contenido nuevo verificado pero durabilidad no confirmada:
        # éxito con advertencia, nunca error ni rollback de bóveda.
        return MigrationResult(
            status=MigrationStatus.COMPLETED,
            message="Clave migrada a la bóveda. "
            "Configuración verificada; durabilidad no confirmada.",
            durability_warning=str(exc),
        )
    except MigrationError:
        return MigrationResult(
            status=MigrationStatus.CONFIG_WRITE_ERROR,
            message="No se pudo actualizar la configuración.",
        )
    return None
