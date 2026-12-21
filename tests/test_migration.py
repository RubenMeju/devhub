"""Tests de migración segura (SOLO directorios temporales y datos ficticios).

Nunca tocan ~/.config, ~/.local/share ni %APPDATA%. Verifican:

- copiar, nunca mover (origen intacto);
- verificación SHA256;
- no sobrescribir destinos diferentes (conserva ambos);
- parada ante dos vault.enc diferentes;
- informe migration_report.json.
"""

from __future__ import annotations

import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.migration import (  # noqa: E402
    file_sha256,
    migrate_legacy_to_new,
    run_legacy_migration_if_needed,
)


def _make_legacy(base: Path, *, vault: bytes = b"VAULT-FICTICIO-1",
                 tasks: str = '{"version": 1, "tasks": []}',
                 config: str = '{"window": {}}') -> tuple[Path, Path]:
    legacy_data = base / "legacy_data"
    legacy_config = base / "legacy_config"
    legacy_data.mkdir(parents=True)
    legacy_config.mkdir(parents=True)
    (legacy_data / "vault.enc").write_bytes(vault)
    (legacy_data / "tasks.json").write_text(tasks, encoding="utf-8")
    (legacy_config / "config.json").write_text(config, encoding="utf-8")
    posters = legacy_data / "media_posters"
    posters.mkdir()
    (posters / "p1.jpg").write_bytes(b"POSTER-FICTICIO")
    return legacy_data, legacy_config


class MigrationTests(unittest.TestCase):
    def test_fresh_copy_verifies_sha_and_keeps_origin(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            legacy_data, legacy_config = _make_legacy(base)
            new_data = base / "new_data"
            new_config = base / "new_config"

            report = migrate_legacy_to_new(
                legacy_data, legacy_config, new_data, new_config
            )

            self.assertTrue(report["migrated"])
            self.assertFalse(report["needs_user_intervention"])
            # Copiado + verificado.
            for name in ("vault.enc", "tasks.json"):
                src, dst = legacy_data / name, new_data / name
                self.assertTrue(dst.is_file())
                self.assertEqual(file_sha256(src), file_sha256(dst))
            # Origen intacto (copiar, nunca mover).
            self.assertTrue((legacy_data / "vault.enc").is_file())
            self.assertTrue((legacy_config / "config.json").is_file())
            # Informe en destino, nunca en origen.
            self.assertTrue((new_data / "migration_report.json").is_file())
            self.assertFalse((legacy_data / "migration_report.json").exists())

    def test_identical_files_are_skipped(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            legacy_data, legacy_config = _make_legacy(base)
            new_data = base / "new_data"
            new_config = base / "new_config"
            migrate_legacy_to_new(legacy_data, legacy_config, new_data, new_config)

            second = migrate_legacy_to_new(
                legacy_data, legacy_config, new_data, new_config
            )
            statuses = {entry["file"]: entry["status"]
                        for entry in second["files"] if "file" in entry}
            self.assertEqual(statuses.get("vault.enc"), "skipped_identical")
            # El segundo informe no sobrescribe el primero.
            reports = list(new_data.glob("migration_report*.json"))
            self.assertGreaterEqual(len(reports), 2)

    def test_different_non_vault_preserves_both(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            legacy_data, legacy_config = _make_legacy(
                base, tasks='{"version": 1, "tasks": ["legacy"]}')
            new_data = base / "new_data"
            new_config = base / "new_config"
            new_data.mkdir(parents=True)
            (new_data / "tasks.json").write_text(
                '{"version": 1, "tasks": ["nuevo"]}', encoding="utf-8")

            report = migrate_legacy_to_new(
                legacy_data, legacy_config, new_data, new_config)

            self.assertFalse(report["needs_user_intervention"])
            # Destino intacto (no sobrescrito).
            self.assertIn("nuevo", (new_data / "tasks.json").read_text(encoding="utf-8"))
            # Legacy conservado bajo nombre alternativo.
            alt = new_data / "tasks.json.migrated-from-legacy"
            self.assertTrue(alt.is_file())
            self.assertIn("legacy", alt.read_text(encoding="utf-8"))
            # Origen intacto.
            self.assertIn("legacy", (legacy_data / "tasks.json").read_text(encoding="utf-8"))

    def test_two_different_vaults_stop_migration(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            legacy_data, legacy_config = _make_legacy(base, vault=b"VAULT-A")
            new_data = base / "new_data"
            new_config = base / "new_config"
            new_data.mkdir(parents=True)
            (new_data / "vault.enc").write_bytes(b"VAULT-B-DIFERENTE")

            report = migrate_legacy_to_new(
                legacy_data, legacy_config, new_data, new_config)

            self.assertTrue(report["needs_user_intervention"])
            self.assertTrue(report["vault_conflict"])
            # Ninguna bóveda tocada: ambas intactas, sin copias extra.
            self.assertEqual((legacy_data / "vault.enc").read_bytes(), b"VAULT-A")
            self.assertEqual((new_data / "vault.enc").read_bytes(), b"VAULT-B-DIFERENTE")
            leftovers = list(new_data.glob("vault.enc.migrated-from-legacy*"))
            self.assertEqual(leftovers, [])

    def test_same_dirs_is_noop(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / "same"
            directory.mkdir()
            report = migrate_legacy_to_new(directory, directory, directory, directory)
            self.assertFalse(report["migrated"])
            self.assertEqual(report["reason"], "same_dirs_noop")

    def test_symlinked_source_file_is_skipped(self) -> None:
        if os.name == "nt":
            self.skipTest("symlinks POSIX")
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            legacy_data, legacy_config = _make_legacy(base)
            outside = base / "outside.json"
            outside.write_text('{"secreto": "fuera del arbol"}', encoding="utf-8")
            # tasks.json pasa a ser un enlace a fuera del árbol legacy.
            (legacy_data / "tasks.json").unlink()
            os.symlink(outside, legacy_data / "tasks.json")
            new_data = base / "new_data"
            new_config = base / "new_config"

            report = migrate_legacy_to_new(
                legacy_data, legacy_config, new_data, new_config
            )
            statuses = {e["file"]: e["status"] for e in report["files"]}
            self.assertEqual(statuses["tasks.json"], "skipped_symlink")
            self.assertFalse((new_data / "tasks.json").exists())

    def test_run_helper_marks_completion_and_skips_second_pass(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            legacy_data, legacy_config = _make_legacy(base)
            new_data = base / "new_data"
            new_config = base / "new_config"

            first = run_legacy_migration_if_needed(
                legacy_data_dir=legacy_data, legacy_config_dir=legacy_config,
                new_data_dir=new_data, new_config_dir=new_config,
            )
            self.assertIsNotNone(first)
            self.assertTrue((new_data / "migration_completed.json").is_file())
            second = run_legacy_migration_if_needed(
                legacy_data_dir=legacy_data, legacy_config_dir=legacy_config,
                new_data_dir=new_data, new_config_dir=new_config,
            )
            self.assertIsNone(second)

    def test_run_helper_noop_when_same(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / "same"
            directory.mkdir()
            result = run_legacy_migration_if_needed(
                legacy_data_dir=directory, legacy_config_dir=directory,
                new_data_dir=directory, new_config_dir=directory,
            )
            self.assertIsNone(result)


class AtomicMigrationTests(unittest.TestCase):
    """Fase 4: copias atómicas (sin destino truncado) y permisos 0700/0600."""

    def test_fresh_copy_permissions_are_private(self) -> None:
        if os.name == "nt":
            self.skipTest("permisos POSIX no aplican en Windows")
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            legacy_data, legacy_config = _make_legacy(base)
            new_data = base / "new_data"
            new_config = base / "new_config"

            migrate_legacy_to_new(
                legacy_data, legacy_config, new_data, new_config
            )

            for directory in (new_data, new_config):
                mode = stat.S_IMODE(directory.stat().st_mode)
                self.assertEqual(mode, 0o700, directory)
            for name in ("vault.enc", "migration_report.json"):
                mode = stat.S_IMODE((new_data / name).stat().st_mode)
                self.assertEqual(mode, 0o600, name)
            # El árbol de pósters también llegó por la ruta atómica.
            self.assertEqual(
                (new_data / "media_posters" / "p1.jpg").read_bytes(),
                b"POSTER-FICTICIO",
            )

    def test_interrupted_copy_leaves_no_truncated_destination(self) -> None:
        def flaky_copy(fsrc, fdst, length=0):
            fdst.write(b"PARCIAL")
            raise OSError("corte simulado a mitad de copia")

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            legacy_data, legacy_config = _make_legacy(base)
            new_data = base / "new_data"
            new_config = base / "new_config"

            with mock.patch("shutil.copyfileobj", flaky_copy):
                report = migrate_legacy_to_new(
                    legacy_data, legacy_config, new_data, new_config
                )

            self.assertGreaterEqual(report["errors"], 1)
            # Sin destino truncado a medias (bug pre-Fase 4: ese resto
            # bloqueaba la siguiente pasada como falso conflicto).
            self.assertFalse((new_data / "vault.enc").exists())
            # Ni temporales abandonados en el directorio destino.
            self.assertEqual(list(new_data.glob(".atomic-*")), [])
            # Origen intacto, siempre.
            self.assertEqual(
                (legacy_data / "vault.enc").read_bytes(),
                b"VAULT-FICTICIO-1",
            )


if __name__ == "__main__":
    unittest.main()
