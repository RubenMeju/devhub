"""Tests de core/http_body.py (lectura HTTP con tope duro)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.http_body import (  # noqa: E402
    AllowlistRedirectHandler,
    image_signature_ok,
    read_body_bounded,
)


class _Resp:
    def __init__(self, data: bytes, sized: bool = True):
        self._data = data
        self._sized = sized

    def read(self, n=-1):
        if not self._sized and n != -1:
            raise TypeError("read() takes no size in this double")
        return self._data if n < 0 else self._data[:n]


class ReadBodyBoundedTests(unittest.TestCase):
    def test_small_body_returned_verbatim(self) -> None:
        self.assertEqual(read_body_bounded(_Resp(b"hola"), 100), b"hola")

    def test_oversize_truncated_to_limit_plus_one(self) -> None:
        body = read_body_bounded(_Resp(b"A" * 5000), 100)
        self.assertEqual(len(body), 101)

    def test_typeerror_without_size_fails_closed(self) -> None:
        # Sin read(n) no hay tope duro posible: debe fallar, no leer
        # el flujo entero sin tamaño y recortar después.
        with self.assertRaises(TypeError):
            read_body_bounded(_Resp(b"B" * 5000, sized=False), 100)

    def test_exact_limit_not_truncated(self) -> None:
        body = read_body_bounded(_Resp(b"C" * 100), 100)
        self.assertEqual(len(body), 100)


class _InfiniteResp:
    """Flujo sin EOF: cada read(n) devuelve n bytes y anota lo pedido."""

    def __init__(self) -> None:
        self.requested: list[int] = []

    def read(self, n=-1):
        self.requested.append(n)
        return b"x" * n


class _StreamResp:
    """Stream con posición real (como http.client): read(n) avanza."""

    def __init__(self, data: bytes):
        self._data = data
        self._pos = 0

    def read(self, n=-1):
        if n < 0:
            n = len(self._data) - self._pos
        chunk = self._data[self._pos:self._pos + n]
        self._pos += len(chunk)
        return chunk


class ReadBodyBoundedStreamingTests(unittest.TestCase):
    def test_infinite_stream_stops_at_limit_plus_one(self) -> None:
        resp = _InfiniteResp()
        body = read_body_bounded(resp, 200_000)
        self.assertEqual(len(body), 200_001)
        # Nunca se pidio mas que el chunk ni mas que el objetivo total:
        # la memoria acumulada no puede superar limit + 1.
        self.assertTrue(all(0 < n <= 65_536 for n in resp.requested))
        self.assertEqual(sum(resp.requested), 200_001)

    def test_chunks_concatenated_in_order(self) -> None:
        data = b"abcd" * 50_000  # 200_000 bytes, varias pasadas de 64 KiB
        body = read_body_bounded(_StreamResp(data), 150_000)
        self.assertEqual(body, data[:150_001])

    def test_short_chunk_is_eof_no_replay_duplication(self) -> None:
        # Doble que devuelve lo mismo en cada read(n): al ser mas corto
        # que lo pedido se interpreta como EOF, sin duplicar el cuerpo.
        body = read_body_bounded(_Resp(b"0123456789"), 100)
        self.assertEqual(body, b"0123456789")

    def test_stream_short_final_chunk_returned_verbatim(self) -> None:
        body = read_body_bounded(_StreamResp(b"fin"), 100)
        self.assertEqual(body, b"fin")

    def test_empty_body(self) -> None:
        self.assertEqual(read_body_bounded(_StreamResp(b""), 10), b"")

    def test_zero_limit_returns_sentinel_byte(self) -> None:
        self.assertEqual(read_body_bounded(_StreamResp(b"abc"), 0), b"a")

    def test_typeerror_small_body_also_fails_closed(self) -> None:
        with self.assertRaises(TypeError):
            read_body_bounded(_Resp(b"hola", sized=False), 100)


class DeadlineTests(unittest.TestCase):
    def test_expired_deadline_raises_timeout(self) -> None:
        import time

        with self.assertRaises(TimeoutError):
            read_body_bounded(_StreamResp(b"x" * 1000), 10, deadline=time.monotonic() - 1)

    def test_future_deadline_reads_normally(self) -> None:
        import time

        body = read_body_bounded(
            _StreamResp(b"fin"), 100, deadline=time.monotonic() + 60
        )
        self.assertEqual(body, b"fin")


class AllowlistRedirectTests(unittest.TestCase):
    def _req(self, url: str):
        import urllib.request

        return urllib.request.Request(
            url,
            headers={"Authorization": "Bearer secret", "User-Agent": "devhub/1.0"},
        )

    def test_same_host_redirect_keeps_authorization(self) -> None:
        handler = AllowlistRedirectHandler({"api.themoviedb.org"})
        new = handler.redirect_request(
            self._req("https://api.themoviedb.org/3/movie/1"),
            None, 302, "Found", {},
            "https://api.themoviedb.org/3/movie/2",
        )
        self.assertIsNotNone(new)
        self.assertEqual(new.get_header("Authorization"), "Bearer secret")

    def test_cross_host_redirect_strips_authorization(self) -> None:
        handler = AllowlistRedirectHandler({"api.example.com", "cdn.example.com"})
        new = handler.redirect_request(
            self._req("https://api.example.com/a"), None, 302, "Found", {},
            "https://cdn.example.com/b",
        )
        self.assertIsNotNone(new)
        self.assertIsNone(new.get_header("Authorization"))
        self.assertEqual(new.get_header("User-agent"), "devhub/1.0")

    def test_evil_host_rejected(self) -> None:
        handler = AllowlistRedirectHandler({"api.themoviedb.org"})
        self.assertIsNone(
            handler.redirect_request(
                self._req("https://api.themoviedb.org/x"), None, 302, "Found", {},
                "https://evil.example/phish",
            )
        )

    def test_http_downgrade_and_ftp_rejected(self) -> None:
        for target in ("http://api.themoviedb.org/x", "ftp://api.themoviedb.org/x"):
            handler = AllowlistRedirectHandler({"api.themoviedb.org"})
            self.assertIsNone(
                handler.redirect_request(
                    self._req("https://api.themoviedb.org/x"), None, 302, "Found", {},
                    target,
                ),
                target,
            )

    def test_too_many_redirects_rejected(self) -> None:
        handler = AllowlistRedirectHandler({"api.themoviedb.org"}, max_redirects=1)
        req = self._req("https://api.themoviedb.org/x")
        first = handler.redirect_request(req, None, 302, "Found", {}, "https://api.themoviedb.org/y")
        self.assertIsNotNone(first)
        self.assertIsNone(
            handler.redirect_request(first, None, 302, "Found", {}, "https://api.themoviedb.org/z")
        )

    def test_userinfo_trick_host_rejected(self) -> None:
        # hostname real tras la @: debe mandar el host, no el prefijo.
        handler = AllowlistRedirectHandler({"api.themoviedb.org"})
        self.assertIsNone(
            handler.redirect_request(
                self._req("https://api.themoviedb.org/x"), None, 302, "Found", {},
                "https://api.themoviedb.org@evil.example/x",
            )
        )


class ImageSignatureTests(unittest.TestCase):
    def test_valid_signatures(self) -> None:
        self.assertTrue(image_signature_ok(b"\xff\xd8\xff\xe0" + b"\x00" * 8))
        self.assertTrue(image_signature_ok(b"\x89PNG\r\n\x1a\n" + b"\x00" * 4))
        self.assertTrue(image_signature_ok(b"GIF89a" + b"\x00" * 6))
        self.assertTrue(image_signature_ok(b"RIFF\x00\x00\x00\x00WEBP"))

    def test_riff_without_webp_rejected(self) -> None:
        self.assertFalse(image_signature_ok(b"RIFF\x00\x00\x00\x00WAVE"))
        self.assertFalse(image_signature_ok(b"RIFF\x00\x00\x00\x00AVI "))

    def test_truncated_rejected(self) -> None:
        self.assertFalse(image_signature_ok(b"\x89PNG"))
        self.assertFalse(image_signature_ok(b""))
        self.assertFalse(image_signature_ok(b"\xff\xd8\xff"))


if __name__ == "__main__":
    unittest.main()
