"""P1-fix: _persist_meta propaga el fallo de save_tmdb_record.

Sin red, sin bóveda/config reales: bóvedas y cachés ficticias en tmp,
TMDB y descargas simulados con mocks. Verifica que un guardado fallido
no se marque como satisfactorio.
"""

from __future__ import annotations

import base64
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

FAKE_PASSWORD = "ficticia-persist-meta-1"
FAKE_KEY = "tmdb-ficticia-persist-meta"
PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


def _make_store(tmp, password: str = FAKE_PASSWORD):
    from core.tmdb_key_store import TmdbKeyStore
    from core.vault_manager import VaultManager

    manager = VaultManager(str(Path(tmp) / "vault.enc"))
    manager.create(password)
    return TmdbKeyStore(manager), manager


def _details(title="Peli Oficial"):
    return {
        "tmdb_id": 11, "title": title, "year": 2021,
        "overview": "ov", "rating": 7.0, "genres": [],
        "poster_url": "/p.jpg",
    }


def _make_downloader(root: Path, store, snap):
    from core.media_manager import MediaManager
    from core.poster_downloader import PosterDownloader

    return PosterDownloader(
        MediaManager(history_path=root / "h.json"), [root],
        snapshot=snap, store=store, poster_dir=root / "posters",
    )


class PersistMetaPropagationTests(unittest.TestCase):
    def _patch_common(self, root: Path, save_result: bool):
        from core import media_manager as mm

        cache = mock.patch.object(mm, "MEDIA_TMDB_CACHE_FILE", root / "c.json")
        save = mock.patch(
            "core.poster_downloader.save_tmdb_record",
            return_value=save_result,
        )
        query = mock.patch(
            "core.poster_downloader.PosterDownloader._query_tmdb",
            return_value=_details(),
        )
        sleep = mock.patch.object(
            __import__("core.poster_downloader", fromlist=["PosterDownloader"]).PosterDownloader,
            "_sleep_interruptible", return_value=True,
        )
        fetch = mock.patch(
            "core.poster_downloader._fetch_image_bytes",
            return_value=base64.b64decode(PNG_B64),
        )
        write = mock.patch(
            "core.poster_downloader._write_image_bytes", return_value=True
        )
        details = mock.patch(
            "core.tmdb_client.TMDBClient.find_details",
            return_value=_details(),
        )
        return cache, save, query, sleep, fetch, write, details

    def _start(self, patches):
        entered = [p.start() for p in patches]
        self.addCleanup(lambda: [p.stop() for p in patches])
        return entered

    def test_movie_save_ok_no_error(self) -> None:
        from core import media_manager as mm

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store, _m = _make_store(tmp)
            store.set_key(FAKE_KEY)
            snap = store.acquire_snapshot()
            dl = _make_downloader(root, store, snap)
            patches = self._patch_common(root, True)
            self._start(patches)
            mm._clear_tmdb_memory_cache()
            item = {"id": "k1", "title": "Vieja", "kind": "movie",
                    "path": "/tmp/Peli (2021).mkv"}
            errors: list = []
            ok = dl._resolve_movie(None, item, 0, 1, [], [], errors)
            self.assertTrue(ok)
            self.assertEqual(errors, [])
            self.assertEqual(item["title"], "Peli Oficial")

    def test_movie_save_fails_reports_error(self) -> None:
        from core import media_manager as mm

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store, _m = _make_store(tmp)
            store.set_key(FAKE_KEY)
            snap = store.acquire_snapshot()
            dl = _make_downloader(root, store, snap)
            patches = self._patch_common(root, False)
            started = self._start(patches)
            save_mock = started[1]
            mm._clear_tmdb_memory_cache()
            item = {"id": "k1", "title": "Vieja", "kind": "movie",
                    "path": "/tmp/Peli (2021).mkv"}
            errors: list = []
            ok = dl._resolve_movie(None, item, 0, 1, [], [], errors)
            # No se detiene el lote, pero el fallo queda registrado.
            self.assertTrue(ok)
            self.assertEqual(len(errors), 1)
            self.assertIn("caché TMDB", errors[0])
            # Coherencia en memoria: el overlay se aplicó igual.
            self.assertEqual(item["title"], "Peli Oficial")
            # Se intentó persistir exactamente una vez.
            self.assertEqual(save_mock.call_count, 1)
            # Nada persistido de verdad (save simulado en fallo).
            self.assertFalse((root / "c.json").exists())

    def test_show_save_fails_reports_once_and_saves_all(self) -> None:
        from core import media_manager as mm

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store, _m = _make_store(tmp)
            store.set_key(FAKE_KEY)
            snap = store.acquire_snapshot()
            dl = _make_downloader(root, store, snap)
            patches = self._patch_common(root, False)
            started = self._start(patches)
            save_mock = started[1]
            mm._clear_tmdb_memory_cache()
            episodes = [
                {"id": "e1", "title": "S", "kind": "series",
                 "show": "Show", "show_key": "sk"},
                {"id": "e2", "title": "S", "kind": "series",
                 "show": "Show", "show_key": "sk"},
            ]
            errors: list = []
            ok = dl._resolve_show(None, "sk", episodes, 0, 1, [], [], errors)
            self.assertTrue(ok)
            self.assertEqual(len(errors), 1)
            self.assertIn("caché TMDB", errors[0])
            # Sin cortocircuito: clave del show + ambos episodios.
            self.assertEqual(save_mock.call_count, 3)

    def test_show_save_ok_no_error(self) -> None:
        from core import media_manager as mm

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store, _m = _make_store(tmp)
            store.set_key(FAKE_KEY)
            snap = store.acquire_snapshot()
            dl = _make_downloader(root, store, snap)
            self._start(self._patch_common(root, True))
            mm._clear_tmdb_memory_cache()
            episodes = [
                {"id": "e1", "title": "S", "kind": "series",
                 "show": "Show", "show_key": "sk"},
            ]
            errors: list = []
            ok = dl._resolve_show(None, "sk", episodes, 0, 1, [], [], errors)
            self.assertTrue(ok)
            self.assertEqual(errors, [])

    def test_single_poster_save_fails_returns_error(self) -> None:
        from core import media_manager as mm
        from core.poster_downloader import PosterDownloader

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store, _m = _make_store(tmp)
            store.set_key(FAKE_KEY)
            snap = store.acquire_snapshot()
            patches = self._patch_common(root, False)
            self._start(patches)
            mm._clear_tmdb_memory_cache()
            item = {"id": "k9", "title": "Peli", "kind": "movie",
                    "path": "/tmp/Peli (2021).mkv"}
            res = PosterDownloader._download_single_poster(
                dict(item), snap, store, poster_dir=root / "p"
            )
            self.assertFalse(res.get("downloaded"))
            self.assertIn("caché TMDB", str(res.get("error")))

    def test_single_poster_save_ok_downloads(self) -> None:
        from core import media_manager as mm
        from core.poster_downloader import PosterDownloader

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store, _m = _make_store(tmp)
            store.set_key(FAKE_KEY)
            snap = store.acquire_snapshot()
            patches = self._patch_common(root, True)
            self._start(patches)
            mm._clear_tmdb_memory_cache()
            with mock.patch(
                "core.poster_downloader.save_tmdb_record",
                return_value=True,
            ):
                item = {"id": "k9", "title": "Peli", "kind": "movie",
                        "path": "/tmp/Peli (2021).mkv"}
                res = PosterDownloader._download_single_poster(
                    dict(item), snap, store, poster_dir=root / "p"
                )
            self.assertTrue(res.get("downloaded"), res)
            self.assertIsNone(res.get("error"))

    def test_show_poster_save_fails_returns_error(self) -> None:
        from core import media_manager as mm
        from core.poster_downloader import PosterDownloader

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store, _m = _make_store(tmp)
            store.set_key(FAKE_KEY)
            snap = store.acquire_snapshot()
            with mock.patch.object(mm, "MEDIA_TMDB_CACHE_FILE", root / "c.json"):
                mm._clear_tmdb_memory_cache()
                with (
                    mock.patch(
                        "core.poster_downloader.save_tmdb_record",
                        return_value=False,
                    ),
                    mock.patch(
                        "core.tmdb_client.TMDBClient.find_details",
                        return_value=_details("Show Oficial"),
                    ),
                ):
                    res = PosterDownloader._download_show_poster(
                        "sk", "Show", snap, store, poster_dir=root / "p"
                    )
            self.assertFalse(res.get("downloaded"))
            self.assertIn("caché TMDB", str(res.get("error")))


if __name__ == "__main__":
    unittest.main()
