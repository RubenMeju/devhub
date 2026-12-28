"""Tests del reproductor musical: cola (repeat/shuffle/autoplay),
resume desde 0, panel de cola, mini-barra y teclas multimedia.

Sobre una pestaña Ocio real offscreen (mismo fixture que
test_ocio_mixins), mockeando el reproductor/`_play_item` o usando un
PlayerWidget real solo donde importa el comportamiento Qt.
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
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
    def _audio(tmp: str, name: str) -> str:
        path = Path(tmp) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"fake-audio")
        return str(path)

    @staticmethod
    def _setup_queue(tab, tmp: str, names=("a.mp3", "b.mp3", "c.mp3")):
        paths = [_TabFixture._audio(tmp, n) for n in names]
        tab._music_queue = [
            {"path": p, "kind": "music", "title": Path(p).stem,
             "artist": "Artista"}
            for p in paths
        ]
        tab._music_queue_pos = 0
        tab._music_queue_active = True
        return paths


class ConfigSanitizerTests(_TabFixture):
    def test_music_sanitizers_defaults_and_invalid(self) -> None:
        from core.config import (
            sanitize_music_mini_player,
            sanitize_music_repeat,
            sanitize_music_resume,
            sanitize_music_shuffle,
        )

        self.assertEqual(sanitize_music_repeat(None), "off")
        self.assertEqual(sanitize_music_repeat("ALL"), "all")
        self.assertEqual(sanitize_music_repeat("one"), "one")
        self.assertEqual(sanitize_music_repeat("basura"), "off")
        self.assertEqual(sanitize_music_repeat(123), "off")
        self.assertFalse(sanitize_music_shuffle(None))
        self.assertTrue(sanitize_music_shuffle(True))
        self.assertFalse(sanitize_music_shuffle("si"))
        self.assertFalse(sanitize_music_resume(None))
        self.assertTrue(sanitize_music_resume(True))
        self.assertTrue(sanitize_music_mini_player(None))
        self.assertFalse(sanitize_music_mini_player(False))


class QueueNavigationTests(_TabFixture):
    def test_next_prev_sequential_and_bounds(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            self._setup_queue(tab, tmp)
            self.assertEqual(tab._music_next_index(), 1)
            self.assertIsNone(tab._music_prev_index())
            tab._music_queue_pos = 2
            self.assertIsNone(tab._music_next_index())
            self.assertEqual(tab._music_prev_index(), 1)

    def test_repeat_all_wraps(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            self._setup_queue(tab, tmp)
            tab._music_repeat = "all"
            tab._music_queue_pos = 2
            self.assertEqual(tab._music_next_index(), 0)
            tab._music_queue_pos = 0
            self.assertEqual(tab._music_prev_index(), 2)

    def test_next_skips_missing_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            paths = self._setup_queue(tab, tmp)
            Path(paths[1]).unlink()
            self.assertEqual(tab._music_next_index(), 2)

    def test_shuffle_next_is_valid_and_not_current(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            self._setup_queue(tab, tmp, names=("a.mp3", "b.mp3", "c.mp3", "d.mp3"))
            tab._music_shuffle = True
            tab._music_shuffle_order = None
            nxt = tab._music_next_index()
            self.assertIn(nxt, (1, 2, 3))
            self.assertEqual(tab._music_prev_index(), tab._music_prev_index())

class GaplessSwapTests(_TabFixture):
    def test_widget_swap_plays_preloaded_and_preloads_following(self) -> None:
        from ui import player_widget as pw
        from ui.player_widget import PlayerWidget

        if not pw.has_multimedia():
            self.skipTest("Qt Multimedia unavailable")
        w = PlayerWidget()
        self.addCleanup(lambda: (w.shutdown(), w.deleteLater(), self._pump()))
        old_active, twin = mock.Mock(), mock.Mock()
        w._player_active = old_active
        w._player_twin = twin
        w._audio_active = mock.Mock()
        w._audio_active.volume.return_value = 0.7
        w._audio_active.isMuted.return_value = False
        w._audio_twin = mock.Mock()
        w._next_source = "music"
        w._is_audio_mode = True
        nxt = {"path": "/m/b.mp3", "kind": "music", "title": "b"}
        following = {"path": "/m/c.mp3", "kind": "music", "title": "c"}
        w._gapless_preloaded_item = dict(nxt)
        w._gapless_preloaded_path = "/m/b.mp3"
        seen: list = []

        def _provider(item):
            seen.append(item)
            return dict(following)

        w._gapless_next_provider = _provider
        self.assertTrue(w._gapless_try_swap())
        self.assertIs(w._player_active, twin)
        self.assertIs(w._player_twin, old_active)
        twin.play.assert_called_once()
        self.assertEqual(w._item["path"], "/m/b.mp3")
        self.assertEqual(w._gapless_swapped_path, "/m/b.mp3")
        self.assertEqual(seen[0]["path"], "/m/b.mp3")
        # El antiguo activo precarga el posterior (setSource de /m/c.mp3).
        sources = [str(c.args[0].toLocalFile())
                   for c in old_active.setSource.call_args_list]
        self.assertIn("/m/c.mp3", sources)
        self.assertEqual(w._gapless_preloaded_path, "/m/c.mp3")

    def test_swap_without_preload_returns_false(self) -> None:
        from ui import player_widget as pw
        from ui.player_widget import PlayerWidget

        if not pw.has_multimedia():
            self.skipTest("Qt Multimedia unavailable")
        w = PlayerWidget()
        self.addCleanup(lambda: (w.shutdown(), w.deleteLater(), self._pump()))
        w._next_source = "music"
        w._is_audio_mode = True
        w._gapless_preloaded_item = None
        w._gapless_preloaded_path = ""
        self.assertFalse(w._gapless_try_swap())

    def test_swap_refreshes_now_playing_header_and_rate(self) -> None:
        from ui import player_widget as pw
        from ui.player_widget import PlayerWidget

        if not pw.has_multimedia():
            self.skipTest("Qt Multimedia unavailable")
        w = PlayerWidget()
        self.addCleanup(lambda: (w.shutdown(), w.deleteLater(), self._pump()))
        w._playback_rate = 1.25
        old_active, twin = mock.Mock(), mock.Mock()
        w._player_active = old_active
        w._player_twin = twin
        w._audio_active = mock.Mock()
        w._audio_active.volume.return_value = 0.7
        w._audio_active.isMuted.return_value = False
        w._audio_twin = mock.Mock()
        w._next_source = "music"
        w._is_audio_mode = True
        w._item = {
            "path": "/m/a.mp3", "kind": "music", "title": "a",
            "artist": "artist a", "album": "album a",
        }
        w.audio_title_label.setText("a")
        w.audio_artist_label.setText("artist a")
        nxt = {
            "path": "/m/b.mp3", "kind": "music", "title": "b",
            "artist": "artist b", "album": "album b",
        }
        w._gapless_preloaded_item = dict(nxt)
        w._gapless_preloaded_path = "/m/b.mp3"
        w._gapless_next_provider = lambda it: None  # noqa: E731 sin siguiente

        self.assertTrue(w._gapless_try_swap())

        self.assertIs(w._player_active, twin)
        # La cabecera Now Playing visible debe ser la del tema nuevo,
        # no la del anterior (solo se refrescaba en open_item/resize).
        self.assertEqual(w.audio_title_label.text(), "b")
        self.assertEqual(w.audio_artist_label.text(), "artist b")
        self.assertEqual(w.audio_album_label.text(), "album b")
        # La tasa elegida se copia al gemelo al precargar/intercambiar.
        self.assertIn(mock.call(1.25), twin.setPlaybackRate.call_args_list)

    def test_bridge_consume_syncs_pos_without_reopen(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            paths = self._setup_queue(tab, tmp)
            fake = SimpleNamespace(
                _gapless_swapped_path=paths[1],
                _gapless_cancel_swap=lambda: self.fail("no debió cancelar"),
            )
            tab._player_widget = fake
            played: list = []
            with mock.patch.object(
                    tab, "_play_item",
                    side_effect=lambda it: played.append(it)):
                tab._on_music_track_finished(
                    {"path": paths[0], "kind": "music"})
            self.assertEqual(played, [])
            self.assertEqual(tab._music_queue_pos, 1)
            self.assertEqual(fake._gapless_swapped_path, "")

    def test_bridge_stale_swap_cancels_and_advances_normally(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            paths = self._setup_queue(tab, tmp)
            cancelled: list = []
            fake = SimpleNamespace(
                _gapless_swapped_path="/m/ya-no-esta.mp3",
                _gapless_cancel_swap=lambda: cancelled.append(True),
            )
            tab._player_widget = fake
            tab._music_queue_pos = 0
            played: list = []
            with mock.patch.object(
                    tab, "_play_item",
                    side_effect=lambda it: played.append(it)):
                tab._on_music_track_finished(
                    {"path": paths[0], "kind": "music"})
            self.assertEqual(cancelled, [True])
            self.assertEqual([p["path"] for p in played], [paths[1]])
            self.assertEqual(tab._music_queue_pos, 1)


class QueueNavigationResumeTests(_TabFixture):
    def test_eof_music_open_skips_stop_and_save(self) -> None:
        # Mitigación gapless: tras EOF musical, _open_in_player no
        # repite stop_and_save (el player ya paró y guardó al final) ni
        # espera flush; sin EOF el camino habitual se conserva.
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            paths = self._setup_queue(tab, tmp)
            player = tab._ensure_player_widget()
            self.assertIsNotNone(player)
            player._item = {"path": paths[0], "kind": "music"}
            player._ended = True
            nxt = {"path": paths[1], "kind": "music", "title": "b"}
            with mock.patch.object(player, "stop_and_save") as stop_mock, \
                    mock.patch.object(player, "open_item", return_value=True):
                self.assertTrue(tab._open_in_player(nxt))
            stop_mock.assert_not_called()
            # Apertura manual (sin EOF): stop_and_save habitual.
            player._item = {"path": paths[0], "kind": "music"}
            player._ended = False
            with mock.patch.object(player, "stop_and_save") as stop_mock, \
                    mock.patch.object(player, "open_item", return_value=True):
                self.assertTrue(tab._open_in_player(nxt))
            stop_mock.assert_called_once()

    def test_play_track_with_queue_context_uses_visible_list(self) -> None:
        # Desde «Canciones» filtrada: la cola es la lista VISIBLE, no
        # el álbum entero; la clave de contexto no contamina la pista.
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            paths = self._setup_queue(tab, tmp)
            played: list = []
            ctx = [
                {"path": paths[2], "kind": "music", "title": "c"},
                {"path": paths[0], "kind": "music", "title": "a"},
            ]
            payload = dict(ctx[1], _queue_context=ctx)
            with mock.patch.object(
                    tab, "_play_item",
                    side_effect=lambda it: played.append(it)):
                tab._play_music_track(payload)
            self.assertEqual(
                [t["path"] for t in tab._music_queue], [paths[2], paths[0]])
            self.assertEqual(tab._music_queue_pos, 1)
            self.assertNotIn("_queue_context", played[0])

    def test_prev_uses_play_history_under_shuffle(self) -> None:
        # «Anterior» vuelve a lo ESCUCHADO, no al vecino en la
        # permutación: con shuffle [0,2,3,1], tras sonar a->c y saltar
        # a b, anterior debe ser c (2), no el previo del orden (d, 3).
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            paths = self._setup_queue(
                tab, tmp, names=("a.mp3", "b.mp3", "c.mp3", "d.mp3"))
            tab._music_shuffle = True
            tab._music_shuffle_order = [0, 2, 3, 1]
            played: list = []
            with mock.patch.object(
                    tab, "_play_item",
                    side_effect=lambda it: played.append(it)):
                tab._music_queue_jump(0)  # suena a
                tab._on_music_track_finished(
                    {"path": paths[0], "kind": "music"})  # shuffle -> c
                tab._music_queue_jump(1)  # salto manual a b
                tab._on_music_prev_requested()
            self.assertEqual(played[-1]["path"], paths[2])
            self.assertEqual(tab._music_queue_pos, 2)

    def test_music_has_nav_without_disk(self) -> None:
        # has_next/has_prev para la mini-barra: solo orden efectivo,
        # sin stat (corre a 10 Hz). Inactiva -> (False, False).
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            self._setup_queue(tab, tmp)
            self.assertEqual(tab._music_has_nav(), (True, False))
            tab._music_queue_pos = 2
            self.assertEqual(tab._music_has_nav(), (False, True))
            tab._music_repeat = "all"
            self.assertEqual(tab._music_has_nav(), (True, True))
            tab._music_queue_active = False
            self.assertEqual(tab._music_has_nav(), (False, False))

    def test_player_next_uses_live_shuffle_order(self) -> None:
        # El botón/tecla siguiente del reproductor no reproduce el
        # precomputado al abrir (secuencial), sino el orden vivo de
        # la cola —mismo camino que el transporte—. Antes, con
        # shuffle activado a mitad de canción, ambos discrepaban.
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            paths = self._setup_queue(
                tab, tmp, names=("a.mp3", "b.mp3", "c.mp3", "d.mp3"))
            tab._music_queue_pos = 0
            tab._music_shuffle = True
            tab._music_shuffle_order = [0, 2, 1, 3]
            precomputed = {"path": paths[1], "kind": "music"}
            played: list = []
            with mock.patch.object(
                    tab, "_play_item",
                    side_effect=lambda it: played.append(it)):
                tab._on_player_next(precomputed)
            # Orden vivo: tras 0 viene 2 (C), no el precomputado B.
            self.assertEqual([p["path"] for p in played], [paths[2]])
            self.assertEqual(tab._music_queue_pos, 2)

    def test_player_next_without_precomputed_wraps_repeat_all(self) -> None:
        # Sin precomputado (última pista) la petición llega como {}
        # y el puente avanza la cola viva: repeat-all envuelve.
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            paths = self._setup_queue(tab, tmp)
            tab._music_queue_pos = 2
            tab._music_repeat = "all"
            played: list = []
            with mock.patch.object(
                    tab, "_play_item",
                    side_effect=lambda it: played.append(it)):
                tab._on_player_next({})
            self.assertEqual([p["path"] for p in played], [paths[0]])
            self.assertEqual(tab._music_queue_pos, 0)

    def test_track_finished_advances_then_deactivates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            paths = self._setup_queue(tab, tmp, names=("a.mp3", "b.mp3"))
            played: list = []
            with mock.patch.object(
                    tab, "_play_item",
                    side_effect=lambda it: played.append(it)):
                tab._on_music_track_finished(
                    {"path": paths[0], "kind": "music"})
                self.assertEqual(tab._music_queue_pos, 1)
                tab._on_music_track_finished(
                    {"path": paths[1], "kind": "music"})
            self.assertFalse(tab._music_queue_active)
            self.assertEqual(tab._music_queue_pos, -1)
            self.assertEqual([p["path"] for p in played], [paths[1]])

    def test_track_finished_repeat_one_replays_without_reopen(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            paths = self._setup_queue(tab, tmp, names=("a.mp3", "b.mp3"))
            tab._music_repeat = "one"
            calls: list = []
            fake_player = SimpleNamespace(
                request_seek=lambda ms, origin=None: calls.append(("seek", ms, origin)),
                toggle_play=lambda: calls.append(("toggle",)),
                _position_ms=180000,
                _item={"path": paths[0], "kind": "music"},
            )
            tab._player_widget = fake_player  # type: ignore[misc]
            with mock.patch.object(tab, "_play_item") as play_item:
                tab._on_music_track_finished(
                    {"path": paths[0], "kind": "music"})
            play_item.assert_not_called()
            self.assertEqual(
                calls, [("seek", 0, "button"), ("toggle",)])
            self.assertEqual(tab._music_queue_pos, 0)

    def test_prev_restarts_track_when_past_3s(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            self._setup_queue(tab, tmp)
            tab._music_queue_pos = 1
            seeks: list = []
            tab._player_widget = SimpleNamespace(  # type: ignore[misc]
                request_seek=lambda ms, origin=None: seeks.append(ms),
                _position_ms=45000,
                _item={"kind": "music"},
            )
            with mock.patch.object(tab, "_play_item") as play_item:
                tab._on_music_prev_requested()
            play_item.assert_not_called()
            self.assertEqual(seeks, [0])
            self.assertEqual(tab._music_queue_pos, 1)

    def test_next_for_player_repeat_one_returns_current(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            paths = self._setup_queue(tab, tmp)
            tab._music_repeat = "one"
            nxt = tab._next_for_player(
                {"path": paths[0], "kind": "music", "title": "a"})
            self.assertIsNotNone(nxt)
            self.assertEqual(nxt["path"], paths[0])  # type: ignore[index]

    def test_next_for_player_repeat_all_wraps(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            paths = self._setup_queue(tab, tmp)
            tab._music_repeat = "all"
            tab._music_queue_pos = 2
            nxt = tab._next_for_player(
                {"path": paths[2], "kind": "music", "title": "c"})
            self.assertIsNotNone(nxt)
            self.assertEqual(nxt["path"], paths[0])  # type: ignore[index]


class MusicResumeTests(_TabFixture):
    def test_music_resume_is_zero_by_default(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            song = self._audio(tmp, "tema.mp3")
            tab._media_manager.mark_watched(
                path=song, title="tema", kind="music",
                progress_ms=60000, duration_ms=180000)
            flush = getattr(tab, "_flush_pending_saves", None)
            if callable(flush):
                flush()
            item = {"path": song, "kind": "music", "title": "tema"}
            self.assertIsNone(tab._resume_position_ms(item))

    def test_music_resume_when_enabled(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp, {"music_resume": True})
            song = self._audio(tmp, "tema.mp3")
            tab._media_manager.mark_watched(
                path=song, title="tema", kind="music",
                progress_ms=60000, duration_ms=180000)
            flush = getattr(tab, "_flush_pending_saves", None)
            if callable(flush):
                flush()
            item = {"path": song, "kind": "music", "title": "tema"}
            self.assertEqual(tab._resume_position_ms(item), 60000)

    def test_movie_resume_unaffected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            clip = str(Path(tmp) / "peli.mkv")
            tab._media_manager.mark_watched(
                path=clip, title="peli", kind="movie",
                progress_ms=120000, duration_ms=3600000)
            flush = getattr(tab, "_flush_pending_saves", None)
            if callable(flush):
                flush()
            item = {"path": clip, "kind": "movie", "title": "peli"}
            self.assertEqual(tab._resume_position_ms(item), 120000)

    def test_video_resume_disabled_starts_zero(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp, {"video_resume": False})
            clip = str(Path(tmp) / "peli.mkv")
            tab._media_manager.mark_watched(
                path=clip, title="peli", kind="movie",
                progress_ms=120000, duration_ms=3600000)
            flush = getattr(tab, "_flush_pending_saves", None)
            if callable(flush):
                flush()
            item = {"path": clip, "kind": "movie", "title": "peli"}
            self.assertIsNone(tab._resume_position_ms(item))

    def test_finished_threshold_90_restarts_but_95_resumes(self) -> None:
        # 92 % visto: con umbral 90 ya es «terminado»; con 95 reanuda.
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp, {"finished_threshold_percent": 90})
            clip = str(Path(tmp) / "peli.mkv")
            tab._media_manager.mark_watched(
                path=clip, title="peli", kind="movie",
                progress_ms=3312000, duration_ms=3600000)
            flush = getattr(tab, "_flush_pending_saves", None)
            if callable(flush):
                flush()
            item = {"path": clip, "kind": "movie", "title": "peli"}
            self.assertIsNone(tab._resume_position_ms(item))
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp, {"finished_threshold_percent": 95})
            clip = str(Path(tmp) / "peli.mkv")
            tab._media_manager.mark_watched(
                path=clip, title="peli", kind="movie",
                progress_ms=3312000, duration_ms=3600000)
            flush = getattr(tab, "_flush_pending_saves", None)
            if callable(flush):
                flush()
            item = {"path": clip, "kind": "movie", "title": "peli"}
            self.assertEqual(tab._resume_position_ms(item), 3312000)


class QueuePanelOpsTests(_TabFixture):
    def test_remove_adjusts_pos_and_clear_keeps_current(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            paths = self._setup_queue(tab, tmp)
            tab._music_queue_pos = 2
            tab._music_queue_remove(0)  # antes de la actual
            self.assertEqual(len(tab._music_queue), 2)
            self.assertEqual(tab._music_queue_pos, 1)
            self.assertEqual(tab._music_queue[1]["path"], paths[2])
            tab._music_queue_clear()  # deja solo la actual
            self.assertEqual(len(tab._music_queue), 1)
            self.assertEqual(tab._music_queue[0]["path"], paths[2])
            self.assertEqual(tab._music_queue_pos, 0)
            self.assertTrue(tab._music_queue_active)

    def test_remove_playing_track_eof_plays_successor(self) -> None:
        # Quitar la pista EN reproducción no debe saltar la siguiente:
        # al terminar la eliminada suena su sucesora (la que ocupó el
        # hueco), no la que venía tras ella.
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            paths = self._setup_queue(tab, tmp)
            tab._music_queue_pos = 1  # suena B
            tab._music_queue_remove(1)
            self.assertEqual(len(tab._music_queue), 2)
            self.assertEqual(tab._music_detached_pos, 1)
            played: list = []
            with mock.patch.object(
                    tab, "_play_item",
                    side_effect=lambda it: played.append(it)):
                tab._on_music_track_finished(
                    {"path": paths[1], "kind": "music"})
            self.assertEqual([p["path"] for p in played], [paths[2]])
            self.assertEqual(tab._music_queue_pos, 1)
            self.assertIsNone(tab._music_detached_pos)

    def test_remove_last_playing_track_eof_stops(self) -> None:
        # Sin sucesora (era la última), al terminar la cola se desactiva.
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            paths = self._setup_queue(tab, tmp)
            tab._music_queue_pos = 2  # suena C (última)
            tab._music_queue_remove(2)
            self.assertIsNone(tab._music_detached_pos)
            played: list = []
            with mock.patch.object(
                    tab, "_play_item",
                    side_effect=lambda it: played.append(it)):
                tab._on_music_track_finished(
                    {"path": paths[2], "kind": "music"})
            self.assertEqual(played, [])
            self.assertFalse(tab._music_queue_active)
            self.assertEqual(tab._music_queue_pos, -1)

    def test_remove_playing_repeat_one_still_advances(self) -> None:
        # repeat-one no debe resucitar una pista eliminada de la cola.
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            paths = self._setup_queue(tab, tmp)
            tab._music_repeat = "one"
            tab._music_queue_pos = 1  # suena B
            tab._music_queue_remove(1)
            played: list = []
            with mock.patch.object(
                    tab, "_play_item",
                    side_effect=lambda it: played.append(it)):
                tab._on_music_track_finished(
                    {"path": paths[1], "kind": "music"})
            self.assertEqual([p["path"] for p in played], [paths[2]])

    def test_remove_and_enqueue_invalidate_shuffle_order(self) -> None:
        # La permutación shuffle se descarta al mutar la cola (si no,
        # remove+enqueue con la misma longitud deja válido un orden
        # calculado sobre otra lista de pistas).
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            self._setup_queue(tab, tmp)
            tab._music_shuffle_order = [2, 0, 1]
            tab._music_queue_remove(0)
            self.assertIsNone(tab._music_shuffle_order)
            extra = self._audio(tmp, "d.mp3")
            tab._music_shuffle_order = [1, 0]
            self.assertTrue(tab._enqueue_track(
                {"path": extra, "kind": "music", "title": "d"}))
            self.assertIsNone(tab._music_shuffle_order)

    def _wait_playlists_republished(self, tab) -> None:
        # F3: el republish relee las .m3u en fondo; esperar al hilo.
        for _ in range(400):
            if getattr(tab, "_music_playlists_thread", None) is None:
                return
            self._app.processEvents()
            time.sleep(0.005)
        self.fail("el republish de playlists no terminó")

    def test_save_queue_as_playlist_and_republish(self) -> None:
        # «Guardar como lista…»: escribe el .m3u8 en la carpeta de
        # música y la colección aparece sin re-escanear.
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp, {"music_folder": tmp})
            self._setup_queue(tab, tmp)
            # Como tras un escaneo real: la biblioteca está aplicada.
            tab._music_items = [dict(t) for t in tab._music_queue]
            with mock.patch(
                    "PySide6.QtWidgets.QInputDialog.getText",
                    return_value=("Mi Cola", True)):
                tab._on_music_save_playlist()
            dest = Path(tmp) / "Mi Cola.m3u8"
            self.assertTrue(dest.is_file())
            text = dest.read_text(encoding="utf-8")
            self.assertIn("a.mp3", text)
            self.assertIn("b.mp3", text)
            self._wait_playlists_republished(tab)
            titles = [c.get("title") for c in tab._music_collections]
            self.assertIn("Mi Cola", titles)
            # Renombrar borra el viejo y deja el nuevo; borrar lo quita.
            renamed = Path(tmp) / "Otra Cola.m3u8"
            item = {"source_path": str(dest), "kind": "musicplaylist"}
            with mock.patch(
                    "PySide6.QtWidgets.QInputDialog.getText",
                    return_value=("Otra Cola", True)):
                tab._on_music_playlist_rename(item)
            self.assertFalse(dest.exists())
            self.assertTrue(renamed.is_file())
            self._wait_playlists_republished(tab)
            titles = [c.get("title") for c in tab._music_collections]
            self.assertIn("Otra Cola", titles)
            from PySide6.QtWidgets import QMessageBox

            with mock.patch.object(
                    QMessageBox, "question",
                    return_value=QMessageBox.StandardButton.Yes):
                tab._on_music_playlist_delete(
                    {"source_path": str(renamed), "kind": "musicplaylist"})
            self.assertFalse(renamed.exists())
            self._wait_playlists_republished(tab)
            titles = [c.get("title") for c in tab._music_collections]
            self.assertNotIn("Otra Cola", titles)

    def test_jump_plays_and_rejects_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            paths = self._setup_queue(tab, tmp)
            played: list = []
            with mock.patch.object(
                    tab, "_play_item",
                    side_effect=lambda it: played.append(it)):
                tab._music_queue_jump(1)
                self.assertEqual(tab._music_queue_pos, 1)
                Path(paths[2]).unlink()
                tab._music_queue_jump(2)  # ausente: no salta
                self.assertEqual(tab._music_queue_pos, 1)
            self.assertEqual([p["path"] for p in played], [paths[1]])

    def test_enqueue_media_paths_files_and_folder(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            root = Path(tmp)
            album = root / "Disco"
            album.mkdir()
            self._audio(str(album), "01 - Uno.mp3")
            self._audio(str(album), "02 - Dos.mp3")
            (album / "notas.txt").write_text("x", encoding="utf-8")
            single = self._audio(tmp, "suelta.mp3")
            seen: list = []
            tab.music_queue_changed.connect(
                lambda tracks, pos: seen.append((len(tracks), pos)))
            tab.enqueue_media_paths([str(album), single, single])
            # La expansión corre en un worker: bombear eventos hasta
            # que encole (carpeta (2) + suelta (1); duplicada fuera).
            for _ in range(500):
                if len(getattr(tab, "_music_queue", [])) >= 3:
                    break
                self._app.processEvents()
                time.sleep(0.01)
            self.assertEqual(len(tab._music_queue), 3)
            self.assertTrue(seen)
            self.assertEqual(seen[-1][0], 3)
            tab.enqueue_media_paths([])
            tab.enqueue_media_paths(["/no/existe/nada.mp3"])
            self.assertEqual(len(tab._music_queue), 3)

    def test_panel_shows_and_reflects_queue(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            self._setup_queue(tab, tmp)
            tab.show_music_queue_panel()
            panel = tab._music_queue_panel
            self.assertIsNotNone(panel)
            self.assertTrue(panel.isVisible() or panel.count_label.text())
            self.assertEqual(panel.list_widget.count(), 3)
            self.assertIn("3 canciones", panel.count_label.text())
            # Quitar vía panel deja la cola en 2.
            panel.remove_requested.emit(0)
            self._pump()
            self.assertEqual(len(tab._music_queue), 2)
            panel.hide()


class MiniPlayerWidgetTests(_TabFixture):
    def _payload(self, **extra):
        base = {
            "active": True, "kind": "music", "title": "Canción uno",
            "artist": "Artista", "cover": "", "playing": True,
            "position_ms": 65000, "duration_ms": 180000,
            "volume": 55, "muted": False, "repeat": "all",
            "shuffle": True, "queue_len": 3, "queue_pos": 0,
            "has_next": True, "has_prev": False,
        }
        base.update(extra)
        return base

    def test_mini_show_hide_and_signals(self) -> None:
        from ui.music_mini_player import MusicMiniPlayer

        mini = MusicMiniPlayer(variant="mini")
        self.addCleanup(mini.deleteLater)
        self.assertFalse(mini.isVisible())
        mini.set_state(self._payload())
        self.assertTrue(mini.isVisible())
        self.assertTrue(mini.is_active())
        self.assertEqual(mini.btn_queue.text(), "Cola (3)")
        # Sin botones de modo: al compacto solo se entra con «—» de la
        # barra de título de la app.
        self.assertFalse(hasattr(mini, "btn_compact"))
        self.assertFalse(hasattr(mini, "btn_minimize"))
        self.assertTrue(mini.btn_shuffle.isChecked())
        self.assertTrue(mini.btn_repeat.isChecked())
        self.assertFalse(mini.btn_prev.isEnabled())
        self.assertTrue(mini.btn_next.isEnabled())
        self.assertIn("cola", mini.btn_repeat.toolTip())

        seen: list = []
        mini.play_pause_requested.connect(lambda: seen.append("play"))
        mini.seek_requested.connect(lambda v: seen.append(("seek", v)))
        mini.btn_play.click()
        mini.seek_slider.sliderMoved.emit(5000)
        self.assertIn("play", seen)
        self.assertIn(("seek", 5000), seen)

        mini.set_state({"active": False})
        self.assertFalse(mini.isVisible())

    def test_transport_variant_has_no_cover_thumb(self) -> None:
        # Now Playing ya muestra la portada grande: el transporte no
        # repite la miniatura (una sola portada por pantalla).
        from ui.music_mini_player import MusicMiniPlayer

        transport = MusicMiniPlayer(variant="transport")
        self.addCleanup(transport.deleteLater)
        transport.show()
        transport.set_state(self._payload())
        self.assertTrue(transport.isVisible())
        self.assertFalse(transport.cover_label.isVisible())
        # Sin «Minimizar»/«Vista compacta»: el compacto se abre solo
        # con el «—» de la barra de título de la app.
        self.assertFalse(hasattr(transport, "btn_minimize"))
        self.assertFalse(hasattr(transport, "btn_compact"))

    def test_compact_winamp_has_playlist_and_stop(self) -> None:
        from ui.music_mini_player import MusicMiniPlayer

        panel = MusicMiniPlayer(variant="compact")
        self.addCleanup(panel.deleteLater)
        panel.show()
        panel.set_state(self._payload(playing=True))
        self.assertIsNotNone(panel.queue_list)
        self.assertIsNotNone(panel.btn_stop)
        # Sin botón de salida propio: se sale con «❐» de la barra de
        # título de la app (restaura el estado anterior).
        self.assertFalse(hasattr(panel, "btn_restore"))
        tracks = [
            {"path": "a.mp3", "kind": "music", "title": "Uno", "artist": "A"},
            {"path": "b.mp3", "kind": "music", "title": "Dos", "artist": "A"},
        ]
        panel.set_queue(tracks, 1)
        self.assertEqual(panel.queue_list.count(), 2)
        self.assertEqual(panel.queue_list.currentRow(), 1)
        self.assertIn("2 canciones", panel.queue_count_label.text())
        jumps: list = []
        panel.queue_jump_requested.connect(lambda i: jumps.append(i))
        item = panel.queue_list.item(0)
        panel.queue_list.itemDoubleClicked.emit(item)
        self.assertEqual(jumps, [0])

    def test_local_paths_from_mime(self) -> None:
        from PySide6.QtCore import QMimeData, QUrl

        from ui.music_mini_player import _local_paths_from_mime

        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile("/tmp/tema uno.mp3"),
                      QUrl.fromLocalFile("/tmp/carpeta")])
        self.assertEqual(
            _local_paths_from_mime(mime),
            ["/tmp/tema uno.mp3", "/tmp/carpeta"])
        self.assertEqual(_local_paths_from_mime(QMimeData()), [])
        self.assertEqual(_local_paths_from_mime(None), [])

    def test_compact_panel_stays_visible_without_music(self) -> None:
        from ui.music_mini_player import MusicMiniPlayer

        panel = MusicMiniPlayer(variant="compact")
        self.addCleanup(panel.deleteLater)
        panel.show()
        panel.set_state({"active": False})
        self.assertTrue(panel.isVisible())
        self.assertFalse(panel.is_active())


class MediaKeyTests(_TabFixture):
    def _make_player(self):
        from ui.player_widget import PlayerWidget, has_multimedia

        if not has_multimedia():
            self.skipTest("Qt Multimedia unavailable")
        player = PlayerWidget()
        self.addCleanup(player.deleteLater)
        return player

    def test_media_next_prev_emit_for_music(self) -> None:
        player = self._make_player()
        player._item = {"path": "x.mp3", "kind": "music", "title": "x"}
        player._next_item = {"path": "y.mp3", "kind": "music", "title": "y"}
        got_next: list = []
        got_prev: list = []
        player.next_requested.connect(lambda it: got_next.append(it))
        player.prev_requested.connect(lambda: got_prev.append(True))
        # Oculto a propósito: las teclas multimedia no exigen visibilidad.
        self.assertTrue(player._handle_player_key("next_track"))
        self.assertTrue(player._handle_player_key("prev_track"))
        self.assertEqual([g["path"] for g in got_next], ["y.mp3"])
        self.assertEqual(got_prev, [True])

    def test_media_next_without_precomputed_still_emits(self) -> None:
        # Sin _next_item precomputado la tecla delega igual ({}):
        # decide la cola viva en OcioTab (repeat-all / encolados).
        player = self._make_player()
        player._item = {"path": "x.mp3", "kind": "music", "title": "x"}
        player._next_item = None
        got: list = []
        player.next_requested.connect(lambda it: got.append(it))
        self.assertTrue(player._handle_player_key("next_track"))
        self.assertEqual(got, [{}])

    def test_audio_mode_hides_player_header(self) -> None:
        # En música la cabecera del reproductor (Volver + título) se
        # oculta: duplicaba datos/controles del transporte de Ocio.
        player = self._make_player()
        player.show()
        self._pump()
        player._item = {"path": "x.mp3", "kind": "music", "title": "x"}
        player._apply_audio_mode()
        self.assertFalse(player.btn_back.isVisible())
        self.assertFalse(player.title_label.isVisible())
        self.assertFalse(player.title_series.isVisible())
        player._item = {"path": "x.mkv", "kind": "movie", "title": "x"}
        player._apply_audio_mode()
        player.show()
        self._pump()
        self.assertTrue(player.title_label.isVisible())

    def test_media_keys_ignored_for_video(self) -> None:
        player = self._make_player()
        player._item = {"path": "x.mkv", "kind": "movie", "title": "x"}
        player._next_item = {"path": "y.mkv", "kind": "movie", "title": "y"}
        self.assertFalse(player._handle_player_key("next_track"))
        self.assertFalse(player._handle_player_key("prev_track"))


class MiniBarExclusionTests(_TabFixture):
    """Mini-barra global oculta mientras Now Playing está en pantalla."""

    def test_mini_hidden_while_now_playing_in_ocio_tab(self) -> None:
        from core.vault_manager import VaultManager
        from ui import vault_tab as vault_mod
        from ui.main_window import MainWindow

        with tempfile.TemporaryDirectory() as tmp:
            vault = VaultManager(str(Path(tmp) / "vault.enc"))
            vault.create("clave-prueba-mini-123")
            config = {
                "close_to_tray": False,
                "window": {},
                "media": {
                    "movies_folder": str(Path(tmp) / "pelis"),
                    "series_folder": "",
                    "scan_on_startup": False,
                },
            }
            with mock.patch.object(vault_mod.VaultTab, "_startup",
                                   lambda self: None), \
                 mock.patch("ui.main_window.MonitorThread.start",
                            lambda self: None), \
                 mock.patch("ui.tasks_tab.TasksTab.start",
                            lambda self: None):
                window = MainWindow(config=config, vault=vault)
            try:
                self.addCleanup(window.deleteLater)
                window.show()
                self._pump()
                mini = window._music_mini
                self.assertIsNotNone(mini)
                ocio_idx = window.tabs.indexOf(window.ocio_tab)
                window.tabs.setCurrentIndex(ocio_idx)
                payload = {
                    "active": True, "now_playing": True, "kind": "music",
                    "title": "Tema", "artist": "Artista", "cover": "",
                    "playing": True, "position_ms": 0, "duration_ms": 1000,
                    "volume": 70, "muted": False, "repeat": "off",
                    "shuffle": False, "queue_len": 2, "queue_pos": 0,
                    "has_next": True, "has_prev": False,
                }
                # Panel compacto oculto fuera de modo compacto, pase lo
                # que pase con el estado (no debe autorrevelarse).
                panel = window._music_compact_panel
                self.assertIsNotNone(panel)
                self.assertFalse(panel.isVisible())
                # La exclusión manda el stack REAL de Ocio en vivo, no la
                # foto now_playing del payload (en pausa no hay pushes
                # nuevos y un replay viejo duplicaría controles al volver).
                def _show_player() -> None:
                    window.ocio_tab.view_stack.setCurrentWidget(
                        window.ocio_tab.player_page)
                    self._pump()

                def _show_library() -> None:
                    window.ocio_tab.view_stack.setCurrentWidget(
                        window.ocio_tab.library_page)
                    self._pump()

                # Now Playing en pantalla (player_page) → mini oculta.
                _show_player()
                window._on_music_playback_state(dict(payload))
                self.assertFalse(mini.isVisible())
                self.assertFalse(panel.isVisible())
                # Biblioteca delante → mini visible, aunque el payload
                # diga now_playing=True: manda el stack en vivo.
                _show_library()
                window._on_music_playback_state(dict(payload))
                self.assertTrue(mini.isVisible())
                # Otra vez player_page y cambio a Dashboard → visible.
                _show_player()
                window._on_music_playback_state(dict(payload))
                self.assertFalse(mini.isVisible())
                window.tabs.setCurrentIndex(0)
                self._pump()
                self.assertTrue(mini.isVisible())
                # Foto vieja: la pila pasa a biblioteca «a tus espaldas»;
                # al volver a Ocio la mini se muestra pese a que el
                # payload guardado dice now_playing=True.
                _show_library()
                window.tabs.setCurrentIndex(ocio_idx)
                self._pump()
                self.assertTrue(mini.isVisible())
                # Reabrir el reproductor oculta por la conexión del
                # stack, sin push nuevo del puente.
                _show_player()
                self.assertFalse(mini.isVisible())
                # Pausa: el retorno a Ocio reevalúa en vivo vía el replay
                # de pestaña (sin pushes nuevos) y no duplica.
                paused = {**payload, "playing": False}
                window._on_music_playback_state(dict(paused))
                self.assertFalse(mini.isVisible())
                window.tabs.setCurrentIndex(0)
                self._pump()
                self.assertTrue(mini.isVisible())
                _h_shown = window.tabs.height()
                window.tabs.setCurrentIndex(ocio_idx)
                self._pump()
                self.assertFalse(mini.isVisible())
                # Sin resto de la mini: las pestañas recuperan su franja.
                self.assertGreater(window.tabs.height(), _h_shown)
                # Modo compacto: solo él muestra el panel (y oculta pestañas).
                window.toggle_compact_mode()
                self._pump()
                self.assertTrue(panel.isVisible())
                self.assertFalse(window.tabs.isVisible())
                window.toggle_compact_mode()
                self._pump()
                self.assertFalse(panel.isVisible())
                self.assertTrue(window.tabs.isVisible())
                # Salir de compacto con Now Playing delante NO resucita
                # la mini (antes: set_state directo la auto-mostraba).
                self.assertFalse(mini.isVisible())
                # Memoria de tamaño: redimensionar en compacto se recuerda.
                from PySide6.QtCore import QSettings

                qs = QSettings("DevHub", "DevHub")
                prev_size = qs.value("ocio/compact_size", None)
                try:
                    window.toggle_compact_mode()
                    self._pump()
                    window.resize(420, 620)
                    self._pump()
                    window.toggle_compact_mode()  # sale: guarda 420x620
                    self._pump()
                    window.toggle_compact_mode()  # entra: restaura
                    self._pump()
                    self.assertEqual(
                        (window.width(), window.height()), (420, 620))
                    window.toggle_compact_mode()
                finally:
                    if prev_size is None:
                        qs.remove("ocio/compact_size")
                    else:
                        qs.setValue("ocio/compact_size", prev_size)
            finally:
                try:
                    window.shutdown()
                except Exception:
                    pass
                window.deleteLater()
                self._pump()

    def test_expand_from_mini_navigates_to_ocio_tab(self) -> None:
        """«Abrir reproductor» desde la mini-barra aterriza en Ocio.

        Sin saltar de pestaña, el stack interno cambiaría tras la
        pestaña oculta y al volver la mini duplicaría el transporte.
        """
        from core.vault_manager import VaultManager
        from ui import vault_tab as vault_mod
        from ui.main_window import MainWindow

        with tempfile.TemporaryDirectory() as tmp:
            vault = VaultManager(str(Path(tmp) / "vault.enc"))
            vault.create("clave-prueba-expand-123")
            config = {
                "close_to_tray": False,
                "window": {},
                "media": {
                    "movies_folder": str(Path(tmp) / "pelis"),
                    "series_folder": "",
                    "scan_on_startup": False,
                },
            }
            with mock.patch.object(vault_mod.VaultTab, "_startup",
                                   lambda self: None), \
                 mock.patch("ui.main_window.MonitorThread.start",
                            lambda self: None), \
                 mock.patch("ui.tasks_tab.TasksTab.start",
                            lambda self: None):
                window = MainWindow(config=config, vault=vault)
            try:
                self.addCleanup(window.deleteLater)
                window.show()
                self._pump()
                window.tabs.setCurrentIndex(0)
                self._pump()
                self.assertIsNotNone(window._music_mini)
                window._music_mini.expand_requested.emit()
                self._pump()
                self.assertIs(window.tabs.currentWidget(), window.ocio_tab)
            finally:
                try:
                    window.shutdown()
                except Exception:
                    pass
                window.deleteLater()
                self._pump()


if __name__ == "__main__":
    unittest.main()
