"""Tests del núcleo de backups automáticos (Oleada 1).

SOLO datos ficticios: bóvedas, contraseñas y directorios temporales.
Nunca tocan el DATA_DIR real ni el vault.enc del usuario: el hook deriva
un sidecar ``<parent>/vault_backups/`` cuando la bóveda no vive en el
DATA_DIR de producción, y la configuración real se evita mediante mocks.
"""

from __future__ import annotations

import errno
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core import vault_backup as vb  # noqa: E402
from core.vault_manager import VaultManager  # noqa: E402

FICTITIOUS_PASSWORD = "ficticia-oleada1-backup-xyz-987"


def _make_vault(tmp: str, *, password: str = FICTITIOUS_PASSWORD,
                entries: int = 2) -> VaultManager:
    manager = VaultManager(str(Path(tmp) / "vault.enc"))
    manager.create(password)
    for i in range(entries):
        manager.add_entry(f"Servicio Ficticio {i}", f"user{i}@ficticio.test",
                          f"clave-ficticia-{i}")
    return manager


class BackupTestBase(unittest.TestCase):
    def setUp(self) -> None:
        # Aislar el hook del config.json real: por defecto desactivado.
        # Se parchea load_config (no get_backup_settings) para ejercitar
        # también la ruta real de saneado en el hook.
        patcher = mock.patch("core.config.load_config",
                             return_value={"vault_backup": {"enabled": False,
                                                            "count": 5}})
        self.mock_config = patcher.start()
        self.addCleanup(patcher.stop)


class CreateVerifyTests(BackupTestBase):
    def test_01_create_backup_ok(self) -> None:
        """1. Crear backup automático."""
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            result = vb.create_backup(manager.vault_path, fernet=manager._fernet)
            self.assertEqual(result.status, "created")
            self.assertIsNotNone(result.path)
            assert result.path is not None
            self.assertTrue(result.path.is_file())
            self.assertEqual(result.path.parent.name, "vault_backups")
            self.assertEqual(result.sha256, vb._file_sha256(manager.vault_path))

    def test_02_verify_correct(self) -> None:
        """2. Verificar copia correcta (estructural + con Fernet)."""
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            result = vb.create_backup(manager.vault_path, fernet=manager._fernet)
            assert result.path is not None
            structural = vb.verify_backup(result.path)
            self.assertEqual(structural.status, "ok")
            self.assertEqual(structural.version, 1)
            authed = vb.verify_backup(result.path, fernet=manager._fernet)
            self.assertEqual(authed.status, "ok")

    def test_06_sha256_matches(self) -> None:
        """6. Comprobar SHA256 copia == origen."""
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            result = vb.create_backup(manager.vault_path)
            assert result.sha256 is not None and result.path is not None
            self.assertEqual(result.sha256, vb._file_sha256(result.path))

    def test_25_empty_vault_is_backed_up(self) -> None:
        """25. Una bóveda vacía válida también se respalda (no se rechaza)."""
        with tempfile.TemporaryDirectory() as tmp:
            manager = VaultManager(str(Path(tmp) / "vault.enc"))
            manager.create(FICTITIOUS_PASSWORD)
            result = vb.create_backup(manager.vault_path, fernet=manager._fernet)
            self.assertEqual(result.status, "created")
            assert result.path is not None
            self.assertEqual(vb.verify_backup(result.path, fernet=manager._fernet).status,
                             "ok")


class CorruptionTests(BackupTestBase):
    def _backup_bytes(self, tmp: str) -> tuple[VaultManager, Path]:
        manager = _make_vault(tmp)
        result = vb.create_backup(manager.vault_path)
        assert result.path is not None
        return manager, result.path

    def test_03_detect_corruption(self) -> None:
        """3. Token manipulado conserva estructura pero falla autenticidad."""
        with tempfile.TemporaryDirectory() as tmp:
            manager, path = self._backup_bytes(tmp)
            raw = json.loads(path.read_text(encoding="utf-8"))
            token = raw["token"]
            flipped = ("A" if token[10] != "A" else "B") + token[11:]
            raw["token"] = token[:10] + flipped
            path.write_text(json.dumps(raw), encoding="utf-8")
            # Estructuralmente sigue siendo envelope (capas separadas)...
            self.assertEqual(vb.verify_backup(path).status, "ok")
            # ...pero no autentica con el Fernet legítimo.
            self.assertEqual(
                vb.verify_backup(path, fernet=manager._fernet).status, "corrupt")

    def test_03b_corrupt_token_fails_auth(self) -> None:
        """3b. Token manipulado no autentica con el Fernet legítimo."""
        with tempfile.TemporaryDirectory() as tmp:
            manager, path = self._backup_bytes(tmp)
            raw = json.loads(path.read_text(encoding="utf-8"))
            token = raw["token"]
            raw["token"] = ("A" if token[10] != "A" else "B") + token[11:]
            path.write_text(json.dumps(raw), encoding="utf-8")
            self.assertEqual(
                vb.verify_backup(path, fernet=manager._fernet).status, "corrupt")

    def test_04_detect_truncated(self) -> None:
        """4. Detectar fichero truncado / vacío / JSON no envelope."""
        with tempfile.TemporaryDirectory() as tmp:
            _, path = self._backup_bytes(tmp)
            full = path.read_bytes()
            path.write_bytes(full[: len(full) // 2])
            self.assertEqual(vb.verify_backup(path).status, "corrupt")
            path.write_bytes(b"")
            self.assertEqual(vb.verify_backup(path).status, "corrupt")
            path.write_text("{}", encoding="utf-8")
            self.assertEqual(vb.verify_backup(path).status, "corrupt")

    def test_05_detect_incompatible_envelope(self) -> None:
        """5. Detectar envelope incompatible y parámetros inválidos."""
        with tempfile.TemporaryDirectory() as tmp:
            _, path = self._backup_bytes(tmp)
            base = json.loads(path.read_text(encoding="utf-8"))
            # Versión futura / KDF desconocido → incompatible (no corrompida).
            for mutate in (
                lambda d: d.update(version=999),
                lambda d: d.update(kdf="argon2id"),
            ):
                clone = dict(base)
                mutate(clone)
                path.write_text(json.dumps(clone), encoding="utf-8")
                self.assertEqual(vb.verify_backup(path).status, "incompatible")
            # Iteraciones fuera de rango → corrupt (igual que _read_envelope:
            # "parámetros de cifrado ... no válidos" → VaultCorruptedError).
            clone = dict(base)
            clone["iterations"] = 100
            path.write_text(json.dumps(clone), encoding="utf-8")
            self.assertEqual(vb.verify_backup(path).status, "corrupt")


class DedupCollisionTests(BackupTestBase):
    def test_07_dedup_identical(self) -> None:
        """7. Deduplicar copias idénticas por SHA256."""
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            first = vb.create_backup(manager.vault_path)
            second = vb.create_backup(manager.vault_path)
            self.assertEqual(first.status, "created")
            self.assertEqual(second.status, "identical")
            assert first.path is not None and second.path is not None
            self.assertEqual(first.path, second.path)
            self.assertEqual(len(vb.list_backups(first.path.parent)), 1)

    def test_08_name_collision_suffix(self) -> None:
        """8. Resolver colisiones de nombre sin sobrescribir."""
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            sha = vb._file_sha256(manager.vault_path)
            dest = vb.backup_dir_for_vault(manager.vault_path)
            dest.mkdir(parents=True, exist_ok=True)
            with mock.patch.object(vb, "_utc_stamp", return_value="20300101-000000"):
                clash = dest / f"vault-20300101-000000-{sha[:8]}.enc"
                clash.write_bytes(b"OCUPADO-POR-OTRO")
                result = vb.create_backup(manager.vault_path)
                self.assertEqual(result.status, "created")
                assert result.path is not None
                self.assertTrue(result.path.name.endswith("-1.enc"))
                self.assertEqual(clash.read_bytes(), b"OCUPADO-POR-OTRO")


class RotationTests(BackupTestBase):
    def test_09_normal_rotation(self) -> None:
        """9. Rotación normal con count=3 y 5 guardados distintos."""
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp, entries=1)
            created: list[Path] = []
            for i in range(5):
                manager.add_entry(f"Srv {i}", "u", f"p-{i}")
                result = vb.create_backup(manager.vault_path, count=3)
                if result.status == "created":
                    assert result.path is not None
                    created.append(result.path)
            self.assertEqual(len(created), 5)
            infos = vb.list_backups(created[0].parent, verify=True)
            valid = [b for b in infos if b.status == "ok"]
            self.assertEqual(len(valid), 3)
            newest = max(created, key=lambda p: p.name)
            self.assertIn(newest, [b.path for b in valid])

    def test_10_preserve_last_good(self) -> None:
        """10. Nunca purgar la última copia buena (queda 1 aunque keep=1)."""
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            result = vb.create_backup(manager.vault_path, count=5)
            assert result.path is not None
            removed, _ = vb.cleanup_old_backups(result.path.parent, keep=1)
            self.assertEqual(removed, 0)
            infos = vb.list_backups(result.path.parent, verify=True)
            self.assertEqual(len([b for b in infos if b.status == "ok"]), 1)

    def test_11_retain_older_than_24h(self) -> None:
        """11. Retención de una copia >24h aunque supere count."""
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp, entries=1)
            old = vb.create_backup(manager.vault_path, count=5)
            assert old.path is not None
            old_renamed = old.path.parent / f"vault-20200101-000000-{old.sha256[:8]}.enc"
            old.path.rename(old_renamed)
            ancient = 25 * 3600
            os.utime(old_renamed, (old_renamed.stat().st_atime - ancient,
                                   old_renamed.stat().st_mtime - ancient))
            manager.add_entry("Srv nuevo", "u", "p-nuevo")
            new = vb.create_backup(manager.vault_path, count=1)
            self.assertEqual(new.status, "created")
            infos = vb.list_backups(old.path.parent, verify=True)
            valid = [b.path.name for b in infos if b.status == "ok"]
            # Retención temporal: vieja + nueva aunque keep=1.
            self.assertEqual(len(valid), 2)
            self.assertIn(old_renamed.name, valid)
            assert new.path is not None
            self.assertIn(new.path.name, valid)

    def test_12_reduce_count_no_mass_purge(self) -> None:
        """12. Reducir count no purga de golpe ni toca la más reciente."""
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp, entries=1)
            created: list[Path] = []
            for i in range(5):
                manager.add_entry(f"Srv {i}", "u", f"p-{i}")
                result = vb.create_backup(manager.vault_path, count=5)
                if result.status == "created":
                    assert result.path is not None
                    created.append(result.path)
            newest = max(created, key=lambda p: p.name)
            removed, errors = vb.cleanup_old_backups(created[0].parent, keep=2)
            self.assertEqual(errors, [])
            infos = vb.list_backups(created[0].parent, verify=True)
            valid = [b.path for b in infos if b.status == "ok"]
            self.assertEqual(len(valid), 2)
            self.assertIn(newest, valid)


class FailureTests(BackupTestBase):
    def test_13_temp_creation_failure(self) -> None:
        """13. Fallo al crear el temporal (ENOSPC): failed + sin purga."""
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            pre = vb.create_backup(manager.vault_path, count=5)
            assert pre.path is not None
            before = sorted(p.path.name for p in vb.list_backups(pre.path.parent))
            manager.add_entry("Srv posterior", "u", "p-nueva")
            with mock.patch("tempfile.mkstemp",
                            side_effect=OSError(errno.ENOSPC, "No space")):
                result = vb.create_backup(manager.vault_path, count=1)
            self.assertEqual(result.status, "failed")
            self.assertEqual(result.reason, "nospace")
            after = sorted(p.path.name for p in vb.list_backups(pre.path.parent))
            self.assertEqual(before, after)

    def test_14_fsync_failure(self) -> None:
        """14. Fallo en fsync: temporal limpio, anteriores intactos."""
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            pre = vb.create_backup(manager.vault_path, count=5)
            assert pre.path is not None
            manager.add_entry("Srv posterior", "u", "p-nueva")
            with mock.patch("os.fsync",
                            side_effect=OSError(errno.EIO, "I/O error")):
                result = vb.create_backup(manager.vault_path, count=5)
            self.assertEqual(result.status, "failed")
            leftovers = list(pre.path.parent.glob(".bak-*.tmp"))
            self.assertEqual(leftovers, [])
            infos = vb.list_backups(pre.path.parent, verify=True)
            self.assertEqual(len([b for b in infos if b.status == "ok"]), 1)

    def test_15_replace_failure(self) -> None:
        """15. Fallo en os.replace (EACCES): failed perm, sin purga."""
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            pre = vb.create_backup(manager.vault_path, count=5)
            assert pre.path is not None
            manager.add_entry("Srv posterior", "u", "p-nueva")
            with mock.patch("os.replace",
                            side_effect=OSError(errno.EACCES, "Denied")):
                result = vb.create_backup(manager.vault_path, count=1)
            self.assertEqual(result.status, "failed")
            self.assertEqual(result.reason, "perm")
            self.assertEqual(list(pre.path.parent.glob(".bak-*.tmp")), [])
            infos = vb.list_backups(pre.path.parent, verify=True)
            self.assertEqual(len([b for b in infos if b.status == "ok"]), 1)

    def test_16_nospace_classification(self) -> None:
        """16. ENOSPC se clasifica como nospace (no io genérico)."""
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            with mock.patch("tempfile.mkstemp",
                            side_effect=OSError(errno.ENOSPC, "No space")):
                result = vb.create_backup(manager.vault_path)
            self.assertEqual((result.status, result.reason), ("failed", "nospace"))

    def test_17_insufficient_permissions(self) -> None:
        """17. Permisos insuficientes al crear temporal: failed perm."""
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            with mock.patch("tempfile.mkstemp",
                            side_effect=OSError(errno.EACCES, "Denied")):
                result = vb.create_backup(manager.vault_path)
            self.assertEqual((result.status, result.reason), ("failed", "perm"))

    def test_19_source_changed_during_copy(self) -> None:
        """19. Origen modificado durante la copia: skipped changed, sin purga."""
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            pre = vb.create_backup(manager.vault_path, count=5)
            assert pre.path is not None
            manager.add_entry("Srv posterior", "u", "p-nueva")
            real_hash = vb._file_sha256

            def _hash_and_mutate(path: Path) -> str:
                if path.name.startswith(".bak-"):
                    # Simula escritura concurrente: el origen cambia mientras
                    # se copiaba; el temporal ya mezcla versiones.
                    with manager.vault_path.open("ab") as handle:
                        handle.write(b"\n# ESCRITURA-CONCURRENTE-FICTICIA")
                return real_hash(path)

            with mock.patch.object(vb, "_file_sha256",
                                   side_effect=_hash_and_mutate):
                result = vb.create_backup(manager.vault_path, count=1)
            self.assertEqual(result.status, "skipped")
            self.assertEqual(result.reason, "changed")
            self.assertEqual(list(pre.path.parent.glob(".bak-*.tmp")), [])
            infos = vb.list_backups(pre.path.parent, verify=True)
            self.assertGreaterEqual(len([b for b in infos if b.status == "ok"]), 1)

    def test_20_orphan_tmp_sweep(self) -> None:
        """20. Temporales huérfanos antiguos se barren; recientes se quedan."""
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "vault_backups"
            dest.mkdir()
            old_tmp = dest / ".bak-viejo.tmp"
            young_tmp = dest / ".bak-joven.tmp"
            old_tmp.write_bytes(b"x")
            young_tmp.write_bytes(b"y")
            ancient = 2 * 3600
            os.utime(old_tmp, (old_tmp.stat().st_atime - ancient,
                               old_tmp.stat().st_mtime - ancient))
            removed = vb.sweep_orphan_temps(dest)
            self.assertEqual(removed, 1)
            self.assertFalse(old_tmp.exists())
            self.assertTrue(young_tmp.exists())


class ConcurrencyConfigTests(BackupTestBase):
    def test_18_concurrent_creations(self) -> None:
        """18. Dos operaciones concurrentes: sin excepción, estado válido."""
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            dest = vb.backup_dir_for_vault(manager.vault_path)
            dest.mkdir(parents=True, exist_ok=True)
            intra = vb._dir_lock(dest)
            self.assertTrue(intra.acquire(blocking=False))
            results: list = []
            try:
                worker = threading.Thread(
                    target=lambda: results.append(
                        vb.create_backup(manager.vault_path, count=5)))
                worker.start()
                worker.join(timeout=15)
                self.assertFalse(worker.is_alive(), "posible deadlock en lock")
            finally:
                intra.release()
            self.assertEqual(len(results), 1)
            self.assertEqual(results[0].status, "skipped")
            self.assertEqual(results[0].reason, "locked")
            ok_result = vb.create_backup(manager.vault_path, count=5)
            self.assertEqual(ok_result.status, "created")

    def test_18b_thread_smoke(self) -> None:
        """18b. 4 hilos simultáneos: como mucho 1-2 ficheros, count honrado."""
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            results: list = []
            errors: list = []

            def _work() -> None:
                try:
                    results.append(vb.create_backup(manager.vault_path, count=5))
                except Exception as exc:  # noqa: BLE001 - no debe ocurrir
                    errors.append(exc)

            threads = [threading.Thread(target=_work) for _ in range(4)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=20)
            self.assertEqual(errors, [])
            self.assertEqual(len(results), 4)
            for result in results:
                self.assertIn(result.status, ("created", "identical", "skipped"))
            infos = vb.list_backups(vb.backup_dir_for_vault(manager.vault_path),
                                    verify=True)
            self.assertLessEqual(len([b for b in infos if b.status == "ok"]), 5)

    def test_21_missing_config(self) -> None:
        """21. Configuración ausente → defaults seguros (True, 5)."""
        from core.config import sanitize_vault_backup_settings

        self.assertEqual(sanitize_vault_backup_settings(None), (True, 5))
        self.assertEqual(sanitize_vault_backup_settings({}), (True, 5))
        self.assertEqual(vb.get_backup_settings(None), (True, 5))
        self.assertEqual(vb.get_backup_settings({}), (True, 5))

    def test_22_invalid_config(self) -> None:
        """22. Configuración inválida → defaults seguros."""
        from core.config import sanitize_vault_backup_settings

        self.assertEqual(sanitize_vault_backup_settings({"enabled": "yes"}), (True, 5))
        self.assertEqual(sanitize_vault_backup_settings({"count": 0}), (True, 5))
        self.assertEqual(sanitize_vault_backup_settings({"count": 99}), (True, 5))
        self.assertEqual(sanitize_vault_backup_settings({"count": True}), (True, 5))
        self.assertEqual(sanitize_vault_backup_settings({"count": "x"}), (True, 5))
        self.assertEqual(sanitize_vault_backup_settings(
            {"enabled": False, "count": 3}), (False, 3))

    def test_23_backup_disabled(self) -> None:
        """23. Backup desactivado: skipped sin crear nada."""
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            result = vb.create_backup(manager.vault_path, enabled=False)
            self.assertEqual(result.status, "skipped")
            self.assertEqual(result.reason, "disabled")
            self.assertFalse((Path(tmp) / "vault_backups").exists())


class HookTests(BackupTestBase):
    def test_24_save_failure_does_not_block_crud(self) -> None:
        """24. Fallo del backup no impide el guardado principal."""
        with tempfile.TemporaryDirectory() as tmp:
            self.mock_config.return_value = {"vault_backup": {"enabled": True, "count": 5}}
            manager = _make_vault(tmp, entries=0)
            with mock.patch.object(vb, "create_backup",
                                   side_effect=RuntimeError("boom-ficticio")):
                entry = manager.add_entry("Srv", "u", "p-ficticia")
            self.assertIn("id", entry)
            self.assertFalse(manager.last_backup_ok)
            self.assertIn("hook", manager.last_backup_message)
            # La bóveda sigue válida con otra instancia y la misma maestra.
            fresh = VaultManager(str(manager.vault_path))
            fresh.unlock(FICTITIOUS_PASSWORD)
            self.assertEqual(len(fresh.list_entries()), 1)

    def test_hook_creates_sidecar_and_status(self) -> None:
        """Hook: tras guardar, sidecar temporal + estado consultable."""
        with tempfile.TemporaryDirectory() as tmp:
            self.mock_config.return_value = {"vault_backup": {"enabled": True, "count": 5}}
            manager = _make_vault(tmp, entries=1)
            self.assertTrue(manager.last_backup_ok)
            result = manager.last_backup_result
            assert result is not None
            self.assertEqual(result.status, "created")
            # Sidecar bajo tmp, jamás el DATA_DIR real.
            from core.config import DATA_DIR

            assert result.path is not None
            self.assertNotEqual(result.path.parent.resolve(),
                                (DATA_DIR / "vault_backups").resolve())
            self.assertEqual(result.path.parent.parent.resolve(),
                             Path(tmp).resolve())
            self.assertIn("created", manager.last_backup_message)
            # Segundo guardado sin cambios → identical, mensaje actualizado.
            manager.add_entry("Otro", "u", "p")
            # Nota: add_entry cambia el contenido → created de nuevo.
            self.assertTrue(manager.last_backup_ok)

    def test_no_stale_error_after_success(self) -> None:
        """Un éxito posterior sustituye al error anterior (sin ranciedad)."""
        with tempfile.TemporaryDirectory() as tmp:
            self.mock_config.return_value = {"vault_backup": {"enabled": True, "count": 5}}
            manager = _make_vault(tmp, entries=0)
            with mock.patch.object(vb, "create_backup",
                                   side_effect=RuntimeError("x")):
                manager.add_entry("A", "u", "p")
            self.assertFalse(manager.last_backup_ok)
            manager.add_entry("B", "u", "p")
            self.assertTrue(manager.last_backup_ok)
            self.assertNotIn("hook", manager.last_backup_message)

    def test_no_secrets_in_state_or_files(self) -> None:
        """Estado y ficheros nunca contienen la contraseña ni el token."""
        secret = "ficticia-mega-secreta-zzz-12345"
        with tempfile.TemporaryDirectory() as tmp:
            self.mock_config.return_value = {"vault_backup": {"enabled": True, "count": 5}}
            manager = _make_vault(tmp, password=secret, entries=1)
            message = manager.last_backup_message
            self.assertNotIn(secret, message)
            result = manager.last_backup_result
            assert result is not None and result.path is not None
            blob = result.path.read_bytes().decode("utf-8", errors="ignore")
            self.assertNotIn(secret, blob)
            self.assertNotIn("clave-ficticia", blob)

    def test_module_has_no_pyside(self) -> None:
        """El núcleo no importa PySide6 ni UI (verificación estática)."""
        import re

        source = (PROJECT_ROOT / "core" / "vault_backup.py").read_text(
            encoding="utf-8")
        import_lines = [line for line in source.splitlines()
                        if re.match(r"\s*(import|from)\s+", line)]
        self.assertFalse(any("PySide6" in line for line in import_lines),
                         f"imports Qt detectados: {import_lines}")
        self.assertFalse(any(re.match(r"\s*(import|from)\s+ui\b", line)
                             for line in import_lines))
        # Y en runtime no exige Qt para lo esencial.
        for name in ("create_backup", "verify_backup", "list_backups",
                     "cleanup_old_backups", "validate_envelope_file"):
            self.assertTrue(callable(getattr(vb, name)))


class Bajo1OverflowTests(BackupTestBase):
    def test_inf_nan_default_safe(self) -> None:
        """BAJO-1: Infinity/-Infinity/NaN → defaults, sin excepción."""
        from core.config import sanitize_vault_backup_settings

        for weird in (float("inf"), float("-inf"), float("nan")):
            self.assertEqual(
                sanitize_vault_backup_settings({"count": weird}), (True, 5))
            self.assertEqual(vb.get_backup_settings({"vault_backup": {"count": weird}}),
                             (True, 5))

    def test_valid_and_out_of_range_unchanged(self) -> None:
        """BAJO-1: valores normales y fuera de rango conservan política."""
        from core.config import sanitize_vault_backup_settings

        self.assertEqual(sanitize_vault_backup_settings(
            {"enabled": False, "count": 3}), (False, 3))
        self.assertEqual(sanitize_vault_backup_settings({"count": 0}), (True, 5))
        self.assertEqual(sanitize_vault_backup_settings({"count": 99}), (True, 5))
        self.assertEqual(sanitize_vault_backup_settings({"count": "4"}), (True, 4))

    def test_backup_never_raises_on_invalid_count(self) -> None:
        """BAJO-1: create_backup con count infinito no propaga excepción."""
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            for weird in (float("inf"), float("-inf"), float("nan")):
                result = vb.create_backup(manager.vault_path, count=weird)  # type: ignore[arg-type]
                self.assertIn(result.status, ("created", "identical"))
            manager.add_entry("Otro", "u", "p")
            result = vb.cleanup_old_backups(
                vb.backup_dir_for_vault(manager.vault_path), keep=float("inf"))  # type: ignore[arg-type]
            # keep inválido → default 5, sin excepción.
            self.assertIsInstance(result, tuple)


class Bajo2LockKeyTests(BackupTestBase):
    def test_relative_and_absolute_share_lock(self) -> None:
        """BAJO-2: representaciones relativa/absoluta comparten lock."""
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "vault_backups"
            dest.mkdir()
            old = os.getcwd()
            os.chdir(tmp)
            try:
                self.assertIs(vb._dir_lock(Path("vault_backups")),
                              vb._dir_lock(dest))
            finally:
                os.chdir(old)

    def test_concurrent_different_spellings_excluded(self) -> None:
        """BAJO-2: dos hilos con distinta grafía no entran a la vez."""
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            dest = vb.backup_dir_for_vault(manager.vault_path)
            dest.mkdir(parents=True, exist_ok=True)
            old = os.getcwd()
            os.chdir(tmp)
            try:
                rel = Path("vault_backups")
                held = vb._dir_lock(rel)
                self.assertTrue(held.acquire(blocking=False))
                results: list = []
                try:
                    worker = threading.Thread(
                        target=lambda: results.append(
                            vb.create_backup(manager.vault_path, count=5)))
                    worker.start()
                    worker.join(timeout=15)
                    self.assertFalse(worker.is_alive(), "posible deadlock")
                finally:
                    held.release()
            finally:
                os.chdir(old)
            self.assertEqual(len(results), 1)
            self.assertEqual((results[0].status, results[0].reason),
                             ("skipped", "locked"))

    def test_lock_released_on_exception(self) -> None:
        """BAJO-2: el lock se libera aunque la operación lance."""
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            with mock.patch.object(vb, "_create_backup_exclusive",
                                   side_effect=RuntimeError("boom-ficticio")):
                with self.assertRaises(RuntimeError):
                    vb.create_backup(manager.vault_path, count=5)
            # El lock intra-proceso queda libre para la siguiente operación.
            self.assertTrue(
                vb._dir_lock(vb.backup_dir_for_vault(manager.vault_path)
                             ).acquire(blocking=False))
            vb._dir_lock(vb.backup_dir_for_vault(manager.vault_path)).release()


class Bajo3QuarantineTests(BackupTestBase):
    def _fail_final_verify(self):
        """Parchea verify_backup: falla solo la verificación post-rename."""
        real_verify = vb.verify_backup

        def _wrapper(path: Path, *, fernet=None):
            info = real_verify(path, fernet=fernet)
            if path.name.startswith(".bak-"):
                return info
            return vb.BackupInfo(path=info.path, created_at=info.created_at,
                                 size=info.size, sha256="0" * 64,
                                 status="corrupt", version=info.version,
                                 iterations=info.iterations)
        return mock.patch.object(vb, "verify_backup", side_effect=_wrapper)

    def test_q1_final_failure_quarantined(self) -> None:
        """1+2. Fallo post-rename → cuarentena, buenas intactas."""
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            pre = vb.create_backup(manager.vault_path, count=5)
            assert pre.path is not None
            manager.add_entry("Srv nuevo", "u", "p-nuevo")
            with self._fail_final_verify():
                result = vb.create_backup(manager.vault_path, count=1)
            self.assertEqual((result.status, result.reason), ("failed", "verify"))
            assert result.path is not None
            self.assertTrue(result.path.name.startswith(".quarantine-"))
            self.assertTrue(result.path.is_file())
            self.assertIn("cuarentena", result.detail)
            # La buena anterior sigue válida; la sospechosa no verifica.
            infos = vb.list_backups(pre.path.parent, verify=True)
            valid = [b for b in infos if b.status == "ok"]
            self.assertEqual(len(valid), 1)
            self.assertEqual(valid[0].path, pre.path)

    def test_q2_quarantine_excluded_everywhere(self) -> None:
        """5. Cuarentena excluida de listado, dedup y retención."""
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "vault_backups"
            dest.mkdir()
            suspect = dest / ".quarantine-20300101-000000-abcdef12.enc"
            suspect.write_bytes(b"{}")
            self.assertEqual(vb.list_backups(dest), [])
            self.assertEqual(vb.list_backups(dest, verify=True), [])
            removed, _ = vb.cleanup_old_backups(dest, keep=1)
            self.assertEqual(removed, 0)
            self.assertTrue(suspect.is_file())

    def test_q3_quarantine_collision(self) -> None:
        """3. Colisión de nombre de cuarentena → sufijo, sin sobrescribir."""
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            manager.add_entry("Srv nuevo", "u", "p-nuevo")
            sha = vb._file_sha256(manager.vault_path)
            dest = vb.backup_dir_for_vault(manager.vault_path)
            dest.mkdir(parents=True, exist_ok=True)
            with mock.patch.object(vb, "_utc_stamp", return_value="20300101-000000"):
                clash = dest / f".quarantine-20300101-000000-{sha[:8]}.enc"
                clash.write_bytes(b"OCUPADO")
                with self._fail_final_verify():
                    result = vb.create_backup(manager.vault_path, count=5)
            self.assertEqual(result.status, "failed")
            assert result.path is not None
            self.assertTrue(result.path.name.endswith("-1.enc"))
            self.assertEqual(clash.read_bytes(), b"OCUPADO")

    def test_q4_quarantine_move_fails(self) -> None:
        """4. Si la cuarentena falla: sin purgas, sospechoso excluido por verificación."""
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            pre = vb.create_backup(manager.vault_path, count=5)
            assert pre.path is not None
            manager.add_entry("Srv nuevo", "u", "p-nuevo")
            real_replace = os.replace
            calls: list = []

            def _replace_once(src, dst):
                calls.append((str(src), str(dst)))
                if len(calls) == 1:
                    return real_replace(src, dst)
                raise OSError(errno.EACCES, "Denied")

            with self._fail_final_verify(), mock.patch("os.replace",
                                                       side_effect=_replace_once):
                result = vb.create_backup(manager.vault_path, count=5)
            self.assertEqual((result.status, result.reason), ("failed", "verify"))
            # El archivo sospechoso sigue como vault-*.enc pero no verifica.
            assert result.path is not None
            self.assertTrue(result.path.is_file())
            self.assertIn("cuarentena", result.detail)
            infos = vb.list_backups(pre.path.parent, verify=True)
            valid = sorted(b.path for b in infos if b.status == "ok")
            # La copia buena anterior intacta; el archivo restante en disco
            # es una copia fiel (el fallo era simulado) y verifica como ok:
            # en un fallo real quedaría marcado como corrupto y excluido.
            self.assertIn(pre.path, valid)
            self.assertIn(result.path, valid)
            # Si el contenido fuese realmente malo, la verificación posterior
            # lo excluye aunque siga con nombre vault-*.enc:
            assert result.path is not None
            raw = result.path.read_bytes()
            result.path.write_bytes(raw[: len(raw) // 2])
            infos = vb.list_backups(pre.path.parent, verify=True)
            self.assertEqual([b.path for b in infos if b.status == "ok"],
                             [pre.path])

    def test_q7_dedup_ignores_quarantine(self) -> None:
        """7. Deduplicación ignora cuarentena con el mismo SHA."""
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            sha = vb._file_sha256(manager.vault_path)
            dest = vb.backup_dir_for_vault(manager.vault_path)
            dest.mkdir(parents=True, exist_ok=True)
            (dest / f".quarantine-20300101-000000-{sha[:8]}.enc").write_bytes(
                manager.vault_path.read_bytes())
            result = vb.create_backup(manager.vault_path, count=5)
            self.assertEqual(result.status, "created")

    def test_q8_rotation_keeps_quarantine_and_goods(self) -> None:
        """6+8. Rotación no toca cuarentena y conserva buenas."""
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp, entries=1)
            created: list = []
            for i in range(3):
                manager.add_entry(f"Srv {i}", "u", f"p-{i}")
                result = vb.create_backup(manager.vault_path, count=5)
                if result.status == "created":
                    assert result.path is not None
                    created.append(result.path)
            suspect = created[0].parent / ".quarantine-manual-ficticia.enc"
            suspect.write_bytes(b"sospechoso-ficticio")
            removed, errors = vb.cleanup_old_backups(created[0].parent, keep=1)
            self.assertEqual(errors, [])
            self.assertTrue(suspect.is_file())
            infos = vb.list_backups(created[0].parent, verify=True)
            self.assertGreaterEqual(len([b for b in infos if b.status == "ok"]), 1)


class Bajo4MessagesTests(BackupTestBase):
    def test_no_absolute_paths_in_errors(self) -> None:
        """BAJO-4: errores con usuario ficticio en ruta, sin filtrarlo."""
        with tempfile.TemporaryDirectory(prefix="ficticio-usuario-xyz-") as tmp:
            marker = "ficticio-usuario-xyz"
            self.assertIn(marker, tmp)
            # 1. Sin bóveda activa.
            missing = str(Path(tmp) / "vault.enc")
            result = vb.create_backup(missing, count=5)
            self.assertEqual((result.status, result.reason), ("skipped", "no_active"))
            self.assertNotIn(marker, result.detail)
            # 2. Fallo de temporal (ENOSPC).
            manager = _make_vault(tmp)
            manager.add_entry("Srv", "u", "p")
            with mock.patch("tempfile.mkstemp",
                            side_effect=OSError(errno.ENOSPC, "No space")):
                result = vb.create_backup(manager.vault_path, count=5)
            self.assertEqual((result.status, result.reason), ("failed", "nospace"))
            self.assertNotIn(marker, result.detail)
            self.assertNotIn(tmp, result.detail)
            # 3. Fallo de rename (EACCES).
            manager.add_entry("Srv2", "u", "p")
            with mock.patch("os.replace",
                            side_effect=OSError(errno.EACCES, "Denied")):
                result = vb.create_backup(manager.vault_path, count=5)
            self.assertEqual((result.status, result.reason), ("failed", "perm"))
            self.assertNotIn(marker, result.detail)
            self.assertNotIn(tmp, result.detail)


class WindowsLockRegressionTests(BackupTestBase):
    """Regresión CI Windows: sin os.fchmod el lock no debe lanzar ni
    filtrar el descriptor (en Windows el fd abierto además impedía
    borrar el TemporaryDirectory: WinError 32/267 en el cleanup)."""

    def test_nb_lock_without_fchmod(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            lock_path = Path(tmp) / "vault_backups" / "rotation.lock"

            def _no_fchmod(*_args, **_kwargs):
                raise AttributeError("module 'os' has no attribute 'fchmod'")

            with mock.patch.object(os, "fchmod", side_effect=_no_fchmod,
                                   create=True):
                handle = vb._try_nb_interprocess_lock(lock_path)
                self.assertIsNotNone(handle)
                # Mientras está adquirido, otro intento en este proceso
                # vía un segundo descriptor debe fallar (lock activo)…
                second = vb._try_nb_interprocess_lock(lock_path)
                self.assertIsNone(second)
                vb._release_nb_lock(handle)
                # …y tras liberar, el lock vuelve a adquirirse: el fd
                # no quedó filtrado ni el estado corrupto.
                again = vb._try_nb_interprocess_lock(lock_path)
                self.assertIsNotNone(again)
                vb._release_nb_lock(again)


if __name__ == "__main__":
    unittest.main()
