"""M-5: concurrencia migración ∥ guardado (ficticio, dirs temporales).

Presupuesto documentado: el guardado espera hasta 5 s el lock compartido;
la migración lo intenta de forma no bloqueante. La sección crítica de la
migración incluye backup + escritura en bóveda verificada + limpieza, por
diseño (no se acorta): un guardado concurrente puede agotar su espera y
debe fallar de forma tipada sin perder preferencias.
"""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

FAKE_PASSWORD = "ficticia-maestra-m5-harness-12345"
FAKE_KEY = "tmdb-ficticia-m5-aaaa-harness"


def _write(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def _legacy(extra: dict | None = None) -> dict:
    media = {
        "movies_folder": "/tmp/ficticio/pelis",
        "tmdb_api_key": FAKE_KEY,
        "download_posters": True,
    }
    cfg: dict = {
        "close_to_tray": True,
        "window": {"width": 950},
        "media": media,
    }
    if extra:
        cfg.update(extra)
    return cfg


class MigrationConcurrencyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cfg = self.root / "config.json"
        self.patch = mock.patch("core.config.CONFIG_FILE", self.cfg)
        self.patch.start()

    def tearDown(self) -> None:
        self.patch.stop()
        self.tmp.cleanup()

    def test_completed_preserves_unrelated_pref(self) -> None:
        from core.tmdb_key_store import TmdbKeyStore
        from core.tmdb_legacy_migration import migrate_legacy_key
        from core.vault_manager import VaultManager

        _write(self.cfg, _legacy())
        vault = VaultManager(self.root / "vault.enc")
        vault.create(FAKE_PASSWORD)
        store = TmdbKeyStore(vault)
        result = migrate_legacy_key(vault, store, self.cfg)
        self.assertEqual(
            result.status.name, "COMPLETED",
            msg=f"{result.message} / {result.protection_warning}")
        # Clave verificada en la bóveda y eliminada del activo.
        self.assertTrue(store.has_key())
        self.assertEqual(store.get_key(), FAKE_KEY)
        final = json.loads(self.cfg.read_text(encoding="utf-8"))
        self.assertNotIn("tmdb_api_key", final.get("media", {}))
        # Preferencia ajena conservada (no last-writer-wins).
        self.assertTrue(final["close_to_tray"])
        self.assertEqual(final["window"], {"width": 950})
        # Backup protegido conservado Y con la clave (es su función:
        # recuperación), distinto del activo ya limpio.
        assert result.backup_path is not None
        self.assertTrue(result.backup_path.is_file())
        stored = json.loads(result.backup_path.read_text(encoding="utf-8"))
        self.assertEqual(stored["media"]["tmdb_api_key"], FAKE_KEY)

    def test_migration_reports_conflict_under_held_lock(self) -> None:
        from core.config_lock import _process_lock_for
        from core.tmdb_key_store import TmdbKeyStore
        from core.tmdb_legacy_migration import migrate_legacy_key
        from core.vault_manager import VaultManager

        _write(self.cfg, _legacy())
        vault = VaultManager(self.root / "vault.enc")
        vault.create(FAKE_PASSWORD)
        store = TmdbKeyStore(vault)
        with _process_lock_for(self.cfg):
            result = migrate_legacy_key(vault, store, self.cfg)
        self.assertEqual(result.status.name, "CONCURRENCY_CONFLICT")
        # Nada irreversible: origen intacto, bóveda vacía, reintentable.
        self.assertFalse(store.has_key())
        final = json.loads(self.cfg.read_text(encoding="utf-8"))
        self.assertEqual(final["media"]["tmdb_api_key"], FAKE_KEY)
        self.assertTrue(final["close_to_tray"])
        again = migrate_legacy_key(vault, store, self.cfg)
        self.assertEqual(
            again.status.name, "COMPLETED",
            msg=f"{again.message} / {again.protection_warning}")

    def test_update_times_out_under_held_lock(self) -> None:
        import time

        import core.config as C

        _write(self.cfg, {"media": {"movies_folder": "A"}})
        from core.config_lock import _process_lock_for

        errors: list = []
        holder = _process_lock_for(self.cfg)
        self.assertTrue(holder.acquire(blocking=False))
        try:

            def writer() -> None:
                try:
                    C.update_config(
                        lambda c: c["media"].__setitem__("movies_folder", "B")
                    )
                except Exception as exc:  # noqa: BLE001 - se registra
                    errors.append(exc)

            start = time.monotonic()
            thread = threading.Thread(target=writer)
            thread.start()
            thread.join(timeout=15)
            elapsed = time.monotonic() - start
            self.assertFalse(thread.is_alive())
        finally:
            holder.release()
        # Presupuesto: espera acotada ~5 s y fallo tipado, disco intacto.
        self.assertEqual(len(errors), 1)
        self.assertIsInstance(errors[0], C.ConfigLockTimeout)
        self.assertLess(elapsed, 15)
        final = json.loads(self.cfg.read_text(encoding="utf-8"))
        self.assertEqual(final["media"]["movies_folder"], "A")


if __name__ == "__main__":
    unittest.main()
