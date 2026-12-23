"""Copias automáticas locales de la bóveda cifrada (Oleada 1).

Alcance
-------
* Solo backup automático local + verificación + rotación. Sin exportación
  manual, sin interfaz gráfica y sin restauración (ver diseño de Fase 2).
* Módulo puro Python: sin PySide6, sin dependencias nuevas. Reutiliza
  ``core/platform_utils.py`` (directorios privados y protección del
  fichero), el algoritmo SHA256 de ``core/migration.py`` y el contrato de
  ``core/filelock.py`` allí donde es aplicable.

Garantías
---------
* La copia es byte a byte del ``vault.enc`` activo: mismo envelope, mismo
  cifrado. Nunca se escribe ni se deriva plaintext.
* El backup se crea DESPUÉS de un guardado principal correcto y nunca lo
  invalida: cualquier fallo aquí se devuelve como resultado estructurado,
  jamás como excepción hacia el CRUD de la bóveda.
* Rotación transaccional: crear → verificar → renombrar → reverificar y
  solo entonces purgar. Nunca se deja cero copias válidas por acción
  propia y nunca se elimina la última copia buena.
* SHA256 demuestra que la copia coincide con el origen, NO que las
  credenciales sean semánticamente correctas. No existe heurística que
  rechace una bóveda vacía válida.

Limitaciones conocidas
----------------------
* ``fsync()`` del directorio solo se intenta en Linux (``O_DIRECTORY``).
  En Windows es best-effort degradado: documentado, no prometido.
* Sin borrado seguro forense de temporales ni de copias purgadas
  (``os.unlink``): los FS con journaling/SSD no lo garantizan.
"""

from __future__ import annotations

import logging

import hashlib
import json
import os
import re
import tempfile
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

# ----------------------------------------------------------------------
# Constantes
# ----------------------------------------------------------------------

logger = logging.getLogger(__name__)
BACKUP_DIRNAME = "vault_backups"
DEFAULT_COUNT = 5
MIN_COUNT = 1
MAX_COUNT = 20
# Antigüedad mínima de la copia de retención temporal (24 h).
RETENTION_OLD_SECONDS = 24 * 3600
# Temporales huérfanos más antiguos se barren en cada rotación.
ORPHAN_TMP_MAX_AGE_SECONDS = 3600

_FILENAME_RE = re.compile(
    r"^vault-(\d{8}-\d{6})-([0-9a-f]{8})(?:-(\d+))?\.enc$"
)
# Valores reexportados del parser único (core/vault_envelope): una
# sola fuente de verdad para manager y backups, sin defaults divergentes.

BackupStatus = Literal["created", "identical", "skipped", "failed"]
VerifyStatus = Literal["ok", "corrupt", "incompatible", "unchecked"]


# ----------------------------------------------------------------------
# Estructuras de retorno explícitas
# ----------------------------------------------------------------------

@dataclass(frozen=True)
class BackupResult:
    """Resultado estructurado de :func:`create_backup`.

    ``status``: ``created`` | ``identical`` | ``skipped`` | ``failed``.
    ``reason``: código máquina (``disabled``, ``locked``, ``no_active``,
    ``changed``, ``verify``, ``io``, ``nospace``, ``perm``, ...).
    ``detail``: mensaje legible sin secretos (nunca incluye tokens, sales
    ni contenido descifrado).
    """

    status: BackupStatus
    path: Path | None = None
    sha256: str | None = None
    reason: str | None = None
    detail: str = ""


@dataclass(frozen=True)
class BackupInfo:
    """Descripción de una copia existente en disco."""

    path: Path
    created_at: datetime | None
    size: int | None
    sha256: str | None
    status: VerifyStatus
    version: int | None = None
    iterations: int | None = None


# ----------------------------------------------------------------------
# Utilidades internas
# ----------------------------------------------------------------------

_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


def _dir_lock(directory: Path) -> threading.Lock:
    try:
        key = str(Path(directory).resolve())
    except OSError:
        key = str(directory)
    with _locks_guard:
        lock = _locks.get(key)
        if lock is None:
            lock = threading.Lock()
            _locks[key] = lock
        return lock


def _file_sha256(path: Path) -> str:
    """SHA256 hex de un fichero (mismo algoritmo que migration.file_sha256)."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _utc_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")


def _parse_stamp(text: str) -> datetime | None:
    try:
        parsed = datetime.strptime(text, "%Y%m%d-%H%M%S")
        return parsed.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def backup_dir_for_vault(vault_path: Path | str) -> Path:
    """Directorio de backups correspondiente a una ruta de bóveda.

    Producción: ``DATA_DIR/vault_backups/`` (la ruta por defecto vive en
    ``DATA_DIR``, por lo que el sidecar coincide con el directorio fijo
    exigido). Rutas personalizadas (tests, bóvedas alternativas): sidecar
    ``<parent>/vault_backups/`` para no tocar jamás el ``DATA_DIR`` real
    desde pruebas con ficheros temporales.
    """
    from core.config import DATA_DIR

    parent = Path(vault_path).parent
    try:
        if parent.resolve() == DATA_DIR.resolve():
            return DATA_DIR / BACKUP_DIRNAME
    except OSError:
        pass
    return parent / BACKUP_DIRNAME


# ----------------------------------------------------------------------
# Validación estructural (sin PBKDF2, sin contraseña)
# ----------------------------------------------------------------------

class BackupVerifyError(Exception):
    """La copia no tiene estructura de bóveda válida."""


class BackupIncompatibleError(BackupVerifyError):
    """Estructura válida pero versión/KDF no soportada (no corrompida)."""


def _validate_envelope_dict(envelope: Any) -> tuple[int | None, int]:
    """Valida un envelope ya parseado delegando en el parser único.

    Retorna ``(version, iterations)``. Lanza :class:`BackupVerifyError` o
    :class:`BackupIncompatibleError`. No ejecuta PBKDF2 ni descifra nada.
    La semántica es exactamente la de ``VaultManager._read_envelope``
    porque ahora comparten ``core/vault_envelope.parse_envelope_dict``
    (antes: defaults divergentes —10k aquí, 600k en el manager— y
    ``version``/``kdf`` ni se miraban en el manager).
    """
    from core.vault_envelope import EnvelopeError, parse_envelope_dict

    try:
        parsed = parse_envelope_dict(envelope)
    except EnvelopeError as exc:
        if exc.kind == "incompatible":
            raise BackupIncompatibleError(str(exc)) from exc
        raise BackupVerifyError(str(exc)) from exc
    return parsed.version, parsed.iterations


def validate_envelope_file(path: Path) -> tuple[int | None, int]:
    """Valida estructuralmente un fichero envelope sin contraseña."""
    from core.vault_envelope import MAX_ENVELOPE_BYTES

    try:
        with path.open("rb") as handle:
            raw = handle.read(MAX_ENVELOPE_BYTES + 1)
    except OSError as exc:
        raise BackupVerifyError(
            f"no se pudo leer ({exc.strerror or type(exc).__name__})") from exc
    if len(raw) > MAX_ENVELOPE_BYTES:
        raise BackupVerifyError("archivo demasiado grande")
    try:
        envelope = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise BackupVerifyError("no es JSON válido") from exc
    return _validate_envelope_dict(envelope)


def verify_envelope_bytes(data: bytes) -> tuple[int | None, int]:
    """Valida estructuralmente un envelope ya leído en memoria (Fase 1, H2).

    Sin contraseña y sin E/S: permite verificar, descifrar y sustituir
    exactamente los mismos bytes (sin TOCTOU entre lecturas). Lanza
    :class:`BackupVerifyError` o :class:`BackupIncompatibleError`.
    """
    from core.vault_envelope import MAX_ENVELOPE_BYTES

    if len(data) > MAX_ENVELOPE_BYTES:
        raise BackupVerifyError("archivo demasiado grande")
    try:
        envelope = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise BackupVerifyError("no es JSON válido") from exc
    return _validate_envelope_dict(envelope)


def verify_backup(path: Path, *, fernet: Any | None = None) -> BackupInfo:
    """Verifica una copia y describe su estado.

    Sin ``fernet``: solo validación estructural (rápida, sin PBKDF2).
    Con ``fernet`` (objeto ya derivado de una bóveda desbloqueada): además
    descifra y valida el payload ``{version, credentials: list}`` sin
    derivar la clave de nuevo.
    """
    size: int | None = None
    try:
        size = path.stat().st_size
    except OSError:
        pass
    if size == 0:
        return BackupInfo(path=path, created_at=None, size=size,
                           sha256=None, status="corrupt")
    # Una sola lectura acotada: estructura, SHA y descifrado comparten
    # exactamente los mismos bytes (antes se leía 3 veces y el fichero
    # podía mutar entre lecturas, mezclando estados).
    from core.vault_envelope import MAX_ENVELOPE_BYTES

    try:
        with path.open("rb") as handle:
            raw_bytes = handle.read(MAX_ENVELOPE_BYTES + 1)
    except OSError:
        return BackupInfo(path=path, created_at=None, size=size,
                           sha256=None, status="corrupt")
    if len(raw_bytes) > MAX_ENVELOPE_BYTES:
        return BackupInfo(path=path, created_at=None, size=size,
                           sha256=None, status="corrupt")
    try:
        envelope = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return BackupInfo(path=path, created_at=None, size=size,
                           sha256=None, status="corrupt")
    try:
        version, iterations = _validate_envelope_dict(envelope)
    except BackupIncompatibleError:
        return BackupInfo(path=path, created_at=None, size=size,
                           sha256=None, status="incompatible",
                           version=None, iterations=None)
    except BackupVerifyError:
        return BackupInfo(path=path, created_at=None, size=size,
                           sha256=None, status="corrupt")
    sha = hashlib.sha256(raw_bytes).hexdigest()
    if fernet is None:
        return BackupInfo(path=path, created_at=None, size=size, sha256=sha,
                           status="ok", version=version, iterations=iterations)
    # Autenticidad Fernet con objeto ya derivado (sin PBKDF2 adicional).
    try:
        token_bytes = str(envelope["token"]).encode("ascii")
        plaintext = fernet.decrypt(token_bytes)
        data = json.loads(plaintext.decode("utf-8"))
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/vault_backup.py:verify_backup fallo ignorado: %r", exc)
        return BackupInfo(path=path, created_at=None, size=size, sha256=sha,
                           status="corrupt", version=version,
                           iterations=iterations)
    creds = data.get("credentials", []) if isinstance(data, dict) else []
    if not isinstance(creds, list):
        return BackupInfo(path=path, created_at=None, size=size, sha256=sha,
                           status="corrupt", version=version,
                           iterations=iterations)
    return BackupInfo(path=path, created_at=None, size=size, sha256=sha,
                       status="ok", version=version, iterations=iterations)


# ----------------------------------------------------------------------
# Listado y limpieza
# ----------------------------------------------------------------------

def _iter_backup_files(backup_dir: Path) -> list[Path]:
    try:
        entries = sorted(backup_dir.glob("vault-*.enc"))
    except OSError:
        return []
    return [p for p in entries if p.is_file() and _FILENAME_RE.match(p.name)]


def _created_at_of(path: Path) -> datetime | None:
    match = _FILENAME_RE.match(path.name)
    if match:
        parsed = _parse_stamp(match.group(1))
        if parsed is not None:
            return parsed
    try:
        return datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
    except OSError:
        return None


def list_backups(backup_dir: Path | str, *, verify: bool = False,
                 fernet: Any | None = None) -> list[BackupInfo]:
    """Lista copias de más reciente a más antigua.

    Con ``verify=False`` no lee contenido (rápido): estado ``unchecked``.
    Con ``verify=True`` valida estructuralmente cada copia (sin PBKDF2;
    con ``fernet`` además autenticidad).
    """
    directory = Path(backup_dir)
    files = _iter_backup_files(directory)
    files.sort(key=lambda p: p.name, reverse=True)
    result: list[BackupInfo] = []
    for path in files:
        size: int | None = None
        try:
            size = path.stat().st_size
        except OSError:
            size = None
        if not verify:
            result.append(BackupInfo(path=path, created_at=_created_at_of(path),
                                     size=size, sha256=None, status="unchecked"))
            continue
        info = verify_backup(path, fernet=fernet)
        result.append(BackupInfo(path=info.path, created_at=_created_at_of(path),
                                 size=size if size is not None else info.size,
                                 sha256=info.sha256, status=info.status,
                                 version=info.version, iterations=info.iterations))
    return result


def sweep_orphan_temps(backup_dir: Path,
                       max_age_seconds: int = ORPHAN_TMP_MAX_AGE_SECONDS) -> int:
    """Elimina temporales ``.bak-*.tmp`` huérfanos antiguos. Retorna nº."""
    removed = 0
    try:
        candidates = sorted(backup_dir.glob(".bak-*.tmp"))
    except OSError:
        return 0
    now = datetime.now(timezone.utc).timestamp()
    for tmp in candidates:
        try:
            age = now - tmp.stat().st_mtime
        except OSError:
            continue
        if age < max_age_seconds:
            continue
        try:
            tmp.unlink()
            removed += 1
        except OSError:
            continue
    return removed


def _fsync_directory(directory: Path) -> bool:
    """Best-effort fsync del directorio (Linux con O_DIRECTORY).

    Retorna True si se consiguió, False si no (Windows u otros): la
    limitación queda documentada en el resultado, nunca como excepción.
    """
    flag = getattr(os, "O_DIRECTORY", 0)
    try:
        fd = os.open(str(directory), os.O_RDONLY | flag)
    except OSError:
        return False
    try:
        os.fsync(fd)
        return True
    except OSError:
        return False
    finally:
        try:
            os.close(fd)
        except OSError:
            pass


def cleanup_old_backups(backup_dir: Path | str, *, keep: int = DEFAULT_COUNT,
                        new_path: Path | None = None,
                        fernet: Any | None = None) -> tuple[int, list[str]]:
    """Poda conservadora. Retorna ``(eliminadas, errores)``.

    Reglas (ver diseño Fase 2 §6):
    * Solo considera copias válidas (``ok``); las
      corruptas/incompatibles jamás se borran automáticamente. Con
      ``fernet`` (lo normal tras un guardado: hay clave derivada),
      "válida" significa AUTENTICADA por Fernet, no solo estructural:
      una copia con el JSON intacto y el token corrupto ya no desplaza
      a las copias buenas antiguas ni cuenta para la retención. Sin
      fernet se mantiene el criterio histórico estructural.
    * Protegidas: la más reciente válida + la válida más reciente con
      antigüedad >24 h (retención temporal; puede superar ``keep``).
    * Nunca deja cero válidas: si solo queda una, no se borra nada.
    * ``new_path`` (recién creada y verificada) siempre protegida.
    """
    from core.config import (  # import diferido: evita ciclos en tests
        BACKUP_MAX_COUNT as _MAX,
        BACKUP_MIN_COUNT as _MIN,
    )
    try:
        keep = max(_MIN, min(_MAX, int(keep)))
    except (TypeError, ValueError, OverflowError):
        keep = DEFAULT_COUNT
    directory = Path(backup_dir)
    infos = [i for i in list_backups(directory, verify=True, fernet=fernet)
             if i.status == "ok"]
    if len(infos) <= 1:
        return 0, []
    # Orden antiguo → reciente para podar por la cola vieja.
    infos.sort(key=lambda i: (i.created_at is not None, i.created_at, i.path.name))
    newest = infos[-1]
    if new_path is not None:
        try:
            newest = next(i for i in infos
                          if i.path.resolve() == Path(new_path).resolve())
        except (OSError, StopIteration):
            pass
    now = datetime.now(timezone.utc).timestamp()

    def _age_seconds(info: BackupInfo) -> float | None:
        if info.created_at is None:
            return None
        try:
            return now - info.created_at.timestamp()
        except (OSError, OverflowError):
            return None

    old_pin: BackupInfo | None = None
    for info in reversed(infos):
        age = _age_seconds(info)
        if age is not None and age > RETENTION_OLD_SECONDS:
            old_pin = info
            break
    protected = {newest.path.name}
    if old_pin is not None:
        protected.add(old_pin.path.name)
    deletable = [i for i in infos if i.path.name not in protected]
    # Número a conservar excluyendo protegidas.
    target_others = max(0, keep - len(protected))
    removed = 0
    errors: list[str] = []
    # Borra las más antiguas primero hasta el objetivo.
    while len(deletable) > target_others:
        victim = deletable.pop(0)
        # Invariante: nunca dejar cero válidas.
        if len(infos) - removed <= 1:
            break
        try:
            victim.path.unlink()
            removed += 1
        except OSError as exc:
            errors.append(f"{victim.path.name}: {exc}")
            break
    return removed, errors


# ----------------------------------------------------------------------
# Creación (flujo obligatorio §§4-5 de la autorización)
# ----------------------------------------------------------------------

def get_backup_settings(config: dict[str, Any] | None) -> tuple[bool, int]:
    """Sanea la sección ``vault_backup`` de la configuración."""
    from core.config import sanitize_vault_backup_settings

    return sanitize_vault_backup_settings(
        config.get("vault_backup") if isinstance(config, dict) else None)


def create_backup(vault_path: Path | str, *, count: int = DEFAULT_COUNT,
                  enabled: bool = True,
                  backup_dir: Path | str | None = None,
                  fernet: Any | None = None) -> BackupResult:
    """Crea una copia automática verificada de ``vault.enc``.

    Nunca lanza por causas operativas: todo fallo se devuelve como
    :class:`BackupResult` con ``status="failed"`` o ``"skipped"``.
    """
    from core.config import BACKUP_MAX_COUNT, BACKUP_MIN_COUNT  # diferido

    try:
        count = max(BACKUP_MIN_COUNT, min(BACKUP_MAX_COUNT, int(count)))
    except (TypeError, ValueError, OverflowError):
        count = DEFAULT_COUNT
    if not enabled:
        return BackupResult(status="skipped", reason="disabled",
                            detail="backup automático desactivado")
    src = Path(vault_path)
    dest_dir = Path(backup_dir) if backup_dir is not None else backup_dir_for_vault(src)

    # Paso 2: directorio privado (reutiliza platform_utils).
    try:
        from core.platform_utils import ensure_private_dir
        ensure_private_dir(dest_dir)
    except OSError as exc:
        return _fail("io", f"no se pudo crear el directorio "
                           f"{dest_dir.name}: {_safe_os_message(exc)}", exc)

    # Paso 3: exclusión mutua intra-proceso (no bloqueante) + barrido.
    intra = _dir_lock(dest_dir)
    if not intra.acquire(blocking=False):
        return BackupResult(status="skipped", reason="locked",
                            detail="otra rotación en curso en este proceso")
    try:
        return _create_backup_locked(src, dest_dir, count, fernet)
    finally:
        try:
            intra.release()
        except RuntimeError:
            pass


def _fail(reason: str, detail: str, exc: BaseException | None = None) -> BackupResult:
    short = f"{type(exc).__name__}" if exc is not None else ""
    text = f"{detail} [{short}]" if short else detail
    # Sin secretos: la traza nunca incluye tokens ni contenido.
    return BackupResult(status="failed", reason=reason, detail=text[:300])


def _classify_os_error(exc: OSError) -> str:
    import errno

    code = getattr(exc, "errno", None)
    if code in (errno.ENOSPC, 28):
        return "nospace"
    if code in (errno.EACCES, errno.EPERM, 13, 1):
        return "perm"
    return "io"


def _safe_os_message(exc: OSError) -> str:
    """Mensaje de error OS sin rutas absolutas (evita filtrar usuarios).

    Usa ``strerror`` (p. ej. "No space left on device") en lugar de
    ``str(exc)``, que incluiría el nombre del fichero con la ruta completa.
    """
    return exc.strerror or type(exc).__name__


def _create_backup_locked(src: Path, dest_dir: Path, count: int,
                          fernet: Any | None) -> BackupResult:
    try:
        sweep_orphan_temps(dest_dir)
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/vault_backup.py:_create_backup_locked fallo ignorado: %r", exc)

    # Paso 3 (multiproceso): intento no bloqueante con el mismo backend que
    # core/filelock (fcntl LOCK_NB / msvcrt LK_NBLCK). Sin backend → se
    # continúa solo con el lock intra-proceso.
    nb = _try_nb_interprocess_lock(dest_dir / "rotation.lock")
    if nb is None:
        return BackupResult(status="skipped", reason="locked",
                            detail="otra rotación en curso en otro proceso")
    try:
        return _create_backup_exclusive(src, dest_dir, count, fernet)
    finally:
        _release_nb_lock(nb)


def _try_nb_interprocess_lock(lock_path: Path):
    """Lock multiproceso no bloqueante. Retorna handle o None si ocupado."""
    try:
        lock_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    except OSError:
        return None
    try:
        os.chmod(lock_path.parent, 0o700)
    except OSError:
        pass
    try:
        fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
    except OSError:
        return None
    # os.fchmod no existe en Windows: sin esta guarda el AttributeError
    # escapaba y el fd quedaba abierto para siempre (en Windows eso
    # además bloquea el borrado del temporal en los tests de CI).
    try:
        if hasattr(os, "fchmod"):
            os.fchmod(fd, 0o600)
    except (OSError, AttributeError):
        pass
    try:
        import fcntl  # type: ignore[import-not-found]

        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return ("fcntl", fd)
        except (OSError, BlockingIOError):
            os.close(fd)
            return None
    except ImportError:
        pass
    try:
        import msvcrt  # type: ignore[import-not-found]

        try:
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)  # type: ignore[attr-defined]
            return ("msvcrt", fd)
        except OSError:
            os.close(fd)
            return None
    except ImportError:
        pass
    return ("noop", fd)


def _release_nb_lock(handle) -> None:
    if handle is None:
        return
    kind, fd = handle
    try:
        if kind == "fcntl":
            import fcntl  # type: ignore[import-not-found]

            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
        elif kind == "msvcrt":
            import msvcrt  # type: ignore[import-not-found]

            try:
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)  # type: ignore[attr-defined]
            except OSError:
                pass
    finally:
        try:
            os.close(fd)
        except OSError:
            pass


def _source_signature(path: Path) -> tuple[int, int]:
    st = path.stat()
    return (st.st_size, st.st_mtime_ns)


def _create_backup_exclusive(src: Path, dest_dir: Path, count: int,
                             fernet: Any | None) -> BackupResult:
    # Paso 4: comprobar origen (existencia + firma + SHA + estructura).
    try:
        sig_before = _source_signature(src)
    except OSError as exc:
        return BackupResult(status="skipped", reason="no_active",
                            detail=f"sin bóveda activa "
                                   f"({_safe_os_message(exc)})")
    try:
        sha_before = _file_sha256(src)
    except OSError as exc:
        return _fail(_classify_os_error(exc), f"no se pudo leer {src.name}", exc)
    try:
        validate_envelope_file(src)
    except BackupIncompatibleError as exc:
        return BackupResult(status="failed", reason="verify",
                            detail=f"origen incompatible: {exc}")
    except BackupVerifyError as exc:
        return BackupResult(status="failed", reason="verify",
                            detail=f"origen inválido: {exc}")

    # Paso 5: deduplicación por SHA256 frente a la copia válida más reciente.
    try:
        existing = [i for i in list_backups(dest_dir, verify=True)
                    if i.status == "ok"]
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/vault_backup.py:_create_backup_exclusive fallo ignorado: %r", exc)
        existing = []
    for info in existing:
        if info.sha256 == sha_before:
            return BackupResult(status="identical", path=info.path,
                                sha256=info.sha256,
                                detail=f"ya existe copia idéntica: {info.path.name}")

    # Paso 6: temporal seguro + copia de bytes + flush + fsync + permisos.
    try:
        fd, tmp_name = tempfile.mkstemp(prefix=".bak-", suffix=".tmp",
                                        dir=str(dest_dir))
    except OSError as exc:
        return _fail(_classify_os_error(exc), "no se pudo crear temporal", exc)
    tmp_path = Path(tmp_name)
    try:
        with src.open("rb") as fin, os.fdopen(fd, "wb") as fout:
            for chunk in iter(lambda: fin.read(131072), b""):
                fout.write(chunk)
            fout.flush()
            try:
                os.fsync(fout.fileno())
            except OSError as exc:
                raise _FsyncFailed(exc) from exc
    except _FsyncFailed as exc:
        tmp_path.unlink(missing_ok=True)
        return _fail("io", f"fsync del temporal falló: {exc.cause}", exc.cause)
    except OSError as exc:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        return _fail(_classify_os_error(exc), "escritura del temporal falló", exc)
    try:
        from core.platform_utils import is_windows as _is_win

        if not _is_win():
            try:
                os.chmod(tmp_path, 0o600)
            except OSError:
                pass
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/vault_backup.py:_create_backup_exclusive fallo ignorado: %r", exc)

    # Paso 7: coherencia ante cambios concurrentes del origen.
    try:
        sha_tmp = _file_sha256(tmp_path)
    except OSError as exc:
        tmp_path.unlink(missing_ok=True)
        return _fail("io", "no se pudo releer el temporal", exc)
    try:
        sig_after = _source_signature(src)
    except OSError:
        tmp_path.unlink(missing_ok=True)
        return BackupResult(status="skipped", reason="no_active",
                            detail="la bóveda desapareció durante la copia")
    if sig_after != sig_before:
        try:
            sha_after = _file_sha256(src)
        except OSError:
            tmp_path.unlink(missing_ok=True)
            return BackupResult(status="skipped", reason="changed",
                                detail="origen modificado durante la copia")
        if sha_after != sha_before or sha_tmp != sha_before:
            tmp_path.unlink(missing_ok=True)
            return BackupResult(status="skipped", reason="changed",
                                detail="origen cambiado durante la copia; "
                                       "se reintentará en el próximo guardado")
    elif sha_tmp != sha_before:
        tmp_path.unlink(missing_ok=True)
        return BackupResult(status="failed", reason="verify",
                            detail="el temporal no coincide con el origen")

    # Paso 8: verificación del temporal (estructural siempre; Fernet si hay).
    try:
        validate_envelope_file(tmp_path)
    except BackupIncompatibleError as exc:
        tmp_path.unlink(missing_ok=True)
        return BackupResult(status="failed", reason="verify",
                            detail=f"temporal incompatible: {exc}")
    except BackupVerifyError as exc:
        tmp_path.unlink(missing_ok=True)
        return BackupResult(status="failed", reason="verify",
                            detail=f"temporal inválido: {exc}")
    if fernet is not None:
        info = verify_backup(tmp_path, fernet=fernet)
        if info.status != "ok":
            tmp_path.unlink(missing_ok=True)
            return BackupResult(status="failed", reason="verify",
                                detail="autenticidad Fernet del temporal falló")

    # Paso 9: renombrado atómico con colisión resuelta (mismo FS).
    base = f"vault-{_utc_stamp()}-{sha_before[:8]}"
    final = dest_dir / f"{base}.enc"
    suffix = 0
    while final.exists():
        suffix += 1
        final = dest_dir / f"{base}-{suffix}.enc"
    # Protección ANTES de publicar (Windows: la ACL del temporal es la
    # que hereda el fichero renombrado; sin ventana heredando la del
    # directorio). Best-effort: no invalida la copia ya verificada.
    try:
        from core.platform_utils import secure_vault_file

        secure_vault_file(tmp_path)
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/vault_backup.py:_create_backup_exclusive fallo ignorado: %r", exc)
    try:
        os.replace(tmp_path, final)
    except OSError as exc:
        tmp_path.unlink(missing_ok=True)
        return _fail(_classify_os_error(exc), "rename atómico falló", exc)

    # Paso 10: durabilidad del directorio (best-effort, documentada).
    dir_fsynced = _fsync_directory(dest_dir)

    # Paso 11: verificación final de la copia renombrada.
    final_info = verify_backup(final, fernet=fernet)
    if final_info.status != "ok" or final_info.sha256 != sha_before:
        quarantined = _quarantine_suspect(final, dest_dir, sha_before)
        if quarantined is not None:
            return BackupResult(status="failed", reason="verify",
                                path=quarantined, sha256=final_info.sha256,
                                detail="la copia final no verifica; movida a "
                                       f"cuarentena: {quarantined.name}. "
                                       "No se purgó nada")
        return BackupResult(status="failed", reason="verify",
                            path=final, sha256=final_info.sha256,
                            detail="la copia final no verifica y no pudo "
                                   "ponerse en cuarentena; no se purgó nada. "
                                   "El archivo sospechoso conserva nombre "
                                   "vault-*.enc pero falla la verificación y "
                                   "queda excluido de rotación y deduplicación")
    # Protección del fichero final (best-effort, no invalida).
    protection_note = ""
    try:
        from core.platform_utils import secure_vault_file

        ok, msg = secure_vault_file(final)
        if not ok:
            protection_note = f" [protección limitada: {msg}]"
    except Exception as exc:  # defensa: la copia YA es válida  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/vault_backup.py:_create_backup_exclusive fallo ignorado: %r", exc)
        protection_note = f" [protección no verificada: {exc}]"

    # Paso 12: rotación conservadora (solo tras verificación final).
    try:
        _removed, _errors = cleanup_old_backups(dest_dir, keep=count,
                                                new_path=final, fernet=fernet)
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/vault_backup.py:_create_backup_exclusive fallo ignorado: %r", exc)
    detail = f"copia verificada: {final.name}"
    if not dir_fsynced:
        detail += " [fsync de directorio no disponible en este SO]"
    detail += protection_note
    return BackupResult(status="created", path=final, sha256=sha_before,
                        detail=detail[:300])


def _quarantine_suspect(path: Path, dest_dir: Path,
                        sha_before: str) -> Path | None:
    """Mueve una copia sospechosa a cuarentena ``.quarantine-*.enc``.

    Retorna la ruta de cuarentena o None si el movimiento falló (en ese
    caso el archivo original se deja intacto: sigue excluido de rotación
    y deduplicación porque falla la verificación estructural).
    Las copias en cuarentena nunca coinciden con ``_FILENAME_RE`` y por
    tanto no listan, no dedupican, no cuentan para retención ni se purgan.
    """
    base = f".quarantine-{_utc_stamp()}-{sha_before[:8]}"
    target = dest_dir / f"{base}.enc"
    suffix = 0
    while target.exists():
        suffix += 1
        target = dest_dir / f"{base}-{suffix}.enc"
    try:
        os.replace(path, target)
    except OSError:
        return None
    return target


class _FsyncFailed(Exception):
    def __init__(self, cause: OSError):
        super().__init__(str(cause))
        self.cause = cause
