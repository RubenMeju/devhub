"""Integración 2E.3: L1/L3/L4/L5 + migración (datos ficticios, dirs temporales)."""

from __future__ import annotations

import copy
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

FAKE_PASSWORD = "ficticia-maestra-2e3-harness-12345"
FAKE_KEY = "tmdb-ficticia-2e3-aaaa-harness"


def _write(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


class Config2E3Tests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cfg_patch = mock.patch("core.config.CONFIG_FILE", self.root / "config.json")
        self.cfg_patch.start()
        import core.config as C

        self.C = C

    def tearDown(self) -> None:
        self.cfg_patch.stop()
        self.tmp.cleanup()

    def test_01_save_strips_legacy_without_mutating_caller(self) -> None:
        cfg = {"media": {"movies_folder": "x", "tmdb_api_key": FAKE_KEY}, "otro": 1}
        before = copy.deepcopy(cfg)
        res = self.C.save_config(cfg)
        self.assertEqual(res.state, "REPLACED_VERIFIED")
        self.assertEqual(cfg, before)  # no muta al llamante
        on_disk = json.loads((self.root / "config.json").read_text())
        self.assertNotIn("tmdb_api_key", on_disk["media"])
        self.assertEqual(on_disk["media"]["movies_folder"], "x")
        self.assertEqual(on_disk["otro"], 1)

    def test_02_save_strips_empty_key(self) -> None:
        self.C.save_config({"media": {"tmdb_api_key": ""}})
        on_disk = json.loads((self.root / "config.json").read_text())
        self.assertNotIn("tmdb_api_key", on_disk.get("media", {}))

    def test_03_stale_dict_cannot_resurrect(self) -> None:
        from core.tmdb_legacy_migration import detect_legacy_key, migrate_legacy_key
        from core.tmdb_key_store import TmdbKeyStore
        from core.vault_manager import VaultManager

        _write(
            self.root / "config.json",
            {"media": {"movies_folder": "x", "tmdb_api_key": FAKE_KEY}},
        )
        stale = json.loads((self.root / "config.json").read_text())
        vault = VaultManager(self.root / "vault.enc")
        vault.create(FAKE_PASSWORD)
        store = TmdbKeyStore(vault)
        res = migrate_legacy_key(vault, store, self.root / "config.json")
        self.assertEqual(res.status.name, "COMPLETED")
        # Escritor obsoleto vía save_config ya no resucita (L1).
        self.C.save_config(stale)
        self.assertEqual(
            detect_legacy_key(self.root / "config.json").status.name, "NOT_FOUND"
        )
        self.assertTrue(store.has_key())

    def test_04_concurrent_writers_preserve_prefs(self) -> None:
        self.C.save_config({"media": {"movies_folder": "A", "series_folder": "B"}})
        barrier = threading.Barrier(2)

        def w1():
            barrier.wait(timeout=10)
            self.C.update_config(lambda c: c["media"].__setitem__("movies_folder", "A2"))

        def w2():
            barrier.wait(timeout=10)
            self.C.update_config(lambda c: c["media"].__setitem__("series_folder", "B2"))

        ts = [threading.Thread(target=w) for w in (w1, w2)]
        [t.start() for t in ts]
        [t.join(timeout=30) for t in ts]
        d = json.loads((self.root / "config.json").read_text())
        self.assertEqual(d["media"]["movies_folder"], "A2")
        self.assertEqual(d["media"]["series_folder"], "B2")
        self.assertNotIn("tmdb_api_key", d["media"])

    def test_05_mutator_exception_writes_nothing(self) -> None:
        self.C.save_config({"media": {"movies_folder": "A"}})
        before = (self.root / "config.json").read_bytes()

        def bad(c):
            c["media"]["movies_folder"] = "XXX"
            raise RuntimeError("ficticio")

        with self.assertRaises(self.C.ConfigWriteError):
            self.C.update_config(bad)
        self.assertEqual((self.root / "config.json").read_bytes(), before)

    def test_06_purge_variadic(self) -> None:
        a = {"media": {"tmdb_api_key": "k"}}
        b = a  # alias
        c = {"media": {}}
        self.assertTrue(self.C.purge_legacy_key_from_memory(a, b, c, None, 42))
        self.assertNotIn("tmdb_api_key", a["media"])
        self.assertFalse(self.C.purge_legacy_key_from_memory({"media": {}}))

    def test_07_malformed_never_overwrites(self) -> None:
        (self.root / "config.json").write_bytes(b"{no json,,,")
        mtime = (self.root / "config.json").stat().st_mtime_ns
        with self.assertRaises(self.C.ConfigMalformedError):
            self.C.update_config(lambda c: None)
        self.assertEqual((self.root / "config.json").stat().st_mtime_ns, mtime)

    def test_08_symlink_refused(self) -> None:
        target = self.root / "real.json"
        _write(target, {"media": {"tmdb_api_key": FAKE_KEY}})
        link = self.root / "config.json"
        try:
            os.symlink(str(target), str(link))
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"symlinks no soportados: {exc}")
        # B-3: excepciones exactas; el archivo (enlace) permanece intacto.
        with self.assertRaises(self.C.SymlinkRefusedError):
            self.C.save_config({"media": {"x": 1}})
        with self.assertRaises(self.C.SymlinkRefusedError):
            self.C.update_config(lambda c: None)
        self.assertTrue(link.is_symlink())

    def test_09_broken_final_symlink_refused(self) -> None:
        link = self.root / "config.json"
        try:
            os.symlink(str(self.root / "no-existe.json"), str(link))
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"symlinks no soportados: {exc}")
        with self.assertRaises(self.C.SymlinkRefusedError):
            self.C.save_config({"media": {"x": 1}})
        with self.assertRaises(self.C.SymlinkRefusedError):
            self.C.update_config(lambda c: None)
        # El enlace roto no se convierte en primera escritura.
        self.assertTrue(link.is_symlink())

    def test_10_stable_parent_symlink_allowed(self) -> None:
        realdir = self.root / "real-cfg"
        realdir.mkdir()
        linkdir = self.root / "enlace-cfg"
        try:
            os.symlink(str(realdir), str(linkdir))
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"symlinks no soportados: {exc}")
        linked = linkdir / "config.json"
        with mock.patch("core.config.CONFIG_FILE", linked):
            res = self.C.save_config({"media": {"movies_folder": "x"}})
            self.assertEqual(res.state, "REPLACED_VERIFIED")
            on_disk = json.loads((realdir / "config.json").read_text())
            self.assertNotIn("tmdb_api_key", on_disk.get("media", {}))
            self.assertEqual(on_disk["media"]["movies_folder"], "x")
            _fresh, res2 = self.C.update_config(
                lambda c: c["media"].__setitem__("series_folder", "y")
            )
            self.assertEqual(res2.state, "REPLACED_VERIFIED")
            self.assertEqual(
                json.loads((realdir / "config.json").read_text())["media"][
                    "series_folder"
                ],
                "y",
            )

    def test_11_parent_swap_rejected(self) -> None:
        realdir = self.root / "real-cfg"
        realdir.mkdir()
        otherdir = self.root / "otro-cfg"
        otherdir.mkdir()
        link = self.root / "enlace-cfg"
        try:
            os.symlink(str(realdir), str(link))
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"symlinks no soportados: {exc}")
        linked = link / "config.json"
        with mock.patch("core.config.CONFIG_FILE", linked):
            self.C.save_config({"media": {"movies_folder": "orig"}})
            original = (realdir / "config.json").read_bytes()
            real_protect = self.C._protect_file

            def swapping_protect(path):
                ok, msg = real_protect(path)
                try:
                    os.unlink(str(link))
                except OSError:
                    pass
                os.symlink(str(otherdir), str(link))
                return ok, msg

            with mock.patch.object(
                self.C, "_protect_file", side_effect=swapping_protect
            ):
                with self.assertRaises(self.C.SymlinkRefusedError):
                    self.C.save_config({"media": {"movies_folder": "nuevo"}})
            # El original permanece intacto; no se afirma éxito.
            self.assertEqual((realdir / "config.json").read_bytes(), original)

    def test_12_escape_outside_allowed_dir_rejected(self) -> None:
        import core.config_lock as L

        allowed = self.root / "cfg-permitida"
        allowed.mkdir()
        outside = self.root / "fuera"
        outside.mkdir()
        link = allowed / "enlace"
        try:
            os.symlink(str(outside), str(link))
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"symlinks no soportados: {exc}")
        with self.assertRaises(L.SymlinkRefusedError):
            L.resolve_config_path(link / "config.json", allowed_dir=allowed)
        # Dentro del permitido con padre estable: permitido.
        ok = allowed / "sub"
        ok.mkdir()
        real_file, _parent = L.resolve_config_path(
            ok / "config.json", allowed_dir=allowed
        )
        self.assertTrue(str(real_file).startswith(str(allowed)))

    def test_13_save_inside_mutator_fails_fast(self) -> None:
        import time

        self.C.save_config({"media": {"movies_folder": "A"}})
        before = (self.root / "config.json").read_bytes()
        start = time.monotonic()

        def evil(c) -> None:
            c["media"]["movies_folder"] = "B"
            self.C.save_config(c)

        with self.assertRaises(self.C.ConfigWriteError):
            self.C.update_config(evil)
        self.assertLess(time.monotonic() - start, 1.0)
        self.assertEqual((self.root / "config.json").read_bytes(), before)
        # La guarda se libera: una actualización normal posterior funciona.
        fresh, res = self.C.update_config(
            lambda c: c["media"].__setitem__("movies_folder", "C")
        )
        self.assertEqual(res.state, "REPLACED_VERIFIED")
        self.assertEqual(fresh["media"]["movies_folder"], "C")

    def test_14_update_inside_mutator_fails_fast(self) -> None:
        import time

        self.C.save_config({"media": {"movies_folder": "A"}})
        before = (self.root / "config.json").read_bytes()
        start = time.monotonic()

        def evil(c) -> None:
            self.C.update_config(lambda d: None)

        with self.assertRaises(self.C.ConfigWriteError):
            self.C.update_config(evil)
        self.assertLess(time.monotonic() - start, 1.0)
        self.assertEqual((self.root / "config.json").read_bytes(), before)

    def test_15_cross_module_exception_identity(self) -> None:
        import core.config_lock as L
        import core.tmdb_legacy_migration as M

        # B-4: identidad y captura cruzada preservando compatibilidad.
        self.assertTrue(issubclass(M.SymlinkRefusedError, L.SymlinkRefusedError))
        self.assertTrue(issubclass(M.ConfigWriteError, L.ConfigWriteError))
        self.assertTrue(issubclass(M.SymlinkRefusedError, M.MigrationError))
        self.assertTrue(issubclass(M.ConfigWriteError, M.MigrationError))
        with self.assertRaises(L.SymlinkRefusedError):
            raise M.SymlinkRefusedError("ficticio")
        with self.assertRaises(L.ConfigWriteError):
            raise M.ConfigWriteError("ficticio")


if __name__ == "__main__":
    unittest.main()
