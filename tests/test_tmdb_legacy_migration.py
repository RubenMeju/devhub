"""Tests del servicio aislado de migración TMDB (Fase 2E.2).

Todo ficticio: bóvedas, contraseñas y claves en directorios temporales.
Nunca se toca la bóveda real, la configuración real ni la red. Las claves
de prueba solo se comparan en memoria dentro del servicio; ningún
resultado, mensaje o excepción debe contenerlas.
"""

from __future__ import annotations

import json
import os
import stat
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.tmdb_key_store import TmdbKeyNotFoundError, TmdbKeyStore  # noqa: E402
from core.tmdb_legacy_migration import (  # noqa: E402
    BackupError,
    ConcurrentChangeError,
    ConfigWriteError,
    DetectionStatus,
    FsyncError,
    MalformedConfigError,
    MigrationStatus,
    SymlinkRefusedError,
    _atomic_rewrite_without_legacy,
    _cleanup_origin,
    _protect_file,
    _process_lock_for,
    create_config_backup,
    detect_legacy_key,
    migrate_legacy_key,
)
from core.vault_manager import VaultError, VaultManager  # noqa: E402

FAKE_PASSWORD = "ficticia-maestra-2e2-harness-12345"
FAKE_KEY = "tmdb-ficticia-2e2-aaaa-harness"
FAKE_KEY_OTHER = "tmdb-ficticia-2e2-bbbb-harness"


def _write_config(path: Path, data: dict) -> bytes:
    raw = (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    path.write_bytes(raw)
    return raw


def _legacy_config(key: str = FAKE_KEY, **extra_media) -> dict:
    media = {
        "movies_folder": "/tmp/ficticio/pelis",
        "series_folder": "/tmp/ficticio/series",
        "scan_on_startup": True,
        "history_limit": 200,
        "tmdb_api_key": key,
        "download_posters": True,
    }
    media.update(extra_media)
    return {
        "vault_backup": {"enabled": True, "count": 5},
        "media": media,
        "desconocido_nivel0": {"anidado": [1, 2, 3]},
    }


def _make_store(root: Path, password: str = FAKE_PASSWORD):
    vault = VaultManager(root / "vault.enc")
    vault.create(password)
    return vault, TmdbKeyStore(vault)


class LegacyMigrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.config = self.root / "config.json"
        # Aislar el hook de backup automático de la bóveda: aunque solo
        # lee configuración, nunca debe rozar la configuración real.
        self._cfg_patch = mock.patch(
            "core.config.CONFIG_FILE", self.root / "config-aislada.json"
        )
        self._cfg_patch.start()

    def tearDown(self) -> None:
        self._cfg_patch.stop()
        self.tmp.cleanup()

    def _backups(self) -> list[Path]:
        return sorted(self.root.glob("config.json.pre-migration-*.bak"))

    # 1. Detectar clave antigua válida.
    def test_01_detect_valid_key(self) -> None:
        _write_config(self.config, _legacy_config())
        detection = detect_legacy_key(self.config)
        self.assertEqual(detection.status, DetectionStatus.FOUND)
        self.assertTrue(detection.found)
        self.assertNotIn(FAKE_KEY, detection.reason)

    # 2. Detectar clave ausente.
    def test_02_detect_missing_key(self) -> None:
        _write_config(self.config, {"media": {"movies_folder": "x"}})
        self.assertEqual(detect_legacy_key(self.config).status, DetectionStatus.NOT_FOUND)
        _write_config(self.config, {"otro": 1})
        self.assertEqual(detect_legacy_key(self.config).status, DetectionStatus.NOT_FOUND)
        missing = self.root / "no-existe.json"
        detection = detect_legacy_key(missing)
        self.assertEqual(detection.status, DetectionStatus.NOT_FOUND)
        self.assertFalse(detection.found)

    # 3. Detectar clave vacía (ausencia, no error).
    def test_03_detect_empty_key(self) -> None:
        for empty in ("", "   ", "\t\n "):
            _write_config(self.config, _legacy_config(key=empty))
            detection = detect_legacy_key(self.config)
            self.assertEqual(detection.status, DetectionStatus.NOT_FOUND, repr(empty))
            self.assertFalse(detection.found)

    # 4. Rechazar tipos incorrectos.
    def test_04_reject_wrong_types(self) -> None:
        for bad in (123, 4.5, True, False, ["x"], {"k": "v"}):
            _write_config(self.config, _legacy_config(key=bad))  # type: ignore[arg-type]
            detection = detect_legacy_key(self.config)
            self.assertEqual(detection.status, DetectionStatus.MALFORMED, repr(bad))

    # 5. Rechazar JSON corrupto.
    def test_05_reject_corrupt_json(self) -> None:
        self.config.write_bytes(b"{no es json,,,")
        detection = detect_legacy_key(self.config)
        self.assertEqual(detection.status, DetectionStatus.MALFORMED)
        self.assertFalse(detection.found)

    # 6. Rechazar estructura `media` malformada (y clave demasiado larga).
    def test_06_reject_malformed_media(self) -> None:
        for bad_media in (["x"], "texto", 42, None):
            _write_config(self.config, {"media": bad_media})
            detection = detect_legacy_key(self.config)
            self.assertEqual(detection.status, DetectionStatus.MALFORMED, repr(bad_media))
        _write_config(self.config, ["lista", "raiz"])
        self.assertEqual(
            detect_legacy_key(self.config).status, DetectionStatus.MALFORMED
        )
        _write_config(self.config, _legacy_config(key="k" * 513))
        self.assertEqual(
            detect_legacy_key(self.config).status, DetectionStatus.MALFORMED
        )

    # 7. Crear y verificar backup.
    def test_07_create_and_verify_backup(self) -> None:
        original = _write_config(self.config, _legacy_config())
        backup = create_config_backup(self.config)
        self.assertTrue(backup.is_file())
        self.assertEqual(backup.read_bytes(), original)
        parsed = json.loads(backup.read_text(encoding="utf-8"))
        self.assertEqual(parsed["media"]["tmdb_api_key"], FAKE_KEY)
        # No sobrescribe: segundo backup coexiste con nombre distinto.
        second = create_config_backup(self.config)
        self.assertNotEqual(backup, second)
        self.assertTrue(second.is_file())

    # 8. Backup con permisos privados en Linux.
    def test_08_backup_private_permissions_linux(self) -> None:
        _write_config(self.config, _legacy_config())
        dir_before = stat.S_IMODE(self.root.stat().st_mode)
        backup = create_config_backup(self.config)
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(backup.stat().st_mode), 0o600)
        # El directorio ajeno no se modifica.
        self.assertEqual(stat.S_IMODE(self.root.stat().st_mode), dir_before)
        self.assertNotIn(FAKE_KEY, backup.name)

    # 9. Fallo de creación del backup (sin tocar bóveda ni original).
    def test_09_backup_creation_failure(self) -> None:
        original = _write_config(self.config, _legacy_config())
        vault, store = _make_store(self.root)
        real_open = os.open

        def failing_open(path, *args, **kwargs):
            if "pre-migration" in str(path):
                raise OSError("fallo ficticio de disco")
            return real_open(path, *args, **kwargs)

        with mock.patch.object(os, "open", side_effect=failing_open):
            result = migrate_legacy_key(vault, store, self.config)
        self.assertEqual(result.status, MigrationStatus.BACKUP_ERROR)
        self.assertFalse(store.has_key())
        self.assertEqual(self.config.read_bytes(), original)
        self.assertEqual(self._backups(), [])
        self.assertNotIn(FAKE_KEY, result.message)

    # 10. Fallo de verificación del backup (se descarta la copia).
    def test_10_backup_verification_failure(self) -> None:
        original = _write_config(self.config, _legacy_config())
        vault, store = _make_store(self.root)
        with mock.patch(
            "core.tmdb_legacy_migration._is_valid_backup", return_value=False
        ):
            with self.assertRaises(BackupError):
                create_config_backup(self.config)
        self.assertEqual(self._backups(), [])
        with mock.patch(
            "core.tmdb_legacy_migration._is_valid_backup", return_value=False
        ):
            result = migrate_legacy_key(vault, store, self.config)
        self.assertEqual(result.status, MigrationStatus.BACKUP_ERROR)
        self.assertFalse(store.has_key())
        self.assertEqual(self.config.read_bytes(), original)

    # 11. Bóveda bloqueada.
    def test_11_vault_locked(self) -> None:
        original = _write_config(self.config, _legacy_config())
        vault, store = _make_store(self.root)
        vault.lock()
        result = migrate_legacy_key(vault, store, self.config)
        self.assertEqual(result.status, MigrationStatus.VAULT_LOCKED)
        self.assertEqual(self.config.read_bytes(), original)
        self.assertEqual(self._backups(), [])

    # 12. Bóveda sin clave: migración completa (caso base feliz).
    def test_12_migrate_without_vault_key(self) -> None:
        _write_config(self.config, _legacy_config())
        vault, store = _make_store(self.root)
        result = migrate_legacy_key(vault, store, self.config)
        self.assertEqual(result.status, MigrationStatus.COMPLETED)
        self.assertFalse(result.resumed)
        self.assertIsNotNone(result.backup_path)
        self.assertTrue(store.has_key())
        final = json.loads(self.config.read_text(encoding="utf-8"))
        self.assertNotIn("tmdb_api_key", final["media"])
        self.assertNotIn(FAKE_KEY, result.message)

    # 13. Bóveda con clave previa diferente: no sobrescribir.
    def test_13_vault_with_different_key(self) -> None:
        original = _write_config(self.config, _legacy_config())
        vault, store = _make_store(self.root)
        store.set_key(FAKE_KEY_OTHER)
        result = migrate_legacy_key(vault, store, self.config)
        self.assertEqual(result.status, MigrationStatus.ALREADY_IN_VAULT)
        self.assertEqual(store.get_key(), FAKE_KEY_OTHER)
        self.assertEqual(self.config.read_bytes(), original)
        self.assertEqual(self._backups(), [])

    # 14. Bóveda con la misma clave: recuperación idempotente.
    def test_14_same_key_idempotent_recovery(self) -> None:
        _write_config(self.config, _legacy_config())
        vault, store = _make_store(self.root)
        store.set_key(FAKE_KEY)
        generation_before = store.generation
        # Sin backup previo: el servicio crea uno válido y limpia el origen.
        result = migrate_legacy_key(vault, store, self.config)
        self.assertEqual(result.status, MigrationStatus.COMPLETED)
        self.assertTrue(result.resumed)
        self.assertEqual(store.generation, generation_before)
        self.assertEqual(store.get_key(), FAKE_KEY)
        final = json.loads(self.config.read_text(encoding="utf-8"))
        self.assertNotIn("tmdb_api_key", final["media"])
        # Con backup previo válido: lo reutiliza sin reescribir la bóveda.
        _write_config(self.config, _legacy_config())
        existing = create_config_backup(self.config)
        generation_before = store.generation
        result = migrate_legacy_key(vault, store, self.config)
        self.assertEqual(result.status, MigrationStatus.COMPLETED)
        self.assertTrue(result.resumed)
        self.assertEqual(result.backup_path, existing)
        self.assertEqual(store.generation, generation_before)

    # 15. Error de set_key(): el original no se modifica.
    def test_15_set_key_failure_keeps_origin(self) -> None:
        original = _write_config(self.config, _legacy_config())
        mtime_before = self.config.stat().st_mtime_ns
        vault, store = _make_store(self.root)
        with mock.patch.object(
            store, "set_key", side_effect=VaultError("fallo ficticio")
        ):
            result = migrate_legacy_key(vault, store, self.config)
        self.assertEqual(result.status, MigrationStatus.VAULT_WRITE_ERROR)
        self.assertFalse(store.has_key())
        self.assertEqual(self.config.read_bytes(), original)
        self.assertEqual(self.config.stat().st_mtime_ns, mtime_before)
        self.assertEqual(len(self._backups()), 1)

    # 16. Error de verificación del destino: se conservan ambas fuentes.
    def test_16_destination_verification_failure(self) -> None:
        original = _write_config(self.config, _legacy_config())
        vault, store = _make_store(self.root)
        real_has_key = store.has_key
        calls = {"n": 0}

        def flaky_has_key():
            calls["n"] += 1
            if calls["n"] == 1:
                return real_has_key()
            return False

        with mock.patch.object(store, "has_key", side_effect=flaky_has_key):
            result = migrate_legacy_key(vault, store, self.config)
        self.assertEqual(result.status, MigrationStatus.VERIFY_ERROR)
        # La bóveda ya guardó (set_key real); el origen intacto: duplicado seguro.
        self.assertTrue(real_has_key())
        self.assertEqual(self.config.read_bytes(), original)

    # 17. Configuración modificada concurrentemente: abortar, conservar ambas.
    def test_17_concurrent_config_change(self) -> None:
        _write_config(self.config, _legacy_config())
        vault, store = _make_store(self.root)
        real_set_key = store.set_key

        def intruder_set_key(key: str) -> None:
            data = json.loads(self.config.read_text(encoding="utf-8"))
            data["media"]["movies_folder"] = "/tmp/ficticio/intruso"
            _write_config(self.config, data)
            real_set_key(key)

        with mock.patch.object(store, "set_key", side_effect=intruder_set_key):
            result = migrate_legacy_key(vault, store, self.config)
        self.assertEqual(result.status, MigrationStatus.CONCURRENCY_CONFLICT)
        self.assertTrue(store.has_key())
        final = json.loads(self.config.read_text(encoding="utf-8"))
        self.assertEqual(final["media"]["tmdb_api_key"], FAKE_KEY)

    # 18. Error al escribir la configuración: no revertir la bóveda.
    def test_18_config_write_failure(self) -> None:
        _write_config(self.config, _legacy_config())
        vault, store = _make_store(self.root)
        real_replace = os.replace

        def failing_replace(src, dst, *args, **kwargs):
            if str(dst).endswith("config.json"):
                raise OSError("fallo ficticio")
            return real_replace(src, dst, *args, **kwargs)

        with mock.patch.object(os, "replace", side_effect=failing_replace):
            result = migrate_legacy_key(vault, store, self.config)
        self.assertEqual(result.status, MigrationStatus.CONFIG_WRITE_ERROR)
        self.assertTrue(store.has_key())
        self.assertEqual(store.get_key(), FAKE_KEY)
        final = json.loads(self.config.read_text(encoding="utf-8"))
        self.assertEqual(final["media"]["tmdb_api_key"], FAKE_KEY)

    # 19. Recuperación tras interrupción entre los pasos críticos.
    def test_19_crash_recovery_between_steps(self) -> None:
        # (a) Interrupción tras guardar en bóveda: misma clave + origen presente.
        _write_config(self.config, _legacy_config())
        vault, store = _make_store(self.root)
        store.set_key(FAKE_KEY)  # "crash" simulado: sin limpieza posterior
        backup = create_config_backup(self.config)  # backup previo al crash
        result = migrate_legacy_key(vault, store, self.config)
        self.assertEqual(result.status, MigrationStatus.COMPLETED)
        self.assertIn(backup, [result.backup_path])
        final = json.loads(self.config.read_text(encoding="utf-8"))
        self.assertNotIn("tmdb_api_key", final["media"])
        # (b) Interrupción tras el backup: bóveda vacía + origen presente.
        other = self.root / "otro"
        other.mkdir()
        other_config = other / "config.json"
        _write_config(other_config, _legacy_config())
        vault2 = VaultManager(other / "vault.enc")
        vault2.create(FAKE_PASSWORD)
        store2 = TmdbKeyStore(vault2)
        stale_backup = create_config_backup(other_config)  # backup "huérfano"
        result = migrate_legacy_key(vault2, store2, other_config)
        self.assertEqual(result.status, MigrationStatus.COMPLETED)
        self.assertFalse(result.resumed)
        self.assertTrue(store2.has_key())
        final = json.loads(other_config.read_text(encoding="utf-8"))
        self.assertNotIn("tmdb_api_key", final["media"])
        self.assertTrue(stale_backup.is_file())

    # 20. Preservación de campos desconocidos.
    def test_20_unknown_fields_preserved(self) -> None:
        _write_config(self.config, _legacy_config())
        vault, store = _make_store(self.root)
        result = migrate_legacy_key(vault, store, self.config)
        self.assertEqual(result.status, MigrationStatus.COMPLETED)
        final = json.loads(self.config.read_text(encoding="utf-8"))
        self.assertEqual(final["desconocido_nivel0"], {"anidado": [1, 2, 3]})
        self.assertEqual(final["vault_backup"], {"enabled": True, "count": 5})

    # 21. Preservación de los demás campos de `media`.
    def test_21_other_media_fields_preserved(self) -> None:
        _write_config(self.config, _legacy_config())
        vault, store = _make_store(self.root)
        result = migrate_legacy_key(vault, store, self.config)
        self.assertEqual(result.status, MigrationStatus.COMPLETED)
        media = json.loads(self.config.read_text(encoding="utf-8"))["media"]
        self.assertEqual(
            media,
            {
                "movies_folder": "/tmp/ficticio/pelis",
                "series_folder": "/tmp/ficticio/series",
                "scan_on_startup": True,
                "history_limit": 200,
                "download_posters": True,
            },
        )

    # 22. Dos migraciones concurrentes: solo una completa, sin pérdida.
    def test_22_concurrent_migrations(self) -> None:
        _write_config(self.config, _legacy_config())
        vault, store = _make_store(self.root)
        results: list = [None, None]
        barrier = threading.Barrier(2)

        def run(slot: int) -> None:
            barrier.wait(timeout=10)
            results[slot] = migrate_legacy_key(vault, store, self.config)

        threads = [threading.Thread(target=run, args=(i,)) for i in (0, 1)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        statuses = {result.status for result in results}
        self.assertIn(MigrationStatus.COMPLETED, statuses)
        self.assertTrue(
            statuses <= {
                MigrationStatus.COMPLETED,
                MigrationStatus.CONCURRENCY_CONFLICT,
                MigrationStatus.NO_LEGACY,
                MigrationStatus.ALREADY_IN_VAULT,
            }
        )
        self.assertTrue(store.has_key())
        self.assertEqual(store.get_key(), FAKE_KEY)
        final = json.loads(self.config.read_text(encoding="utf-8"))
        self.assertNotIn("tmdb_api_key", final.get("media", {}))

    def test_22b_held_lock_reports_conflict(self) -> None:
        _write_config(self.config, _legacy_config())
        vault, store = _make_store(self.root)
        with _process_lock_for(self.config):
            result = migrate_legacy_key(vault, store, self.config)
        self.assertEqual(result.status, MigrationStatus.CONCURRENCY_CONFLICT)
        self.assertFalse(store.has_key())

    # 23. Ausencia de fugas de claves en mensajes, excepciones y logs.
    def test_23_no_secret_leaks(self) -> None:
        messages: list[str] = []
        _write_config(self.config, _legacy_config())
        vault, store = _make_store(self.root)
        detection = detect_legacy_key(self.config)
        messages.append(detection.reason + repr(detection))
        result = migrate_legacy_key(vault, store, self.config)
        messages.append(result.message + repr(result))
        locked_dir = self.root / "bloqueada"
        locked_dir.mkdir()
        locked_vault, locked_store = _make_store(locked_dir)
        _write_config(self.config, _legacy_config())
        locked_vault.lock()
        result_locked = migrate_legacy_key(locked_vault, locked_store, self.config)
        messages.append(result_locked.message + repr(result_locked))
        try:
            create_config_backup(self.root / "inexistente.json")
        except BackupError as exc:
            messages.append(str(exc))
        try:
            _write_config(self.config, {"media": {"tmdb_api_key": 123}})
            create_config_backup(self.config)
        except MalformedConfigError as exc:
            messages.append(str(exc))
        for message in messages:
            self.assertNotIn(FAKE_KEY, message)
            self.assertNotIn("ficticia-2e2", message)

    # 24. Un fallo nunca elimina la única copia válida de la clave.
    def test_24_failure_never_deletes_only_copy(self) -> None:
        real_replace = os.replace

        def failing_replace(src, dst, *args, **kwargs):
            if str(dst).endswith("config.json"):
                raise OSError("fallo ficticio")
            return real_replace(src, dst, *args, **kwargs)

        def scenario_backup_fail(workdir: Path):
            _write_config(workdir / "config.json", _legacy_config())
            vault, store = _make_store(workdir)
            with mock.patch(
                "core.tmdb_legacy_migration.create_config_backup",
                side_effect=BackupError("ficticio"),
            ):
                result = migrate_legacy_key(vault, store, workdir / "config.json")
            return result, vault, store, workdir / "config.json"

        def scenario_set_fail(workdir: Path):
            _write_config(workdir / "config.json", _legacy_config())
            vault, store = _make_store(workdir)
            with mock.patch.object(
                store, "set_key", side_effect=VaultError("ficticio")
            ):
                result = migrate_legacy_key(vault, store, workdir / "config.json")
            return result, vault, store, workdir / "config.json"

        def scenario_write_fail(workdir: Path):
            _write_config(workdir / "config.json", _legacy_config())
            vault, store = _make_store(workdir)
            with mock.patch.object(os, "replace", side_effect=failing_replace):
                result = migrate_legacy_key(vault, store, workdir / "config.json")
            return result, vault, store, workdir / "config.json"

        builders = [scenario_backup_fail, scenario_set_fail, scenario_write_fail]
        for index, build in enumerate(builders):
            with self.subTest(build=build.__name__):
                workdir = self.root / f"caso-{index}"
                workdir.mkdir()
                result, vault, store, config_path = build(workdir)
                self.assertNotEqual(result.status, MigrationStatus.COMPLETED)
                origin_raw = config_path.read_bytes()
                try:
                    origin_key = json.loads(origin_raw.decode("utf-8"))["media"].get(
                        "tmdb_api_key"
                    )
                except (ValueError, KeyError, AttributeError):
                    origin_key = None
                vault_has = False
                try:
                    vault_has = bool(store.has_key()) and store.get_key() == FAKE_KEY
                except Exception:
                    vault_has = False
                origin_has = origin_key == FAKE_KEY
                # Al menos una copia válida sobrevive; si la bóveda guardó,
                # el origen sigue intacto (duplicado seguro, nunca pérdida).
                self.assertTrue(origin_has or vault_has)
                if vault_has and result.status is MigrationStatus.CONFIG_WRITE_ERROR:
                    self.assertTrue(origin_has)


    # 25. Claves Unicode: detección, backup, migración e idempotencia.
    def test_25_unicode_keys_full_cycle(self) -> None:
        unicode_keys = [
            "tmdb-ficticia-2e2-ñandu-harness",
            "tmdb-ficticia-2e2-áéíóú-harness",
            "tmdb-ficticia-2e2-日本語-harness",
            "tmdb-ficticia-2e2-🎬-harness",
        ]
        for index, key in enumerate(unicode_keys):
            with self.subTest(key=key):
                workdir = self.root / f"unicode-{index}"
                workdir.mkdir()
                config = workdir / "config.json"
                _write_config(config, _legacy_config(key=key))
                self.assertEqual(
                    detect_legacy_key(config).status, DetectionStatus.FOUND
                )
                backup = create_config_backup(config)
                self.assertTrue(backup.is_file())
                vault = VaultManager(workdir / "vault.enc")
                vault.create(FAKE_PASSWORD)
                store = TmdbKeyStore(vault)
                result = migrate_legacy_key(vault, store, config)
                self.assertEqual(result.status, MigrationStatus.COMPLETED)
                self.assertEqual(store.get_key(), key)
                final = json.loads(config.read_text(encoding="utf-8"))
                self.assertNotIn("tmdb_api_key", final["media"])
                # Reintento idempotente con la misma clave Unicode.
                _write_config(config, _legacy_config(key=key))
                again = migrate_legacy_key(vault, store, config)
                self.assertEqual(again.status, MigrationStatus.COMPLETED)
                self.assertTrue(again.resumed)
                self.assertNotIn(key, again.message + repr(again))

    # 26. Protección Windows correcta (mock): la migración completa.
    def test_26_windows_protection_success(self) -> None:
        _write_config(self.config, _legacy_config())
        vault, store = _make_store(self.root)
        from core import platform_utils as platform_module

        with (
            mock.patch.object(
                platform_module, "is_windows", return_value=True
            ),
            mock.patch.object(
                platform_module,
                "secure_vault_file",
                return_value=(True, "ficticio"),
            ),
        ):
            result = migrate_legacy_key(vault, store, self.config)
        self.assertEqual(result.status, MigrationStatus.COMPLETED)
        self.assertIsNone(result.protection_warning)
        self.assertTrue(store.has_key())

    # 27. Protección Windows fallida (mock): aborta sin modificar nada.
    def test_27_windows_protection_failure(self) -> None:
        original = _write_config(self.config, _legacy_config())
        vault, store = _make_store(self.root)
        from core import platform_utils as platform_module

        with (
            mock.patch.object(
                platform_module, "is_windows", return_value=True
            ),
            mock.patch.object(
                platform_module,
                "secure_vault_file",
                return_value=(False, "ACL ficticia denegada"),
            ),
        ):
            result = migrate_legacy_key(vault, store, self.config)
        self.assertEqual(result.status, MigrationStatus.BACKUP_ERROR)
        self.assertIsNotNone(result.protection_warning)
        self.assertNotIn(FAKE_KEY, result.protection_warning or "")
        self.assertFalse(store.has_key())
        self.assertEqual(self.config.read_bytes(), original)
        with (
            mock.patch.object(
                platform_module, "is_windows", return_value=True
            ),
            mock.patch.object(
                platform_module,
                "secure_vault_file",
                return_value=(False, "ficticio"),
            ),
        ):
            with self.assertRaises(BackupError) as raised:
                create_config_backup(self.config)
        self.assertIsNotNone(raised.exception.protection_warning)

    # 28. Fallo de protección POSIX: aborta y no deja restos.
    def test_28_posix_protection_failure(self) -> None:
        original = _write_config(self.config, _legacy_config())
        vault, store = _make_store(self.root)
        with mock.patch.object(Path, "chmod", side_effect=OSError("ficticio")):
            result = migrate_legacy_key(vault, store, self.config)
        self.assertEqual(result.status, MigrationStatus.BACKUP_ERROR)
        self.assertFalse(store.has_key())
        self.assertEqual(self.config.read_bytes(), original)
        self.assertEqual(self._backups(), [])
        # Rama de verificación por stat: chmod correcto pero modo indebido.
        probe = self.root / "probe.json"
        probe.write_bytes(b"{}")
        ok, warning = _protect_file(probe)
        self.assertTrue(ok)
        self.assertIsNone(warning)
        fake_stat = mock.Mock()
        fake_stat.st_mode = 0o100644
        with mock.patch.object(os, "stat", return_value=fake_stat):
            ok, warning = _protect_file(probe)
        self.assertFalse(ok)
        self.assertIsNotNone(warning)

    # 29. Fallo de fsync del archivo: aborta y conserva una copia válida.
    def test_29_fsync_file_failure(self) -> None:
        original = _write_config(self.config, _legacy_config())
        vault, store = _make_store(self.root)
        with mock.patch.object(os, "fsync", side_effect=OSError("ENOSPC ficticio")):
            result = migrate_legacy_key(vault, store, self.config)
        self.assertEqual(result.status, MigrationStatus.BACKUP_ERROR)
        self.assertFalse(store.has_key())
        self.assertEqual(self.config.read_bytes(), original)
        self.assertEqual(self._backups(), [])

    # 30. Fallo de fsync del directorio: aborta y conserva una copia válida.
    def test_30_fsync_directory_failure(self) -> None:
        original = _write_config(self.config, _legacy_config())
        vault, store = _make_store(self.root)
        with mock.patch(
            "core.tmdb_legacy_migration._fsync_directory",
            side_effect=FsyncError("ficticio"),
        ):
            result = migrate_legacy_key(vault, store, self.config)
        self.assertEqual(result.status, MigrationStatus.BACKUP_ERROR)
        self.assertFalse(store.has_key())
        self.assertEqual(self.config.read_bytes(), original)
        self.assertEqual(self._backups(), [])

    # 31. En Windows se omite expresamente el fsync de directorio.
    def test_31_windows_directory_fsync_skipped(self) -> None:
        from core import platform_utils as platform_module
        from core.tmdb_legacy_migration import _fsync_directory

        with mock.patch.object(
            platform_module, "is_windows", return_value=True
        ):
            with mock.patch.object(
                os, "open", side_effect=AssertionError("no debe abrir el dir")
            ):
                _fsync_directory(self.root)  # No lanza ni toca disco.

    # 32. Symlink válido: rechazo antes de cualquier escritura.
    def test_32_symlink_valid_refused(self) -> None:
        target = self.root / "real.json"
        _write_config(target, _legacy_config())
        link = self.root / "config.json"
        try:
            os.symlink(str(target), str(link))
        except (OSError, NotImplementedError, AttributeError) as exc:
            self.skipTest(f"symlinks no soportados: {exc}")
        vault, store = _make_store(self.root)
        result = migrate_legacy_key(vault, store, link)
        self.assertEqual(result.status, MigrationStatus.SYMLINK_REFUSED)
        self.assertFalse(store.has_key())
        self.assertEqual(
            json.loads(target.read_bytes().decode("utf-8"))["media"]["tmdb_api_key"],
            FAKE_KEY,
        )
        self.assertEqual(self._backups(), [])
        with self.assertRaises(SymlinkRefusedError):
            create_config_backup(link)

    # 33. Symlink roto: rechazo (no NOT_FOUND).
    def test_33_symlink_broken_refused(self) -> None:
        link = self.root / "config.json"
        try:
            os.symlink(str(self.root / "no-existe.json"), str(link))
        except (OSError, NotImplementedError, AttributeError) as exc:
            self.skipTest(f"symlinks no soportados: {exc}")
        vault, store = _make_store(self.root)
        result = migrate_legacy_key(vault, store, link)
        self.assertEqual(result.status, MigrationStatus.SYMLINK_REFUSED)
        self.assertFalse(store.has_key())
        with self.assertRaises(SymlinkRefusedError):
            create_config_backup(link)

    # 34. Colisión EEXIST: reintenta con el siguiente sufijo sin sobrescribir.
    def test_34_eexist_collision_retries(self) -> None:
        original = _write_config(self.config, _legacy_config())
        vault, store = _make_store(self.root)
        preoccupied = self.root / (
            self.config.name + ".pre-migration-colision.bak"
        )
        preoccupied.write_bytes(b'{"ficticio": true}')
        real_open = os.open
        calls = {"n": 0}

        def flaky_open(path, *args, **kwargs):
            if "pre-migration" in str(path) and calls["n"] == 0:
                calls["n"] += 1
                raise FileExistsError("EEXIST ficticio")
            return real_open(path, *args, **kwargs)

        with mock.patch.object(os, "open", side_effect=flaky_open):
            result = migrate_legacy_key(vault, store, self.config)
        self.assertEqual(result.status, MigrationStatus.COMPLETED)
        self.assertEqual(preoccupied.read_bytes(), b'{"ficticio": true}')
        self.assertTrue(store.has_key())
        final = json.loads(self.config.read_text(encoding="utf-8"))
        self.assertNotIn("tmdb_api_key", final["media"])
        self.assertEqual(self.config.read_bytes() == original, False)

    # 35. Fallo de lectura del backup: se limpia sin borrar previos válidos.
    def test_35_backup_read_failure_cleans_up(self) -> None:
        _write_config(self.config, _legacy_config())
        keeper = create_config_backup(self.config)
        real_read_bytes = Path.read_bytes

        def flaky_read_bytes(self):
            if "pre-migration" in str(self):
                raise OSError("fallo ficticio de lectura")
            return real_read_bytes(self)

        with mock.patch.object(Path, "read_bytes", flaky_read_bytes):
            with self.assertRaises(BackupError):
                create_config_backup(self.config)
        # La copia previa válida se conserva; la fallida no queda en disco.
        self.assertTrue(keeper.is_file())
        leftovers = [
            p for p in self._backups() if p.name != keeper.name
        ]
        self.assertEqual(leftovers, [])

    # 36. Rutas equivalentes comparten el lock (realpath).
    def test_36_equivalent_paths_share_lock(self) -> None:
        realdir = self.root / "real"
        realdir.mkdir()
        config = realdir / "config.json"
        _write_config(config, _legacy_config())
        try:
            os.symlink(str(realdir), str(self.root / "enlace"))
        except (OSError, NotImplementedError, AttributeError) as exc:
            self.skipTest(f"symlinks no soportados: {exc}")
        vault = VaultManager(self.root / "vault.enc")
        vault.create(FAKE_PASSWORD)
        store = TmdbKeyStore(vault)
        via_link = self.root / "enlace" / "config.json"
        with _process_lock_for(config):
            result = migrate_legacy_key(vault, store, via_link)
        # H-1: el padre enlazado estable se permite y comparte el lock
        # canónico; con el candado retenido hay contienda, no rechazo.
        self.assertEqual(result.status, MigrationStatus.CONCURRENCY_CONFLICT)
        with _process_lock_for(config):
            other = realdir / "." / "config.json"
            result = migrate_legacy_key(vault, store, other)
        self.assertEqual(result.status, MigrationStatus.CONCURRENCY_CONFLICT)
        self.assertFalse(store.has_key())
        # H-1: sin contención, la ruta por padre enlazado estable se acepta
        # y migra con normalidad.
        result = migrate_legacy_key(vault, store, via_link)
        self.assertEqual(result.status, MigrationStatus.COMPLETED)
        self.assertTrue(store.has_key())
        final = json.loads(config.read_text(encoding="utf-8"))
        self.assertNotIn("tmdb_api_key", final["media"])

    # 37. Idempotencia con error de limpieza: el backup acompaña al error.
    def test_37_idempotent_cleanup_error_carries_backup(self) -> None:
        _write_config(self.config, _legacy_config())
        vault, store = _make_store(self.root)
        store.set_key(FAKE_KEY)
        with mock.patch(
            "core.tmdb_legacy_migration._atomic_rewrite_without_legacy",
            side_effect=ConfigWriteError("ficticio"),
        ):
            result = migrate_legacy_key(vault, store, self.config)
        self.assertEqual(result.status, MigrationStatus.CONFIG_WRITE_ERROR)
        self.assertIsNotNone(result.backup_path)
        self.assertTrue(result.backup_path.is_file())
        final = json.loads(self.config.read_text(encoding="utf-8"))
        self.assertEqual(final["media"]["tmdb_api_key"], FAKE_KEY)

    # 38. Error de lectura: READ_ERROR tipado en detección y migración.
    def test_38_read_error_status(self) -> None:
        _write_config(self.config, _legacy_config())
        with mock.patch.object(
            Path, "read_bytes", side_effect=OSError("EACCES ficticio")
        ):
            detection = detect_legacy_key(self.config)
            self.assertEqual(detection.status, DetectionStatus.READ_ERROR)
        vault, store = _make_store(self.root)
        with mock.patch.object(
            Path, "read_bytes", side_effect=OSError("EACCES ficticio")
        ):
            result = migrate_legacy_key(vault, store, self.config)
        self.assertEqual(result.status, MigrationStatus.READ_ERROR)
        self.assertFalse(store.has_key())

    # 39. Regresión MEDIO-4: un escritor externo puede resucitar la clave.
    def test_39_external_writer_resurrection(self) -> None:
        _write_config(self.config, _legacy_config())
        vault, store = _make_store(self.root)
        result = migrate_legacy_key(vault, store, self.config)
        self.assertEqual(result.status, MigrationStatus.COMPLETED)
        self.assertNotIn(
            "tmdb_api_key", json.loads(self.config.read_text(encoding="utf-8"))["media"]
        )
        # Un escritor ajeno al lock (p. ej. save_config con un dict antiguo
        # en memoria) reintroduce la clave en texto claro.
        stale_copy = _legacy_config()
        _write_config(self.config, stale_copy)
        detection = detect_legacy_key(self.config)
        self.assertEqual(detection.status, DetectionStatus.FOUND)
        # La bóveda sigue intacta: la resurrección es solo en texto claro.
        self.assertEqual(store.get_key(), FAKE_KEY)

    # 43. M-3: cambio concurrente de preferencia ajena durante la
    # reescritura: se detecta (CONCURRENCY_CONFLICT), sin pérdida.
    def test_43_concurrent_unrelated_pref_detected(self) -> None:
        _write_config(self.config, _legacy_config())
        vault, store = _make_store(self.root)
        real_open = os.open

        def intruder_open(path, *args, **kwargs):
            if ".migration.tmp" in str(path):
                # Escritor ajeno al lock que cambia una preferencia ajena
                # a mitad de la reescritura atómica.
                data = json.loads(self.config.read_text(encoding="utf-8"))
                data["close_to_tray"] = False
                _write_config(self.config, data)
            return real_open(path, *args, **kwargs)

        with mock.patch.object(os, "open", side_effect=intruder_open):
            result = migrate_legacy_key(vault, store, self.config)
        self.assertEqual(result.status, MigrationStatus.CONCURRENCY_CONFLICT)
        # La bóveda ya guardó (verificada); el origen conserva AMBAS
        # fuentes: clave antigua + preferencia del intruso.
        self.assertTrue(store.has_key())
        self.assertEqual(store.get_key(), FAKE_KEY)
        final = json.loads(self.config.read_text(encoding="utf-8"))
        self.assertEqual(final["media"]["tmdb_api_key"], FAKE_KEY)
        self.assertFalse(final["close_to_tray"])
        self.assertIsNotNone(result.backup_path)

    # 40. Errores tipados en la reescritura atómica (sin subcadenas).
    def test_40_atomic_rewrite_typed_errors(self) -> None:
        original = _write_config(self.config, _legacy_config())
        with self.assertRaises(ConcurrentChangeError):
            _atomic_rewrite_without_legacy(
                self.config, b'{"media": {"otro": 1}}', FAKE_KEY
            )
        self.assertEqual(self.config.read_bytes(), original)
        stale = _cleanup_origin(self.config, "huella-ficticia", original, FAKE_KEY)
        self.assertIsNotNone(stale)
        assert stale is not None
        self.assertEqual(stale.status, MigrationStatus.CONCURRENCY_CONFLICT)
        self.assertEqual(self.config.read_bytes(), original)


    # 41. Windows: un backup previo válido no se reutiliza sin ACL verificable.
    def test_41_windows_prior_backup_not_reused(self) -> None:
        from core import platform_utils as platform_module

        _write_config(self.config, _legacy_config())
        vault, store = _make_store(self.root)
        store.set_key(FAKE_KEY)
        existing = create_config_backup(self.config)
        backups_before = set(self._backups())
        with (
            mock.patch.object(
                platform_module, "is_windows", return_value=True
            ),
            mock.patch.object(
                platform_module,
                "secure_vault_file",
                return_value=(True, "ficticio"),
            ),
        ):
            result = migrate_legacy_key(vault, store, self.config)
        # No reutiliza: crea una copia nueva con ACL exigida en el momento.
        self.assertEqual(result.status, MigrationStatus.COMPLETED)
        self.assertTrue(result.resumed)
        self.assertIsNotNone(result.backup_path)
        self.assertNotEqual(result.backup_path, existing)
        self.assertNotIn(result.backup_path, backups_before)
        self.assertTrue(result.backup_path.is_file())
        self.assertTrue(existing.is_file())
        self.assertIsNone(result.protection_warning)
        self.assertEqual(store.get_key(), FAKE_KEY)
        final = json.loads(self.config.read_text(encoding="utf-8"))
        self.assertNotIn("tmdb_api_key", final["media"])

    # 42. Windows: si la protección del backup nuevo falla, se aborta.
    def test_42_windows_new_backup_protection_failure_aborts(self) -> None:
        from core import platform_utils as platform_module

        for index, secure_result in enumerate(
            [(False, "ACL ficticia denegada"), Exception("fallo ficticio")]
        ):
            with self.subTest(case=index):
                workdir = self.root / f"win-{index}"
                workdir.mkdir()
                config = workdir / "config.json"
                _write_config(config, _legacy_config())
                vault = VaultManager(workdir / "vault.enc")
                vault.create(FAKE_PASSWORD)
                store = TmdbKeyStore(vault)
                store.set_key(FAKE_KEY)
                existing = create_config_backup(config)
                if isinstance(secure_result, Exception):
                    secure_mock = mock.patch.object(
                        platform_module,
                        "secure_vault_file",
                        side_effect=secure_result,
                    )
                else:
                    secure_mock = mock.patch.object(
                        platform_module,
                        "secure_vault_file",
                        return_value=secure_result,
                    )
                with (
                    mock.patch.object(
                        platform_module, "is_windows", return_value=True
                    ),
                    secure_mock,
                ):
                    result = migrate_legacy_key(vault, store, config)
                self.assertEqual(result.status, MigrationStatus.BACKUP_ERROR)
                self.assertIsNotNone(result.protection_warning)
                self.assertNotIn(FAKE_KEY, result.protection_warning or "")
                # La copia previa sigue intacta; no queda copia nueva.
                leftovers = sorted(workdir.glob("config.json.pre-migration-*.bak"))
                self.assertEqual(leftovers, [existing])
                # Origen intacto; bóveda intacta (idempotencia, sin reescritura).
                final = json.loads(config.read_text(encoding="utf-8"))
                self.assertEqual(final["media"]["tmdb_api_key"], FAKE_KEY)
                self.assertEqual(store.get_key(), FAKE_KEY)
                # Ningún resultado indica éxito con copia no protegida.
                self.assertNotEqual(result.status, MigrationStatus.COMPLETED)


if __name__ == "__main__":
    unittest.main()
