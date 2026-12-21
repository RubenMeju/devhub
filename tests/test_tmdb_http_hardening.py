"""Tests Fase 2b: Bearer TMDB (fuera de la URL), errores sin filtrar
y allowlist de imagen HTTPS/image.tmdb.org en las descargas."""

from __future__ import annotations

import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core import http_body  # noqa: E402
from core.tmdb_client import (  # noqa: E402
    TMDBClient,
    TMDBError,
    download_image,
    is_allowed_image_url,
    safe_trailer_url,
)

CLAVE = "clave-ficticia-secreta"


class _Headers:
    def get_content_type(self):
        return "image/png"


class _Resp:
    """Respuesta con stream real (BytesIO): read(n) avanza."""

    def __init__(self, payload: bytes, status: int = 200):
        self._bio = io.BytesIO(payload)
        self.status = status
        self.headers = _Headers()

    def read(self, n=-1):
        return self._bio.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class BearerTests(unittest.TestCase):
    def test_build_url_contains_no_key(self) -> None:
        cliente = TMDBClient(CLAVE)
        url = cliente._build_url("/search/movie", {"query": "x"})
        self.assertNotIn(CLAVE, url)
        self.assertNotIn("api_key", url)

    def test_key_only_in_authorization_header(self) -> None:
        capturada = {}

        def fake_urlopen(req, timeout=None, **_kw):
            capturada["req"] = req
            return _Resp(b"{}")

        cliente = TMDBClient(CLAVE)
        with mock.patch.object(
            http_body, "open_allowed_url", fake_urlopen
        ):
            resultado = cliente._request(cliente._build_url("/search/movie"))
        self.assertEqual(resultado, {})
        req = capturada["req"]
        self.assertNotIn(CLAVE, req.full_url)
        self.assertEqual(
            req.get_header("Authorization"), f"Bearer {CLAVE}"
        )

    def test_generic_error_message_does_not_leak(self) -> None:
        def fake_urlopen(req, timeout=None, **_kw):
            raise ValueError(f"boom en {req.full_url} con {CLAVE}")

        cliente = TMDBClient(CLAVE)
        with mock.patch.object(http_body, "open_allowed_url", fake_urlopen):
            with self.assertRaises(TMDBError) as ctx:
                cliente._request(cliente._build_url("/search/movie"))
        self.assertNotIn(CLAVE, str(ctx.exception))
        self.assertNotIn("api_key", str(ctx.exception))


class TrailerUrlTests(unittest.TestCase):
    """Fase 0 (L2): trailer_url solo YouTube HTTPS normalizada."""

    def test_safe_trailer_url_accepts_youtube_watch(self) -> None:
        self.assertEqual(
            safe_trailer_url("https://www.youtube.com/watch?v=abc123_-X"),
            "https://www.youtube.com/watch?v=abc123_-X",
        )
        # Parámetros extra se descartan al normalizar.
        self.assertEqual(
            safe_trailer_url(
                "https://www.youtube.com/watch?v=abc123&t=9s#frag"),
            "https://www.youtube.com/watch?v=abc123",
        )

    def test_safe_trailer_url_rejects_everything_else(self) -> None:
        for url in (
            "http://www.youtube.com/watch?v=abc123",
            "https://evil.example.com/watch?v=abc123",
            "https://www.youtube.com.evil.example/watch?v=abc123",
            "https://www.youtube.com/watch?v=abc123%26injected",
            "https://www.youtube.com/watch?v=",
            "https://www.youtube.com/embed/abc123",
            "file:///etc/passwd",
            "javascript:alert(1)",
            "",
            None,
            42,
        ):
            self.assertIsNone(safe_trailer_url(url), repr(url))


class ImageAllowlistTests(unittest.TestCase):
    def test_is_allowed_image_url(self) -> None:
        self.assertTrue(
            is_allowed_image_url("https://image.tmdb.org/t/p/w500/x.jpg")
        )
        for url in (
            "http://image.tmdb.org/t/p/w500/x.jpg",
            "https://evil.example.com/x.jpg",
            "https://image.tmdb.org@evil.example.com/x.jpg",
            "https://api.themoviedb.org/3/movie/1",
            "http://169.254.169.254/latest/meta-data",
            "",
        ):
            self.assertFalse(is_allowed_image_url(url), url)

    def test_download_image_rejected_without_network(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "x.jpg"
            with mock.patch.object(
                http_body, "open_allowed_url"
            ) as opener:
                self.assertFalse(
                    download_image("http://169.254.169.254/x.jpg", dest)
                )
            opener.assert_not_called()
            self.assertFalse(dest.exists())

    def test_download_image_allowed_host_downloads(self) -> None:
        payload = b"\xff\xd8\xff\xe0" + b"A" * 100
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "x.jpg"
            with mock.patch.object(
                http_body,
                "open_allowed_url",
                return_value=_Resp(payload),
            ):
                self.assertTrue(
                    download_image(
                        "https://image.tmdb.org/t/p/w500/x.jpg", dest
                    )
                )
            self.assertEqual(dest.read_bytes(), payload)

    def test_poster_downloader_fetch_rejects_without_network(self) -> None:
        from core import poster_downloader as pd

        with mock.patch.object(http_body, "open_allowed_url") as opener:
            self.assertIsNone(
                pd._fetch_image_bytes("https://evil.example.com/x.jpg")
            )
        opener.assert_not_called()

    def test_poster_downloader_fetch_allowed_host(self) -> None:
        from core import poster_downloader as pd

        payload = b"\xff\xd8\xff\xe0" + b"B" * 50
        with mock.patch.object(
            http_body, "open_allowed_url", return_value=_Resp(payload)
        ):
            self.assertEqual(
                pd._fetch_image_bytes(
                    "https://image.tmdb.org/t/p/w500/x.jpg"
                ),
                payload,
            )


class InputValidationTests(unittest.TestCase):
    def test_videos_reject_non_int_ids_without_network(self) -> None:
        cliente = TMDBClient(CLAVE)
        with mock.patch.object(http_body, "open_allowed_url") as opener:
            for bad in (0, -1, True, "11", "../search/movie", 1.5, None):
                with self.assertRaises(TMDBError, msg=repr(bad)):
                    cliente.get_movie_videos(bad)  # type: ignore[arg-type]
                with self.assertRaises(TMDBError, msg=repr(bad)):
                    cliente.get_tv_videos(bad)  # type: ignore[arg-type]
        opener.assert_not_called()

    def test_trailer_key_injection_skipped(self) -> None:
        videos = [
            {"site": "YouTube", "type": "Trailer", "key": "abc&list=evil"},
            {"site": "YouTube", "type": "Trailer", "key": "dQw4w9WgXcQ"},
        ]
        self.assertEqual(
            TMDBClient._pick_trailer(videos),
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        )
        self.assertIsNone(
            TMDBClient._pick_trailer(
                [{"site": "YouTube", "type": "Trailer", "key": "a b?x=1"}]
            )
        )

    def test_tmdb_key_with_spaces_rejected_at_save(self) -> None:
        from core.tmdb_key_store import TmdbKeyStore
        from core.vault_manager import VaultError

        with self.assertRaises(VaultError):
            TmdbKeyStore._validate("clave con espacios")
        with self.assertRaises(VaultError):
            TmdbKeyStore._validate("clave\ncon\tcontroles")
        self.assertEqual(
            TmdbKeyStore._validate("abcDEF0123._-xyz"), "abcDEF0123._-xyz"
        )

    def test_poster_id_confinement(self) -> None:
        from core.media_manager import downloaded_poster
        from core.poster_downloader import _poster_dest, _write_image_bytes

        self.assertIsNone(downloaded_poster("../fuera"))
        self.assertIsNone(downloaded_poster("a/b"))
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            self.assertIsNone(_poster_dest(base, "../fuera"))
            self.assertIsNone(_poster_dest(base, ""))
            self.assertEqual(
                _poster_dest(base, "abc123"), base / "abc123.jpg"
            )
            # _write_image_bytes rechaza nombres fuera del patrón.
            payload = b"\xff\xd8\xff\xe0" + b"A" * 20
            self.assertFalse(_write_image_bytes(payload, base / "con espacio.jpg"))


if __name__ == "__main__":
    unittest.main()
