"""Encrypted local password vault.

Security model
--------------
* The master password never touches disk.
* A Fernet key is derived from it with PBKDF2-HMAC-SHA256 and a random salt.
* ``vault.enc`` stores a JSON envelope with the KDF parameters and the
  Fernet token.  The token contains the encrypted credential list.
* The file is written atomically and with ``0600`` permissions.
"""

from __future__ import annotations

import logging

import base64
import contextlib
import json
import os
import secrets
import string
import tempfile
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

from core.config import VAULT_FILE
from core.filelock import fdopen_owning, file_lock
from core.platform_utils import is_windows as _is_windows

# Objetivo actual (OWASP para PBKDF2-HMAC-SHA256). Las bóvedas con
# menos iteraciones se rehashean automáticamente al desbloquear
# (ver unlock): ningún vault queda anclado para siempre en un KDF viejo.
# Los límites del envelope viven en core/vault_envelope (parser único
# manager+backups) y se reexportan aquí por compatibilidad de imports.
from core.vault_envelope import (  # noqa: E402
    MAX_ITERATIONS,
    MIN_ITERATIONS,
    SALT_BYTES,
    VAULT_VERSION,
)

logger = logging.getLogger(__name__)
KDF_ITERATIONS = 600_000
# Mínimo solo para CREAR bóvedas (``_validate_master_password`` solo se
# llama desde ``create``): las bóvedas legacy con contraseñas de
# 8–11 caracteres siguen pudiendo desbloquearse (``unlock`` no valida
# longitud), pero cualquier bóveda nueva exige 12.
MIN_MASTER_PASSWORD_LENGTH = 12


class VaultError(Exception):
    """Base class for vault-related errors."""


class VaultLockedError(VaultError):
    """Raised when an operation requires an unlocked vault."""


class WrongMasterPasswordError(VaultError):
    """Raised when the supplied master password cannot decrypt the vault."""


class VaultCorruptedError(VaultError):
    """Raised when ``vault.enc`` is not a valid vault file."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def generate_password(length: int = 20, use_symbols: bool = True) -> str:
    """Generate a cryptographically secure password."""
    length = max(MIN_MASTER_PASSWORD_LENGTH, min(128, int(length)))
    letters = string.ascii_letters
    digits = string.digits
    symbols = "!@#$%^&*()-_=+[]{};:,.?/|~"

    alphabet = letters + digits + (symbols if use_symbols else "")
    required = [secrets.choice(letters), secrets.choice(digits)]
    if use_symbols:
        required.append(secrets.choice(symbols))

    remaining = max(0, length - len(required))
    password = required + [secrets.choice(alphabet) for _ in range(remaining)]
    secrets.SystemRandom().shuffle(password)
    return "".join(password)


def _replace_with_retry(source: Path, destination: Path) -> None:
    """`os.replace` con reintentos ante bloqueos transitorios de Windows
    (AV o lectores con el destino abierto → WinError 5 momentáneo)."""
    for attempt in range(10):
        try:
            os.replace(source, destination)
            return
        except PermissionError:
            if attempt == 9:
                raise
            time.sleep(0.05)


class VaultManager:
    """Read/write access to the encrypted credential vault.

    Advertencia de compatibilidad (Fase 1): el payload cifrado puede
    incluir ``app_data`` (datos privados de aplicación, p. ej. la clave
    TMDB). Una versión anterior de DevHub abre estas bóvedas sin error,
    pero su ``_save()`` reescribe el payload solo con ``credentials`` y
    **descarta ``app_data`` silenciosamente**. No abrir y guardar con una
    versión anterior una bóveda que contenga datos privados ``app_data``.
    """

    def __init__(self, vault_path: Path | str | None = None):
        self.vault_path = Path(vault_path) if vault_path is not None else VAULT_FILE
        self._fernet: Fernet | None = None
        self._credentials: list[dict[str, str]] = []
        # Datos privados de aplicación (Fase 1: TMDB), separados de las
        # credenciales de usuario. Solo viven descifrados en memoria
        # cuando la bóveda está desbloqueada; en disco viajan dentro del
        # mismo payload cifrado bajo ``payload["app_data"]``. Los métodos
        # CRUD de credenciales nunca los leen ni los devuelven.
        # Política conservadora (Fase 1.1-D): un ``app_data`` malformado
        # (no-dict) se conserva tal cual en memoria y se reescribe
        # verbatim en ``_save()``; los accesores lo tratan como ausente
        # y las escrituras que lo descartarían se rechazan con error.
        self._app_data: Any = {}
        self._salt: bytes | None = None
        self._iterations = KDF_ITERATIONS
        # Autoridad única de generación para snapshots de app_data
        # (Fase 1.1-B): la comparten todos los lectores asociados a esta
        # bóveda. Se invalida en ``lock()``, escrituras TMDB y limpiezas;
        # nunca retrocede (desbloquear no revalida generaciones viejas).
        self._generation_lock = threading.Lock()
        self._generation = 0
        # Compuerta de persistencia condicional (Fase 2C, H4): hoja que
        # ordena la comprobación de generación + persistencia local de
        # resultados TMDB frente a TODAS las invalidaciones. Se toma en
        # ``invalidate_app_generations()``, ``lock()`` y las escrituras
        # TMDB, y en ``run_if_generation_current()``. Nunca se mantiene
        # durante red; solo cubre memoria y disco local (rápido).
        # Jerarquía de locks (acíclica): TmdbKeyStore._lock >
        # _persist_gate > _generation_lock > (_TMDB_CACHE_LOCK, dir-locks).
        # RLock (no Lock): composición interna legítima como lock()
        # llamado desde una sección ya poseída o getters invocados
        # dentro de run_if_generation_current() no deben auto-bloquearse;
        # la exclusión entre hilos distintos se mantiene igual.
        self._persist_gate = threading.RLock()
        # Protección del fichero tras el último guardado:
        # (True, mensaje) si chmod/ACL aplicado; (False, motivo) si no.
        # En Windows, SIEMPRE consultar antes de afirmar protección.
        self._protection_ok: bool | None = None
        self._protection_message: str = "Aún no guardada."
        # Resultado del último backup automático (Oleada 1, solo memoria):
        # None hasta el primer guardado. Nunca contiene secretos.
        self._last_backup: Any | None = None

    @property
    def protection_ok(self) -> bool | None:
        """True si el último guardado aplicó protección, False si falló."""
        return self._protection_ok

    @property
    def protection_message(self) -> str:
        """Detalle legible del estado de protección del fichero."""
        return self._protection_message

    @property
    def protection_warning(self) -> str | None:
        """Mensaje de advertencia visible si la protección NO está garantizada."""
        if self._protection_ok is False:
            return (
                "Advertencia: no se pudo restringir el acceso a vault.enc "
                f"({self._protection_message}). Cualquier usuario del equipo "
                "podría leer el archivo cifrado."
            )
        return None

    # ------------------------------------------------------------------
    # Estado del backup automático (Oleada 1, solo lectura para futura UI)
    # ------------------------------------------------------------------
    @property
    def last_backup_result(self) -> Any | None:
        """Último :class:`BackupResult` (None hasta el primer guardado)."""
        return self._last_backup

    @property
    def last_backup_ok(self) -> bool | None:
        """True si el último backup se creó/dedupó, False si falló/omitió."""
        result = self._last_backup
        if result is None:
            return None
        return result.status in ("created", "identical")

    @property
    def last_backup_message(self) -> str:
        """Resumen legible del último backup (sin secretos)."""
        result = self._last_backup
        if result is None:
            return "Sin copias todavía."
        status = getattr(result, "status", "?")
        detail = getattr(result, "detail", "") or ""
        reason = getattr(result, "reason", "") or ""
        extra = f" ({reason})" if status in ("skipped", "failed") and reason else ""
        return f"{status}{extra}: {detail}".strip(": ")

    def _run_auto_backup_best_effort(self) -> None:
        """Intenta el backup automático tras un guardado correcto.

        Best-effort estricto: registra el resultado en ``_last_backup`` y
        nunca lanza. El CRUD que llamó a ``_save()`` ya triunfó; un fallo
        aquí no revierte memoria ni convierte el guardado en error.
        """
        try:
            from core import vault_backup as _backup
            from core.config import load_config
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/vault_manager.py:_run_auto_backup_best_effort fallo ignorado: %r", exc)
            return
        try:
            try:
                config = load_config()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("core/vault_manager.py:_run_auto_backup_best_effort fallo ignorado: %r", exc)
                config = None
            enabled, count = _backup.get_backup_settings(config)
            result = _backup.create_backup(
                self.vault_path, count=count, enabled=enabled,
                fernet=self._fernet,
            )
            self._last_backup = result
        except Exception as exc:  # defensa en profundidad: jamás al CRUD  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/vault_manager.py:_run_auto_backup_best_effort fallo ignorado: %r", exc)
            try:
                from core.vault_backup import BackupResult as _BR

                self._last_backup = _BR(
                    status="failed", reason="hook",
                    detail=f"error interno del backup: {type(exc).__name__}"[:300],
                )
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("core/vault_manager.py:_run_auto_backup_best_effort fallo ignorado: %r", exc)

    # ------------------------------------------------------------------
    # State
    # ------------------------------------------------------------------
    @property
    def exists(self) -> bool:
        return self.vault_path.is_file()

    @property
    def is_unlocked(self) -> bool:
        return self._fernet is not None

    def _require_unlocked(self) -> None:
        if not self.is_unlocked:
            raise VaultLockedError("La bóveda está bloqueada.")

    def lock(self) -> None:
        """Drop the derived key and all plaintext data from memory.

        Invalida credenciales, ``app_data`` (incluida la clave TMDB) y
        cualquier snapshot derivado: las operaciones nuevas deberán
        desbloquear de nuevo. También invalida todas las generaciones
        entregadas por lectores asociados (ver ``app_generation``), sin
        necesidad de que nadie llame a limpiarlos antes. Nota honesta:
        esto elimina referencias; Python no garantiza borrado forense de
        cadenas en memoria.
        """
        # Todo el cuerpo bajo el gate: limpiar el plaintext ANTES de
        # tomarlo rompía la atomicidad documentada (un
        # run_if_generation_current en curso veía el estado ya vaciado
        # con la generación aún vigente).
        with self._persist_gate:
            self._fernet = None
            self._credentials = []
            self._app_data = {}
            self._salt = None
            self._iterations = KDF_ITERATIONS
            self._bump_locked()

    def _bump_locked(self) -> None:
        """Incrementa la generación; el llamante debe tener ``_persist_gate``."""
        with self._generation_lock:
            self._generation += 1

    @property
    def app_generation(self) -> int:
        """Generación vigente de snapshots de ``app_data`` (solo crece)."""
        with self._generation_lock:
            return self._generation

    def invalidate_app_generations(self) -> None:
        """Declara obsoletas todas las generaciones anteriores.

        No requiere bóveda desbloqueada y no toca ningún dato: solo
        invalida. La llaman ``lock()``, las escrituras TMDB y las
        limpiezas de memoria para que ``is_fresh()`` de los lectores
        devuelva ``False`` sobre generaciones previas. Toma
        ``_persist_gate`` para ordenarse frente a ``run_if_generation_current()``
        (Fase 2C, H4): una persistencia condicional queda totalmente
        antes del bump o totalmente después (y entonces se rechaza).
        """
        with self._persist_gate:
            self._bump_locked()

    # ------------------------------------------------------------------
    # Cryptography helpers
    # ------------------------------------------------------------------
    @staticmethod
    def _derive_key(password: str, salt: bytes, iterations: int) -> bytes:
        kdf = PBKDF2HMAC(
            algorithm=hashes.SHA256(),
            length=32,
            salt=salt,
            iterations=iterations,
        )
        return base64.urlsafe_b64encode(kdf.derive(password.encode("utf-8")))

    @classmethod
    def _build_fernet(cls, password: str, salt: bytes, iterations: int) -> Fernet:
        return Fernet(cls._derive_key(password, salt, iterations))

    @staticmethod
    def _validate_master_password(password: str) -> None:
        if len(password) < MIN_MASTER_PASSWORD_LENGTH:
            raise VaultError(
                f"La contraseña maestra debe tener al menos "
                f"{MIN_MASTER_PASSWORD_LENGTH} caracteres."
            )

    # ------------------------------------------------------------------
    # Envelope persistence
    #
    # Concurrencia P2 — orden obligatorio de adquisición (nunca inverso):
    #   1. ``_persist_gate`` (hilos del proceso)
    #   2. ``file_lock`` sobre ``vault.lock`` (procesos)
    # Toda mutación persistente (``add/update/delete_entry``,
    # ``set/delete_tmdb_api_key``, ``create``) ejecuta bajo ``_locked()``
    # el ciclo completo: releer envelope → descifrar → aplicar SOLO su
    # mutación sobre el estado fresco → cifrar → escritura atómica →
    # publicar memoria + bump. De ese modo dos procesos con snapshots
    # obsoletos no se pisan: el segundo relee lo que escribió el primero.
    # ``config_lock`` nunca interviene aquí (es outermost y ``_persist_gate``
    # jamás lo adquiere); ``file_lock`` de caché TMDB e historial son
    # archivos distintos y jamás se anidan con este.
    # ------------------------------------------------------------------
    @contextlib.contextmanager
    def _locked(self) -> Iterator[None]:
        """Sección crítica de bóveda: gate (hilos) -> file_lock (procesos)."""
        with self._persist_gate:
            with file_lock(self._lock_path()):
                yield

    def _lock_path(self) -> Path:
        """Archivo de bloqueo interproceso (separado del vault cifrado)."""
        return self.vault_path.with_name(self.vault_path.stem + ".lock")

    def _reload_state_under_lock(self) -> None:
        """Relee el envelope y reconstruye el estado en memoria.

        Requiere bóveda desbloqueada y ``_locked()`` (gate + file_lock).
        En éxito publica ``_credentials/_app_data/_salt/_iterations``
        frescos; ante cualquier fallo de lectura/descifrado/validación
        lanza (``VaultCorruptedError`` o ``VaultError`` si el sobre es
        de otra sesión) sin modificar nada. El llamante no debe escribir
        en ese caso. Nunca crea ni repara archivos.
        """
        self._require_unlocked()
        if self._fernet is None:
            raise VaultLockedError("La bóveda está bloqueada.")
        salt, iterations, token = self._read_envelope()
        try:
            plaintext = self._fernet.decrypt(token)
        except InvalidToken as exc:
            raise VaultError(
                "La bóveda cambió en disco y no puede descifrarse con la "
                "sesión actual. Bloquea y desbloquea de nuevo antes de "
                "guardar; no se ha modificado nada."
            ) from exc
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/vault_manager.py:_reload_state_under_lock fallo ignorado: %r", exc)
            raise VaultCorruptedError(
                "No se pudo descifrar la bóveda."
            ) from exc
        try:
            data = json.loads(plaintext.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise VaultCorruptedError(
                "El contenido de la bóveda está dañado."
            ) from exc
        raw_entries: Any = (
            data.get("credentials", []) if isinstance(data, dict) else []
        )
        if not isinstance(raw_entries, list):
            raise VaultCorruptedError(
                "El contenido de la bóveda está dañado."
            )
        self._credentials = [
            self._normalize_entry(entry)
            for entry in raw_entries
            if isinstance(entry, dict)
        ]
        self._app_data = (
            data.get("app_data", {}) if isinstance(data, dict) else {}
        )
        self._salt = salt
        self._iterations = iterations

    @staticmethod
    def _fsync_parent_dir(path: Path) -> None:
        """fsync best-effort del directorio tras ``os.replace``."""
        from core.filelock import fsync_parent_dir

        fsync_parent_dir(path)

    @staticmethod
    def _read_bounded(path: Path) -> bytes:
        """Lee ``path`` acotado a ``MAX_ENVELOPE_BYTES + 1`` bytes.

        El byte extra actúa de centinela: quien escribe de vuelta debe
        rechazar ``len > MAX`` explícitamente (nunca truncar en
        silencio); quien solo compara contra unos bytes ya acotados
        puede conformarse con la desigualdad. Sin esto, un «backup»
        gigante seleccionado por el usuario cargaba el fichero entero
        en memoria antes de que ``verify_envelope_bytes`` aplicara el
        tope (DoS local).
        """
        from core.vault_envelope import MAX_ENVELOPE_BYTES

        with path.open("rb") as handle:
            return handle.read(MAX_ENVELOPE_BYTES + 1)

    def _read_envelope(self) -> tuple[bytes, int, bytes]:
        # En Windows, abrir vault.enc mientras otro proceso lo reemplaza
        # puede denegarse transitoriamente (WinError 13/5): se reintenta
        # unas veces antes de declarar la bóveda ilegible. Solo se
        # reintenta PermissionError; el resto conserva su semántica.
        from core.vault_envelope import MAX_ENVELOPE_BYTES

        text: str | None = None
        for attempt in range(10):
            try:
                # Lectura acotada de verdad (read(MAX+1)), sin depender
                # de un stat previo: un envelope mayor que el tope es
                # ilegítimo y no se carga entero en memoria.
                with self.vault_path.open("rb") as handle:
                    raw_bytes = handle.read(MAX_ENVELOPE_BYTES + 1)
                if len(raw_bytes) > MAX_ENVELOPE_BYTES:
                    raise VaultCorruptedError(
                        "El archivo de la bóveda es demasiado grande."
                    )
                text = raw_bytes.decode("utf-8")
                break
            except VaultCorruptedError:
                raise
            except PermissionError as exc:
                if attempt == 9:
                    raise VaultCorruptedError(
                        f"No se pudo leer la bóveda: {exc}") from exc
                time.sleep(0.05)
            except (OSError, UnicodeDecodeError) as exc:
                # UnicodeDecodeError (subclase de ValueError, no de OSError):
                # un vault.enc con bytes no UTF-8 debe tratarse como bóveda
                # dañada con feedback visual, nunca como excepción silenciosa
                # en el slot de desbloqueo. Captura precisa: no oculta otros
                # errores de programación.
                raise VaultCorruptedError(
                    f"No se pudo leer la bóveda: {exc}") from exc

        if text is None:
            raise VaultCorruptedError("El archivo de la bóveda no es válido.")
        try:
            envelope = json.loads(text)
        except (json.JSONDecodeError, RecursionError) as exc:
            # RecursionError: JSON patológicamente anidado. Se trata
            # como sobre inválido con la misma semántica fail-closed.
            raise VaultCorruptedError("El archivo de la bóveda no es válido.") from exc

        # Parser único (core/vault_envelope): mismas reglas que los
        # backups — version/kdf incompatibles y salt/iterations/token
        # fuera de rango son bóveda dañada; sin iterations no se adivina
        # ningún coste KDF (antes 600k aquí y 10k en backups).
        from core.vault_envelope import EnvelopeError, parse_envelope_dict

        try:
            parsed = parse_envelope_dict(envelope)
        except EnvelopeError as exc:
            raise VaultCorruptedError(
                "El archivo de la bóveda no es válido."
            ) from exc
        return parsed.salt, parsed.iterations, parsed.token_bytes

    def _save(self) -> None:
        self._require_unlocked()
        if self._fernet is None or self._salt is None:
            raise VaultLockedError("La bóveda está bloqueada.")

        # El payload conserva ``credentials`` intacto y añade ``app_data``
        # solo cuando está presente: las bóvedas sin datos privados
        # mantienen el formato histórico, y el código anterior (que solo
        # lee ``credentials``) ignora el campo adicional al leer (pero lo
        # descartaría al escribir: ver advertencia en la clase).
        # Un ``app_data`` malformado se reescribe verbatim: ningún guardado
        # destruye silenciosamente datos desconocidos.
        payload_obj: dict[str, Any] = {
            "version": VAULT_VERSION,
            "credentials": self._credentials,
        }
        if self._app_data:
            payload_obj["app_data"] = self._app_data
        payload = json.dumps(payload_obj, ensure_ascii=False).encode("utf-8")
        token = self._fernet.encrypt(payload).decode("ascii")
        envelope = {
            "version": VAULT_VERSION,
            "kdf": "pbkdf2-hmac-sha256",
            "iterations": self._iterations,
            "salt": base64.b64encode(self._salt).decode("ascii"),
            "token": token,
        }

        parent = self.vault_path.parent
        parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if not _is_windows():
            try:
                parent.chmod(0o700)
            except OSError:
                pass

        temp_path: Path | None = None
        try:
            fd, temp_name = tempfile.mkstemp(
                prefix=".vault-", suffix=".tmp", dir=str(parent)
            )
            temp_path = Path(temp_name)
            with fdopen_owning(fd, "w", encoding="utf-8") as handle:
                json.dump(envelope, handle, ensure_ascii=False)
                handle.flush()
                os.fsync(handle.fileno())
            try:
                if not _is_windows():
                    os.chmod(temp_path, 0o600)
            except OSError:
                pass
            # Windows: ACL solo-usuario sobre el TEMPORAL antes del
            # replace (el fichero publicado nace ya protegido, sin
            # ventana con la ACL heredada). Best-effort: el resultado
            # se sigue reportando tras el replace vía _protection_ok.
            if _is_windows():
                try:
                    from core.platform_utils import secure_vault_file

                    secure_vault_file(temp_path)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("core/vault_manager.py:_save fallo ignorado: %r", exc)
            _replace_with_retry(temp_path, self.vault_path)
            self._fsync_parent_dir(parent)
        except OSError as exc:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)
            raise VaultError(f"No se pudo guardar la bóveda: {exc}") from exc

        # Protección post-escritura: chmod (Linux) o ACL NTFS (Windows).
        # Nunca se afirma protección si secure_vault_file() falla.
        try:
            from core.platform_utils import secure_vault_file

            protected, message = secure_vault_file(self.vault_path)
        except Exception as exc:  # defensa: el guardado YA fue correcto  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/vault_manager.py:_save fallo ignorado: %r", exc)
            protected, message = False, f"Error al proteger vault.enc: {exc}"
        self._protection_ok = protected
        self._protection_message = message

        # Backup automático local (Oleada 1): posterior al os.replace()
        # principal, best-effort. No altera el contrato de errores de _save().
        self._run_auto_backup_best_effort()

    # ------------------------------------------------------------------
    # Create / unlock
    # ------------------------------------------------------------------
    def create(self, master_password: str) -> None:
        """Create a new empty vault protected by ``master_password``.

        La comprobación de existencia se repite bajo el bloqueo
        interproceso: dos procesos que crean a la vez no se pisan; el
        segundo recibe ``VaultError`` y conserva la bóveda del primero.
        """
        if self.exists:
            raise VaultError("Ya existe una bóveda. Desbloquéala para continuar.")
        self._validate_master_password(master_password)

        salt = secrets.token_bytes(SALT_BYTES)
        iterations = KDF_ITERATIONS
        self._fernet = self._build_fernet(master_password, salt, iterations)
        self._salt = salt
        self._iterations = iterations
        self._credentials = []
        self._app_data = {}

        try:
            with self._locked():
                if self.vault_path.is_file():
                    raise VaultError(
                        "Ya existe una bóveda. Desbloquéala para continuar."
                    )
                self._save()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/vault_manager.py:create fallo ignorado: %r", exc)
            # Fuera del bloqueo: ``lock()`` toma ``_persist_gate``
            # (no reentrante) y no puede llamarse teniéndolo.
            self.lock()
            raise

    def unlock(self, master_password: str) -> None:
        """Verify the master password and load the credentials into memory."""
        salt, iterations, token = self._read_envelope()
        fernet = self._build_fernet(master_password, salt, iterations)

        try:
            plaintext = fernet.decrypt(token)
        except InvalidToken as exc:
            raise WrongMasterPasswordError("Contraseña maestra incorrecta.") from exc
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/vault_manager.py:unlock fallo ignorado: %r", exc)
            raise VaultCorruptedError(f"No se pudo descifrar la bóveda: {exc}") from exc

        try:
            data = json.loads(plaintext.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise VaultCorruptedError("El contenido de la bóveda está dañado.") from exc

        raw_entries: Any = data.get("credentials", []) if isinstance(data, dict) else []
        if not isinstance(raw_entries, list):
            raise VaultCorruptedError("El contenido de la bóveda está dañado.")

        credentials = [
            self._normalize_entry(entry)
            for entry in raw_entries
            if isinstance(entry, dict)
        ]

        # ``app_data`` es opcional y opaco para el núcleo: las bóvedas
        # antiguas (sin el campo) se abren con ``{}``. Un valor malformado
        # (no-dict) se conserva tal cual en memoria y se reescribe
        # verbatim en ``_save()``: abrir y operar no destruye datos
        # desconocidos; los accesores lo tratan como ausente.
        raw_app_data: Any = data.get("app_data", {}) if isinstance(data, dict) else {}

        self._fernet = fernet
        self._salt = salt
        self._iterations = iterations
        self._credentials = credentials
        self._app_data = raw_app_data

        # Rehash oportunista: bóvedas creadas con un objetivo KDF
        # anterior se refuerzan ahora que la contraseña maestra está
        # probada (sal nueva + iteraciones actuales), en el mismo
        # guardado atómico de siempre. Best-effort: si el guardado
        # falla se revierten los atributos y se sigue desbloqueado con
        # los parámetros antiguos (el reintento ocurrirá al próximo
        # unlock); abrir la bóveda nunca depende de este paso extra.
        #
        # Fase 3: el rehash es una MUTACIÓN persistente más, así que
        # sigue el mismo ciclo que el CRUD (``_locked()`` →
        # releer sobre fresco → cifrar → atómico): sin el bloqueo,
        # otra instancia/proceso que mutara entre la lectura del
        # sobre de arriba y este guardado vería su cambio revertido
        # por el snapshot ya obsoleto (actualizacion perdida). Con
        # bloqueo, esa mutación o bien ya estaba en disco al releer
        # (queda incluida) o bien espera y, al releer un sobre con
        # parámetros nuevos que su sesión no puede descifrar, falla
        # explícitamente pidiendo re-bloquear: nunca en silencio.
        if iterations < KDF_ITERATIONS:
            new_salt = secrets.token_bytes(SALT_BYTES)
            new_fernet = self._build_fernet(
                master_password, new_salt, KDF_ITERATIONS
            )
            previous = None
            try:
                with self._locked():
                    previous = (
                        self._fernet,
                        self._salt,
                        self._iterations,
                        self._credentials,
                        self._app_data,
                    )
                    self._reload_state_under_lock()
                    self._fernet = new_fernet
                    self._salt = new_salt
                    self._iterations = KDF_ITERATIONS
                    self._save()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("core/vault_manager.py:unlock fallo ignorado: %r", exc)
                # ``lock()`` no puede llamarse aquí dentro (el gate
                # no es reentrante); basta restaurar los atributos.
                # ``previous`` None = ni siquiera se entro al bloqueo:
                # el estado de unlock queda intacto tal cual estaba.
                if previous is not None:
                    (
                        self._fernet,
                        self._salt,
                        self._iterations,
                        self._credentials,
                        self._app_data,
                    ) = previous

    # ------------------------------------------------------------------
    # Restore from backup (Fase 1, F1)
    # ------------------------------------------------------------------
    def restore_from_backup(
        self, backup_path: str | Path, master_password: str
    ) -> Path | None:
        """Restaura ``vault.enc`` desde una copia verificada (Fase 1, F1).

        Garantías (en este orden):

        1. Exige bóveda bloqueada: si está desbloqueada lanza ``VaultError``
           sin tocar nada.
        2. Lee la copia UNA sola vez y verifica, descifra y sustituye
           exactamente esos bytes (H2, sin TOCTOU): estructural con
           :func:`core.vault_backup.verify_envelope_bytes` y después
           criptográfica con ``master_password`` (la de la copia, que puede
           diferir de la actual). La contraseña solo vive en memoria.
        3. Copia previa de la bóveda actual con
           :func:`core.vault_backup.create_backup`; si no se crea o no
           verifica, se aborta sin sustituir nada.
        4. Sustitución atómica bajo ``_locked()`` (``_persist_gate`` +
           ``file_lock``): escribe los bytes verificados en temporal +
           ``fsync`` + ``0600`` + ``os.replace`` + ``fsync`` del directorio,
           relee el resultado y exige igualdad de bytes + descifrado con la
           contraseña de la copia. Ante fallo revierte desde la copia
           previa y VERIFICA la reversión (H1): nunca se afirma una
           reversión no comprobada y los archivos de recuperación se
           conservan siempre.
        5. Al terminar (éxito o fallo) la bóveda queda bloqueada y la
           generación se invalida (``lock()``), de modo que snapshots y
           datos en memoria dejan de ser válidos. El usuario debe
           desbloquear con la contraseña de la copia restaurada.

        Retorna la ruta de la copia previa (``None`` si no había bóveda
        activa). Nunca guarda contraseñas en disco, registros ni errores.
        """
        if self.is_unlocked:
            raise VaultError(
                "Bloquea la bóveda antes de restaurar una copia."
            )
        if not isinstance(master_password, str) or not master_password:
            raise VaultError("Introduce la contraseña de la copia.")

        from core import vault_backup as _backup

        candidate = Path(backup_path)
        # H2: lectura ÚNICA. Todo lo que sigue (verificar, descifrar,
        # sustituir) opera sobre estos bytes; el fichero no se relee.
        try:
            candidate_bytes = self._read_bounded(candidate)
        except OSError:
            candidate_bytes = b""
        if not candidate_bytes:
            raise VaultError("La copia seleccionada ya no existe o no se puede leer.")
        from core.vault_envelope import MAX_ENVELOPE_BYTES

        if len(candidate_bytes) > MAX_ENVELOPE_BYTES:
            raise VaultCorruptedError(
                "La copia está dañada y no se puede restaurar."
            )

        # 2a. Estructural (sin contraseña, sin PBKDF2) sobre los bytes.
        try:
            _backup.verify_envelope_bytes(candidate_bytes)
        except _backup.BackupIncompatibleError as exc:
            raise VaultError(
                "La copia usa una versión o KDF no soportada."
            ) from exc
        except _backup.BackupVerifyError as exc:
            raise VaultCorruptedError(
                "La copia está dañada y no se puede restaurar."
            ) from exc

        # 2b. Criptográfica con la contraseña de LA COPIA (memoria solo).
        try:
            envelope = json.loads(candidate_bytes.decode("utf-8"))
            salt = base64.b64decode(str(envelope["salt"]), validate=True)
            iterations = int(envelope.get("iterations", KDF_ITERATIONS))
            token = str(envelope["token"]).encode("ascii")
        except (UnicodeDecodeError, ValueError, KeyError, TypeError) as exc:
            raise VaultCorruptedError(
                "La copia está dañada y no se puede restaurar."
            ) from exc
        if len(salt) < SALT_BYTES or not (
            MIN_ITERATIONS <= iterations <= MAX_ITERATIONS
        ):
            raise VaultCorruptedError(
                "La copia está dañada y no se puede restaurar."
            )
        candidate_fernet = self._build_fernet(master_password, salt, iterations)
        try:
            plaintext = candidate_fernet.decrypt(token)
            payload = json.loads(plaintext.decode("utf-8"))
        except InvalidToken as exc:
            raise WrongMasterPasswordError(
                "La contraseña no corresponde a esta copia."
            ) from exc
        except (UnicodeDecodeError, ValueError) as exc:
            raise VaultCorruptedError(
                "La copia está dañada y no se puede restaurar."
            ) from exc
        creds = payload.get("credentials", []) if isinstance(payload, dict) else []
        if not isinstance(creds, list):
            raise VaultCorruptedError(
                "La copia está dañada y no se puede restaurar."
            )

        # 3+4. Copia previa y sustitución bajo bloqueo total.
        with self._locked():
            pre_path: Path | None = None
            pre_bytes: bytes | None = None
            if self.vault_path.is_file():
                try:
                    result = _backup.create_backup(self.vault_path)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("core/vault_manager.py:<módulo> fallo ignorado: %r", exc)
                    raise VaultError(
                        "No se pudo crear la copia previa; "
                        "restauración abortada."
                    ) from exc
                if result.status not in ("created", "identical"):
                    reason = getattr(result, "reason", "") or ""
                    detail = getattr(result, "detail", "") or ""
                    raise VaultError(
                        "No se pudo crear la copia previa "
                        f"({reason}): {detail}. Restauración abortada."
                    )
                pre_path = result.path
                if pre_path is None:
                    raise VaultError(
                        "No se pudo verificar la copia previa; "
                        "restauración abortada."
                    )
                try:
                    pre_bytes = self._read_bounded(pre_path)
                    from core.vault_envelope import MAX_ENVELOPE_BYTES

                    if len(pre_bytes) > MAX_ENVELOPE_BYTES:
                        raise VaultError(
                            "No se pudo releer la copia previa; "
                            "restauración abortada sin sustituir nada."
                        )
                except VaultError:
                    raise
                except OSError as exc:
                    raise VaultError(
                        "No se pudo releer la copia previa; "
                        "restauración abortada sin sustituir nada."
                    ) from exc
            try:
                self._atomic_write_bytes(candidate_bytes)
            except VaultError as exc:
                # H1: reversión con verificación; nunca se afirma lo no
                # comprobado y la copia previa se conserva siempre.
                self._revert_or_raise(
                    pre_path, pre_bytes,
                    "La restauración falló al sustituir la bóveda.",
                    exc,
                )
                raise  # inalcanzable: _revert_or_raise siempre lanza.
            # 4c. Verificación final: los bytes escritos deben ser
            # EXACTAMENTE los verificados (H2) y descifrar con la
            # contraseña de la copia.
            try:
                # Acotada: si excede el máximo no puede igualar a
                # ``candidate_bytes`` (ya acotados) y dispara reversión.
                final_bytes = self._read_bounded(self.vault_path)
            except OSError as exc:
                self._revert_or_raise(
                    pre_path, pre_bytes,
                    "La restauración no dejó un archivo legible.",
                    exc,
                )
                raise  # inalcanzable.
            if final_bytes != candidate_bytes:
                self._revert_or_raise(
                    pre_path, pre_bytes,
                    "El archivo final no coincide con la copia verificada.",
                    VaultCorruptedError("divergencia de bytes tras sustituir"),
                )
                raise  # inalcanzable.
            try:
                final_raw = json.loads(final_bytes.decode("utf-8"))
                final_token = str(final_raw["token"]).encode("ascii")
                final_plain = candidate_fernet.decrypt(final_token)
                final_payload = json.loads(final_plain.decode("utf-8"))
                final_creds = (
                    final_payload.get("credentials", [])
                    if isinstance(final_payload, dict)
                    else []
                )
                if not isinstance(final_creds, list):
                    raise VaultCorruptedError("contenido inválido")
            except (InvalidToken, UnicodeDecodeError, ValueError, KeyError) as exc:
                self._revert_or_raise(
                    pre_path, pre_bytes,
                    "La copia restaurada no verifica.",
                    exc,
                )
                raise  # inalcanzable.
        # 5. Bloqueada + generación invalidada (aunque ya lo estaba, el
        # bump invalida snapshots entregados: TMDB, cachés de la UI).
        try:
            self.lock()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/vault_manager.py:<módulo> fallo ignorado: %r", exc)
        try:
            del candidate_fernet
            del plaintext
        except NameError:
            pass
        return pre_path

    def _try_rollback_verified(
        self, pre_path: Path, pre_bytes: bytes
    ) -> bool:
        """Reintenta la copia previa y COMPRUEBA el resultado (H1).

        Retorna True solo si los bytes resultantes coinciden con la copia
        previa. Nunca lanza y nunca borra archivos de recuperación.
        """
        try:
            self._atomic_replace_with(pre_path)
        except VaultError:
            return False
        try:
            current = self._read_bounded(self.vault_path)
        except OSError:
            return False
        return current == pre_bytes

    def _revert_or_raise(
        self,
        pre_path: Path | None,
        pre_bytes: bytes | None,
        reason: str,
        cause: BaseException,
    ) -> None:
        """Revierte con verificación y lanza el error final exacto (H1).

        Nunca retorna: siempre lanza, conservando ``cause`` como causa.
        Distingue sin copia previa / reversión verificada / reversión no
        garantizada, e indica la copia previa por nombre (sin rutas
        absolutas ni secretos).
        """
        if pre_path is None or pre_bytes is None:
            raise VaultError(
                f"{reason} No había copia previa disponible: no se afirma "
                "ningún estado de la bóveda; verifícala antes de usarla y "
                "no la consideres operativa."
            ) from cause
        if self._try_rollback_verified(pre_path, pre_bytes):
            raise VaultCorruptedError(
                f"{reason} La bóveda anterior se ha restaurado y verificado: "
                f"su contenido coincide con la copia previa ({pre_path.name}), "
                "que se conserva. Consérvala antes de reintentar."
            ) from cause
        raise VaultError(
            f"{reason} La reversión automática NO está garantizada: el "
            "estado de la bóveda es incierto y no debe considerarse "
            "operativa. "
            f"Copia previa conservada en {pre_path.name}; no la borres y "
            "pide revisión antes de reintentar."
        ) from cause

    def _atomic_write_bytes(self, data: bytes) -> None:
        """Escribe ``data`` como nuevo ``vault_path`` (atómico).

        Temporal + ``fsync`` + ``0600`` + ``os.replace`` + ``fsync`` del
        directorio + protección best-effort. Lanza ``VaultError`` con
        mensajes sin rutas absolutas. No borra ningún archivo existente
        salvo el temporal propio ante fallo.
        """
        parent = self.vault_path.parent
        try:
            parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        except OSError as exc:
            raise VaultError(
                "No se pudo preparar el directorio de la bóveda."
            ) from exc
        temp_path: Path | None = None
        try:
            fd, temp_name = tempfile.mkstemp(
                prefix=".vault-restore-", suffix=".tmp", dir=str(parent)
            )
            temp_path = Path(temp_name)
            with os.fdopen(fd, "wb") as fout:
                fout.write(data)
                fout.flush()
                os.fsync(fout.fileno())
            if not _is_windows():
                try:
                    os.chmod(temp_path, 0o600)
                except OSError:
                    pass
            _replace_with_retry(temp_path, self.vault_path)
            self._fsync_parent_dir(self.vault_path)
        except OSError as exc:
            if temp_path is not None:
                try:
                    temp_path.unlink(missing_ok=True)
                except OSError:
                    pass
            raise VaultError(
                "No se pudo sustituir la bóveda de forma segura."
            ) from exc
        try:
            from core.platform_utils import secure_vault_file

            protected, message = secure_vault_file(self.vault_path)
        except Exception as exc:  # defensa: la sustitución YA fue correcta  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/vault_manager.py:_atomic_write_bytes fallo ignorado: %r", exc)
            protected, message = False, f"Error al proteger vault.enc: {exc}"
        self._protection_ok = protected
        self._protection_message = message

    def _atomic_replace_with(self, src: Path) -> None:
        """Sustituye ``vault_path`` por los bytes de ``src`` (atómico).

        Lee ``src`` una vez y delega en :meth:`_atomic_write_bytes`.
        Lanza ``VaultError`` con mensajes sin rutas absolutas.
        """
        try:
            data = self._read_bounded(src)
        except OSError as exc:
            raise VaultError(
                "No se pudo leer el archivo de origen para sustituir."
            ) from exc
        from core.vault_envelope import MAX_ENVELOPE_BYTES

        if len(data) > MAX_ENVELOPE_BYTES:
            raise VaultError(
                "El archivo de origen es demasiado grande; no se sustituye nada."
            )
        if not data:
            raise VaultError(
                "El archivo de origen está vacío; no se sustituye nada."
            )
        self._atomic_write_bytes(data)

    @staticmethod
    def _normalize_entry(raw: dict[str, Any]) -> dict[str, str]:
        timestamp = _now()
        return {
            "id": str(raw.get("id") or uuid.uuid4().hex),
            "service": str(raw.get("service", "")),
            "username": str(raw.get("username", "")),
            "password": str(raw.get("password", "")),
            "created_at": str(raw.get("created_at") or timestamp),
            "updated_at": str(raw.get("updated_at") or timestamp),
        }

    # ------------------------------------------------------------------
    # CRUD
    # ------------------------------------------------------------------
    def list_entries(self) -> list[dict[str, str]]:
        """Return a sorted copy of the decrypted credentials.

        Snapshot bajo ``_persist_gate``: sin compuerta, un ``lock()``
        o un CRUD concurrente podía entregar una lista mezclada de
        dos estados. El gate es RLock: componer estas lecturas dentro
        de ``run_if_generation_current`` no auto-bloquea.
        """
        with self._persist_gate:
            self._require_unlocked()
            entries = sorted(
                self._credentials,
                key=lambda item: (
                    item.get("service", "").lower(),
                    item.get("username", "").lower(),
                ),
            )
            return [dict(entry) for entry in entries]

    def get_entry(self, entry_id: str) -> dict[str, str] | None:
        with self._persist_gate:
            self._require_unlocked()
            for entry in self._credentials:
                if entry["id"] == entry_id:
                    return dict(entry)
            return None

    def add_entry(self, service: str, username: str, password: str) -> dict[str, str]:
        self._require_unlocked()
        service = service.strip()
        username = username.strip()
        if not service:
            raise VaultError("El nombre del servicio es obligatorio.")
        if not password:
            raise VaultError("La contraseña es obligatoria.")

        timestamp = _now()
        entry = {
            "id": uuid.uuid4().hex,
            "service": service,
            "username": username,
            "password": password,
            "created_at": timestamp,
            "updated_at": timestamp,
        }
        # P2: recarga bajo bloqueo interproceso antes de modificar, para
        # no sobrescribir lo que otro proceso haya guardado entretanto.
        # En memoria solo se publica tras ``_save()`` correcto; ante fallo
        # se restaura el estado previo exacto (sin éxito falso).
        with self._locked():
            old_credentials = self._credentials
            old_app_data = self._app_data
            old_salt = self._salt
            old_iterations = self._iterations
            self._reload_state_under_lock()
            self._credentials = list(self._credentials) + [entry]
            try:
                self._save()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("core/vault_manager.py:add_entry fallo ignorado: %r", exc)
                self._credentials = old_credentials
                self._app_data = old_app_data
                self._salt = old_salt
                self._iterations = old_iterations
                raise
            self._bump_locked()
        return dict(entry)

    def update_entry(self, entry_id: str, **fields: str) -> dict[str, str]:
        self._require_unlocked()
        with self._locked():
            old_credentials = self._credentials
            old_app_data = self._app_data
            old_salt = self._salt
            old_iterations = self._iterations
            self._reload_state_under_lock()
            for index, entry in enumerate(self._credentials):
                if entry["id"] != entry_id:
                    continue

                updated = dict(entry)
                for field in ("service", "username", "password"):
                    if field in fields and fields[field] is not None:
                        updated[field] = fields[field]

                updated["service"] = updated["service"].strip()
                updated["username"] = updated["username"].strip()
                if not updated["service"]:
                    raise VaultError("El nombre del servicio es obligatorio.")
                if not updated["password"]:
                    raise VaultError("La contraseña es obligatoria.")
                updated["updated_at"] = _now()

                fresh = list(self._credentials)
                fresh[index] = updated
                self._credentials = fresh
                try:
                    self._save()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("core/vault_manager.py:update_entry fallo ignorado: %r", exc)
                    self._credentials = old_credentials
                    self._app_data = old_app_data
                    self._salt = old_salt
                    self._iterations = old_iterations
                    raise
                self._bump_locked()
                return dict(updated)

            raise VaultError("Credencial no encontrada.")

    def delete_entry(self, entry_id: str) -> bool:
        self._require_unlocked()
        with self._locked():
            old_credentials = self._credentials
            old_app_data = self._app_data
            old_salt = self._salt
            old_iterations = self._iterations
            self._reload_state_under_lock()
            for index, entry in enumerate(self._credentials):
                if entry["id"] != entry_id:
                    continue
                fresh = list(self._credentials)
                fresh.pop(index)
                self._credentials = fresh
                try:
                    self._save()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("core/vault_manager.py:delete_entry fallo ignorado: %r", exc)
                    self._credentials = old_credentials
                    self._app_data = old_app_data
                    self._salt = old_salt
                    self._iterations = old_iterations
                    raise
                self._bump_locked()
                return True
            return False

    # ------------------------------------------------------------------
    # Datos privados de aplicación: TMDB (Fase 1)
    # ------------------------------------------------------------------
    # Viven en ``payload["app_data"]["tmdb"]["api_key"]``, separados de
    # ``credentials``. Ningún método CRUD de credenciales los toca; los
    # listados nunca los incluyen. Los mensajes de error jamás contienen
    # el valor. Requieren bóveda desbloqueada.

    TMDB_APP_SECTION = "tmdb"
    TMDB_MAX_KEY_LENGTH = 512

    def _tmdb_section(self) -> dict[str, Any] | None:
        """Sección ``app_data["tmdb"]`` si es un dict, si no ``None``.

        Un ``app_data`` o una sección no-dict se tratan como ausentes
        sin destruirlos: la preservación ocurre en ``_save()``.
        """
        if not isinstance(self._app_data, dict):
            return None
        section = self._app_data.get(self.TMDB_APP_SECTION)
        return section if isinstance(section, dict) else None

    # -- Token de ListenBrainz (scrobbling) -----------------------------
    # Misma maquinaria que TMDB (misma compuerta, misma generación):
    # sección ``app_data["listenbrainz"]``, clave ``token``.
    LB_APP_SECTION = "listenbrainz"
    LB_MAX_TOKEN_LENGTH = 512

    def _lb_section(self) -> dict[str, Any] | None:
        """Sección ``app_data["listenbrainz"]`` si es un dict, si no ``None``."""
        if not isinstance(self._app_data, dict):
            return None
        section = self._app_data.get(self.LB_APP_SECTION)
        return section if isinstance(section, dict) else None

    def has_tmdb_api_key(self) -> bool:
        """True si hay una clave TMDB válida almacenada (requiere desbloqueo)."""
        with self._persist_gate:
            self._require_unlocked()
            section = self._tmdb_section()
            if section is None:
                return False
            return isinstance(section.get("api_key"), str) and bool(section["api_key"])

    def get_tmdb_api_key(self) -> str | None:
        """Devuelve la clave TMDB o ``None`` si no existe (requiere desbloqueo)."""
        with self._persist_gate:
            self._require_unlocked()
            section = self._tmdb_section()
            if section is None:
                return None
            key = section.get("api_key")
            return key if isinstance(key, str) and key else None

    def set_tmdb_api_key(self, key: str) -> None:
        """Guarda la clave TMDB (requiere desbloqueo) preservando el resto.

        Valida tipo/contenido sin incluir el valor en los errores. Las
        claves hermanas de la sección y de ``app_data`` se conservan.
        Si existe una estructura desconocida (``app_data`` o sección
        ``tmdb`` no-dict), se rechaza con error en lugar de
        sobrescribirla: hay que resolverla explícitamente fuera.
        Si el guardado falla, restaura exactamente el estado anterior en
        memoria y propaga la excepción: nunca queda una falsa indicación
        de éxito.
        """
        self._require_unlocked()
        if not isinstance(key, str):
            raise VaultError("La clave TMDB debe ser una cadena de texto.")
        cleaned = key.strip()
        if not cleaned:
            raise VaultError("La clave TMDB no puede estar vacía.")
        if len(cleaned) > self.TMDB_MAX_KEY_LENGTH:
            raise VaultError("La clave TMDB excede la longitud máxima.")
        # Misma validación que TmdbKeyStore._validate (defensa en
        # profundidad: el manager no guarda basura aunque otro
        # llamante salte el store).
        import re as _re

        if not _re.fullmatch(r"[A-Za-z0-9._-]+", cleaned):
            raise VaultError("La clave TMDB contiene caracteres no válidos.")
        if not isinstance(self._app_data, dict):
            raise VaultError(
                "Los datos privados de la bóveda tienen un formato no válido;"
                " no se puede guardar la clave sin descartarlos."
            )
        raw_section = self._app_data.get(self.TMDB_APP_SECTION)
        if raw_section is not None and not isinstance(raw_section, dict):
            raise VaultError(
                "La sección TMDB de la bóveda tiene un formato no válido;"
                " no se puede guardar la clave sin descartarla."
            )
        # Restauración por reasignación: ``_reload_state_under_lock``
        # reemplaza ``self._app_data`` por el objeto fresco de disco, así
        # que ``old_app_data`` sigue apuntando al estado previo exacto y
        # reasignarlo revierte la mutación sin aliasar datos nuevos.
        # Fase 2C (H4): mutación + guardado + bump bajo la misma
        # compuerta, para que ninguna persistencia condicional
        # (``run_if_generation_current``) intercale en medio: o queda
        # totalmente antes, o ve la generación nueva y se rechaza.
        # ``_save()`` solo hace I/O local (disco + backup), nunca red.
        # P2: además bajo ``file_lock`` interproceso con recarga previa,
        # para no pisar lo guardado por otro proceso.
        with self._locked():
            old_app_data = self._app_data
            old_credentials = self._credentials
            old_salt = self._salt
            old_iterations = self._iterations
            self._reload_state_under_lock()
            if not isinstance(self._app_data, dict):
                raise VaultError(
                    "Los datos privados de la bóveda tienen un formato no válido;"
                    " no se puede guardar la clave sin descartarlos."
                )
            raw_section = self._app_data.get(self.TMDB_APP_SECTION)
            if raw_section is not None and not isinstance(raw_section, dict):
                raise VaultError(
                    "La sección TMDB de la bóveda tiene un formato no válido;"
                    " no se puede guardar la clave sin descartarla."
                )
            section: dict[str, Any] = (
                self._app_data.setdefault(self.TMDB_APP_SECTION, {})
            )
            section["api_key"] = cleaned
            section["updated_at"] = _now()
            try:
                self._save()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("core/vault_manager.py:set_tmdb_api_key fallo ignorado: %r", exc)
                self._app_data = old_app_data
                self._credentials = old_credentials
                self._salt = old_salt
                self._iterations = old_iterations
                raise
            self._bump_locked()

    def delete_tmdb_api_key(self) -> bool:
        """Elimina la clave TMDB. Retorna True si existía (requiere desbloqueo).

        Fase 2C (H4): la invalidación vive aquí (bajo la misma compuerta
        que mutación + guardado), siempre en éxito, exista o no clave
        previa. Así ``TmdbKeyStore.delete_key`` ya no necesita bump propio
        y ningún llamante directo puede eludir la invalidación.
        P2: bajo ``file_lock`` interproceso con recarga previa.
        """
        self._require_unlocked()
        with self._locked():
            old_app_data = self._app_data
            old_credentials = self._credentials
            old_salt = self._salt
            old_iterations = self._iterations
            self._reload_state_under_lock()
            section = self._tmdb_section()
            if section is None or not isinstance(section.get("api_key"), str):
                self._bump_locked()
                return False
            existed = bool(section.get("api_key"))
            section.pop("api_key", None)
            section.pop("updated_at", None)
            if not section:
                self._app_data.pop(self.TMDB_APP_SECTION, None)
            try:
                self._save()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("core/vault_manager.py:delete_tmdb_api_key fallo ignorado: %r", exc)
                self._app_data = old_app_data
                self._credentials = old_credentials
                self._salt = old_salt
                self._iterations = old_iterations
                raise
            self._bump_locked()
            return existed

    def has_listenbrainz_token(self) -> bool:
        """True si hay token de ListenBrainz válido (requiere desbloqueo)."""
        with self._persist_gate:
            self._require_unlocked()
            section = self._lb_section()
            if section is None:
                return False
            return isinstance(section.get("token"), str) and bool(section["token"])

    def get_listenbrainz_token(self) -> str | None:
        """Devuelve el token de ListenBrainz o ``None`` (requiere desbloqueo)."""
        with self._persist_gate:
            self._require_unlocked()
            section = self._lb_section()
            if section is None:
                return None
            token = section.get("token")
            return token if isinstance(token, str) and token else None

    def set_listenbrainz_token(self, token: str) -> None:
        """Guarda el token de ListenBrainz (requiere desbloqueo) preservando el resto.

        Mismo contrato que ``set_tmdb_api_key``: valida sin incluir
        el valor en los errores, rechaza estructuras desconocidas sin
        sobrescribirlas y restaura el estado previo si el guardado
        falla.
        """
        self._require_unlocked()
        if not isinstance(token, str):
            raise VaultError("El token de ListenBrainz debe ser una cadena de texto.")
        cleaned = token.strip()
        if not cleaned:
            raise VaultError("El token de ListenBrainz no puede estar vacío.")
        if len(cleaned) > self.LB_MAX_TOKEN_LENGTH:
            raise VaultError("El token de ListenBrainz excede la longitud máxima.")
        import re as _re

        if not _re.fullmatch(r"[A-Za-z0-9._-]+", cleaned):
            raise VaultError("El token de ListenBrainz contiene caracteres no válidos.")
        if not isinstance(self._app_data, dict):
            raise VaultError(
                "Los datos privados de la bóveda tienen un formato no válido;"
                " no se puede guardar el token sin descartarlos."
            )
        raw_section = self._app_data.get(self.LB_APP_SECTION)
        if raw_section is not None and not isinstance(raw_section, dict):
            raise VaultError(
                "La sección ListenBrainz de la bóveda tiene un formato no válido;"
                " no se puede guardar el token sin descartarla."
            )
        with self._locked():
            old_app_data = self._app_data
            old_credentials = self._credentials
            old_salt = self._salt
            old_iterations = self._iterations
            self._reload_state_under_lock()
            if not isinstance(self._app_data, dict):
                raise VaultError(
                    "Los datos privados de la bóveda tienen un formato no válido;"
                    " no se puede guardar el token sin descartarlos."
                )
            raw_section = self._app_data.get(self.LB_APP_SECTION)
            if raw_section is not None and not isinstance(raw_section, dict):
                raise VaultError(
                    "La sección ListenBrainz de la bóveda tiene un formato no válido;"
                    " no se puede guardar el token sin descartarla."
                )
            section: dict[str, Any] = (
                self._app_data.setdefault(self.LB_APP_SECTION, {})
            )
            section["token"] = cleaned
            section["updated_at"] = _now()
            try:
                self._save()
            except Exception as exc:  # noqa: BLE001 - restauración exacta y propagación
                logger.debug("core/vault_manager.py:set_listenbrainz_token fallo ignorado: %r", exc)
                self._app_data = old_app_data
                self._credentials = old_credentials
                self._salt = old_salt
                self._iterations = old_iterations
                raise
            self._bump_locked()

    def delete_listenbrainz_token(self) -> bool:
        """Elimina el token de ListenBrainz. Retorna True si existía.

        Misma invalidación por generación que ``delete_tmdb_api_key``
        (bajo la misma compuerta, siempre en éxito).
        """
        self._require_unlocked()
        with self._locked():
            old_app_data = self._app_data
            old_credentials = self._credentials
            old_salt = self._salt
            old_iterations = self._iterations
            self._reload_state_under_lock()
            section = self._lb_section()
            if section is None or not isinstance(section.get("token"), str):
                self._bump_locked()
                return False
            existed = bool(section.get("token"))
            section.pop("token", None)
            section.pop("updated_at", None)
            if not section:
                self._app_data.pop(self.LB_APP_SECTION, None)
            try:
                self._save()
            except Exception as exc:  # noqa: BLE001 - restauración exacta y propagación
                logger.debug("core/vault_manager.py:delete_listenbrainz_token fallo ignorado: %r", exc)
                self._app_data = old_app_data
                self._credentials = old_credentials
                self._salt = old_salt
                self._iterations = old_iterations
                raise
            self._bump_locked()
            return existed

    def run_if_generation_current(self, generation: int, fn) -> bool:
        """Ejecuta ``fn()`` solo si la bóveda sigue desbloqueada y con la generación dada.

        Fase 2C (H4): comprobación + ejecución atómicas bajo
        ``_persist_gate`` frente a ``lock()``, escrituras TMDB e
        invalidaciones. ``fn`` debe ser rápido y local (memoria/disco);
        nunca red. Devuelve True si se ejecutó, False si se descartó
        (bóveda bloqueada o generación obsoleta). No lanza por descarte
        y jamás expone secretos en errores (``fn`` es responsabilidad
        del llamante).
        """
        with self._persist_gate:
            if self._fernet is None:
                return False
            if generation != self._generation:
                return False
            fn()
            return True
