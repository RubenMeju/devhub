"""Tests del almacenamiento privado TMDB en la bóveda (Fase 1).

Todo ficticio: bóvedas, contraseñas y claves en directorios temporales.
Nunca se toca la bóveda real ni la API key real. Sin red.
"""

from __future__ import annotations

import base64
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.tmdb_key_store import (  # noqa: E402
    TmdbKeyNotFoundError,
    TmdbKeyStore,
)
from core.vault_manager import (  # noqa: E402
    VaultError,
    VaultLockedError,
    VaultManager,
)

FAKE_PASSWORD = "ficticia-maestra-12345-harness"
FAKE_KEY_A = "tmdb-ficticia-aaaa-1111-harness"
FAKE_KEY_B = "tmdb-ficticia-bbbb-2222-harness"


def _make_vault(tmp: Path, password: str = FAKE_PASSWORD) -> VaultManager:
    manager = VaultManager(tmp / "vault.enc")
    manager.create(password)
    return manager


def _raw_payload(manager: VaultManager) -> dict:
    """Payload descifrado del envelope en disco (simula lector antiguo para credentials)."""
    envelope = json.loads(manager.vault_path.read_text(encoding="utf-8"))
    assert manager._fernet is not None
    plaintext = manager._fernet.decrypt(envelope["token"].encode("ascii"))
    return json.loads(plaintext.decode("utf-8"))


def _rewrite_payload(manager: VaultManager, payload: dict) -> None:
    """Reescribe el payload cifrado en disco con la misma clave derivada."""
    assert manager._fernet is not None
    token = manager._fernet.encrypt(
        json.dumps(payload, ensure_ascii=False).encode("utf-8")
    ).decode("ascii")
    envelope = json.loads(manager.vault_path.read_text(encoding="utf-8"))
    envelope["token"] = token
    manager.vault_path.write_text(
        json.dumps(envelope, ensure_ascii=False), encoding="utf-8"
    )


class TmdbKeyStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    # 1. Crear una bóveda sin app_data.
    def test_01_create_has_no_app_data(self) -> None:
        manager = _make_vault(self.root)
        payload = _raw_payload(manager)
        self.assertIn("credentials", payload)
        self.assertNotIn("app_data", payload)

    # 2. Leer una bóveda antigua sin clave TMDB.
    def test_02_old_vault_opens_without_tmdb_key(self) -> None:
        manager = _make_vault(self.root)
        fresh = VaultManager(manager.vault_path)
        fresh.unlock(FAKE_PASSWORD)
        store = TmdbKeyStore(fresh)
        self.assertTrue(store.is_available)
        self.assertFalse(store.has_key())
        with self.assertRaises(TmdbKeyNotFoundError):
            store.get_key()

    # 3+4. Guardar una clave ficticia y recuperarla.
    def test_03_04_roundtrip(self) -> None:
        manager = _make_vault(self.root)
        store = TmdbKeyStore(manager)
        self.assertFalse(store.has_key())
        store.set_key(FAKE_KEY_A)
        self.assertTrue(store.has_key())
        self.assertEqual(store.get_key(), FAKE_KEY_A)

    def test_strip_applied(self) -> None:
        manager = _make_vault(self.root)
        store = TmdbKeyStore(manager)
        store.set_key("  " + FAKE_KEY_A + "\n")
        self.assertEqual(store.get_key(), FAKE_KEY_A)

    # 5. Sustituirla.
    def test_05_replace(self) -> None:
        manager = _make_vault(self.root)
        store = TmdbKeyStore(manager)
        store.set_key(FAKE_KEY_A)
        store.set_key(FAKE_KEY_B)
        self.assertEqual(store.get_key(), FAKE_KEY_B)

    # 6. Eliminarla.
    def test_06_delete(self) -> None:
        manager = _make_vault(self.root)
        store = TmdbKeyStore(manager)
        self.assertFalse(store.delete_key())
        store.set_key(FAKE_KEY_A)
        self.assertTrue(store.delete_key())
        self.assertFalse(store.has_key())
        self.assertFalse(store.delete_key())

    # 7. Distinguir bóveda bloqueada de clave inexistente.
    def test_07_locked_vs_missing(self) -> None:
        manager = _make_vault(self.root)
        store = TmdbKeyStore(manager)
        manager.lock()
        self.assertFalse(store.is_available)
        with self.assertRaises(VaultLockedError):
            store.has_key()
        with self.assertRaises(VaultLockedError):
            store.get_key()
        manager.unlock(FAKE_PASSWORD)
        with self.assertRaises(TmdbKeyNotFoundError):
            store.get_key()

    # 8. Bloquear invalida la clave en memoria.
    def test_08_lock_invalidates(self) -> None:
        manager = _make_vault(self.root)
        store = TmdbKeyStore(manager)
        store.set_key(FAKE_KEY_A)
        stale = store.get_key()
        self.assertEqual(stale, FAKE_KEY_A)
        manager.lock()
        with self.assertRaises(VaultLockedError):
            store.get_key()
        with self.assertRaises(VaultLockedError):
            store.has_key()
        # Tras re-desbloquear, la clave persistida sigue disponible.
        manager.unlock(FAKE_PASSWORD)
        self.assertEqual(store.get_key(), FAKE_KEY_A)

    # 9/10/11. CRUD de credenciales preserva app_data.
    def test_09_10_11_crud_preserves_app_data(self) -> None:
        manager = _make_vault(self.root)
        store = TmdbKeyStore(manager)
        store.set_key(FAKE_KEY_A)
        entry = manager.add_entry("ficticio-svc", "ficticio-user", "ficticia-pass")
        self.assertEqual(store.get_key(), FAKE_KEY_A)
        manager.update_entry(entry["id"], password="ficticia-pass-2")
        self.assertEqual(store.get_key(), FAKE_KEY_A)
        self.assertTrue(manager.delete_entry(entry["id"]))
        self.assertEqual(store.get_key(), FAKE_KEY_A)
        # Y la clave sobrevive a re-apertura desde disco.
        fresh = VaultManager(manager.vault_path)
        fresh.unlock(FAKE_PASSWORD)
        self.assertEqual(TmdbKeyStore(fresh).get_key(), FAKE_KEY_A)

    # 12. Listados normales nunca muestran la clave.
    def test_12_listings_never_show_key(self) -> None:
        manager = _make_vault(self.root)
        store = TmdbKeyStore(manager)
        store.set_key(FAKE_KEY_A)
        manager.add_entry("ficticio-svc", "ficticio-user", "ficticia-pass")
        blob = json.dumps(manager.list_entries(), ensure_ascii=False)
        self.assertNotIn(FAKE_KEY_A, blob)
        entry = manager.get_entry(manager.list_entries()[0]["id"])
        self.assertNotIn(FAKE_KEY_A, json.dumps(entry, ensure_ascii=False))
        self.assertNotIn(FAKE_KEY_A, repr(manager))

    # 13. Errores y logs no contienen la clave ficticia.
    def test_13_errors_never_contain_key(self) -> None:
        manager = _make_vault(self.root)
        store = TmdbKeyStore(manager)
        for bad in ("", "   ", "x" * 513, 12345, None, b"bytes"):
            try:
                store.set_key(bad)  # type: ignore[arg-type]
            except (VaultError, TypeError) as exc:
                self.assertNotIn(FAKE_KEY_A, str(exc))
            else:
                self.fail("set_key aceptó un valor inválido")
        store.set_key(FAKE_KEY_A)
        manager.lock()
        try:
            store.get_key()
        except VaultLockedError as exc:
            self.assertNotIn(FAKE_KEY_A, str(exc))
        else:
            self.fail("get_key no lanzó con bóveda bloqueada")

    # 14. Backup y verificación siguen funcionando con el nuevo campo.
    def test_14_backup_with_app_data(self) -> None:
        from core import vault_backup as backup

        manager = _make_vault(self.root)
        TmdbKeyStore(manager).set_key(FAKE_KEY_A)
        dest = self.root / "backups"
        result = backup.create_backup(
            manager.vault_path, backup_dir=dest, fernet=manager._fernet
        )
        self.assertIn(result.status, ("created", "identical"))
        self.assertIsNotNone(result.path)
        assert result.path is not None
        info = backup.verify_backup(result.path, fernet=manager._fernet)
        self.assertEqual(info.status, "ok")
        # La copia es del envelope cifrado: sin clave en claro.
        raw = result.path.read_bytes()
        self.assertNotIn(FAKE_KEY_A.encode("utf-8"), raw)
        # Y restaura la clave al abrir la copia como bóveda.
        clone = VaultManager(result.path)
        clone.unlock(FAKE_PASSWORD)
        self.assertEqual(TmdbKeyStore(clone).get_key(), FAKE_KEY_A)

    # 15. Concurrencia entre lectura y limpieza de memoria.
    def test_15_concurrent_read_and_clear(self) -> None:
        manager = _make_vault(self.root)
        store = TmdbKeyStore(manager)
        store.set_key(FAKE_KEY_A)
        errors: list[str] = []
        stop = threading.Event()

        def reader() -> None:
            try:
                while not stop.is_set():
                    gen = store.generation
                    try:
                        key = store.get_key()
                    except (VaultLockedError, TmdbKeyNotFoundError):
                        continue
                    if key != FAKE_KEY_A:
                        errors.append("valor inesperado")
                        return
                    # La generación puede haber avanzado: solo comprobar tipo.
                    store.is_fresh(gen)
            except Exception as exc:  # noqa: BLE001 - el test debe reportarlo
                errors.append(f"{type(exc).__name__}")

        threads = [threading.Thread(target=reader) for _ in range(4)]
        for thread in threads:
            thread.start()
        gen_before = store.generation
        for _ in range(50):
            store.clear_memory()
        stop.set()
        for thread in threads:
            thread.join(timeout=10)
        self.assertEqual(errors, [])
        self.assertGreater(store.generation, gen_before)
        # Tras la limpieza, la clave persistida sigue legible (no se borra).
        self.assertEqual(store.get_key(), FAKE_KEY_A)

    # Compatibilidad: lector antiguo (solo credentials) sobre bóveda nueva.
    def test_legacy_reader_ignores_app_data(self) -> None:
        manager = _make_vault(self.root)
        TmdbKeyStore(manager).set_key(FAKE_KEY_A)
        payload = _raw_payload(manager)
        legacy_credentials = payload.get("credentials", [])
        self.assertIsInstance(legacy_credentials, list)

    # app_data inválido: apertura segura, credenciales intactas,
    # valor desconocido preservado verbatim tras escrituras (Fase 1.1-D).
    def test_invalid_app_data_is_safe(self) -> None:
        manager = _make_vault(self.root)
        manager.add_entry("ficticio-svc", "ficticio-user", "ficticia-pass")
        # Corrompe solo app_data en el payload cifrado (firma válida).
        payload = _raw_payload(manager)
        payload["app_data"] = "basura-no-dict"
        _rewrite_payload(manager, payload)
        fresh = VaultManager(manager.vault_path)
        fresh.unlock(FAKE_PASSWORD)
        self.assertEqual(len(fresh.list_entries()), 1)
        self.assertFalse(TmdbKeyStore(fresh).has_key())
        # Operar tras ello no destruye credenciales ni el dato desconocido.
        fresh.add_entry("otro", "u", "p")
        self.assertEqual(len(fresh.list_entries()), 2)
        self.assertEqual(_raw_payload(fresh)["app_data"], "basura-no-dict")
        # Intentar guardar clave rechaza sin destruir (error claro y seguro).
        with self.assertRaises(VaultError):
            TmdbKeyStore(fresh).set_key(FAKE_KEY_A)
        self.assertEqual(_raw_payload(fresh)["app_data"], "basura-no-dict")
        self.assertFalse(TmdbKeyStore(fresh).has_key())

    # A. Rollback real: fallo de _save() en set restaura memoria exacta.
    def test_rollback_set_on_save_failure(self) -> None:
        manager = _make_vault(self.root)
        store = TmdbKeyStore(manager)
        store.set_key(FAKE_KEY_A)
        before = json.loads(json.dumps(manager._app_data))
        with mock.patch.object(
            manager, "_save", side_effect=OSError("disco ficticio lleno")
        ):
            with self.assertRaises(OSError):
                store.set_key(FAKE_KEY_B)
        self.assertEqual(manager._app_data, before)
        self.assertEqual(manager.get_tmdb_api_key(), FAKE_KEY_A)
        self.assertEqual(store.get_key(), FAKE_KEY_A)

    # A. Rollback real: fallo de _save() en delete restaura memoria exacta.
    def test_rollback_delete_on_save_failure(self) -> None:
        manager = _make_vault(self.root)
        store = TmdbKeyStore(manager)
        store.set_key(FAKE_KEY_A)
        before = json.loads(json.dumps(manager._app_data))
        with mock.patch.object(
            manager, "_save", side_effect=OSError("permiso ficticio denegado")
        ):
            with self.assertRaises(OSError):
                store.delete_key()
        self.assertEqual(manager._app_data, before)
        self.assertEqual(store.get_key(), FAKE_KEY_A)

    # B. lock() invalida generaciones entregadas (mismo store).
    def test_lock_invalidates_generations(self) -> None:
        manager = _make_vault(self.root)
        store = TmdbKeyStore(manager)
        store.set_key(FAKE_KEY_A)
        gen = store.generation
        self.assertTrue(store.is_fresh(gen))
        manager.lock()
        self.assertFalse(store.is_fresh(gen))
        # Desbloquear no revalida la generación antigua (solo crece).
        manager.unlock(FAKE_PASSWORD)
        self.assertFalse(store.is_fresh(gen))
        fresh_gen = store.generation
        self.assertTrue(store.is_fresh(fresh_gen))
        self.assertEqual(store.get_key(), FAKE_KEY_A)

    # B. Dos stores sobre la misma bóveda comparten invalidación.
    def test_two_stores_share_invalidation(self) -> None:
        manager = _make_vault(self.root)
        store_a = TmdbKeyStore(manager)
        store_b = TmdbKeyStore(manager)
        store_a.set_key(FAKE_KEY_A)
        gen_b = store_b.generation
        self.assertEqual(store_b.get_key(), FAKE_KEY_A)
        store_a.clear_memory()
        self.assertFalse(store_b.is_fresh(gen_b))
        gen_b2 = store_b.generation
        manager.lock()
        self.assertFalse(store_b.is_fresh(gen_b2))
        self.assertFalse(store_a.is_fresh(gen_b2))

    # B. Sustitución y eliminación invalidan generaciones previas.
    def test_mutation_bumps_generation(self) -> None:
        manager = _make_vault(self.root)
        store = TmdbKeyStore(manager)
        store.set_key(FAKE_KEY_A)
        gen = store.generation
        store.set_key(FAKE_KEY_B)
        self.assertFalse(store.is_fresh(gen))
        self.assertEqual(store.get_key(), FAKE_KEY_B)
        gen2 = store.generation
        store.delete_key()
        self.assertFalse(store.is_fresh(gen2))

    # C. Escritura antigua: replica el _save() previo (solo credentials).
    def test_legacy_write_drops_app_data(self) -> None:
        """Documenta la incompatibilidad de escritura con versiones antiguas.

        Una versión anterior abre la bóveda y lee credenciales, pero su
        guardado reescribe el payload sin ``app_data``: la clave TMDB se
        pierde y las credenciales permanecen. De ahí la advertencia de
        no-downgrade en ``VaultManager``.
        """
        manager = _make_vault(self.root)
        TmdbKeyStore(manager).set_key(FAKE_KEY_A)
        manager.add_entry("ficticio-svc", "ficticio-user", "ficticia-pass")
        # Réplica exacta del _save() anterior a app_data.
        legacy_payload = {
            "version": 1,
            "credentials": _raw_payload(manager)["credentials"],
        }
        _rewrite_payload(manager, legacy_payload)
        fresh = VaultManager(manager.vault_path)
        fresh.unlock(FAKE_PASSWORD)
        self.assertEqual(len(fresh.list_entries()), 1)
        self.assertFalse(TmdbKeyStore(fresh).has_key())
        with self.assertRaises(TmdbKeyNotFoundError):
            TmdbKeyStore(fresh).get_key()

    # D. app_data.tmdb no-dict: ausente, rechazo explícito, preservación.
    def test_malformed_tmdb_section(self) -> None:
        manager = _make_vault(self.root)
        payload = _raw_payload(manager)
        payload["app_data"] = {"tmdb": "no-dict", "other": {"x": 1}}
        _rewrite_payload(manager, payload)
        fresh = VaultManager(manager.vault_path)
        fresh.unlock(FAKE_PASSWORD)
        store = TmdbKeyStore(fresh)
        self.assertFalse(store.has_key())
        with self.assertRaises(TmdbKeyNotFoundError):
            store.get_key()
        self.assertFalse(fresh.delete_tmdb_api_key())
        with self.assertRaises(VaultError):
            store.set_key(FAKE_KEY_A)
        # CRUD y escrituras fallidas no destruyen lo desconocido.
        fresh.add_entry("ficticio-svc", "ficticio-user", "ficticia-pass")
        reopened = _raw_payload(fresh)
        self.assertEqual(
            reopened["app_data"], {"tmdb": "no-dict", "other": {"x": 1}}
        )

    # D. api_key de tipo inesperado: ausente, recuperación explícita.
    def test_unexpected_api_key_type(self) -> None:
        manager = _make_vault(self.root)
        payload = _raw_payload(manager)
        payload["app_data"] = {"tmdb": {"api_key": 12345, "note": "s"}}
        _rewrite_payload(manager, payload)
        fresh = VaultManager(manager.vault_path)
        fresh.unlock(FAKE_PASSWORD)
        store = TmdbKeyStore(fresh)
        self.assertFalse(store.has_key())
        self.assertIsNone(fresh.get_tmdb_api_key())
        with self.assertRaises(TmdbKeyNotFoundError):
            store.get_key()
        # Borrar con tipo inesperado no toca la sección (conservador).
        self.assertFalse(fresh.delete_tmdb_api_key())
        self.assertEqual(
            _raw_payload(fresh)["app_data"],
            {"tmdb": {"api_key": 12345, "note": "s"}},
        )
        # Fijar una clave válida es la recuperación explícita: conserva
        # las claves hermanas de la sección conocida.
        store.set_key(FAKE_KEY_A)
        self.assertEqual(store.get_key(), FAKE_KEY_A)
        self.assertEqual(
            _raw_payload(fresh)["app_data"]["tmdb"]["note"], "s"
        )

    # Payload antiguo cifrado a mano (sin app_data) se abre.
    def test_handcrafted_old_envelope(self) -> None:
        from core.vault_manager import KDF_ITERATIONS
        import secrets as _secrets

        vault_path = self.root / "vault.enc"
        salt = _secrets.token_bytes(16)
        fernet = VaultManager._build_fernet(FAKE_PASSWORD, salt, KDF_ITERATIONS)
        payload = {"version": 1, "credentials": []}
        envelope = {
            "version": 1,
            "kdf": "pbkdf2-hmac-sha256",
            "iterations": KDF_ITERATIONS,
            "salt": base64.b64encode(salt).decode("ascii"),
            "token": fernet.encrypt(
                json.dumps(payload, ensure_ascii=False).encode("utf-8")
            ).decode("ascii"),
        }
        vault_path.write_text(json.dumps(envelope, ensure_ascii=False), encoding="utf-8")
        manager = VaultManager(vault_path)
        manager.unlock(FAKE_PASSWORD)
        self.assertFalse(TmdbKeyStore(manager).has_key())


if __name__ == "__main__":
    unittest.main()
