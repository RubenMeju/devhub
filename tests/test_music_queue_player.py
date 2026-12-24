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
        self.assertEqual(mini.btn_compact.text(), "Vista compacta")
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
        self.assertEqual(transport.btn_minimize.text(), "Minimizar")
        self.assertEqual(transport.btn_compact.text(), "Vista compacta")

    def test_compact_winamp_has_playlist_and_stop(self) -> None:
        from ui.music_mini_player import MusicMiniPlayer

        panel = MusicMiniPlayer(variant="compact")
        self.addCleanup(panel.deleteLater)
        panel.show()
        panel.set_state(self._payload(playing=True))
        self.assertIsNotNone(panel.queue_list)
        self.assertIsNotNone(panel.btn_stop)
        self.assertIsNotNone(panel.btn_restore)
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
