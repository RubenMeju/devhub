"""Externos en «Continuar viendo» (core.row_model): «Abrir con» a medias."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.row_model import build_rows, external_continue_items  # noqa: E402

TS = "2026-12-30T10:00:00+00:00"


def _rec(path="/tmp/peli.mkv", kind="movie", progress=600_000, duration=7_200_000):
    return {
        "path": path,
        "title": "Peli externa",
        "kind": kind,
        "progress_ms": progress,
        "duration_ms": duration,
        "watched_at": TS,
    }


class ExternalContinueItemsTests(unittest.TestCase):
    def test_in_progress_external_included(self) -> None:
        items = external_continue_items([_rec()], [])
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["path"], "/tmp/peli.mkv")
        self.assertTrue(items[0]["history_external"])
        self.assertNotIn("external", items[0])

    def test_filters(self) -> None:
        records = [
            _rec(path="/tmp/a.mkv"),  # incluido
            _rec(path="/tmp/b.mkv", kind="music"),  # música no
            _rec(path="/tmp/c.mkv", progress=0),  # sin posición
            _rec(path="/tmp/d.mkv", progress=7_200_000),  # vista (100 %)
            _rec(path="/tmp/a.mkv"),  # conocida: fuera
            {"path": "", "kind": "movie"},
            "no-dict",
        ]
        items = external_continue_items(records, ["/tmp/a.mkv"])
        self.assertEqual(items, [])


class BuildRowsExternalTests(unittest.TestCase):
    def test_external_only_in_continue_row(self) -> None:
        ext = external_continue_items([_rec()], [])
        rows = build_rows([], [], [], [], externals=ext)
        self.assertEqual([r.row_id for r in rows], ["continue"])
        self.assertEqual(rows[0].items[0]["path"], "/tmp/peli.mkv")

    def test_external_deduped_against_library(self) -> None:
        movie = {
            "path": "/tmp/peli.mkv",
            "id": "/tmp/peli.mkv",
            "title": "Peli",
            "kind": "movie",
            "progress_ms": 600_000,
            "duration_ms": 7_200_000,
            "watched_at": TS,
        }
        ext = external_continue_items([_rec()], [])
        rows = build_rows([movie], [], [], [], externals=ext)
        cont = [r for r in rows if r.row_id == "continue"]
        self.assertEqual(len(cont), 1)
        self.assertEqual(len(cont[0].items), 1)


if __name__ == "__main__":
    unittest.main()
