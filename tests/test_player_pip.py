"""Tests PiP + fases 1/2/4 (offscreen, sin red).

- Fase 1: la música no abre sesiones ni suma en las estadísticas.
- Fase 2: la música no aparece en «Continuar viendo» (Inicio/Historial).
- Fase 3: PiP de vídeo conmuta el VideoOutput sin detener; PiP musical
  se muestra vía OcioPipMixin; config ``media.player_pip`` por defecto ON.
- Fase 4: la fuente del «siguiente» la declara el proveedor, no el kind.
"""

from __future__ import annotations

import os
import sys
import unittest
from datetime import date
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import qapp, teardown_player_widget  # noqa: E402


class MusicStatsExclusionTests(unittest.TestCase):
    def test_music_session_not_counted_in_stats(self) -> None:
        from core.stats import compute_stats

        out = compute_stats(
            [{
                "date": "2026-03-10", "seconds_played": 3600,
                "kind": "music", "title": "Canción",
                "started_at": "2026-03-10T10:00:00+01:00",
            }],
            today=date(2026, 3, 10),
        )
        self.assertEqual(out["total_seconds"], 0)
        self.assertFalse(out["has_sessions"])
        self.assertEqual(out["top_content"], [])

    def test_missing_kind_still_counts_as_movie(self) -> None:
        from core.stats import compute_stats

        out = compute_stats(
            [{"date": "2026-03-10", "seconds_played": 600, "title": "Peli"}],
            today=date(2026, 3, 10),
        )
        self.assertEqual(out["total_seconds"], 600)

    def test_build_session_meta_preserves_music_kind(self) -> None:
        from core import watch_sessions as ws

        meta = ws.build_session_meta(
            {"path": "/m/a.mp3", "title": "Song", "kind": "music"},
            "2026-03-10T10:00:00+01:00", "2026-03-10",
        )
        self.assertEqual(meta["kind"], "music")

    def test_player_does_not_open_session_for_music(self) -> None:
        qapp()
        import ui.player_widget as pw

        if not pw.has_multimedia():
            self.skipTest("Qt Multimedia unavailable")
        widget = pw.PlayerWidget()
        try:
            widget._start_session(
                {"path": "/tmp/a.mp3", "title": "Song", "kind": "music"}
            )
            self.assertFalse(widget._session_open)
            self.assertIsNone(widget._session_tracker)
            widget._start_session(
                {"path": "/tmp/a.mp4", "title": "Peli", "kind": "movie"}
            )
            self.assertTrue(widget._session_open)
        finally:
            teardown_player_widget(widget)


class ContinueWatchingExcludesMusicTests(unittest.TestCase):
    def test_home_continue_row_excludes_music_artists(self) -> None:
        from core.row_model import build_rows

        artist = {
            "id": "art1", "title": "Artista", "kind": "musicartist",
            "albums": [{"tracks": [{
                "path": "/m/a.mp3", "progress_ms": 60000,
                "duration_ms": 180000, "watched_at": "2026-01-01T10:00:00",
            }]}],
        }
        rows = build_rows([], [], music=[artist])
        ids = [r.row_id for r in rows]
        self.assertNotIn("continue", ids)
        self.assertIn("music", ids)  # su fila propia sí aparece

    def test_history_continue_filter_excludes_music(self) -> None:
        from core.history_progress import (
            build_history_entries,
            filter_history_entries,
        )

        disp = {
            "item": {
                "path": "/m/a.mp3", "title": "Song", "kind": "music",
                "progress_ms": 60000, "duration_ms": 180000,
                "watched_at": "2026-01-01T10:00:00",
            },
            "title": "Song", "kind": "music",
            "progress": {"state": "en_progreso", "percent": 33,
                         "label": "En curso"},
            "watched_at": "2026-01-01T10:00:00",
        }
        entries = build_history_entries([disp])
        self.assertEqual(len(entries), 1)  # sigue en la lista completa
        self.assertEqual(filter_history_entries(entries, state="continue"), [])


class PlayerPipTests(unittest.TestCase):
    def setUp(self) -> None:
        qapp()

    def _video_widget(self):  # noqa: ANN202 - helper local
        import ui.player_widget as pw

        if not pw.has_multimedia():
            self.skipTest("Qt Multimedia unavailable")
        widget = pw.PlayerWidget()
        widget._item = {"path": "/tmp/a.mp4", "title": "Peli", "kind": "movie"}
        return widget

    def test_enter_exit_pip_switches_video_output(self) -> None:
        widget = self._video_widget()
        try:
            self.assertIs(widget._player.videoOutput(), widget._video)
            self.assertTrue(widget.enter_pip_video())
            win = widget._pip_window
            self.assertIsNotNone(win)
            self.assertIs(widget._player.videoOutput(), win.video_widget)
            self.assertTrue(widget.is_pip_active())
            self.assertTrue(win.isVisible())
            widget.exit_pip_video()
            self.assertIs(widget._player.videoOutput(), widget._video)
            self.assertFalse(widget.is_pip_active())
            self.assertFalse(win.isVisible())
        finally:
            teardown_player_widget(widget)

    def test_no_pip_for_music_or_fullscreen(self) -> None:
        widget = self._video_widget()
        try:
            widget._item = {"path": "/tmp/a.mp3", "title": "Song", "kind": "music"}
            widget._is_audio_mode = True
            self.assertFalse(widget.enter_pip_video())
            widget._is_audio_mode = False
            widget._item = {"path": "/tmp/a.mp4", "title": "Peli", "kind": "movie"}
            widget._is_fullscreen = True
            self.assertFalse(widget.enter_pip_video())
        finally:
            teardown_player_widget(widget)

    def test_pip_restore_emits_signal(self) -> None:
        widget = self._video_widget()
        seen: list[bool] = []
        try:
            widget.pip_restore_requested.connect(lambda: seen.append(True))
            self.assertTrue(widget.enter_pip_video())
            widget._on_pip_restore_requested()
            self.assertEqual(seen, [True])
        finally:
            teardown_player_widget(widget)

    def test_pip_close_button_emits_close_signal(self) -> None:
        widget = self._video_widget()
        seen: list[bool] = []
        try:
            widget.pip_close_requested.connect(lambda: seen.append(True))
            self.assertTrue(widget.enter_pip_video())
            win = widget._pip_window
            self.assertIsNotNone(win)
            win.handle.btn_close.click()
            self.assertEqual(seen, [True])
            # El ✕ no detiene nada: solo avisa (OcioTab oculta/suprime).
            self.assertTrue(widget.is_pip_active())
        finally:
            teardown_player_widget(widget)

    def test_end_of_media_exits_pip_and_cancels_autoplay(self) -> None:
        import ui.player_widget as pw

        if not pw.has_multimedia():
            self.skipTest("Qt Multimedia unavailable")
        from PySide6.QtMultimedia import QMediaPlayer as _P

        widget = self._video_widget()
        try:
            widget._item = {"path": "/tmp/a.mp4", "title": "Show", "kind": "series"}
            widget._next_item = {"path": "/tmp/b.mp4", "title": "Show", "kind": "series"}
            widget._next_source = "series"
            widget._duration_ms = 100000
            self.assertTrue(widget.enter_pip_video())
            widget._on_media_status(_P.MediaStatus.EndOfMedia)
            # Política A: miniatura cerrada y cuenta cancelada sin rearmar.
            self.assertFalse(widget.is_pip_active())
            self.assertTrue(bool(widget._next_no_rearm))
        finally:
            teardown_player_widget(widget)

    def test_next_clicked_blocked_when_window_hidden(self) -> None:
        from PySide6.QtWidgets import QWidget

        widget = self._video_widget()
        win = QWidget()
        seen: list[dict] = []
        try:
            widget.setParent(win)
            widget._item = {"path": "/tmp/a.mp4", "title": "Show", "kind": "series"}
            widget._next_item = {"path": "/tmp/b.mp4", "title": "Show", "kind": "series"}
            widget.next_requested.connect(seen.append)
            win.show()
            win.showMinimized()
            qapp().processEvents()
            if not win.isMinimized():
                self.skipTest("la plataforma offscreen no minimiza")
            widget._on_next_clicked()
            self.assertEqual(seen, [])  # sin autoplay en oculto
            self.assertTrue(bool(widget._next_no_rearm))
        finally:
            teardown_player_widget(widget)
            try:
                win.hide()
                win.deleteLater()
            except Exception:
                pass
            qapp().processEvents()

    def test_next_source_overrides_kind(self) -> None:
        widget = self._video_widget()
        try:
            widget._item = {"path": "/tmp/a.mp4", "title": "Show", "kind": "series"}
            widget._next_item = {"path": "/tmp/b.mp4", "title": "Show"}
            widget._next_source = "music"  # proveedor manda: sin tarjeta
            self.assertFalse(widget._next_eligible())
            widget._next_source = "series"
            self.assertTrue(widget._next_eligible())
            widget._next_source = ""  # fallback histórico por kind
            self.assertTrue(widget._next_eligible())
            widget._item = {"path": "/tmp/m.mp4", "title": "Peli", "kind": "movie"}
            self.assertFalse(widget._next_eligible())
        finally:
            teardown_player_widget(widget)


def _pip_stub(snapshot: dict):  # noqa: ANN202 - factoría de tests
    """Stub mínimo de OcioTab+OcioPipMixin con el snapshot dado."""
    from ui.ocio_pip import OcioPipMixin

    class _FakePlayer:
        _item = {"path": "/tmp/a.mp3", "title": "Song", "kind": "music"}

        def __init__(self) -> None:
            self.toggles = 0

        def playback_snapshot(self):  # noqa: ANN202
            return dict(snapshot)

        def toggle_play(self) -> None:
            self.toggles += 1

        def is_pip_active(self) -> bool:
            return False

        def exit_pip_video(self) -> None:
            pass

    class _Stub(OcioPipMixin):
        def __init__(self) -> None:
            self._player_widget = _FakePlayer()
            self._player_item = None
            self._pip_music_window = None
            self._pip_suppressed = False
            self.pushed = 0
            self.toggles = 0

        def _music_push_state(self) -> None:
            self.pushed += 1

        def music_toggle_play(self) -> None:
            self.toggles += 1
        def music_next_track(self) -> None: pass
        def music_prev_track(self) -> None: pass
        def music_seek(self, _v: int) -> None: pass
        def music_seek_final(self, _v: int) -> None: pass
        def music_set_volume(self, _v: int) -> None: pass
        def music_toggle_mute(self) -> None: pass
        def music_set_shuffle(self, _on: bool) -> None: pass
        def music_cycle_repeat(self) -> None: pass
        def show_music_queue_panel(self) -> None: pass
        def music_stop(self) -> None: pass

    return _Stub()


def _drop_stub_window(stub) -> None:  # noqa: ANN001 - helper de tests
    win = getattr(stub, "_pip_music_window", None)
    if win is not None:
        try:
            win.hide()
            win.deleteLater()
        except Exception:
            pass
    qapp().processEvents()


class PipGateTests(unittest.TestCase):
    """Puerta de entrada: playing sí; pausado/parado/ended no."""

    def setUp(self) -> None:
        qapp()

    def _enter(self, snap: dict) -> bool:
        stub = _pip_stub(snap)
        try:
            return bool(stub.enter_pip())
        finally:
            _drop_stub_window(stub)

    def test_paused_does_not_enter(self) -> None:
        self.assertFalse(self._enter(
            {"active": True, "playing": False, "paused": True,
             "kind": "music", "ended": False}))

    def test_ended_paused_does_not_enter(self) -> None:
        # Qt puede reportar Paused tras EndOfMedia: ended manda.
        self.assertFalse(self._enter(
            {"active": True, "playing": False, "paused": True,
             "kind": "music", "ended": True}))

    def test_stopped_not_ended_does_not_enter(self) -> None:
        # Regresión del fallthrough: parado sin ended tampoco entra.
        self.assertFalse(self._enter(
            {"active": True, "playing": False, "paused": False,
             "kind": "music", "ended": False}))

    def test_playing_enters_and_close_suppresses_until_restore(self) -> None:
        stub = _pip_stub({"active": True, "playing": True, "paused": False,
                          "kind": "music", "ended": False})
        try:
            self.assertTrue(stub.enter_pip())
            win = stub._pip_music_window
            self.assertIsNotNone(win)
            self.assertTrue(win.isVisible())
            # ✕ de la barra: pausa (estaba sonando), oculta y suprime.
            stub._on_pip_close_requested()
            self.assertEqual(stub._player_widget.toggles, 1)
            self.assertFalse(win.isVisible())
            self.assertFalse(stub.enter_pip())
            # Mostrar la ventana (exit_pip) limpia la supresión.
            stub.exit_pip()
            self.assertTrue(stub.enter_pip())
            self.assertTrue(win.isVisible())
        finally:
            _drop_stub_window(stub)

    def test_close_when_paused_does_not_toggle(self) -> None:
        # Con el vídeo ya en pausa, el ✕ oculta/suprime pero NO pulsa
        # play (toggle_play reanudaría): cero toggles.
        stub = _pip_stub({"active": True, "playing": False, "paused": True,
                          "kind": "music", "ended": False})
        try:
            stub._pip_suppressed = False
            stub._on_pip_close_requested()
            self.assertEqual(stub._player_widget.toggles, 0)
            self.assertTrue(stub._pip_suppressed)
        finally:
            _drop_stub_window(stub)


class MusicQueueEndHidesPipTests(unittest.TestCase):
    def setUp(self) -> None:
        qapp()

    def _fake_with_pip(self, queue_active: bool):  # noqa: ANN202
        from PySide6.QtCore import QObject, Signal

        from ui.ocio_music import OcioMusicMixin
        from ui.pip_window import PipMusicWindow

        class _Sig(QObject):
            changed = Signal(dict)

        class _P:
            _item = {"path": "/tmp/a.mp3", "title": "Song", "kind": "music",
                     "artist": "Art", "cover": "", "album": "", "year": None}

            def playback_snapshot(self):  # noqa: ANN202
                return {"item": dict(self._item), "kind": "music",
                        "title": "Song", "artist": "Art", "album": "",
                        "year": None, "status": "", "cover": "",
                        "active": False, "playing": False, "paused": False,
                        "seeking_resume": False, "ended": True,
                        "has_next": False}

        fake = object.__new__(OcioMusicMixin)
        fake.music_playback_changed = _Sig().changed
        fake._player_widget = _P()
        fake._player_item = dict(_P._item)
        fake._music_queue = []
        fake._music_queue_pos = -1
        fake._music_queue_active = queue_active
        fake._music_repeat = "off"
        fake._music_shuffle = False
        fake._music_ambient = True
        fake._music_transport = None
        win = PipMusicWindow()
        fake._pip_music_window = win
        return fake, win

    def test_queue_end_hides_wrapper(self) -> None:
        fake, win = self._fake_with_pip(queue_active=False)
        try:
            win.show()
            qapp().processEvents()
            fake._music_push_state()
            self.assertFalse(win.isVisible())
        finally:
            try:
                win.hide()
                win.deleteLater()
            except Exception:
                pass
            qapp().processEvents()

    def test_active_queue_keeps_wrapper_during_advance(self) -> None:
        fake, win = self._fake_with_pip(queue_active=True)
        try:
            win.show()
            qapp().processEvents()
            fake._music_push_state()
            self.assertTrue(win.isVisible())
        finally:
            try:
                win.hide()
                win.deleteLater()
            except Exception:
                pass
            qapp().processEvents()


class MusicPipMixinTests(unittest.TestCase):
    def setUp(self) -> None:
        qapp()

    def test_enter_pip_shows_music_window(self) -> None:
        from ui.ocio_pip import OcioPipMixin

        class _FakePlayer:
            _item = {"path": "/tmp/a.mp3", "title": "Song", "kind": "music"}

            def playback_snapshot(self):  # noqa: ANN202
                return {"active": True, "playing": True, "paused": False,
                        "kind": "music", "ended": False}

            def is_pip_active(self) -> bool:
                return False

            def exit_pip_video(self) -> None:
                pass

        class _Stub(OcioPipMixin):
            def __init__(self) -> None:
                self._player_widget = _FakePlayer()
                self._player_item = None
                self._pip_music_window = None
                self.pushed = 0

            def _music_push_state(self) -> None:
                self.pushed += 1

            # APIs reales de OcioTab que el cableado referencia:
            def music_toggle_play(self) -> None: pass
            def music_next_track(self) -> None: pass
            def music_prev_track(self) -> None: pass
            def music_seek(self, _v: int) -> None: pass
            def music_seek_final(self, _v: int) -> None: pass
            def music_set_volume(self, _v: int) -> None: pass
            def music_toggle_mute(self) -> None: pass
            def music_set_shuffle(self, _on: bool) -> None: pass
            def music_cycle_repeat(self) -> None: pass
            def show_music_queue_panel(self) -> None: pass
            def music_stop(self) -> None: pass
            def _on_pip_restore_requested(self) -> None: pass

        stub = _Stub()
        try:
            self.assertTrue(stub.enter_pip())
            win = stub._pip_music_window
            self.assertIsNotNone(win)
            self.assertTrue(win.isVisible())
            self.assertGreaterEqual(stub.pushed, 1)
            stub.exit_pip()
            self.assertFalse(win.isVisible())
        finally:
            win = getattr(stub, "_pip_music_window", None)
            if win is not None:
                try:
                    win.hide()
                    win.deleteLater()
                except Exception:
                    pass
            qapp().processEvents()


class PlayerPipConfigTests(unittest.TestCase):
    def test_sanitize_player_pip_defaults_on(self) -> None:
        from core.config import sanitize_player_pip

        self.assertTrue(sanitize_player_pip(None))
        self.assertTrue(sanitize_player_pip(True))
        self.assertFalse(sanitize_player_pip(False))
        self.assertTrue(sanitize_player_pip("x"))

    def test_default_config_has_player_pip_on(self) -> None:
        from core.config import DEFAULT_CONFIG

        self.assertIs(DEFAULT_CONFIG["media"]["player_pip"], True)


if __name__ == "__main__":
    unittest.main()
