"""Tests Fase 2b: Bearer TMDB (fuera de la URL), errores sin filtrar
y allowlist de imagen HTTPS/image.tmdb.org en las descargas."""

from __future__ import annotations

import io
import sys
import tempfile
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.tmdb_client import (  # noqa: E402
    TMDBClient,
    TMDBError,
    download_image,
    is_allowed_image_url,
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

        def fake_urlopen(req, timeout=None):
            capturada["req"] = req
            return _Resp(b"{}")

        cliente = TMDBClient(CLAVE)
        with mock.patch.object(
            urllib.request, "urlopen", fake_urlopen
        ):
            resultado = cliente._request(cliente._build_url("/search/movie"))
        self.assertEqual(resultado, {})
        req = capturada["req"]
        self.assertNotIn(CLAVE, req.full_url)
        self.assertEqual(
            req.get_header("Authorization"), f"Bearer {CLAVE}"
        )

    def test_generic_error_message_does_not_leak(self) -> None:
        def fake_urlopen(req, timeout=None):
            raise ValueError(f"boom en {req.full_url} con {CLAVE}")

        cliente = TMDBClient(CLAVE)
        with mock.patch.object(urllib.request, "urlopen", fake_urlopen):
            with self.assertRaises(TMDBError) as ctx:
                cliente._request(cliente._build_url("/search/movie"))
        self.assertNotIn(CLAVE, str(ctx.exception))
        self.assertNotIn("api_key", str(ctx.exception))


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
                urllib.request, "urlopen"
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
                urllib.request,
                "urlopen",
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

        with mock.patch.object(urllib.request, "urlopen") as opener:
            self.assertIsNone(
                pd._fetch_image_bytes("https://evil.example.com/x.jpg")
            )
        opener.assert_not_called()

    def test_poster_downloader_fetch_allowed_host(self) -> None:
        from core import poster_downloader as pd

        payload = b"\xff\xd8\xff\xe0" + b"B" * 50
        with mock.patch.object(
            urllib.request, "urlopen", return_value=_Resp(payload)
        ):
            self.assertEqual(
                pd._fetch_image_bytes(
                    "https://image.tmdb.org/t/p/w500/x.jpg"
                ),
                payload,
            )


if __name__ == "__main__":
    unittest.main()
