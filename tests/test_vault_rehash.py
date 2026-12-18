"""Rehash oportunista al desbloquear bóvedas con KDF antiguo.

Una bóveda creada con pocas iteraciones PBKDF2 debe reforzarse sola
al primer unlock correcto (sal nueva + KDF_ITERATIONS actuales) sin
perder credenciales ni romper la contraseña incorrecta. Todo ficticio
en directorios temporales.
"""

from __future__ import annotations

import base64
import json
import os
import secrets
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PASSWORD = "ficticia-rehash-12345678"
OLD_ITERATIONS = 10_000


def _write_old_vault(path: Path) -> None:
    from core.vault_manager import SALT_BYTES, VAULT_VERSION, VaultManager

    salt = secrets.token_bytes(SALT_BYTES)
    fernet = VaultManager._build_fernet(PASSWORD, salt, OLD_ITERATIONS)
    payload = {
        "version": VAULT_VERSION,
        "credentials": [
            {
                "id": "uno",
                "service": "Ejemplo",
                "username": "user",
                "password": "secreto",
            }
        ],
    }
    token = fernet.encrypt(
        json.dumps(payload).encode("utf-8")
    ).decode("ascii")
    envelope = {
        "version": VAULT_VERSION,
        "kdf": "pbkdf2-hmac-sha256",
        "iterations": OLD_ITERATIONS,
        "salt": base64.b64encode(salt).decode("ascii"),
        "token": token,
    }
    path.write_text(json.dumps(envelope), encoding="utf-8")


def _envelope_iterations(path: Path) -> int:
    return int(json.loads(path.read_text(encoding="utf-8"))["iterations"])


class VaultRehashTests(unittest.TestCase):
    def test_unlock_rehashes_old_iterations(self) -> None:
        from core.vault_manager import KDF_ITERATIONS, VaultManager

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "vault.enc"
            _write_old_vault(path)
            self.assertEqual(_envelope_iterations(path), OLD_ITERATIONS)

            manager = VaultManager(str(path))
            manager.unlock(PASSWORD)

            self.assertTrue(manager.is_unlocked)
            self.assertEqual(
                _envelope_iterations(path), KDF_ITERATIONS
            )
            names = [c.get("service") for c in manager.list_entries()]
            self.assertIn("Ejemplo", names)
            manager.lock()

            # Segundo unlock con los parámetros nuevos sigue funcionando.
            manager2 = VaultManager(str(path))
            manager2.unlock(PASSWORD)
            self.assertTrue(manager2.is_unlocked)

    def test_wrong_password_still_rejected_after_rehash(self) -> None:
        from core.vault_manager import VaultManager, WrongMasterPasswordError

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "vault.enc"
            _write_old_vault(path)
            VaultManager(str(path)).unlock(PASSWORD)
            with self.assertRaises(WrongMasterPasswordError):
                VaultManager(str(path)).unlock("incorrecta-12345678")


if __name__ == "__main__":
    unittest.main()
