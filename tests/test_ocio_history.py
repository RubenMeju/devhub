"""Tests directos del mixin de historial de OcioTab (ui/ocio_history.py).

Antes este mixin (~850 líneas de UI de usuario: resume, borrar/
restaurar/deshacer, limpiar, siguiente episodio) no tenía ningún
test directo: en el resto de la suite se mockeaba. Aquí se ejercita
sobre una pestaña Ocio real offscreen con MediaManager temporal.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class _TabFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def _pump(self) -> None:
        self._app.processEvents()
        self._app.processEvents()

    def _make_tab(self, tmp: str, media_extra: dict | None = None):
        from core.media_manager import MediaManager
        from ui.ocio_tab import OcioTab

        root = Path(tmp)
        media = {
            "movies_folder": str(root / "pelis"),
            "series_folder": str(root / "series"),
            "download_folders": [str(root / "dl")],
            "scan_on_startup": False,
        }
        media.update(media_extra or {})
        tab = OcioTab(config={"media": media})
        tab._media_manager = MediaManager(str(root / "history.json"))

        def _cleanup() -> None:
            try:
                tab.cleanup()
            except Exception:
                pass
            tab.deleteLater()
            self._pump()

        self.addCleanup(_cleanup)
        return tab

    @staticmethod
    def _file(tmp: str, rel: str) -> str:
        path = Path(tmp) / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"\x00" * 32)
        return str(path)

    def _seed(self, tab, path: str, title: str, kind: str, **kw) -> None:
        tab._media_manager.mark_watched(path, title, kind, **kw)

    def _series_setup(self, tab, tmp: str, count: int = 3) -> list[dict]:
        from core.media_manager import show_key

        eps: list[dict] = []
        for i in range(1, count + 1):
            path = self._file(tmp, f"Show/S01E{i:02d}.mkv")
            eps.append({
                "path": path,
                "title": "Show",
                "kind": "series",
                "show_key": show_key("Show"),
                "season": 1,
                "episode": i,
            })
        tab._series_episodes = list(eps)
        tab._rebuild_history_library_index()
        return eps

    def _record(self, tab, path: str) -> dict | None:
        for rec in tab._media_manager.get_history(limit=5000):
            if rec.get("path") == path:
                return rec
        return None


class ResumeTests(_TabFixture):
    def test_watched_paths_and_record_lookup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            a = self._file(tmp, "a.mkv")
            self._seed(tab, a, "A", "movie", progress_ms=1000,
                       duration_ms=9000)
            self.assertEqual(tab._watched_paths(), {a})
            rec = tab._history_record_for(a)
            self.assertIsNotNone(rec)
            self.assertEqual(rec["progress_ms"], 1000)
            self.assertIsNone(tab._history_record_for("/m/nope.mkv"))
            self.assertIsNone(tab._history_record_for(""))

    def test_resume_mid_progress_and_finished(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            mid = self._file(tmp, "mid.mkv")
            done = self._file(tmp, "done.mkv")
            zero = self._file(tmp, "zero.mkv")
            self._seed(tab, mid, "Mid", "movie", progress_ms=50000,
                       duration_ms=100000)
            self._seed(tab, done, "Done", "movie", progress_ms=96000,
                       duration_ms=100000)
            self._seed(tab, zero, "Zero", "movie", progress_ms=0,
                       duration_ms=100000)
            self.assertEqual(
                tab._resume_position_ms({"path": mid, "kind": "movie"}),
                50000)
            # >=95%: ya vista, reiniciar desde el principio.
            self.assertIsNone(
                tab._resume_position_ms({"path": done, "kind": "movie"}))
            self.assertIsNone(
                tab._resume_position_ms({"path": zero, "kind": "movie"}))
            self.assertIsNone(tab._resume_position_ms(
                {"path": "/m/inexistente.mkv", "kind": "movie"}))

    def test_resume_restart_flag_and_memory_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            a = self._file(tmp, "a.mkv")
            tab._media_manager.queue_mark_watched(
                a, "A", "movie", progress_ms=50000, duration_ms=100000,
                restart=True)
            self.assertTrue(tab._media_manager.flush_pending_saves(5))
            self.assertIsNone(
                tab._resume_position_ms({"path": a, "kind": "movie"}))
            # Marca en memoria (_restart_paths) sin flag persistido.
            b = self._file(tmp, "b.mkv")
            self._seed(tab, b, "B", "movie", progress_ms=50000,
                       duration_ms=100000)
            tab._restart_paths.add(b)
            self.assertIsNone(
                tab._resume_position_ms({"path": b, "kind": "movie"}))

    def test_resume_music_off_by_default_and_video_toggle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            song = self._file(tmp, "tema.mp3")
            self._seed(tab, song, "Tema", "music", progress_ms=30000,
                       duration_ms=200000)
            # Música: sin music_resume no se reanuda a mitad de canción.
            self.assertIsNone(
                tab._resume_position_ms({"path": song, "kind": "music"}))
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp, {"music_resume": True})
            song = self._file(tmp, "tema.mp3")
            self._seed(tab, song, "Tema", "music", progress_ms=30000,
                       duration_ms=200000)
            self.assertEqual(
                tab._resume_position_ms({"path": song, "kind": "music"}),
                30000)
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp, {"video_resume": False})
            movie = self._file(tmp, "peli.mkv")
            self._seed(tab, movie, "Peli", "movie", progress_ms=30000,
                       duration_ms=200000)
            self.assertIsNone(
                tab._resume_position_ms({"path": movie, "kind": "movie"}))

    def test_known_duration(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            a = self._file(tmp, "a.mkv")
            self._seed(tab, a, "A", "movie", progress_ms=1000,
                       duration_ms=9000)
            self.assertEqual(tab._known_duration_ms({"path": a}), 9000)
            self.assertIsNone(tab._known_duration_ms({"path": "/m/x.mkv"}))


class NextEpisodeTests(_TabFixture):
    def test_find_next_episode_existing_and_missing_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            eps = self._series_setup(tab, tmp)
            nxt, known = tab._find_next_episode(
                {"path": eps[0]["path"], "title": "Show"})
            self.assertTrue(known)
            self.assertEqual(nxt["path"], eps[1]["path"])
            # El siguiente debe existir en disco: sin salto al E03.
            Path(eps[1]["path"]).unlink()
            nxt, known = tab._find_next_episode(
                {"path": eps[0]["path"], "title": "Show"})
            self.assertTrue(known)
            self.assertIsNone(nxt)
            # Último episodio: sin siguiente.
            nxt, known = tab._find_next_episode(
                {"path": eps[2]["path"], "title": "Show"})
            self.assertTrue(known)
            self.assertIsNone(nxt)

    def test_find_next_episode_unknown_library(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            nxt, known = tab._find_next_episode(
                {"path": "/x/S01E01.mkv", "title": "Show"})
            self.assertIsNone(nxt)
            self.assertFalse(known)

    def test_next_for_player_series_movie_and_ex(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            eps = self._series_setup(tab, tmp)
            item = {"path": eps[0]["path"], "title": "Show",
                    "kind": "series",
                    "episode_label": "S01E01"}
            got = tab._next_for_player(item)
            self.assertIsNotNone(got)
            self.assertEqual(got["path"], eps[1]["path"])
            nxt, src = tab._next_for_player_ex(item)
            self.assertEqual(src, "series")
            self.assertEqual(nxt["path"], eps[1]["path"])
            # Película: sin siguiente.
            self.assertIsNone(tab._next_for_player(
                {"path": eps[0]["path"], "kind": "movie"}))
            nxt, src = tab._next_for_player_ex(
                {"path": eps[0]["path"], "kind": "movie"})
            self.assertIsNone(nxt)
            self.assertEqual(src, "")

    def test_next_for_player_music_queue(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            paths = [self._file(tmp, n) for n in ("a.mp3", "b.mp3", "c.mp3")]
            queue = [{"path": p, "kind": "music"} for p in paths]
            tab._music_queue = list(queue)
            tab._music_queue_pos = 0
            tab._music_queue_active = True
            got = tab._next_for_player({"path": paths[0], "kind": "music"})
            self.assertEqual(got["path"], paths[1])
            # Repeat-one: el "siguiente" es la misma canción.
            tab._music_repeat = "one"
            got = tab._next_for_player({"path": paths[0], "kind": "music"})
            self.assertEqual(got["path"], paths[0])
            # Cola inactiva: sin siguiente para el reproductor.
            tab._music_repeat = "off"
            tab._music_queue_active = False
            self.assertIsNone(tab._next_for_player(
                {"path": paths[0], "kind": "music"}))

    def test_first_unwatched_episode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            eps = self._series_setup(tab, tmp)
            self._seed(tab, eps[0]["path"], "Show", "series",
                       progress_ms=100000, duration_ms=100000)
            got = tab._first_unwatched_episode(
                {"seasons": {1: list(eps)}})
            self.assertEqual(got["path"], eps[1]["path"])

    def test_first_unwatched_prefers_in_progress(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            eps = self._series_setup(tab, tmp)
            mid = dict(eps[1], progress_ms=50000, duration_ms=100000,
                       watched_at="2026-02-01T10:00:00+00:00")
            got = tab._first_unwatched_episode(
                {"seasons": {1: [eps[0], mid, eps[2]]}})
            self.assertEqual(got["path"], eps[1]["path"])


class HistoryActionsTests(_TabFixture):
    def test_snapshot_dedupes_and_restore_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            a = self._file(tmp, "a.mkv")
            self._seed(tab, a, "A", "movie", progress_ms=1234,
                       duration_ms=9000,
                       watched_at="2026-02-01T10:00:00+00:00")
            snap = tab._snapshot_history_records([a, a, "", "/m/nope.mkv"])
            self.assertEqual(len(snap), 1)
            self.assertEqual(snap[0]["progress_ms"], 1234)
            tab._media_manager.delete_history_entry(a)
            self.assertIsNone(self._record(tab, a))
            tab._on_history_restore(snap)
            rec = self._record(tab, a)
            self.assertIsNotNone(rec)
            self.assertEqual(rec["progress_ms"], 1234)
            self.assertEqual(rec["duration_ms"], 9000)
            self.assertEqual(rec["watched_at"], "2026-02-01T10:00:00+00:00")

    def test_delete_with_undo_and_restart_paths_cleared(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            a = self._file(tmp, "a.mkv")
            b = self._file(tmp, "b.mkv")
            self._seed(tab, a, "A", "movie", progress_ms=100,
                       duration_ms=9000)
            self._seed(tab, b, "B", "movie", progress_ms=100,
                       duration_ms=9000)
            tab._restart_paths.add(a)
            undos: list = []
            with mock.patch.object(
                    tab, "_show_history_undo",
                    side_effect=lambda recs, msg: undos.append((recs, msg))):
                tab._on_history_delete([{"path": a}])
            self.assertIsNone(self._record(tab, a))
            self.assertIsNotNone(self._record(tab, b))
            self.assertNotIn(a, tab._restart_paths)
            self.assertEqual(len(undos), 1)
            self.assertEqual(undos[0][0][0]["path"], a)
            # Forma tolerante: un único dict.
            tab._on_history_delete({"path": b})
            self.assertIsNone(self._record(tab, b))

    def test_restart_deletes_record_and_clears_memory_flag(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            a = self._file(tmp, "a.mkv")
            self._seed(tab, a, "A", "movie", progress_ms=5000,
                       duration_ms=9000)
            tab._restart_paths.add(a)
            undos: list = []
            with mock.patch.object(
                    tab, "_show_history_undo",
                    side_effect=lambda recs, msg: undos.append(recs)):
                tab._on_history_restart({"path": a})
            self.assertIsNone(self._record(tab, a))
            self.assertNotIn(a, tab._restart_paths)
            self.assertEqual(len(undos), 1)

    def test_mark_seen_with_and_without_duration(self) -> None:
        from PySide6.QtWidgets import QMessageBox

        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            a = self._file(tmp, "a.mkv")
            self._seed(tab, a, "A", "movie", progress_ms=1000,
                       duration_ms=9000)
            undos: list = []
            with mock.patch.object(
                    tab, "_show_history_undo",
                    side_effect=lambda recs, msg: undos.append(recs)):
                tab._on_history_mark_seen(
                    {"path": a, "title": "A", "kind": "movie"})
            rec = self._record(tab, a)
            self.assertEqual(rec["progress_ms"], 9000)
            self.assertEqual(rec["duration_ms"], 9000)
            self.assertEqual(len(undos), 1)
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            a = self._file(tmp, "a.mkv")
            self._seed(tab, a, "A", "movie", progress_ms=1000,
                       duration_ms=None)
            with mock.patch(
                    "ui.ocio_history.QMessageBox.information") as info:
                info.return_value = QMessageBox.StandardButton.Ok
                tab._on_history_mark_seen(
                    {"path": a, "title": "A", "kind": "movie"})
            self.assertTrue(info.called)
            self.assertEqual(self._record(tab, a)["progress_ms"], 1000)

    def test_clear_history_seen_scope_and_cancel(self) -> None:
        from PySide6.QtWidgets import QMessageBox

        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            seen_p = self._file(tmp, "seen.mkv")
            mid_p = self._file(tmp, "mid.mkv")
            self._seed(tab, seen_p, "Seen", "movie", progress_ms=9000,
                       duration_ms=9000)
            self._seed(tab, mid_p, "Mid", "movie", progress_ms=1000,
                       duration_ms=9000)
            # Cancelar (No) no borra nada.
            with mock.patch.object(
                    QMessageBox, "question",
                    return_value=QMessageBox.StandardButton.No):
                tab._clear_history("seen")
            self.assertIsNotNone(self._record(tab, seen_p))
            # Aceptar con scope "seen" solo borra las vistas.
            with mock.patch.object(
                    QMessageBox, "question",
                    return_value=QMessageBox.StandardButton.Yes):
                tab._clear_history("seen")
            self.assertIsNone(self._record(tab, seen_p))
            self.assertIsNotNone(self._record(tab, mid_p))

    def test_clear_history_all(self) -> None:
        from PySide6.QtWidgets import QMessageBox

        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            a = self._file(tmp, "a.mkv")
            b = self._file(tmp, "b.mkv")
            self._seed(tab, a, "A", "movie", progress_ms=100,
                       duration_ms=9000)
            self._seed(tab, b, "B", "series", progress_ms=100,
                       duration_ms=9000)
            with mock.patch.object(
                    QMessageBox, "question",
                    return_value=QMessageBox.StandardButton.Yes):
                tab._clear_history("all")
            self.assertEqual(tab._media_manager.get_history(limit=10), [])


class DisplayAndQueueTests(_TabFixture):
    def test_history_display_movie_and_series_next(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            eps = self._series_setup(tab, tmp)
            self._seed(tab, eps[0]["path"], "Show", "series",
                       progress_ms=50000, duration_ms=100000,
                       subtitle="S01E01")
            rec = self._record(tab, eps[0]["path"])
            disp = tab._history_display(rec)
            self.assertTrue(disp["file_exists"])
            self.assertIsNotNone(disp["series"])
            self.assertEqual(disp["next_item"]["path"], eps[1]["path"])

    def test_load_history_populates_entries(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            a = self._file(tmp, "a.mkv")
            self._seed(tab, a, "A", "movie", progress_ms=100,
                       duration_ms=9000)
            tab._load_history()
            self.assertEqual(len(tab._history_entries), 1)

    def test_resolve_poster_from_library_and_cache(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            a = self._file(tmp, "a.mkv")
            tab._history_lib_by_path = {a: {"poster": "/posters/a.jpg"}}
            self.assertEqual(
                tab._resolve_history_poster({"path": a, "kind": "movie"}),
                "/posters/a.jpg")
            self.assertIsNone(tab._resolve_history_poster(
                {"path": "/m/desconocida.mkv", "kind": "movie"}))

    def test_queue_mark_watched_enqueues_and_sync_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            a = self._file(tmp, "a.mkv")
            tab._queue_mark_watched(path=a, title="A", kind="movie",
                                    progress_ms=321, duration_ms=9000)
            self.assertTrue(tab._media_manager.flush_pending_saves(5))
            self.assertEqual(self._record(tab, a)["progress_ms"], 321)

        # Manager sin cola: cae a mark_watched síncrono.
        class _SyncManager:
            def __init__(self) -> None:
                self.calls: list[dict] = []

            def mark_watched(self, **kwargs) -> None:
                self.calls.append(kwargs)

        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            sync = _SyncManager()
            tab._media_manager = sync  # type: ignore[assignment]
            tab._queue_mark_watched(path="/m/x.mkv", title="X",
                                    kind="movie", progress_ms=1)
            self.assertEqual(len(sync.calls), 1)
            self.assertEqual(sync.calls[0]["path"], "/m/x.mkv")

    def test_show_history_undo_delegates_to_page(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            seen: list = []
            page = SimpleNamespace(
                show_undo=lambda recs, msg: seen.append((recs, msg)))
            tab._home_stack = SimpleNamespace(history_page=page)
            tab._show_history_undo([{"path": "/m/a.mkv"}], "Borrado")
            self.assertEqual(len(seen), 1)
            self.assertEqual(seen[0][1], "Borrado")
            tab._home_stack = None
            toasts: list = []
            orig_toast = tab.show_toast
            tab.show_toast = lambda msg: toasts.append(msg)  # type: ignore[method-assign]
            try:
                tab._show_history_undo([], "Sin página")
            finally:
                tab.show_toast = orig_toast  # type: ignore[method-assign]
            self.assertEqual(toasts, ["Sin página"])
