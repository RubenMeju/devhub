"""Tests PiP + fases 1/2/4 (offscreen, sin red).

- Fase 1: la música no abre sesiones ni suma en las estadísticas.
- Fase 2: la música no aparece en «Continuar viendo» (Inicio/Historial).
- Fase 3: PiP de vídeo conmuta el VideoOutput sin detener (solo al
  minimizar/ocultar; la música no abre flotante); config
  ``media.player_pip`` por defecto ON.
- Fase 4: la fuente del «siguiente» la declara el proveedor, no el kind.
"""

from __future__ import annotations

import os
import sys
import unittest
from datetime import date
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from ui.player_helpers import has_multimedia  # noqa: E402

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

        if not has_multimedia():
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

        if not has_multimedia():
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

    def test_no_pip_for_music_but_exits_fullscreen_first(self) -> None:
        widget = self._video_widget()
        try:
            widget._item = {"path": "/tmp/a.mp3", "title": "Song", "kind": "music"}
            widget._is_audio_mode = True
            self.assertFalse(widget.enter_pip_video())
            widget._is_audio_mode = False
            widget._item = {"path": "/tmp/a.mp4", "title": "Peli", "kind": "movie"}
            # Minimizar en FS: sale de fullscreen y entra en PiP.
            widget._is_fullscreen = True
            self.assertTrue(widget.enter_pip_video())
            self.assertFalse(widget._is_fullscreen)
            self.assertTrue(widget.is_pip_active())
        finally:
            teardown_player_widget(widget)

    def test_enter_fullscreen_exits_pip_first(self) -> None:
        widget = self._video_widget()
        try:
            self.assertTrue(widget.enter_pip_video())
            widget.toggle_fullscreen()
            self.assertTrue(widget._is_fullscreen)
            self.assertFalse(widget.is_pip_active())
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

        if not has_multimedia():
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


def _pip_stub(snapshot: dict, kind: str = "music"):  # noqa: ANN202 - factoría de tests
    """Stub mínimo de OcioTab+OcioPipMixin con el snapshot dado."""
    from ui.ocio_pip import OcioPipMixin

    class _FakePlayer:
        def __init__(self) -> None:
            self._item = {"path": "/tmp/a.mp3", "title": "Song", "kind": kind}
            self.toggles = 0
            self.enter_video_calls = 0
            self.exit_video_calls = 0

        def playback_snapshot(self):  # noqa: ANN202
            return dict(snapshot)

        def toggle_play(self) -> None:
            self.toggles += 1

        def is_pip_active(self) -> bool:
            return False

        def enter_pip_video(self) -> bool:
            self.enter_video_calls += 1
            return True

        def exit_pip_video(self) -> None:
            self.exit_video_calls += 1

    class _Stub(OcioPipMixin):
        def __init__(self) -> None:
            self._player_widget = _FakePlayer()
            self._player_item = None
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
    # Sin ventana flotante musical ya; se conserva por compatibilidad
    # con los llamantes (solo bombea eventos).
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
                          "kind": "movie", "ended": False}, kind="movie")
        try:
            self.assertTrue(stub.enter_pip())
            self.assertEqual(stub._player_widget.enter_video_calls, 1)
            # ✕ de la barra: pausa (estaba sonando), oculta y suprime.
            stub._on_pip_close_requested()
            self.assertEqual(stub._player_widget.toggles, 1)
            self.assertFalse(stub.enter_pip())
            # Mostrar la ventana (exit_pip) limpia la supresión.
            stub.exit_pip()
            self.assertTrue(stub.enter_pip())
        finally:
            _drop_stub_window(stub)

    def test_close_when_paused_does_not_toggle(self) -> None:
        # Con el vídeo ya en pausa, el ✕ oculta/suprime pero NO pulsa
        # play (toggle_play reanudaría): cero toggles.
        stub = _pip_stub({"active": True, "playing": False, "paused": True,
                          "kind": "movie", "ended": False}, kind="movie")
        try:
            stub._pip_suppressed = False
            stub._on_pip_close_requested()
            self.assertEqual(stub._player_widget.toggles, 0)
            self.assertTrue(stub._pip_suppressed)
        finally:
            _drop_stub_window(stub)


class EnterPipGateTests(unittest.TestCase):
    """La PiP solo se abre al minimizar/ocultar (``enter_pip()``).

    Sin puerta de pestaña: salir de Ocio con un vídeo ya no abre la
    miniatura (se pausa y guarda vía ``pause_video_and_save``).
    """

    def setUp(self) -> None:
        qapp()

    def test_music_never_opens_floating(self) -> None:
        # Minimizar con música: minimizado simple sonando (sin
        # flotante; la mini-vista musical es el modo compacto).
        stub = _pip_stub({"active": True, "playing": True, "paused": False,
                          "kind": "music", "ended": False})
        try:
            self.assertFalse(stub.enter_pip())
            self.assertFalse(hasattr(stub, "_pip_music_window"))
            self.assertEqual(stub._player_widget.enter_video_calls, 0)
        finally:
            _drop_stub_window(stub)

    def test_movie_enters_video_pip(self) -> None:
        stub = _pip_stub({"active": True, "playing": True, "paused": False,
                          "kind": "movie", "ended": False}, kind="movie")
        try:
            self.assertTrue(stub.enter_pip())
            self.assertEqual(stub._player_widget.enter_video_calls, 1)
        finally:
            _drop_stub_window(stub)

    def test_video_close_pauses_and_suppresses(self) -> None:
        stub = _pip_stub({"active": True, "playing": True, "paused": False,
                          "kind": "movie", "ended": False}, kind="movie")
        try:
            self.assertTrue(stub.enter_pip())
            stub._on_pip_close_requested()
            self.assertEqual(stub._player_widget.toggles, 1)
            self.assertTrue(stub._pip_suppressed)
            self.assertGreaterEqual(stub._player_widget.exit_video_calls, 1)
            # Suprimida: no vuelve a abrir hasta restaurar la ventana.
            self.assertFalse(stub.enter_pip())
        finally:
            _drop_stub_window(stub)


class PauseVideoOnLeaveTests(unittest.TestCase):
    """Salir de Ocio con vídeo: pausa + guarda; música intacta."""

    def setUp(self) -> None:
        qapp()

    def _stub(self, kind: str, playing: bool):  # noqa: ANN202
        from ui.ocio_player_bridge import OcioPlayerBridgeMixin

        class _FakePlayer:
            def __init__(self) -> None:
                self._item = {"path": "/tmp/a.bin", "title": "X", "kind": kind}
                self.toggles = 0
                self.saves = 0

            def playback_snapshot(self):  # noqa: ANN202
                return {"playing": playing, "kind": kind}

            def toggle_play(self) -> None:
                self.toggles += 1

            def save_progress_now(self) -> None:
                self.saves += 1

        class _Stub(OcioPlayerBridgeMixin):
            def __init__(self) -> None:
                self._player_widget = _FakePlayer()
                self._player_item = None

        return _Stub()

    def test_playing_video_pauses_and_saves(self) -> None:
        stub = self._stub("movie", playing=True)
        stub.pause_video_and_save()
        self.assertEqual(stub._player_widget.toggles, 1)
        self.assertEqual(stub._player_widget.saves, 1)

    def test_paused_video_saves_without_toggling(self) -> None:
        # toggle con el vídeo pausado reanudaría: solo guardar.
        stub = self._stub("movie", playing=False)
        stub.pause_video_and_save()
        self.assertEqual(stub._player_widget.toggles, 0)
        self.assertEqual(stub._player_widget.saves, 1)

    def test_music_untouched(self) -> None:
        stub = self._stub("music", playing=True)
        stub.pause_video_and_save()
        self.assertEqual(stub._player_widget.toggles, 0)
        self.assertEqual(stub._player_widget.saves, 0)



class TabLeavePipTests(unittest.TestCase):
    """Integración MainWindow: salir de Ocio con vídeo pausa y guarda.

    La PiP flotante ya no se abre al cambiar de pestaña: es solo la
    respuesta a minimizar/ocultar la ventana (``_enter_pip``). Al
    salir de Ocio sonando, el vídeo se pausa y se guarda el progreso;
    la música sigue con la mini-barra global, sin tocar.
    """

    def setUp(self) -> None:
        qapp()

    def _pump(self) -> None:
        for _ in range(5):
            qapp().processEvents()

    def _make_window(self, tmp: str, *, pip_enabled: bool = True):  # noqa: ANN202
        from unittest import mock

        from core.vault_manager import VaultManager
        from ui import vault_tab as vault_mod
        from ui.main_window import MainWindow

        vault = VaultManager(str(Path(tmp) / "vault.enc"))
        vault.create("clave-prueba-pip-123")
        config = {
            "close_to_tray": False,
            "window": {},
            "media": {
                "player_pip": bool(pip_enabled),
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
        window.show()
        self._pump()
        return window

    def _attach_player(self, window, snap: dict, *, kind: str = "movie"):  # noqa: ANN001, ANN202
        import ui.player_widget as pw

        if not has_multimedia():
            self.skipTest("Qt Multimedia unavailable")
        widget = pw.PlayerWidget()
        item = {"path": "/tmp/a.mp4", "title": "Peli", "kind": kind}
        widget._item = dict(item)
        widget.playback_snapshot = lambda: dict(snap)
        saved: list[bool] = []
        toggles: list[bool] = []
        widget._pip_test_saved = saved
        widget._pip_test_toggles = toggles
        widget.save_progress_now = lambda: saved.append(True)
        widget.toggle_play = lambda: toggles.append(True)
        window.ocio_tab._player_widget = widget
        window.ocio_tab._player_item = dict(item)
        return widget

    def _teardown(self, window, widget) -> None:  # noqa: ANN001
        try:
            if widget is not None:
                window.ocio_tab._player_widget = None
        except Exception:
            pass
        if widget is not None:
            teardown_player_widget(widget)
        try:
            window.shutdown()
        except Exception:
            pass
        try:
            window.deleteLater()
        except Exception:
            pass
        self._pump()

    @staticmethod
    def _snap(*, playing: bool, kind: str = "movie") -> dict:
        return {"active": True, "playing": playing, "paused": not playing,
                "kind": kind, "ended": False}

    def test_leave_ocio_playing_video_pauses_and_saves(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            window = self._make_window(tmp)
            widget = None
            try:
                widget = self._attach_player(window, self._snap(playing=True))
                ocio_idx = window.tabs.indexOf(window.ocio_tab)
                window.tabs.setCurrentIndex(ocio_idx)
                self._pump()
                self.assertFalse(widget.is_pip_active())
                self.assertIs(widget._player.videoOutput(), widget._video)
                # Salir a Dashboard sonando: pausa + guarda, sin PiP.
                window.tabs.setCurrentIndex(0)
                self._pump()
                self.assertFalse(widget.is_pip_active())
                self.assertIs(widget._player.videoOutput(), widget._video)
                self.assertEqual(widget._pip_test_toggles, [True])  # pausa
                self.assertTrue(widget._pip_test_saved)  # guardado
                # Volver a Ocio: sigue embebido, sin miniatura.
                window.tabs.setCurrentIndex(ocio_idx)
                self._pump()
                self.assertFalse(widget.is_pip_active())
                self.assertIs(widget._player.videoOutput(), widget._video)
            finally:
                self._teardown(window, widget)

    def test_paused_leave_saves_without_toggling(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            window = self._make_window(tmp)
            widget = None
            try:
                widget = self._attach_player(window, self._snap(playing=False))
                window.tabs.setCurrentIndex(window.tabs.indexOf(window.ocio_tab))
                self._pump()
                window.tabs.setCurrentIndex(0)
                self._pump()
                self.assertFalse(widget.is_pip_active())
                # Ya pausado: toggle reanudaría; solo se guarda.
                self.assertEqual(widget._pip_test_toggles, [])
                self.assertTrue(widget._pip_test_saved)
            finally:
                self._teardown(window, widget)

    def test_pip_disabled_by_config_blocks_minimize_entry(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            window = self._make_window(tmp, pip_enabled=False)
            widget = None
            try:
                widget = self._attach_player(window, self._snap(playing=True))
                window.tabs.setCurrentIndex(window.tabs.indexOf(window.ocio_tab))
                self._pump()
                window._enter_pip()  # lo que dispara minimizar
                self.assertFalse(widget.is_pip_active())
            finally:
                self._teardown(window, widget)

    def test_music_leave_untouched(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            window = self._make_window(tmp)
            widget = None
            try:
                widget = self._attach_player(
                    window, self._snap(playing=True, kind="music"), kind="music")
                window.tabs.setCurrentIndex(window.tabs.indexOf(window.ocio_tab))
                self._pump()
                window.tabs.setCurrentIndex(0)
                self._pump()
                # La música no se pausa ni abre flotante al salir.
                self.assertEqual(widget._pip_test_toggles, [])
                self.assertFalse(widget.is_pip_active())
                self.assertFalse(hasattr(window.ocio_tab, "_pip_music_window"))
            finally:
                self._teardown(window, widget)

    def test_minimize_pip_survives_dashboard_and_restore_lands_in_ocio(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            window = self._make_window(tmp)
            widget = None
            try:
                widget = self._attach_player(window, self._snap(playing=True))
                ocio_idx = window.tabs.indexOf(window.ocio_tab)
                window.tabs.setCurrentIndex(ocio_idx)
                self._pump()
                # Minimizar (simulado): la PiP se abre desde Ocio.
                window._enter_pip()
                self._pump()
                self.assertTrue(widget.is_pip_active())
                # Cambiar a Dashboard NO retira la miniatura (guarda de
                # pestaña); el vídeo se pausa al salir de Ocio.
                window.tabs.setCurrentIndex(0)
                self._pump()
                self.assertTrue(widget.is_pip_active())
                self.assertIs(window.tabs.currentWidget(), window.dashboard_tab)
                window._exit_pip()
                self.assertTrue(widget.is_pip_active())
                # ⤢: aterriza en Ocio y la PiP se retira.
                window.ocio_tab.pip_restore_requested.emit()
                self._pump()
                self.assertIs(window.tabs.currentWidget(), window.ocio_tab)
                self.assertFalse(widget.is_pip_active())
                self.assertIs(widget._player.videoOutput(), widget._video)
            finally:
                self._teardown(window, widget)

    def test_force_exit_bypasses_tab_guard(self) -> None:
        # Ajustes→off y «cerrar reproductor» salen vía ocio_tab.exit_pip
        # directo: la guarda de pestaña de MainWindow no debe retener.
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            window = self._make_window(tmp)
            widget = None
            try:
                widget = self._attach_player(window, self._snap(playing=True))
                window.tabs.setCurrentIndex(window.tabs.indexOf(window.ocio_tab))
                self._pump()
                window._enter_pip()
                self._pump()
                self.assertTrue(widget.is_pip_active())
                window.tabs.setCurrentIndex(0)
                self._pump()
                self.assertTrue(widget.is_pip_active())
                window.ocio_tab.exit_pip()
                self.assertFalse(widget.is_pip_active())
                self.assertIs(widget._player.videoOutput(), widget._video)
            finally:
                self._teardown(window, widget)


class PipButtonsResolutionTests(unittest.TestCase):
    """⤢/✕ de la PiP deben resolver a OcioPipMixin, no a stubs del host.

    Regresión: OcioHostAttrs declaraba métodos no-op con esos nombres y,
    al ir antes en el MRO que OcioPipMixin, los botones de restaurar y
    cerrar de la miniatura quedaban sin efecto (solo pausa funcionaba).
    """

    def test_ocio_tab_binds_real_pip_button_handlers(self) -> None:
        from ui.ocio_host import OcioHostAttrs
        from ui.ocio_pip import OcioPipMixin
        from ui.ocio_tab import OcioTab

        self.assertIs(
            OcioTab._on_pip_restore_requested,
            OcioPipMixin._on_pip_restore_requested,
        )
        self.assertIs(
            OcioTab._on_pip_close_requested,
            OcioPipMixin._on_pip_close_requested,
        )
        self.assertNotIn("_on_pip_restore_requested", OcioHostAttrs.__dict__)
        self.assertNotIn("_on_pip_close_requested", OcioHostAttrs.__dict__)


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
