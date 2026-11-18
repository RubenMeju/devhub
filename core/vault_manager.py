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

import base64
import json
import os
import secrets
import string
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

from core.config import VAULT_FILE
from core.platform_utils import is_windows as _is_windows

KDF_ITERATIONS = 390_000
MIN_ITERATIONS = 10_000
MAX_ITERATIONS = 2_000_000
SALT_BYTES = 16
MIN_MASTER_PASSWORD_LENGTH = 8
VAULT_VERSION = 1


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


class VaultManager:
    """Read/write access to the encrypted credential vault."""

    def __init__(self, vault_path: Path | str | None = None):
        self.vault_path = Path(vault_path) if vault_path is not None else VAULT_FILE
        self._fernet: Fernet | None = None
        self._credentials: list[dict[str, str]] = []
        self._salt: bytes | None = None
        self._iterations = KDF_ITERATIONS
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
        except Exception:
            return
        try:
            try:
                config = load_config()
            except Exception:
                config = None
            enabled, count = _backup.get_backup_settings(config)
            result = _backup.create_backup(
                self.vault_path, count=count, enabled=enabled,
                fernet=self._fernet,
            )
            self._last_backup = result
        except Exception as exc:  # defensa en profundidad: jamás al CRUD
            try:
                from core.vault_backup import BackupResult as _BR

                self._last_backup = _BR(
                    status="failed", reason="hook",
                    detail=f"error interno del backup: {type(exc).__name__}"[:300],
                )
            except Exception:
                pass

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
        """Drop the derived key and all plaintext data from memory."""
        self._fernet = None
        self._credentials = []
        self._salt = None
        self._iterations = KDF_ITERATIONS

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
    # ------------------------------------------------------------------
    def _read_envelope(self) -> tuple[bytes, int, bytes]:
        try:
            text = self.vault_path.read_text(encoding="utf-8")
        except OSError as exc:
            raise VaultCorruptedError(f"No se pudo leer la bóveda: {exc}") from exc

        try:
            envelope = json.loads(text)
        except json.JSONDecodeError as exc:
            raise VaultCorruptedError("El archivo de la bóveda no es válido.") from exc

        if not isinstance(envelope, dict):
            raise VaultCorruptedError("El archivo de la bóveda no es válido.")

        salt_b64 = envelope.get("salt")
        token = envelope.get("token")
        if not isinstance(salt_b64, str) or not isinstance(token, str) or not token:
            raise VaultCorruptedError("Faltan datos de cifrado en la bóveda.")

        try:
            salt = base64.b64decode(salt_b64, validate=True)
        except (ValueError, TypeError) as exc:
            raise VaultCorruptedError("La sal de la bóveda no es válida.") from exc

        try:
            iterations = int(envelope.get("iterations", KDF_ITERATIONS))
        except (TypeError, ValueError) as exc:
            raise VaultCorruptedError("El coste KDF de la bóveda no es válido.") from exc

        if len(salt) < SALT_BYTES or not (MIN_ITERATIONS <= iterations <= MAX_ITERATIONS):
            raise VaultCorruptedError("Los parámetros de cifrado de la bóveda no son válidos.")

        try:
            token_bytes = token.encode("ascii")
        except UnicodeEncodeError as exc:
            raise VaultCorruptedError("El token de la bóveda no es válido.") from exc

        return salt, iterations, token_bytes

    def _save(self) -> None:
        self._require_unlocked()
        assert self._fernet is not None and self._salt is not None

        payload = json.dumps(
            {"version": VAULT_VERSION, "credentials": self._credentials},
            ensure_ascii=False,
        ).encode("utf-8")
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
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(envelope, handle, ensure_ascii=False)
                handle.flush()
                os.fsync(handle.fileno())
            try:
                if not _is_windows():
                    os.chmod(temp_path, 0o600)
            except OSError:
                pass
            os.replace(temp_path, self.vault_path)
        except OSError as exc:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)
            raise VaultError(f"No se pudo guardar la bóveda: {exc}") from exc

        # Protección post-escritura: chmod (Linux) o ACL NTFS (Windows).
        # Nunca se afirma protección si secure_vault_file() falla.
        try:
            from core.platform_utils import secure_vault_file

            protected, message = secure_vault_file(self.vault_path)
        except Exception as exc:  # defensa: el guardado YA fue correcto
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
        """Create a new empty vault protected by ``master_password``."""
        if self.exists:
            raise VaultError("Ya existe una bóveda. Desbloquéala para continuar.")
        self._validate_master_password(master_password)

        salt = secrets.token_bytes(SALT_BYTES)
        iterations = KDF_ITERATIONS
        self._fernet = self._build_fernet(master_password, salt, iterations)
        self._salt = salt
        self._iterations = iterations
        self._credentials = []

        try:
            self._save()
        except Exception:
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
        except Exception as exc:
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

        self._fernet = fernet
        self._salt = salt
        self._iterations = iterations
        self._credentials = credentials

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
        """Return a sorted copy of the decrypted credentials."""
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
        self._credentials.append(entry)
        try:
            self._save()
        except Exception:
            self._credentials.remove(entry)
            raise
        return dict(entry)

    def update_entry(self, entry_id: str, **fields: str) -> dict[str, str]:
        self._require_unlocked()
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

            self._credentials[index] = updated
            try:
                self._save()
            except Exception:
                self._credentials[index] = entry
                raise
            return dict(updated)

        raise VaultError("Credencial no encontrada.")

    def delete_entry(self, entry_id: str) -> bool:
        self._require_unlocked()
        for index, entry in enumerate(self._credentials):
            if entry["id"] != entry_id:
                continue
            self._credentials.pop(index)
            try:
                self._save()
            except Exception:
                self._credentials.insert(index, entry)
                raise
            return True
        return False
