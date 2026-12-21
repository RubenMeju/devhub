"""Pruebas Fase 2C: protección completa de la API key TMDB.

Todo ficticio: bóvedas, contraseñas y claves en directorios temporales,
HTTP simulado con mocks, QApplication offscreen. Nunca se toca la bóveda
real, la config real, la red ni AppImages. Sin QThread.terminate().
"""

from __future__ import annotations

import base64
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

FAKE_PASSWORD = "ficticia-2c-maestra-harness"
FAKE_KEY = "tmdb-ficticia-2c-aaaa-harness"
FAKE_KEY_B = "tmdb-ficticia-2c-bbbb-harness"
PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


def _make_store(tmp, password: str = FAKE_PASSWORD):
    from core.tmdb_key_store import TmdbKeyStore
    from core.vault_manager import VaultManager

    manager = VaultManager(str(Path(tmp) / "vault.enc"))
    manager.create(password)
    return TmdbKeyStore(manager), manager


def _api_payload(*, movie_id=11, title="Peli Uno", year="2021-01-01"):
    return {
        "id": movie_id, "title": title, "release_date": year,
        "vote_average": 7.5, "overview": "ov", "runtime": 100,
        "genres": [], "poster_path": "/p.jpg", "backdrop_path": None,
    }


def _fake_urlopen_factory(log=None, block_event=None):
    import urllib.request

    def _fake(req, timeout=None, **_kw):
        url = req.full_url if isinstance(req, urllib.request.Request) else req
        if log is not None:
            log.append(url)
        if block_event is not None and "image.tmdb" not in url:
            block_event.wait(30)
        if "image.tmdb" in url:
            raw = base64.b64decode(PNG_B64)

            class R:
                status = 200

                def __init__(self):
                    import io as _io
                    self._bio = _io.BytesIO(raw)

                def read(self, n=-1):
                    return self._bio.read(n)

                def __enter__(self):
                    return self

                def __exit__(self, *a):
                    return False

            return R()
        if "/search/movie" in url or "/search/tv" in url:
            payload = {"results": [{
                "id": 11, "title": "Peli Uno", "name": "Peli Uno",
                "release_date": "2021-01-01", "first_air_date": "2021-01-01",
                "poster_path": "/p.jpg",
            }]}
        elif "videos" in url:
            payload = {"results": []}
        elif "/movie/11" in url or "/tv/11" in url:
            payload = _api_payload()
        else:  # pragma: no cover - ayuda a detectar URLs inesperadas
            raise AssertionError(f"URL no simulada: {url}")
        raw = json.dumps(payload).encode("utf-8")

        class R2:
            status = 200

            def __init__(self):
                import io as _io
                self._bio = _io.BytesIO(raw)

            def read(self, n=-1):
                return self._bio.read(n)

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        return R2()

    return _fake


def _http_error(code):
    import urllib.error

    return urllib.error.HTTPError("http://x", code, "e", {}, None)


class ClientGuardTests(unittest.TestCase):
    def test_hook_runs_per_request_and_abort_propagates(self) -> None:
        from core.tmdb_client import TMDBClient, TMDBRequestAbortedError

        calls = []

        def guard():
            calls.append(1)
            if len(calls) == 2:
                raise TMDBRequestAbortedError("stale")

        client = TMDBClient(FAKE_KEY, on_request=guard)
        with mock.patch(
            "core.http_body.open_allowed_url", side_effect=_fake_urlopen_factory()
        ):
            with self.assertRaises(TMDBRequestAbortedError) as ctx:
                client.find_details("movie", "Peli Uno", 2021)
            self.assertEqual(ctx.exception.reason, "stale")
            # search(1) + details(2, aborta): 2 llamadas a la guarda.
            self.assertEqual(len(calls), 2)

    def test_401_429_classification(self) -> None:
        from core.tmdb_client import TMDBClient

        client = TMDBClient(FAKE_KEY)
        with mock.patch(
            "core.http_body.open_allowed_url", side_effect=_http_error(401)
        ):
            res = client.find_details("movie", "X")
            self.assertEqual(res.get("code"), "auth")
        with mock.patch(
            "core.http_body.open_allowed_url", side_effect=_http_error(429)
        ):
            res = client.find_details("movie", "X")
            self.assertEqual(res.get("code"), "rate")
        import urllib.error

        with mock.patch(
            "core.http_body.open_allowed_url",
            side_effect=urllib.error.URLError("down"),
        ):
            res = client.find_details("movie", "X")
            self.assertEqual(res.get("code"), "network")


class GuardOrderTests(unittest.TestCase):
    def test_order_interrupted_locked_stale(self) -> None:
        from core.tmdb_client import TMDBRequestAbortedError
        from core.tmdb_provider import make_tmdb_guard

        with tempfile.TemporaryDirectory() as tmp:
            store, manager = _make_store(tmp)
            store.set_key(FAKE_KEY)
            snap = store.acquire_snapshot()
            g_int = make_tmdb_guard(store, snap.generation, lambda: True)
            with self.assertRaises(TMDBRequestAbortedError) as ctx:
                g_int()
            self.assertEqual(ctx.exception.reason, "interrupted")
            manager.lock()
            g_lock = make_tmdb_guard(store, snap.generation)
            with self.assertRaises(TMDBRequestAbortedError) as ctx:
                g_lock()
            self.assertEqual(ctx.exception.reason, "locked")
            manager.unlock(FAKE_PASSWORD)
            store.set_key(FAKE_KEY_B)
            with self.assertRaises(TMDBRequestAbortedError) as ctx:
                g_lock()
            self.assertEqual(ctx.exception.reason, "stale")

    def test_missing_is_not_locked(self) -> None:
        from core.tmdb_provider import resolve_tmdb_client, resolve_tmdb_context

        with tempfile.TemporaryDirectory() as tmp:
            store, _manager = _make_store(tmp)
            res = resolve_tmdb_client(store)
            self.assertEqual(res.status, "missing")
            self.assertIsNone(resolve_tmdb_context(store))


class WorkerRunTests(unittest.TestCase):
    def _setup_library(self, root: Path, names):
        films = root / "films"
        films.mkdir(exist_ok=True)
        for name in names:
            (films / name).write_bytes(b"x")
        return films

    def _run_worker(self, root, store, manager, films):
        from core import media_manager as mm
        from core.media_manager import MediaManager
        from core.poster_downloader import PosterDownloader

        with mock.patch.object(mm, "MEDIA_TMDB_CACHE_FILE", root / "c.json"):
            mm._clear_tmdb_memory_cache()
            with mock.patch(
                "core.http_body.open_allowed_url",
                side_effect=_fake_urlopen_factory(),
            ):
                dl = PosterDownloader(
                    MediaManager(), [films],
                    snapshot=store.acquire_snapshot(), store=store,
                    poster_dir=root / "posters", kinds="movie",
                )
                got = {}
                dl.completed.connect(lambda p: got.update(payload=p))
                dl.run()
                return got["payload"]

    def test_ok_run_persists(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            films = self._setup_library(root, ["Peli Uno (2021).mkv"])
            store, _m = _make_store(tmp)
            store.set_key(FAKE_KEY)
            payload = self._run_worker(root, store, _m, films)
            self.assertIsNone(payload["error"])
            self.assertFalse(payload.get("stale"))
            self.assertEqual(len(payload["downloaded"]), 1)
            self.assertEqual(len(list((root / "posters").glob("*.jpg"))), 1)

    def test_locked_at_start_no_network(self) -> None:
        from core.poster_downloader import PosterDownloader
        from core.media_manager import MediaManager

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            films = self._setup_library(root, ["Peli Uno (2021).mkv"])
            store, manager = _make_store(tmp)
            store.set_key(FAKE_KEY)
            snap = store.acquire_snapshot()
            manager.lock()
            dl = PosterDownloader(
                MediaManager(), [films], snapshot=snap, store=store,
                poster_dir=root / "posters", kinds="movie",
            )
            got = {}
            dl.completed.connect(lambda p: got.update(payload=p))
            with mock.patch(
                "core.http_body.open_allowed_url",
                side_effect=AssertionError("no debe haber red"),
            ):
                dl.run()
            # Snapshot válido invalidado antes de arrancar: stale (hubo
            # transición), sin red, sin persistencia, sin error de conexión.
            self.assertTrue(got["payload"].get("stale"))
            self.assertIn("bóveda", got["payload"]["error"].lower())
            self.assertEqual(got["payload"]["downloaded"], [])
            self.assertEqual(list((root / "posters").glob("*.jpg")), [])

    def test_lock_mid_run_stale_no_new_requests_no_persist(self) -> None:
        from core import media_manager as mm
        from core.media_manager import MediaManager
        from core.poster_downloader import PosterDownloader

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            films = self._setup_library(
                root, ["Peli Uno (2021).mkv", "Peli Dos (2022).mkv"]
            )
            store, manager = _make_store(tmp)
            store.set_key(FAKE_KEY)
            snap = store.acquire_snapshot()
            calls = []
            fake = _fake_urlopen_factory(log=calls)

            def gated(req, timeout=None, **_kw):
                out = fake(req, timeout)
                if len(calls) == 2:
                    manager.lock()
                return out

            with mock.patch.object(mm, "MEDIA_TMDB_CACHE_FILE", root / "c.json"):
                mm._clear_tmdb_memory_cache()
                dl = PosterDownloader(
                    MediaManager(), [films], snapshot=snap, store=store,
                    poster_dir=root / "posters", kinds="movie",
                )
                got = {}
                dl.completed.connect(lambda p: got.update(payload=p))
                with mock.patch("core.http_body.open_allowed_url", side_effect=gated):
                    dl.run()
                payload = got["payload"]
                self.assertTrue(payload.get("stale"))
                self.assertTrue(payload.get("cancelled"))
                self.assertIsNotNone(payload["error"])
                for bad in ("red", "conexi"):
                    self.assertNotIn(bad, payload["error"].lower())
                # Nada persistido: ni jpg ni registros de caché.
                self.assertEqual(list((root / "posters").glob("*.jpg")), [])
                try:
                    cached = json.loads((root / "c.json").read_text())
                except FileNotFoundError:
                    cached = {}
                self.assertEqual(cached, {})
                # Sin peticiones nuevas tras el bloqueo: como mucho la que
                # ya estaba en vuelo (search+details de la 1ª tanda parcial).
                self.assertLessEqual(len(calls), 4)

    def test_rotation_and_delete_mid_run(self) -> None:
        from core import media_manager as mm
        from core.media_manager import MediaManager
        from core.poster_downloader import PosterDownloader

        for mutate in ("rotate", "delete"):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                films = self._setup_library(root, ["Peli Uno (2021).mkv"])
                store, manager = _make_store(tmp)
                store.set_key(FAKE_KEY)
                snap = store.acquire_snapshot()
                calls = []
                fake = _fake_urlopen_factory(log=calls)

                def gated(req, timeout=None, **_kw):
                    out = fake(req, timeout)
                    if len(calls) == 2:
                        if mutate == "rotate":
                            store.set_key(FAKE_KEY_B)
                        else:
                            store.delete_key()
                    return out

                with mock.patch.object(
                    mm, "MEDIA_TMDB_CACHE_FILE", root / "c.json"
                ):
                    mm._clear_tmdb_memory_cache()
                    dl = PosterDownloader(
                        MediaManager(), [films], snapshot=snap, store=store,
                        poster_dir=root / "posters", kinds="movie",
                    )
                    got = {}
                    dl.completed.connect(lambda p: got.update(payload=p))
                    with mock.patch("core.http_body.open_allowed_url", side_effect=gated):
                        dl.run()
                    payload = got["payload"]
                    self.assertTrue(
                        payload.get("stale"), f"mutate={mutate}: {payload}"
                    )
                    # Ninguna petición con la clave nueva dentro del lote.
                    for url in calls:
                        self.assertNotIn(
                            FAKE_KEY_B, url, f"mutate={mutate}"
                        )

    def test_completed_items_kept_inflight_discarded(self) -> None:
        from core import media_manager as mm
        from core.media_manager import MediaManager
        from core.poster_downloader import PosterDownloader

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            films = self._setup_library(
                root, ["Peli Uno (2021).mkv", "Peli Dos (2022).mkv"]
            )
            store, manager = _make_store(tmp)
            store.set_key(FAKE_KEY)
            snap = store.acquire_snapshot()
            calls = []
            fake = _fake_urlopen_factory(log=calls)

            def gated(req, timeout=None, **_kw):
                out = fake(req, timeout)
                # Bloquear durante el SEGUNDO elemento (tras su búsqueda).
                if len(calls) == 6:
                    manager.lock()
                return out

            with mock.patch.object(mm, "MEDIA_TMDB_CACHE_FILE", root / "c.json"):
                mm._clear_tmdb_memory_cache()
                dl = PosterDownloader(
                    MediaManager(), [films], snapshot=snap, store=store,
                    poster_dir=root / "posters", kinds="movie",
                )
                got = {}
                dl.completed.connect(lambda p: got.update(payload=p))
                with mock.patch("core.http_body.open_allowed_url", side_effect=gated):
                    dl.run()
                payload = got["payload"]
                self.assertTrue(payload.get("stale"))
                # El lote informa incompleto.
                self.assertIsNotNone(payload["error"])
                # Primer elemento completo conservado; segundo descartado.
                self.assertEqual(len(payload["downloaded"]), 1)
                jpg = list((root / "posters").glob("*.jpg"))
                self.assertEqual(len(jpg), 1)

    def test_cancel_during_backoff_is_fast(self) -> None:
        import time

        from core.media_manager import MediaManager
        from core.poster_downloader import PosterDownloader

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store, _m = _make_store(tmp)
            store.set_key(FAKE_KEY)
            snap = store.acquire_snapshot()
            dl = PosterDownloader(
                MediaManager(), [root], snapshot=snap, store=store,
                poster_dir=root / "posters",
            )
            t0 = time.monotonic()

            def canceller():
                time.sleep(0.2)
                dl.cancel()
                dl.cancel()  # idempotente

            threading.Thread(target=canceller, daemon=True).start()
            self.assertFalse(dl._sleep_interruptible(12.0))
            self.assertLess(time.monotonic() - t0, 5.0)
            self.assertTrue(dl.is_cancelled())

    def test_result_carries_stale_flag(self) -> None:
        from core.poster_downloader import PosterDownloader

        res = PosterDownloader._result([], [], [], [], [], "x", cancelled=True)
        self.assertFalse(res.get("stale"))
        res = PosterDownloader._stale_result([], [], [], [], [])
        self.assertTrue(res.get("stale") and res.get("cancelled"))


class StaticHelpersTests(unittest.TestCase):
    def test_single_poster_stale_and_locked(self) -> None:
        from core import media_manager as mm
        from core.poster_downloader import PosterDownloader

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store, manager = _make_store(tmp)
            store.set_key(FAKE_KEY)
            item = {"id": "k1", "title": "Peli Uno", "kind": "movie",
                    "path": "/tmp/Peli Uno (2021).mkv"}
            with mock.patch.object(mm, "MEDIA_TMDB_CACHE_FILE", root / "c.json"):
                mm._clear_tmdb_memory_cache()
                snap = store.acquire_snapshot()
                manager.lock()
                with mock.patch(
                    "core.http_body.open_allowed_url",
                    side_effect=AssertionError("no debe haber red"),
                ):
                    res = PosterDownloader._download_single_poster(
                        dict(item), snap, store, poster_dir=root / "p"
                    )
                self.assertFalse(res.get("downloaded"))
                self.assertIn("bloqueada", res.get("error", ""))

    def test_single_poster_ok_and_show_ok(self) -> None:
        from core import media_manager as mm
        from core.poster_downloader import PosterDownloader

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store, _m = _make_store(tmp)
            store.set_key(FAKE_KEY)
            with mock.patch.object(mm, "MEDIA_TMDB_CACHE_FILE", root / "c.json"):
                mm._clear_tmdb_memory_cache()
                with mock.patch(
                    "core.http_body.open_allowed_url",
                    side_effect=_fake_urlopen_factory(),
                ):
                    snap = store.acquire_snapshot()
                    item = {"id": "k1", "title": "Peli Uno", "kind": "movie",
                            "path": "/tmp/Peli Uno (2021).mkv"}
                    res = PosterDownloader._download_single_poster(
                        item, snap, store, poster_dir=root / "p"
                    )
                    self.assertTrue(res.get("downloaded"), res)
                    res2 = PosterDownloader._download_show_poster(
                        "show-x", "Peli Uno", snap, store,
                        poster_dir=root / "p",
                    )
                    self.assertTrue(res2.get("downloaded"), res2)


class PersistGateTests(unittest.TestCase):
    def test_persist_rejected_after_lock(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store, manager = _make_store(tmp)
            store.set_key(FAKE_KEY)
            snap = store.acquire_snapshot()
            self.assertTrue(store.persist_if_fresh(snap.generation, lambda: None))
            manager.lock()
            self.assertFalse(store.persist_if_fresh(snap.generation, lambda: None))

    def test_concurrent_persist_and_mutations_no_deadlock(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store, manager = _make_store(tmp)
            store.set_key(FAKE_KEY)
            stop = threading.Event()
            failures = []

            def hammer_persist():
                try:
                    while not stop.is_set():
                        try:
                            snap = store.acquire_snapshot()
                        except Exception:
                            continue
                        store.persist_if_fresh(snap.generation, lambda: None)
                except Exception as exc:  # pragma: no cover
                    failures.append(exc)

            def hammer_mutate():
                try:
                    for _ in range(20):
                        store.set_key(FAKE_KEY)
                        manager.lock()
                        manager.unlock(FAKE_PASSWORD)
                        store.clear_memory()
                except Exception as exc:  # pragma: no cover
                    failures.append(exc)

            threads = [threading.Thread(target=hammer_persist) for _ in range(4)]
            mut = threading.Thread(target=hammer_mutate)
            for thread in threads:
                thread.start()
            mut.start()
            mut.join(60)
            stop.set()
            for thread in threads:
                thread.join(60)
            self.assertEqual(failures, [])
            self.assertFalse(any(t.is_alive() for t in threads))
            # Bóveda consistente tras la tormenta.
            fresh = store.acquire_snapshot()
            self.assertEqual(store.get_key(), fresh.key)

    def test_create_delete_bump_at_vault_level(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            _store, manager = _make_store(tmp)
            gen0 = manager.app_generation
            self.assertFalse(manager.delete_tmdb_api_key())
            self.assertEqual(manager.app_generation, gen0 + 1)
            manager.set_tmdb_api_key(FAKE_KEY)
            gen1 = manager.app_generation
            self.assertTrue(manager.delete_tmdb_api_key())
            self.assertEqual(manager.app_generation, gen1 + 1)


class DialogLifecycleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def test_dialog_close_aborts_thread_safely(self) -> None:
        from ui.media_detail_dialog import MediaDetailDialog
        from core.tmdb_provider import resolve_tmdb_context

        with tempfile.TemporaryDirectory() as tmp:
            store, _m = _make_store(tmp)
            store.set_key(FAKE_KEY)
            ctx = resolve_tmdb_context(store)
            assert ctx is not None
            gate = threading.Event()

            def hanging(req, timeout=None, **_kw):
                if "image.tmdb" not in req.full_url:
                    gate.wait(30)
                return _fake_urlopen_factory()(req, timeout)

            with mock.patch("core.http_body.open_allowed_url", side_effect=hanging):
                # Diálogo creado dentro del mock: HTTP simulado desde el arranque.
                dlg = MediaDetailDialog(
                    {"title": "T", "kind": "movie", "year": 2020},
                    tmdb=ctx, tmdb_status="ok",
                )
                thread = dlg._fetch_thread
                self.assertIsNotNone(thread)
                assert thread is not None
                self.assertTrue(thread.isRunning())
                t0 = time.monotonic()
                dlg.close()  # debe retornar de inmediato
                self.assertLess(time.monotonic() - t0, 5.0)
                # H-2C-02: la referencia fuerte se conserva hasta finished.
                self.assertIs(thread, dlg._fetch_thread)
            gate.set()
            self.assertTrue(thread.wait(10000))
            self._app.processEvents()
            self._app.processEvents()
            self.assertIsNone(dlg._fetch_thread)

    def test_stale_thread_never_touches_dead_ui(self) -> None:
        from ui.media_detail_dialog import MediaDetailFetchThread
        from core.tmdb_provider import resolve_tmdb_context

        with tempfile.TemporaryDirectory() as tmp:
            store, manager = _make_store(tmp)
            store.set_key(FAKE_KEY)
            ctx = resolve_tmdb_context(store)
            assert ctx is not None
            manager.lock()
            t = MediaDetailFetchThread(ctx, "movie", "T", 2020)
            got = {}
            t.ready.connect(lambda *a: got.update(kind="ready"))
            t.error.connect(lambda m: got.update(kind="error"))
            t.stale.connect(lambda r: got.update(kind="stale", reason=r))
            with mock.patch(
                "core.http_body.open_allowed_url",
                side_effect=AssertionError("no debe haber red"),
            ):
                t.start()
                self.assertTrue(t.wait(10000))
            self._app.processEvents()
            self._app.processEvents()
            self.assertEqual(got.get("kind"), "stale")


class DownloadImageThreadSafetyTests(unittest.TestCase):
    """El worker decodifica QImage (no QPixmap: solo-hilo-GUI)."""

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def _png_bytes(self) -> bytes:
        from PySide6.QtCore import QBuffer, QIODevice
        from PySide6.QtGui import QColor, QImage

        image = QImage(20, 20, QImage.Format.Format_RGB32)
        image.fill(QColor(10, 20, 30))
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        image.save(buffer, "PNG")
        return bytes(buffer.data())

    def test_download_image_returns_qimage_not_qpixmap(self) -> None:
        from PySide6.QtGui import QImage, QPixmap

        from ui.media_detail_dialog import MediaDetailFetchThread

        payload = self._png_bytes()

        class _Resp:
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self, n=-1):
                return payload if n < 0 else payload[:n]

        thread = MediaDetailFetchThread(None, "movie", "T", 2020)
        with mock.patch(
            "core.http_body.open_allowed_url",
            return_value=_Resp(),
        ):
            result = thread._download_image(
                "https://image.tmdb.org/t/p/w500/x.jpg", (300, 450)
            )
        self.assertIsInstance(result, QImage)
        self.assertNotIsInstance(result, QPixmap)
        self.assertFalse(result.isNull())

    def test_download_image_oversize_returns_none(self) -> None:
        from ui import media_detail_dialog as mdd

        payload = self._png_bytes()

        class _Resp:
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self, n=-1):
                data = payload * 100
                return data if n < 0 else data[:n]

        thread = mdd.MediaDetailFetchThread(None, "movie", "T", 2020)
        with mock.patch.object(
            mdd, "MAX_IMAGE_BYTES", 1024
        ), mock.patch(
            "core.http_body.open_allowed_url",
            return_value=_Resp(),
        ):
            result = thread._download_image(
                "https://image.tmdb.org/t/p/w500/x.jpg", (300, 450)
            )
        self.assertIsNone(result)


class SinglePosterThreadTests(unittest.TestCase):
    """La re-descarga individual corre en QThread, no en el hilo GUI."""

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def test_emits_result_from_background_thread(self) -> None:
        from core.poster_downloader import PosterDownloader
        from ui.ocio_tab import _SinglePosterThread

        got: list = []
        item = {"id": "k", "title": "T", "kind": "movie", "path": "/x"}
        thread = _SinglePosterThread(item, snapshot=None, store=None)
        thread.finished_result.connect(got.append)
        with mock.patch.object(
            PosterDownloader,
            "_download_single_poster",
            return_value={"downloaded": True},
        ) as downloader:
            thread.start()
            self.assertTrue(thread.wait(10000))
            downloader.assert_called_once()
        for _ in range(5):
            self._app.processEvents()
        self.assertEqual(got, [{"downloaded": True}])

    def test_downloader_exception_becomes_error_result(self) -> None:
        from core.poster_downloader import PosterDownloader
        from ui.ocio_tab import _SinglePosterThread

        got: list = []
        item = {"id": "k", "title": "T", "kind": "movie", "path": "/x", "seasons": {}}
        thread = _SinglePosterThread(item, snapshot=None, store=None)
        thread.finished_result.connect(got.append)
        with mock.patch.object(
            PosterDownloader,
            "_download_show_poster",
            side_effect=RuntimeError("boom"),
        ):
            thread.start()
            self.assertTrue(thread.wait(10000))
        for _ in range(5):
            self._app.processEvents()
        self.assertEqual(len(got), 1)
        self.assertIn("boom", str(got[0].get("error")))


class RegistryShutdownTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def test_request_quit_defers_until_drained(self) -> None:
        from PySide6.QtCore import QThread
        from core.tmdb_worker_registry import TmdbWorkerRegistry
        from ui.main_window import MainWindow

        with tempfile.TemporaryDirectory() as tmp:
            store, manager = _make_store(tmp)
            registry = TmdbWorkerRegistry()
            release = threading.Event()

            class HangingT(QThread):
                def cancel(self):
                    pass

                def run(self):
                    release.wait(30)

            hanging = HangingT()
            from ui import vault_tab as vault_mod

            with (
                mock.patch.object(
                    vault_mod.VaultTab, "_startup", lambda self: None
                ),
                mock.patch(
                    "ui.main_window.MonitorThread.start", lambda self: None
                ),
                mock.patch(
                    "ui.tasks_tab.TasksTab.start", lambda self: None
                ),
            ):
                window = MainWindow(
                    config={"close_to_tray": False, "window": {}},
                    vault=manager, tmdb_store=store,
                    worker_registry=registry,
                )
                try:
                    registry.track(hanging)
                    hanging.start()
                    self.assertTrue(hanging.isRunning())
                    with mock.patch.object(
                        type(self._app), "quit"
                    ) as quit_spy:
                        window.request_quit()
                        self._app.processEvents()
                        quit_spy.assert_not_called()
                        self.assertTrue(window.isHidden())
                        release.set()
                        self.assertTrue(hanging.wait(10000))
                        for _ in range(50):
                            self._app.processEvents()
                        quit_spy.assert_called()
                finally:
                    release.set()
                    window.shutdown()
                    window.deleteLater()
                    self._app.processEvents()

    def test_no_terminate_in_flows(self) -> None:
        from PySide6.QtCore import QThread

        with mock.patch.object(
            QThread, "terminate", side_effect=AssertionError("prohibido")
        ):
            with tempfile.TemporaryDirectory() as tmp:
                store, manager = _make_store(tmp)
                store.set_key(FAKE_KEY)
                store.acquire_snapshot()
                manager.lock()
                # cleanup de Ocio con barriers: no debe terminar hilos.
                from ui import ocio_tab as mod

                tab = mod.OcioTab.__new__(mod.OcioTab)
                tab._tmdb_store = store
                tab._tmdb_client_cache = "x"
                tab._player_widget = None
                tab._scan_thread = None
                tab._poster_thread = None
                tab._open_detail_dialogs = []
                tab._active_series_dialog = None
                mod.OcioTab.cleanup(tab)
                self.assertIsNone(tab._tmdb_client_cache)


class OcioIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def _bare_ocio(self, store):
        from ui import ocio_tab as mod

        tab = mod.OcioTab.__new__(mod.OcioTab)
        tab._tmdb_store = store
        tab._tmdb_client_cache = None
        tab._worker_registry = None
        tab._poster_thread = None
        tab._open_detail_dialogs = []
        tab._active_series_dialog = None
        return tab, mod

    def test_locked_and_missing_no_network_no_prompt(self) -> None:
        from core.tmdb_provider import resolve_tmdb_client

        with tempfile.TemporaryDirectory() as tmp:
            store, manager = _make_store(tmp)
            tab, _mod = self._bare_ocio(store)
            manager.lock()
            with mock.patch(
                "core.http_body.open_allowed_url",
                side_effect=AssertionError("no debe haber red"),
            ):
                ctx, status = tab._tmdb_context_or_none()
                self.assertIsNone(ctx)
                self.assertEqual(status, "locked")
                self.assertEqual(resolve_tmdb_client(store).status, "locked")
            manager.unlock(FAKE_PASSWORD)
            with mock.patch(
                "core.http_body.open_allowed_url",
                side_effect=AssertionError("no debe haber red"),
            ):
                ctx, status = tab._tmdb_context_or_none()
                self.assertIsNone(ctx)
                self.assertEqual(status, "missing")

    def test_no_config_writes_in_tmdb_flows(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store, manager = _make_store(tmp)
            manager.lock()
            tab, mod = self._bare_ocio(store)
            with (
                mock.patch.object(
                    mod, "update_media_preferences",
                    side_effect=AssertionError("no debe guardar config"),
                ),
                mock.patch(
                    "core.config.update_config",
                    side_effect=AssertionError("no debe guardar config"),
                ),
                mock.patch.object(
                    mod.QMessageBox, "information", return_value=None
                ),
            ):
                tab._download_missing_posters()
                tab._on_redownload_poster({"id": "k", "title": "T",
                                           "kind": "movie", "path": "/x"})
            # Y la clave antigua de mentira en config jamás se lee.
            tab.config = {"media": {"tmdb_api_key": "tmdb-ficticia-vieja"}}
            with mock.patch(
                "core.http_body.open_allowed_url",
                side_effect=AssertionError("no debe haber red"),
            ):
                ctx, status = tab._tmdb_context_or_none()
                self.assertIsNone(ctx)


class FailsafeTests(unittest.TestCase):
    """H-2C-01: el failsafe es alarma, nunca cierre forzado."""

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def _hanging(self, release):
        from PySide6.QtCore import QThread

        class HangingT(QThread):
            def cancel(self):
                pass

            def run(self):
                release.wait(30)

        return HangingT()

    def test_zero_workers_drain_immediate(self) -> None:
        from core.tmdb_worker_registry import TmdbWorkerRegistry

        registry = TmdbWorkerRegistry(failsafe_timeout_s=0.2)
        drained = []
        registry.drained.connect(lambda: drained.append(1))
        self.assertTrue(registry.is_empty)
        self.assertTrue(registry.begin_drain())
        self.assertFalse(registry.failsafe_tripped)
        self.assertEqual(registry.failsafe_rounds, 0)
        for _ in range(10):
            self._app.processEvents()
        self.assertEqual(drained, [])

    def test_failsafe_never_drains_with_active_worker(self) -> None:
        import time

        from core.tmdb_worker_registry import TmdbWorkerRegistry

        registry = TmdbWorkerRegistry(failsafe_timeout_s=0.2)
        release = threading.Event()
        worker = self._hanging(release)
        drained = []
        registry.drained.connect(lambda: drained.append(1))
        self.assertTrue(registry.track(worker))
        worker.start()
        self.assertTrue(worker.isRunning())
        try:
            self.assertFalse(registry.begin_drain())
            # Dos rondas completas con el worker bloqueado.
            deadline = time.monotonic() + 1.5
            while time.monotonic() < deadline:
                self._app.processEvents()
                time.sleep(0.02)
            self.assertEqual(drained, [])
            self.assertTrue(registry.failsafe_tripped)
            self.assertEqual(registry.failsafe_rounds, 2)
            self.assertEqual(len(registry.failsafe_log), 2)
            for entry in registry.failsafe_log:
                self.assertNotIn("tmdb-", entry)
                self.assertNotIn("ficticia", entry)
            # Al liberar, drained exactamente una vez.
            release.set()
            self.assertTrue(worker.wait(10000))
            for _ in range(50):
                self._app.processEvents()
            self.assertEqual(drained, [1])
            self.assertTrue(registry.is_empty)
        finally:
            release.set()

    def test_active_worker_never_triggers_quit(self) -> None:
        import time

        from core.tmdb_worker_registry import TmdbWorkerRegistry

        registry = TmdbWorkerRegistry(failsafe_timeout_s=0.1)
        release = threading.Event()
        worker = self._hanging(release)
        quit_calls = []
        try:
            self.assertTrue(registry.track(worker))
            worker.start()
            self.assertFalse(registry.begin_drain())
            # Simula el cableado de MainWindow: solo drained pide quit.
            registry.drained.connect(lambda: quit_calls.append(1))
            deadline = time.monotonic() + 0.8
            while time.monotonic() < deadline:
                self._app.processEvents()
                time.sleep(0.02)
            self.assertEqual(quit_calls, [])
            release.set()
            self.assertTrue(worker.wait(10000))
            for _ in range(50):
                self._app.processEvents()
            self.assertEqual(quit_calls, [1])
        finally:
            release.set()


class FetchThreadOwnershipTests(unittest.TestCase):
    """H-2C-02: el QThread sobrevive al diálogo hasta finished."""

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def _ctx(self, tmp):
        from core.tmdb_provider import resolve_tmdb_context

        store, _m = _make_store(tmp)
        store.set_key(FAKE_KEY)
        ctx = resolve_tmdb_context(store)
        assert ctx is not None
        return ctx

    def test_dialog_destroyed_thread_survives(self) -> None:
        import shiboken6

        from ui.media_detail_dialog import MediaDetailDialog

        with tempfile.TemporaryDirectory() as tmp:
            ctx = self._ctx(tmp)
            gate = threading.Event()
            entered = threading.Event()

            def hanging(req, timeout=None, **_kw):
                if "image.tmdb" not in req.full_url:
                    entered.set()
                    gate.wait(30)
                return _fake_urlopen_factory()(req, timeout)

            with mock.patch("core.http_body.open_allowed_url", side_effect=hanging):
                # El diálogo se crea dentro del mock para que el hilo use
                # HTTP simulado desde el arranque.
                dlg = MediaDetailDialog(
                    {"title": "T", "kind": "movie", "year": 2020},
                    tmdb=ctx, tmdb_status="ok",
                )
                thread = dlg._fetch_thread
                self.assertIsNotNone(thread)
                assert thread is not None
                # Determinista: esperar a que el hilo bloquee en urlopen.
                self.assertTrue(entered.wait(10))
                self.assertTrue(thread.isRunning())
                dlg.close()
                # La referencia fuerte se conserva hasta finished.
                self.assertIs(thread, dlg._fetch_thread)
                # Destruir el diálogo NO destruye el hilo activo.
                dlg.deleteLater()
                del dlg
                self._app.processEvents()
                self._app.processEvents()
                self.assertTrue(thread.isRunning())
                self.assertTrue(shiboken6.isValid(thread))
            gate.set()
            self.assertTrue(thread.wait(10000))
            for _ in range(50):
                self._app.processEvents()
            # Tras finished, deleteLater lo recoge (sin loop no hay aviso).
            assert thread is not None
            self._app.processEvents()

    def test_registry_none_still_safe(self) -> None:
        from ui.media_detail_dialog import MediaDetailDialog

        with tempfile.TemporaryDirectory() as tmp:
            ctx = self._ctx(tmp)
            gate = threading.Event()
            entered = threading.Event()

            def hanging(req, timeout=None, **_kw):
                entered.set()
                gate.wait(30)
                return _fake_urlopen_factory()(req, timeout)

            dlg = None
            try:
                with mock.patch("core.http_body.open_allowed_url", side_effect=hanging):
                    # Diálogo creado dentro del mock: el hilo usa HTTP simulado.
                    dlg = MediaDetailDialog(
                        {"title": "T", "kind": "movie", "year": 2020},
                        tmdb=ctx, tmdb_status="ok",
                        worker_registry=None,
                    )
                    thread = dlg._fetch_thread
                    self.assertIsNotNone(thread)
                    assert thread is not None
                    # Determinista: esperar a que bloquee en urlopen.
                    self.assertTrue(entered.wait(10))
                    requested_text = dlg.overview_label.text()
                    dlg.close()
                    # Retención local: el hilo sigue referenciado y vivo.
                    self.assertIs(thread, dlg._fetch_thread)
                    self.assertTrue(thread.isRunning())
            finally:
                gate.set()
            assert thread is not None
            self.assertTrue(thread.wait(10000))
            for _ in range(50):
                self._app.processEvents()
            # finished libera la referencia local.
            self.assertIsNone(dlg._fetch_thread)
            # Sin callbacks a widgets destruidos: el texto no cambió por
            # ready/stale (señales desconectadas al cerrar).
            self.assertEqual(dlg.overview_label.text(), requested_text)
            dlg.deleteLater()
            self._app.processEvents()
            # finished libera la referencia local.
            self.assertIsNone(dlg._fetch_thread)
            # Sin callbacks a widgets destruidos: el texto no cambió por
            # ready/stale (señales desconectadas al cerrar).
            self.assertEqual(dlg.overview_label.text(), requested_text)
            dlg.deleteLater()
            self._app.processEvents()


class DrainGuardTests(unittest.TestCase):
    """H-2C-03: ningún worker nuevo durante el drenaje."""

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def test_track_rejects_when_draining(self) -> None:
        from PySide6.QtCore import QThread
        from core.tmdb_worker_registry import TmdbWorkerRegistry

        registry = TmdbWorkerRegistry()
        self.assertTrue(registry.begin_drain())
        worker = QThread()
        self.assertFalse(registry.track(worker))
        self.assertEqual(registry.active_count, 0)
        self.assertFalse(worker.isRunning())

    def test_ocio_bulk_not_started_when_draining(self) -> None:
        from ui import ocio_tab as mod

        with tempfile.TemporaryDirectory() as tmp:
            store, manager = _make_store(tmp)
            store.set_key(FAKE_KEY)
            registry = self._registry_draining()
            tab = mod.OcioTab.__new__(mod.OcioTab)
            tab._tmdb_store = store
            tab._tmdb_client_cache = None
            tab._worker_registry = registry
            tab._poster_thread = None
            tab._open_detail_dialogs = []
            tab._active_series_dialog = None
            tab.config = {"media": {"movies_folder": "", "series_folder": ""}}
            with mock.patch(
                "ui.poster_dialog.PosterDownloadDialog",
                side_effect=AssertionError("sin diálogo durante drenaje"),
            ):
                tab._download_missing_posters()
            self.assertIsNone(tab._poster_thread)
            self.assertTrue(registry.is_empty)

    def _registry_draining(self):
        from core.tmdb_worker_registry import TmdbWorkerRegistry

        registry = TmdbWorkerRegistry()
        self.assertTrue(registry.begin_drain())
        return registry

    def test_ocio_card_opens_local_when_draining(self) -> None:
        from ui import ocio_tab as mod

        with tempfile.TemporaryDirectory() as tmp:
            store, manager = _make_store(tmp)
            store.set_key(FAKE_KEY)
            registry = self._registry_draining()
            tab = mod.OcioTab.__new__(mod.OcioTab)
            tab._tmdb_store = store
            tab._tmdb_client_cache = None
            tab._worker_registry = registry
            tab._poster_thread = None
            tab._open_detail_dialogs = []
            tab._active_series_dialog = None
            tab.config = {"media": {}}
            created = {}

            class FakeDialog:
                def __init__(self, **kwargs):
                    created.update(kwargs)
                    self.play_requested = mock.Mock()
                    self.poster_redownload_requested = mock.Mock()
                    self.attributes: list = []

                def setAttribute(self, attr) -> None:
                    self.attributes.append(attr)

                def exec(self):
                    return 0

            with mock.patch(
                "ui.media_detail_dialog.MediaDetailDialog", FakeDialog,
            ):
                tab._on_card_clicked(
                    {"id": "k", "title": "T", "kind": "movie"}
                )
            # Sin contexto TMDB (modo local), pero la ficha se abre.
            self.assertIsNone(created.get("tmdb"))
            self.assertTrue(registry.is_empty)

    def test_show_from_external_blocked_when_draining(self) -> None:
        from ui.main_window import MainWindow
        from ui import vault_tab as vault_mod

        with tempfile.TemporaryDirectory() as tmp:
            store, manager = _make_store(tmp)
            registry = self._registry_draining()
            with (
                mock.patch.object(
                    vault_mod.VaultTab, "_startup", lambda self: None
                ),
                mock.patch(
                    "ui.main_window.MonitorThread.start", lambda self: None
                ),
                mock.patch(
                    "ui.tasks_tab.TasksTab.start", lambda self: None
                ),
            ):
                window = MainWindow(
                    config={"close_to_tray": False, "window": {}},
                    vault=manager, tmdb_store=store,
                    worker_registry=registry,
                )
                try:
                    window.show()
                    self._app.processEvents()
                    self.assertTrue(window.isVisible())
                    window.hide()
                    window.show_from_external()
                    self._app.processEvents()
                    self.assertTrue(window.isHidden())
                finally:
                    window.shutdown()
                    window.deleteLater()
                    self._app.processEvents()

    def test_tray_toggle_no_reopen_when_draining(self) -> None:
        from ui import tray as tray_mod

        registry = self._registry_draining()
        window = mock.Mock()
        window.isVisible.return_value = False
        window.tmdb_workers = registry
        instance = tray_mod.DevHubTray.__new__(tray_mod.DevHubTray)
        instance.window = window
        instance._sync_toggle_label = mock.Mock()
        tray_mod.DevHubTray.toggle_window(instance)
        window.show_from_external.assert_not_called()
        window.hide.assert_not_called()

    def test_tray_toggle_normal_still_works(self) -> None:
        from ui import tray as tray_mod

        window = mock.Mock()
        window.isVisible.return_value = False
        window.tmdb_workers = None
        instance = tray_mod.DevHubTray.__new__(tray_mod.DevHubTray)
        instance.window = window
        instance._sync_toggle_label = mock.Mock()
        tray_mod.DevHubTray.toggle_window(instance)
        window.show_from_external.assert_called_once_with()

    def test_close_to_tray_unchanged(self) -> None:
        from ui.main_window import MainWindow
        from ui import vault_tab as vault_mod

        with tempfile.TemporaryDirectory() as tmp:
            store, manager = _make_store(tmp)
            with (
                mock.patch.object(
                    vault_mod.VaultTab, "_startup", lambda self: None
                ),
                mock.patch(
                    "ui.main_window.MonitorThread.start", lambda self: None
                ),
                mock.patch(
                    "ui.tasks_tab.TasksTab.start", lambda self: None
                ),
            ):
                window = MainWindow(
                    config={"close_to_tray": True, "window": {},
                            "tray_hint_shown": True},
                    vault=manager, tmdb_store=store,
                )
                try:
                    fake_tray = mock.Mock()
                    fake_tray.is_visible.return_value = True
                    window._tray = fake_tray
                    from PySide6.QtGui import QCloseEvent

                    window.show()
                    self._app.processEvents()
                    window.closeEvent(QCloseEvent())
                    self._app.processEvents()
                    # Cierre a bandeja: ventana oculta, sin quit diferido.
                    self.assertTrue(window.isHidden())
                    self.assertFalse(window._deferred_quit)
                    self.assertFalse(window._shutting_down)
                finally:
                    window.shutdown()
                    window.deleteLater()
                    self._app.processEvents()

    def test_no_terminate_in_drain_flows(self) -> None:
        from PySide6.QtCore import QThread

        with mock.patch.object(
            QThread, "terminate",
            side_effect=AssertionError("prohibido terminate"),
        ):
            with tempfile.TemporaryDirectory() as tmp:
                store, manager = _make_store(tmp)
                store.set_key(FAKE_KEY)
                release = threading.Event()

                class HangingT(QThread):
                    def cancel(self):
                        pass

                    def run(self):
                        release.wait(15)

                worker = HangingT()
                from core.tmdb_worker_registry import TmdbWorkerRegistry

                registry = TmdbWorkerRegistry(failsafe_timeout_s=0.2)
                try:
                    self.assertTrue(registry.track(worker))
                    worker.start()
                    self.assertTrue(worker.isRunning())
                    registry.begin_drain()
                    release.set()
                    self.assertTrue(worker.wait(10000))
                    for _ in range(20):
                        self._app.processEvents()
                finally:
                    release.set()


if __name__ == "__main__":
    unittest.main()
