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


if __name__ == "__main__":
    unittest.main()
