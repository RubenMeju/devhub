"""Tests Fase A: registro de sesiones de visionado (puros + PlayerWidget).

Offscreen; sin red ni librería personal. El jsonl va a tmp.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
_TESTS_DIR = Path(__file__).resolve().parent
if str(_TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(_TESTS_DIR))

from core import watch_sessions as ws  # noqa: E402
from helpers import qapp as _app  # noqa: E402
from ui.player_helpers import has_multimedia  # noqa: E402
from ui.player_widget import PlayerWidget  # noqa: E402


class TrackerTests(unittest.TestCase):
    def test_simple_playback_accumulates(self) -> None:
        tr = ws.SessionTracker()
        t0 = 1000.0
        tr.feed(0, True, t0)
        for i in range(1, 13):
            added = tr.feed(i * 1000, True, t0 + i)
            self.assertGreaterEqual(added, 0.0)
        self.assertAlmostEqual(tr.seconds(), 12.0, places=6)

    def test_pause_does_not_count(self) -> None:
        tr = ws.SessionTracker()
        tr.feed(5000, True, 1000.0)
        tr.feed(6000, True, 1001.0)
        self.assertAlmostEqual(tr.seconds(), 1.0, places=6)
        tr.feed(6000, False, 1011.0)  # 10 s en pausa
        self.assertAlmostEqual(tr.seconds(), 1.0, places=6)
        tr.feed(7000, True, 1012.0)  # reanuda: 1 s coherente
        self.assertAlmostEqual(tr.seconds(), 2.0, places=6)

    def test_seek_forward_does_not_count(self) -> None:
        tr = ws.SessionTracker()
        tr.feed(10000, True, 2000.0)
        tr.feed(11000, True, 2001.0)
        self.assertAlmostEqual(tr.seconds(), 1.0, places=6)
        tr.feed(300000, True, 2002.0)  # salto +289 s en 1 s
        self.assertAlmostEqual(tr.seconds(), 1.0, places=6)
        tr.feed(301000, True, 2003.0)  # sigue normal tras el salto
        self.assertAlmostEqual(tr.seconds(), 2.0, places=6)

    def test_seek_backward_does_not_count(self) -> None:
        tr = ws.SessionTracker()
        tr.feed(60000, True, 3000.0)
        tr.feed(61000, True, 3001.0)
        tr.feed(10000, True, 3002.0)  # atrás
        self.assertAlmostEqual(tr.seconds(), 1.0, places=6)

    def test_rebuffering_does_not_count(self) -> None:
        tr = ws.SessionTracker()
        tr.feed(20000, True, 4000.0)
        tr.feed(20000, True, 4010.0)  # 10 s congelado
        self.assertAlmostEqual(tr.seconds(), 0.0, places=6)

    def test_short_session_discarded(self) -> None:
        tr = ws.SessionTracker()
        tr.feed(0, True, 5000.0)
        tr.feed(5000, True, 5005.0)
        meta = ws.build_session_meta(
            {"path": "/v/a.mp4", "title": "A", "kind": "movie"},
            "2026-01-01T10:00:00+01:00",
            "2026-01-01",
        )
        self.assertIsNone(tr.finalize(meta))

    def test_finalize_needs_path_and_dates(self) -> None:
        tr = ws.SessionTracker()
        tr.feed(0, True, 6000.0)
        tr.feed(15000, True, 6015.0)
        self.assertIsNone(tr.finalize({}))


class IoTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.mkdtemp(prefix="devhub-sessions-")
        self.tmp = Path(tmp)
        self.path = self.tmp / "watch_sessions.jsonl"

    def test_append_and_read_roundtrip(self) -> None:
        rec = {
            "v": 1, "path": "/v/a.mp4", "title": "A", "kind": "movie",
            "show": None, "season": None, "episode": None,
            "started_at": "2026-01-01T10:00:00+01:00", "date": "2026-01-01",
            "seconds_played": 65,
        }
        self.assertTrue(ws.append_session(rec, path=self.path))
        out = ws.read_sessions(self.path)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["seconds_played"], 65)
        self.assertEqual(out[0]["title"], "A")

    def test_corrupt_lines_ignored(self) -> None:
        with open(self.path, "w", encoding="utf-8") as h:
            h.write("no-json\n")
            h.write('{"seconds_played": 5}\n')  # sin date/started
            h.write('{"seconds_played": 30, "date": "2026-01-02",'
                    ' "started_at": "x", "path": "p"}\n')
            h.write("[1,2]\n")
        out = ws.read_sessions(self.path)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["date"], "2026-01-02")

    def test_missing_file_reads_empty(self) -> None:
        self.assertEqual(ws.read_sessions(self.tmp / "nope.jsonl"), [])

    def test_read_includes_archived_rotation(self) -> None:
        archived = self.tmp / "watch_sessions.2026-01-01-000000.jsonl"
        archived.write_text(
            '{"v": 1, "path": "/old", "title": "Old", "kind": "movie", '
            '"started_at": "2026-01-01T10:00:00+01:00", "date": "2026-01-01", '
            '"seconds_played": 60}\n',
            encoding="utf-8",
        )
        self.assertTrue(
            ws.append_session(
                {
                    "v": 1,
                    "path": "/new",
                    "title": "New",
                    "kind": "movie",
                    "started_at": "2026-01-02T10:00:00+01:00",
                    "date": "2026-01-02",
                    "seconds_played": 90,
                },
                path=self.path,
            )
        )
        out = ws.read_sessions(self.path)
        self.assertEqual(len(out), 2)
        self.assertEqual({row["title"] for row in out}, {"Old", "New"})
        only_current = ws.read_sessions(self.path, include_archived=False)
        self.assertEqual(len(only_current), 1)
        self.assertEqual(only_current[0]["title"], "New")

    def test_append_failure_never_raises(self) -> None:
        # Apuntar a un directorio: debe devolver False, no lanzar.
        self.assertFalse(ws.append_session({"a": 1}, path=self.tmp))

    def test_rotate_archives_without_deleting(self) -> None:
        self.path.write_bytes(b"x" * 100)
        archived = ws.maybe_rotate(self.path, max_bytes=10)
        self.assertIsNotNone(archived)
        self.assertTrue(Path(str(archived)).is_file())
        self.assertFalse(self.path.exists())
        # Los datos archivados siguen ahí.
        self.assertEqual(Path(str(archived)).stat().st_size, 100)

    def test_no_rotate_when_small(self) -> None:
        self.path.write_bytes(b"x" * 10)
        self.assertIsNone(ws.maybe_rotate(self.path, max_bytes=10 * 1024))


class PlayerHookTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()
        tmp = tempfile.mkdtemp(prefix="devhub-player-sess-")
        self.tmp = Path(tmp)
        self.clip = self.tmp / "clip.mp4"
        self.clip.write_bytes(b"\x00" * 64)
        self.jsonl = self.tmp / "watch_sessions.jsonl"

    def _widget(self) -> PlayerWidget:
        w = PlayerWidget()
        w._session_file = self.jsonl
        return w

    @staticmethod
    def _teardown(w) -> None:  # type: ignore[no-untyped-def]
        from helpers import teardown_player_widget

        teardown_player_widget(w)

    def test_save_progress_payload_unchanged(self) -> None:
        if not has_multimedia():
            self.skipTest("Qt Multimedia unavailable")
        w = self._widget()
        try:
            payloads: list[dict] = []
            w.save_progress.connect(payloads.append)
            item = {"path": str(self.clip), "title": "Clip", "kind": "movie"}
            self.assertTrue(w.open_item(item))
            self.assertGreaterEqual(len(payloads), 1)
            first = payloads[0]
            self.assertEqual(
                set(first.keys()),
                {"path", "title", "kind", "progress_ms", "duration_ms",
                 "year", "subtitle"},
            )
            self.assertEqual(first["path"], str(self.clip))
            self.assertEqual(first["progress_ms"], 0)
            self.assertIsNone(first["duration_ms"])
        finally:
            self._teardown(w)

    def test_session_written_and_idempotent(self) -> None:
        w = self._widget()
        try:
            item = {"path": str(self.clip), "title": "Clip", "kind": "movie"}
            w.open_item(item)
            tr = w._session_tracker
            self.assertIsNotNone(tr)
            t0 = 7000.0
            tr.feed(0, True, t0)
            for i in range(1, 13):
                tr.feed(i * 1000, True, t0 + i)
            w._close_session()
            w._close_session()  # idempotente: una sola escritura
            lines = self.jsonl.read_text(encoding="utf-8").strip().splitlines()
            self.assertEqual(len(lines), 1)
            rec = json.loads(lines[0])
            self.assertEqual(rec["seconds_played"], 12)
            self.assertEqual(rec["path"], str(self.clip))
            self.assertEqual(rec["v"], 1)
        finally:
            self._teardown(w)

    def test_short_session_not_written(self) -> None:
        w = self._widget()
        try:
            w.open_item({"path": str(self.clip), "title": "C", "kind": "movie"})
            tr = w._session_tracker
            tr.feed(0, True, 8000.0)
            tr.feed(3000, True, 8003.0)
            w._close_session()
            self.assertFalse(self.jsonl.exists())
        finally:
            self._teardown(w)

    def test_item_change_closes_previous(self) -> None:
        w = self._widget()
        try:
            clip2 = self.tmp / "clip2.mp4"
            clip2.write_bytes(b"\x00" * 64)
            w.open_item({"path": str(self.clip), "title": "A", "kind": "movie"})
            tr = w._session_tracker
            t0 = 9000.0
            tr.feed(0, True, t0)
            for i in range(1, 12):
                tr.feed(i * 1000, True, t0 + i)
            w.open_item({"path": str(clip2), "title": "B", "kind": "movie"})
            lines = self.jsonl.read_text(encoding="utf-8").strip().splitlines()
            self.assertEqual(len(lines), 1)
            rec = json.loads(lines[0])
            self.assertEqual(rec["title"], "A")
            self.assertIsNotNone(w._session_tracker)
            self.assertEqual((w._session_meta or {}).get("title"), "B")
        finally:
            self._teardown(w)

    def test_missing_file_preserves_current_item_and_session(self) -> None:
        # Regresión: open_item validaba el archivo DESPUÉS de mutar el
        # estado: cerraba la sesión anterior, abría una para el item
        # inexistente y cambiaba _item/títulos aunque nada sonara.
        if not has_multimedia():
            self.skipTest("Qt Multimedia unavailable")
        w = self._widget()
        try:
            item = {"path": str(self.clip), "title": "A", "kind": "movie"}
            self.assertTrue(w.open_item(item))
            errors: list[str] = []
            w.error_message.connect(errors.append)
            missing = {
                "path": str(self.tmp / "nope.mp4"),
                "title": "Ghost",
                "kind": "movie",
            }
            self.assertFalse(w.open_item(missing))
            self.assertEqual(len(errors), 1)
            self.assertEqual(w._item, item)
            self.assertEqual((w._session_meta or {}).get("title"), "A")
            self.assertFalse(self.jsonl.exists())  # sesión anterior intacta
        finally:
            self._teardown(w)

    def test_write_failure_never_breaks_playback(self) -> None:
        if not has_multimedia():
            self.skipTest("Qt Multimedia unavailable")
        w = self._widget()
        w._session_file = self.tmp  # directorio: append fallará
        try:
            payloads: list[dict] = []
            w.save_progress.connect(payloads.append)
            self.assertTrue(
                w.open_item({"path": str(self.clip), "title": "C",
                             "kind": "movie"})
            )
            tr = w._session_tracker
            tr.feed(0, True, 9500.0)
            tr.feed(12000, True, 9512.0)
            w._close_session()  # no debe lanzar
            w._on_back()  # no debe lanzar
            self.assertGreaterEqual(len(payloads), 1)
        finally:
            self._teardown(w)


if __name__ == "__main__":
    unittest.main()
