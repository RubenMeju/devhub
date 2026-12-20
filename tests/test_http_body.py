"""Tests de core/http_body.py (lectura HTTP con tope duro)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.http_body import read_body_bounded  # noqa: E402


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

    def test_typeerror_fallback_still_bounded(self) -> None:
        body = read_body_bounded(_Resp(b"B" * 5000, sized=False), 100)
        self.assertEqual(len(body), 101)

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

    def test_typeerror_small_body_verbatim(self) -> None:
        body = read_body_bounded(_Resp(b"hola", sized=False), 100)
        self.assertEqual(body, b"hola")


if __name__ == "__main__":
    unittest.main()
