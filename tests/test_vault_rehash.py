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
import threading
import unittest
from pathlib import Path
from unittest import mock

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

    def test_failed_rehash_save_keeps_unlocked_with_old_params(self) -> None:
        """Best-effort: si el guardado del rehash falla, unlock no
        depende de el: sigue desbloqueado con los parametros viejos
        y el siguiente unlock reintenta el refuerzo."""
        from core.vault_manager import VaultError, VaultManager

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "vault.enc"
            _write_old_vault(path)
            manager = VaultManager(str(path))
            with mock.patch.object(
                manager, "_save", side_effect=VaultError("boom")
            ):
                manager.unlock(PASSWORD)
            self.assertTrue(manager.is_unlocked)
            self.assertEqual(_envelope_iterations(path), OLD_ITERATIONS)
            names = [c.get("service") for c in manager.list_entries()]
            self.assertIn("Ejemplo", names)

    def test_concurrent_mutation_during_rehash_not_silently_lost(
        self,
    ) -> None:
        """Fase 3: una mutacion de otra instancia lanzada DURANTE el
        guardado del rehash debe esperar al lock interproceso y, al
        despertar sobre un sobre con parametros nuevos que su sesion
        (vieja) no puede descifrar, fallar EXPLICITAMENTE. Antes de
        la Fase 3 esa mutacion \"tenia exito\" y el guardado del
        rehash la revertia en silencio (actualizacion perdida)."""
        from core import vault_manager as vm_module
        from core.vault_manager import (
            KDF_ITERATIONS,
            VaultError,
            VaultManager,
        )

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "vault.enc"
            _write_old_vault(path)

            # Otra instancia con snapshot de parametros viejos: su
            # unlock no rehasha (objetivo parcheado a OLD), asi que
            # conserva un fernet de la generacion anterior.
            other = VaultManager(str(path))
            with mock.patch.object(
                vm_module, "KDF_ITERATIONS", OLD_ITERATIONS
            ):
                other.unlock(PASSWORD)
            self.assertTrue(other.is_unlocked)

            resultado: dict = {}

            def attempt_other() -> None:
                try:
                    other.add_entry("Concurrente", "u2", "pw2-secreta")
                    resultado["ok"] = True
                except Exception as exc:  # noqa: BLE001 - se aserta abajo
                    resultado["error"] = exc

            manager = VaultManager(str(path))
            original_save = manager._save

            def save_wrap() -> None:
                hilo = threading.Thread(
                    target=attempt_other, daemon=True
                )
                hilo.start()
                resultado["hilo"] = hilo
                hilo.join(timeout=2.0)
                resultado["alive_during"] = hilo.is_alive()
                return original_save()

            manager._save = save_wrap  # type: ignore[method-assign]
            manager.unlock(PASSWORD)
            hilo = resultado["hilo"]
            hilo.join(timeout=10.0)

            self.assertTrue(manager.is_unlocked)
            self.assertEqual(_envelope_iterations(path), KDF_ITERATIONS)
            self.assertTrue(
                resultado.get("alive_during"),
                "la mutacion concurrente no espero al lock del rehash",
            )
            self.assertFalse(hilo.is_alive())
            self.assertNotIn("ok", resultado)
            self.assertIsInstance(resultado.get("error"), VaultError)

            # Disco = estado previo al rehash; B fue avisado, nada
            # se perdio en silencio.
            fresh = VaultManager(str(path))
            fresh.unlock(PASSWORD)
            services = [c.get("service") for c in fresh.list_entries()]
            self.assertEqual(services, ["Ejemplo"])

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
