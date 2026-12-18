"""Tests de ``core.storage_info`` (rescatados de
``test_fase4_appearance_storage`` en la poda Fase 0).

Medición de almacenamiento, huérfanos y limpiezas en directorios
sintéticos: los ficheros ``*.corrupt-*`` son intocables y las limpiezas
solo borran contenido regenerable (caché/pósters huérfanos), nunca la
bóveda ni el historial. Sin Qt, sin datos reales.
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


class StorageInfoTests(unittest.TestCase):
    def _layout(self, tmp: str) -> tuple[Path, Path]:
        config_dir = Path(tmp) / "config"
        data_dir = Path(tmp) / "data"
        config_dir.mkdir()
        data_dir.mkdir()
        (config_dir / "config.json").write_text("{}", encoding="utf-8")
        (data_dir / "tasks.json").write_text("[]", encoding="utf-8")
        (data_dir / "media_history.json").write_text(
            json.dumps({"version": 1, "items": []}), encoding="utf-8"
        )
        (data_dir / "media_tmdb_cache.json").write_text(
            json.dumps({"abc123": {"title": "X"}}), encoding="utf-8"
        )
        posters = data_dir / "media_posters"
        posters.mkdir()
        (posters / "abc123.jpg").write_bytes(b"\x00" * 100)
        (posters / "huerfano.jpg").write_bytes(b"\x00" * 50)
        (data_dir / "x.corrupt-20240101-000000").write_bytes(b"resto")
        backups = data_dir / "vault_backups"
        backups.mkdir()
        (backups / "vault-20240101-000000-deadbeef.enc").write_bytes(b"\x00" * 10)
        return config_dir, data_dir

    def test_collect_lists_everything(self) -> None:
        from core import storage_info

        with tempfile.TemporaryDirectory() as tmp:
            config_dir, data_dir = self._layout(tmp)
            info = storage_info.collect_storage_info(config_dir, data_dir)
            keys = {e["key"] for e in info["entries"]}
            self.assertTrue(
                {"config", "tasks", "history", "tmdb_cache",
                 "posters", "backups"}.issubset(keys)
            )
            self.assertIsNotNone(info["total_bytes"])
            self.assertGreater(info["total_bytes"], 0)
            # .corrupt-* detectado pero jamás en limpieza.
            self.assertEqual(len(info["corrupt_files"]), 1)

    def test_missing_files_reported_not_invented(self) -> None:
        from core import storage_info

        with tempfile.TemporaryDirectory() as tmp:
            info = storage_info.collect_storage_info(
                Path(tmp) / "c", Path(tmp) / "d")
            self.assertIsNone(info["total_bytes"])
            for entry in info["entries"]:
                self.assertFalse(entry["exists"])

    def test_format_bytes(self) -> None:
        from core.storage_info import format_bytes

        self.assertEqual(format_bytes(None), "—")
        self.assertEqual(format_bytes(-5), "—")
        self.assertEqual(format_bytes(512), "512 B")
        self.assertIn("KB", format_bytes(2048))
        self.assertIn("MB", format_bytes(3 * 1024 * 1024))

    def test_orphans_respect_references(self) -> None:
        from core import storage_info

        with tempfile.TemporaryDirectory() as tmp:
            _config_dir, data_dir = self._layout(tmp)
            posters = data_dir / "media_posters"
            referenced = storage_info.referenced_poster_names(
                [{"path": "/no/existe/peli.mkv"}],
                [],
                {"abc123": {"title": "X"}},
            )
            self.assertIn("abc123.jpg", referenced)
            orphans = storage_info.find_orphan_posters(posters, referenced)
            names = [p.name for p in orphans]
            self.assertIn("huerfano.jpg", names)
            self.assertNotIn("abc123.jpg", names)
            # .corrupt-* nunca es huérfano (aunque esté en pósters).
            (posters / "z.corrupt-1").write_bytes(b"r")
            self.assertNotIn(
                "z.corrupt-1",
                [p.name for p in storage_info.find_orphan_posters(
                    posters, referenced)],
            )

    def test_clean_cache_deletes_only_cache(self) -> None:
        from core import storage_info

        with tempfile.TemporaryDirectory() as tmp:
            _config_dir, data_dir = self._layout(tmp)
            cache = data_dir / "media_tmdb_cache.json"
            tasks = data_dir / "tasks.json"
            result = storage_info.clean_tmdb_cache(cache)
            self.assertTrue(result["deleted"])
            self.assertFalse(cache.exists())
            self.assertTrue(tasks.exists())  # intacto
            again = storage_info.clean_tmdb_cache(cache)
            self.assertFalse(again["deleted"])

    def test_clean_posters_refuses_unsafe(self) -> None:
        from core import storage_info

        with tempfile.TemporaryDirectory() as tmp:
            _config_dir, data_dir = self._layout(tmp)
            posters = data_dir / "media_posters"
            target = posters / "huerfano.jpg"
            vault_like = data_dir / "vault.enc"
            vault_like.write_bytes(b"secreto")
            result = storage_info.clean_poster_files(
                [target, vault_like, data_dir / "media_history.json",
                 Path("/etc/passwd"), posters / "x.corrupt-1",
                 posters / "nota.txt"],
                posters,
            )
            self.assertEqual(result["deleted"], ["huerfano.jpg"])
            self.assertFalse(target.exists())
            self.assertTrue(vault_like.exists())
            self.assertTrue((data_dir / "media_history.json").exists())
            self.assertEqual(len(result["refused"]), 5)


if __name__ == "__main__":
    unittest.main()
