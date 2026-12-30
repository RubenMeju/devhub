"""Portadas sin API key: IMDb, TVmaze y flujo sin TMDB."""

from __future__ import annotations

import base64
import json
import tempfile
from pathlib import Path
from unittest import mock

from tests.helpers import qapp as ensure_qapp

PNG_B64 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="


class _Resp:
    status = 200

    def __init__(self, payload: bytes, content_type: str = "image/jpeg"):
        import io

        self._bio = io.BytesIO(payload)
        self._content_type = content_type
        self.headers = self

    def get_content_type(self) -> str:
        return self._content_type

    def read(self, n: int = -1) -> bytes:
        return self._bio.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _json_resp(payload) -> _Resp:
    return _Resp(json.dumps(payload).encode("utf-8"), "application/json")


def _http_factory(routes):
    import urllib.request

    calls: list[str] = []

    def _fake(req, timeout=None, **_kw):
        url = req.full_url if isinstance(req, urllib.request.Request) else req
        calls.append(url)
        for needle, factory in routes:
            if needle in url:
                return factory()
        raise AssertionError(f"URL no simulada: {url}")

    return _fake, calls


class _NoCache:
    def __enter__(self):
        from core import media_poster_sources as mps

        self._tmp = tempfile.TemporaryDirectory()
        self._patch = mock.patch.object(
            mps, "_cache_path", lambda: Path(self._tmp.name) / "cache.json"
        )
        self._patch.start()
        return self

    def __exit__(self, *args):
        self._patch.stop()
        self._tmp.cleanup()
        return False


def test_pick_imdb_result_matches_title_year_and_type():
    from core.media_poster_sources import pick_imdb_result

    results = [
        {
            "id": "tt2",
            "l": "Otra película",
            "qid": "movie",
            "y": 1999,
            "i": {"imageUrl": "https://m.media-amazon.com/images/M/otra.jpg"},
        },
        {
            "id": "tt1",
            "l": "The Matrix",
            "qid": "movie",
            "y": 1999,
            "i": {"imageUrl": "https://m.media-amazon.com/images/M/matrix.jpg"},
        },
        {
            "id": "tt3",
            "l": "The Matrix",
            "qid": "tvSeries",
            "y": 1999,
            "i": {"imageUrl": "https://m.media-amazon.com/images/M/serie.jpg"},
        },
    ]
    best = pick_imdb_result(results, "The Matrix", 1999, "movie")
    assert best is not None and best["id"] == "tt1"
    assert pick_imdb_result(results, "The Matrix", 2015, "movie") is None
    # Serie: no debe devolver la película homónima.
    best_series = pick_imdb_result(results, "The Matrix", 1999, "series")
    assert best_series is not None and best_series["id"] == "tt3"


def test_pick_imdb_accepts_localized_alias_top_result():
    from core.media_poster_sources import pick_imdb_result

    results = [
        {
            "id": "tt6468322",
            "l": "Money Heist",
            "qid": "tvSeries",
            "y": 2017,
            "i": {"imageUrl": "https://m.media-amazon.com/images/M/heist@._V1_.jpg"},
        }
    ]
    best = pick_imdb_result(results, "La Casa de Papel", 2017, "series")
    assert best is not None and best["id"] == "tt6468322"


def test_pick_tvmaze_result_requires_similar_title():
    from core.media_poster_sources import pick_tvmaze_result

    results = [
        {
            "show": {
                "name": "Dark",
                "premiered": "2017-12-01",
                "image": {
                    "original": "https://static.tvmaze.com/uploads/images/original_untouched/1.jpg",
                    "medium": "https://static.tvmaze.com/uploads/images/medium_portrait/1.jpg",
                },
            }
        },
        {
            "show": {
                "name": "Otra serie",
                "premiered": "2020-01-01",
                "image": {
                    "original": "https://static.tvmaze.com/uploads/images/original_untouched/2.jpg",
                },
            }
        },
    ]
    best = pick_tvmaze_result(results, "Dark", 2017)
    assert best is not None and best["name"] == "Dark"
    assert pick_tvmaze_result(results, "Dark", 2020) is None
    assert pick_tvmaze_result(results, "Serie inexistente XYZ", None) is None


def test_public_image_url_allowlist_and_upgrade():
    from core.media_poster_sources import (
        is_allowed_poster_image_url,
        upgrade_imdb_image_url,
    )

    assert is_allowed_poster_image_url("https://m.media-amazon.com/images/M/x@._V1_.jpg")
    assert is_allowed_poster_image_url(
        "https://static.tvmaze.com/uploads/images/original_untouched/1.jpg"
    )
    for bad in (
        "http://m.media-amazon.com/images/M/x.jpg",
        "https://m.media-amazon.com.evil.example/x.jpg",
        "https://image.tmdb.org/t/p/w500/x.jpg",
        "file:///etc/passwd",
        "",
        None,
    ):
        assert not is_allowed_poster_image_url(bad), bad
    assert upgrade_imdb_image_url("https://m.media-amazon.com/images/M/x@._V1_.jpg").endswith(
        "._V1_UX500_.jpg"
    )


def test_find_and_download_public_poster_imdb():
    from core import media_poster_sources as mps

    payload = base64.b64decode(PNG_B64)
    results = {
        "d": [
            {
                "id": "tt0133093",
                "l": "The Matrix",
                "qid": "movie",
                "y": 1999,
                "i": {"imageUrl": "https://m.media-amazon.com/images/M/x@._V1_.jpg"},
            }
        ]
    }
    fake, calls = _http_factory(
        [
            ("v3.sg.media-imdb.com", lambda: _json_resp(results)),
            ("m.media-amazon.com", lambda: _Resp(payload)),
        ]
    )
    with _NoCache():
        with mock.patch("core.http_body.open_allowed_url", side_effect=fake):
            hit = mps.find_public_poster("movie", "The Matrix", 1999)
            assert hit is not None
            assert hit.source == "imdb"
            assert hit.url.endswith("._V1_UX500_.jpg")
            data = mps.download_public_poster(hit)
            assert data == payload
    assert any("v3.sg.media-imdb.com" in u for u in calls)
    assert any("m.media-amazon.com" in u for u in calls)


def test_find_public_poster_cache_works_with_guard():
    """La caché también se usa cuando hay ``on_request`` (flujo TMDB)."""
    from core import media_poster_sources as mps

    results = {
        "d": [
            {
                "id": "tt0133093",
                "l": "The Matrix",
                "qid": "movie",
                "y": 1999,
                "i": {"imageUrl": "https://m.media-amazon.com/images/M/x@._V1_.jpg"},
            }
        ]
    }
    fake, calls = _http_factory([("v3.sg.media-imdb.com", lambda: _json_resp(results))])
    guard_calls: list[int] = []

    def guard() -> None:
        guard_calls.append(1)

    with _NoCache():
        with mock.patch("core.http_body.open_allowed_url", side_effect=fake):
            first = mps.find_public_poster("movie", "The Matrix", 1999, on_request=guard)
            self_calls = len(calls)
            second = mps.find_public_poster("movie", "The Matrix", 1999, on_request=guard)
    assert first is not None and second is not None
    assert first.url == second.url
    # Segunda vez: servida desde caché, sin red y sin ejecutar la guarda.
    assert len(calls) == self_calls
    assert len(guard_calls) == 1


def test_find_public_poster_series_falls_back_to_tvmaze():
    from core import media_poster_sources as mps

    tvmaze = [
        {
            "show": {
                "name": "La Casa de Papel",
                "premiered": "2017-05-02",
                "image": {
                    "original": "https://static.tvmaze.com/uploads/images/original_untouched/1.jpg"
                },
            }
        }
    ]
    fake, _calls = _http_factory(
        [
            ("v3.sg.media-imdb.com", lambda: _json_resp({"d": []})),
            ("api.tvmaze.com", lambda: _json_resp(tvmaze)),
        ]
    )
    with _NoCache():
        with mock.patch("core.http_body.open_allowed_url", side_effect=fake):
            hit = mps.find_public_poster("series", "La Casa de Papel", 2017)
    assert hit is not None
    assert hit.source == "tvmaze"
    assert hit.url.startswith("https://static.tvmaze.com/")


def test_public_poster_rejects_evil_image_without_network():
    from core import media_poster_sources as mps

    hit = mps.PublicPosterHit(
        url="http://169.254.169.254/latest/meta-data",
        source="imdb",
        title="x",
    )
    with mock.patch("core.http_body.open_allowed_url") as opener:
        assert mps.download_public_poster(hit) is None
    opener.assert_not_called()


def test_poster_downloader_no_key_batch_movies_and_series():
    from core import poster_downloader as pd
    from core.media_manager import MediaManager

    payload = base64.b64decode(PNG_B64)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        films = root / "films"
        shows = root / "series" / "Show"
        films.mkdir(parents=True)
        shows.mkdir(parents=True)
        (films / "Peli Uno (2021).mkv").write_bytes(b"x")
        (shows / "Show S01E01.mkv").write_bytes(b"x")
        calls: list[tuple[str, str]] = []

        def fake_public(kind, title, year, timeout, on_request=None):
            calls.append((kind, title))
            return payload

        dl = pd.PosterDownloader(
            MediaManager(history_path=root / "h.json"),
            [films, shows],
            snapshot=None,
            store=None,
            poster_dir=root / "posters",
            kinds=["movie", "series"],
        )
        got = {}
        dl.completed.connect(lambda p: got.update(payload=p))
        with (
            mock.patch.object(pd, "_public_image_bytes", side_effect=fake_public),
            mock.patch.object(dl, "_sleep_interruptible", return_value=True),
        ):
            dl.run()
        payload_result = got["payload"]
        assert payload_result["error"] is None
        assert len(payload_result["downloaded"]) == 2
        assert len(list((root / "posters").glob("*.jpg"))) == 2
        assert any(kind == "movie" for kind, _t in calls)
        assert any(kind == "series" for kind, _t in calls)


def test_single_poster_no_key_movie_and_show():
    from core import poster_downloader as pd

    payload = base64.b64decode(PNG_B64)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        with mock.patch.object(pd, "_public_image_bytes", return_value=payload):
            item = {
                "id": "k1",
                "title": "Peli Uno",
                "kind": "movie",
                "path": "/tmp/Peli Uno (2021).mkv",
                "year": 2021,
            }
            res = pd.PosterDownloader._download_single_poster(
                item, None, None, poster_dir=root / "p"
            )
            assert res.get("downloaded") is True, res
            assert item.get("poster") and Path(item["poster"]).is_file()
            res_show = pd.PosterDownloader._download_show_poster(
                "show-x", "Serie Uno", None, None, poster_dir=root / "p"
            )
            assert res_show.get("downloaded") is True, res_show


def test_poster_dialog_no_key_text_and_selections():
    ensure_qapp()
    from ui.poster_dialog import PosterDownloadDialog

    dialog = PosterDownloadDialog(None, movies_count=2, series_count=1, no_key=True)
    assert "Sin clave TMDB" in dialog.info_label.text()
    assert "IMDb" in dialog.info_label.text()
    assert dialog.selections() == {
        "movies": True,
        "series": True,
        "downloads": False,
        "music": False,
        "only_missing": True,
    }
    dialog.close()


def test_ocio_batch_uses_public_sources_without_tmdb_key():
    ensure_qapp()
    from core.media_manager import MediaManager
    from ui.ocio_tab import OcioTab

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "pelis").mkdir()
        tab = OcioTab(
            config={
                "media": {
                    "movies_folder": str(root / "pelis"),
                    "series_folder": str(root / "series"),
                    "download_folders": [],
                    "scan_on_startup": False,
                }
            }
        )
        tab._media_manager = MediaManager(history_path=root / "h.json")
        tab._worker_registry = None
        tab._poster_thread = None
        seen: dict = {}

        class FakeDialog:
            def __init__(self, *a, **k):
                seen["kwargs"] = k

            def exec(self):
                return True

            def selections(self):
                return {
                    "movies": True,
                    "series": False,
                    "downloads": False,
                    "music": False,
                    "only_missing": True,
                }

        with (
            mock.patch.object(tab, "_tmdb_context_or_none", return_value=(None, "missing")),
            mock.patch("ui.poster_dialog.PosterDownloadDialog", FakeDialog),
            mock.patch("ui.ocio_posters.PosterDownloaderThread") as thread_cls,
        ):
            tab._download_missing_posters()
            thread_cls.assert_called_once()
            kwargs = thread_cls.call_args.kwargs
            assert kwargs["snapshot"] is None
            assert kwargs["store"] is None
            assert seen["kwargs"].get("no_key") is True
        try:
            tab.cleanup()
        except Exception:
            pass
        tab.deleteLater()
        ensure_qapp().processEvents()
