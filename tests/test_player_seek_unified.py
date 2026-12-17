"""Tests de la vía única de seeks, timeout de resume, poll con geometría,
modo HD del monitor y refresco de historial durante reproducción.

Todo offscreen con player mockeado; sin clips reales.
"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
_TESTS_DIR = Path(__file__).resolve().parent
if str(_TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(_TESTS_DIR))

from PySide6.QtWidgets import QWidget  # noqa: E402

from helpers import (  # noqa: E402
    qapp as _app,
    stop_timers,
    teardown_player_widget as _teardown_widget,
)
from ui import player_widget as pw  # noqa: E402
from ui.player_widget import PlayerWidget  # noqa: E402


def _make_widget() -> PlayerWidget:
    _app()
    w = PlayerWidget()
    stop_timers(w, ("_poll_timer", "_resume_timer"))
    return w


def _fake_item(widget: PlayerWidget, path: str = "/tmp/x.mp4") -> None:
    widget._item = {"path": path, "title": "X", "kind": "movie"}
    widget._duration_ms = 120000
    widget._position_ms = 10000


class SeekUnifiedTests(unittest.TestCase):
    def test_drag_throttles_and_release_flushes(self) -> None:
        w = _make_widget()
        try:
            _fake_item(w)
            w._player = mock.Mock()
            w._last_manual_seek_ms = 10**12  # fuerza throttle
            w.request_seek(20000, origin="slider")
            w.request_seek(30000, origin="slider")
            w._player.setPosition.assert_not_called()
            self.assertEqual(w._pending_manual_seek_ms, 30000)
            w._on_slider_released()
            w._player.setPosition.assert_called_once_with(30000)
            self.assertEqual(w._position_ms, 30000)
        finally:
            _teardown_widget(w)

    def test_release_without_pending_is_noop(self) -> None:
        w = _make_widget()
        try:
            _fake_item(w)
            w._player = mock.Mock()
            w._pending_manual_seek_ms = None
            w._on_slider_released()
            w._player.setPosition.assert_not_called()
        finally:
            _teardown_widget(w)

    def test_button_seek_ignored_during_resume(self) -> None:
        w = _make_widget()
        try:
            _fake_item(w)
            w._player = mock.Mock()
            w._seeking_resume = True
            w._resume_target_ms = 60000
            self.assertFalse(w.request_seek(40000, origin="button"))
            w._player.setPosition.assert_not_called()
            self.assertTrue(w._seeking_resume)
        finally:
            _teardown_widget(w)

    def test_slider_seek_abandons_resume(self) -> None:
        w = _make_widget()
        try:
            _fake_item(w)
            w._player = mock.Mock()
            w._seeking_resume = True
            w._resume_target_ms = 60000
            w._pending_resume_ms = 60000
            w._last_manual_seek_ms = 0.0
            self.assertTrue(w.request_seek(40000, origin="release"))
            self.assertFalse(w._seeking_resume)
            w._player.setPosition.assert_called_once_with(40000)
        finally:
            _teardown_widget(w)

    def test_keyboard_seek_delegates_with_guards(self) -> None:
        if not pw.has_multimedia():
            self.skipTest("Qt Multimedia unavailable")
        w = _make_widget()
        try:
            _fake_item(w)
            w._player = mock.Mock()
            w._position_ms = 50000
            w._fs_key_value = -10000
            w._on_fs_key_action("seek_delta")
            w._player.setPosition.assert_called_once_with(40000)
            # Durante resume se ignora (antes forzaba setPosition).
            w._player.reset_mock()
            w._seeking_resume = True
            w._on_fs_key_action("seek_delta")
            w._player.setPosition.assert_not_called()
            self.assertTrue(w._seeking_resume)
        finally:
            _teardown_widget(w)


class ResumeTimeoutTests(unittest.TestCase):
    def test_timeout_abandons_and_plays(self) -> None:
        w = _make_widget()
        try:
            _fake_item(w)
            w._player = mock.Mock()
            w._seeking_resume = True
            w._pending_resume_ms = 60000
            w._resume_target_ms = 60000
            w._on_resume_timeout()
            self.assertFalse(w._seeking_resume)
            w._player.play.assert_called_once_with()
        finally:
            _teardown_widget(w)

    def test_timeout_noop_when_not_restoring(self) -> None:
        w = _make_widget()
        try:
            w._player = mock.Mock()
            w._seeking_resume = False
            w._on_resume_timeout()
            w._player.play.assert_not_called()
        finally:
            _teardown_widget(w)


class PollGeometryTests(unittest.TestCase):
    def test_cursor_outside_valid_geometry_ignored(self) -> None:
        from PySide6.QtCore import QPoint, QRect

        if not pw.has_multimedia():
            self.skipTest("Qt Multimedia unavailable")
        w = _make_widget()
        try:
            w.toggle_fullscreen()
            w._hide_fs_controls()
            w._fs_last_cursor_pos = QPoint(5, 5)
            w._fs_window.setGeometry(QRect(0, 0, 800, 600))
            with mock.patch(
                "PySide6.QtGui.QCursor.pos", return_value=QPoint(5000, 5000)
            ):
                w._on_fs_poll()
            self.assertFalse(w._fs_overlay.isVisible())
            with mock.patch(
                "PySide6.QtGui.QCursor.pos", return_value=QPoint(400, 300)
            ):
                w._on_fs_poll()
            self.assertTrue(w._fs_overlay.isVisible())
        finally:
            _teardown_widget(w)


class MonitorHdModeTests(unittest.TestCase):
    def test_set_interval_clamps(self) -> None:
        from core.monitor import MonitorThread

        t = MonitorThread(interval_ms=1500)
        t.set_interval_ms(5000)
        self.assertAlmostEqual(t._interval_s, 5.0)
        t.set_interval_ms(1)  # bajo mínimo: 0.25 s
        self.assertAlmostEqual(t._interval_s, 0.25)
        t.set_interval_ms(10**9)  # sobre máximo: 30 s
        self.assertAlmostEqual(t._interval_s, 30.0)

    def test_main_window_hd_mode_switches_interval(self) -> None:
        """Modo cine: PAUSA el monitor (ya no relaja la cadencia a 5 s)
        y suspende la sonda de latencia; al salir reanuda todo."""
        from ui.main_window import MainWindow

        thread = mock.Mock()
        probe = mock.Mock()
        stub = SimpleNamespace(
            _video_hd_mode=False,
            monitor_thread=thread,
            latency_probe=probe,
            config={"monitor_interval_ms": 1500},
            _as_int=MainWindow._as_int,
        )
        MainWindow.set_video_hd_mode(stub, True)
        thread.set_paused.assert_called_once_with(True)
        thread.set_interval_ms.assert_not_called()
        probe.pause.assert_called_once_with()
        # Idempotente: segunda llamada no toca nada.
        thread.reset_mock()
        probe.reset_mock()
        MainWindow.set_video_hd_mode(stub, True)
        thread.set_paused.assert_not_called()
        probe.pause.assert_not_called()
        MainWindow.set_video_hd_mode(stub, False)
        thread.set_paused.assert_called_once_with(False)
        probe.resume.assert_called_once_with()

    def test_main_window_hd_mode_tolerates_no_probe(self) -> None:
        from ui.main_window import MainWindow

        thread = mock.Mock()
        stub = SimpleNamespace(
            _video_hd_mode=False,
            monitor_thread=thread,
            config={"monitor_interval_ms": 1500},
            _as_int=MainWindow._as_int,
        )
        MainWindow.set_video_hd_mode(stub, True)  # sin latency_probe: no lanza
        thread.set_paused.assert_called_once_with(True)
        MainWindow.set_video_hd_mode(stub, False)
        thread.set_paused.assert_called_with(False)

    def test_monitor_thread_pauses_collection(self) -> None:
        """Pausado, el hilo no recolecta (ni emite); al reanudar sigue."""
        import threading
        import time as _time

        from core.monitor import MonitorThread

        calls = {"n": 0}
        lock = threading.Lock()

        class _FakeCollector:
            def warmup(self) -> None:
                pass

            def collect(self) -> dict:
                with lock:
                    calls["n"] += 1
                return {"timestamp": 0}

        def _count() -> int:
            with lock:
                return int(calls["n"])

        def _wait_for(predicate, timeout_s: float = 4.0) -> bool:
            deadline = _time.monotonic() + timeout_s
            while _time.monotonic() < deadline:
                if predicate():
                    return True
                _time.sleep(0.02)
            return predicate()

        t = MonitorThread(interval_ms=250, collector=_FakeCollector())
        t.start()
        try:
            self.assertTrue(_wait_for(lambda: _count() >= 2))
            t.set_paused(True)
            self.assertTrue(t.is_paused)
            _time.sleep(0.15)  # deja terminar un ciclo en curso
            frozen = _count()
            _time.sleep(0.9)
            self.assertEqual(_count(), frozen)
            t.set_paused(False)
            self.assertFalse(t.is_paused)
            self.assertTrue(_wait_for(lambda: _count() > frozen))
        finally:
            t.stop()
        self.assertFalse(t.isRunning())

    def test_latency_probe_pauses_probing(self) -> None:
        """Pausada, la sonda no sondea ni emite; al reanudar sigue."""
        import threading
        import time as _time

        calls = {"n": 0}
        lock = threading.Lock()

        def _fake_probe(host, port, timeout):  # noqa: ANN001 - firma real
            with lock:
                calls["n"] += 1
            return 1.0, None

        def _count() -> int:
            with lock:
                return int(calls["n"])

        def _wait_for(predicate, timeout_s: float = 4.0) -> bool:
            deadline = _time.monotonic() + timeout_s
            while _time.monotonic() < deadline:
                if predicate():
                    return True
                _time.sleep(0.02)
            return predicate()

        from core.net_latency import LatencyProbe

        with mock.patch("core.netstats.probe_tcp", _fake_probe):
            probe = LatencyProbe("example.invalid", 443, parent=None)
            probe.start()
            try:
                self.assertTrue(_wait_for(lambda: _count() >= 1))
                probe.pause()
                self.assertTrue(probe.is_paused)
                _time.sleep(0.15)
                frozen = _count()
                _time.sleep(1.3)  # > intervalo mínimo (1 s)
                self.assertEqual(_count(), frozen)
                probe.resume()
                self.assertFalse(probe.is_paused)
                self.assertTrue(_wait_for(lambda: _count() > frozen))
            finally:
                probe.stop()
            self.assertFalse(probe.isRunning())


class HistoryRefreshSkipTests(unittest.TestCase):
    def _make_tab(self):
        import tempfile

        from ui import ocio_tab as ocio_mod

        _app()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        from core.media_manager import MediaManager

        tab = ocio_mod.OcioTab.__new__(ocio_mod.OcioTab)
        tab.config = {"media": {"history_limit": 200}}
        tab._series_episodes = []
        tab.movies_grid = SimpleNamespace(_all_items=[])
        tab._history_lib_by_path = {}
        tab._history_lib_by_show = {}
        tab._history_poster_cache = {}
        tab._media_manager = MediaManager(
            history_path=Path(tmp.name) / "media_history.json"
        )
        tab.history_list = mock.Mock()
        tab._player_item = None
        from PySide6.QtWidgets import QStackedWidget

        tab.library_page = QWidget()
        tab.player_page = QWidget()
        stack = QStackedWidget()
        stack.addWidget(tab.library_page)
        stack.addWidget(tab.player_page)
        tab.view_stack = stack
        return tab

    def _teardown_tab(self, tab) -> None:  # type: ignore[no-untyped-def]
        """Destruye el stack/páginas reales; la tab es __new__ sin C++
        válido (ver test_player_widget): basta romper referencias."""
        try:
            stack = getattr(tab, "view_stack", None)
            if stack is not None:
                try:
                    stack.hide()
                except Exception:
                    pass
                try:
                    stack.deleteLater()
                except Exception:
                    pass
                try:
                    _app().processEvents()
                except Exception:
                    pass
        except Exception:
            pass
        for _attr in ("view_stack", "library_page", "player_page", "history_list"):
            try:
                setattr(tab, _attr, None)
            except Exception:
                pass

    def test_skips_home_refresh_while_playing(self) -> None:
        tab = self._make_tab()
        try:
            tab._refresh_home = mock.Mock()
            tab.view_stack.setCurrentWidget(tab.player_page)
            tab._player_item = {"path": "/tmp/x.mp4"}
            tab._load_history()
            tab.history_list.set_items.assert_called_once()
            tab._refresh_home.assert_not_called()
        finally:
            self._teardown_tab(tab)

    def test_refreshes_home_when_back_in_library(self) -> None:
        tab = self._make_tab()
        try:
            tab._refresh_home = mock.Mock()
            tab.view_stack.setCurrentWidget(tab.library_page)
            tab._player_item = None
            tab._load_history()
            tab._refresh_home.assert_called_once()
        finally:
            self._teardown_tab(tab)

    def test_player_save_skips_history_rebuild_while_playing(self) -> None:
        """El guardado periódico persiste pero NO reconstruye el
        historial en el hilo GUI mientras se reproduce (modo cine)."""
        tab = self._make_tab()
        try:
            tab._load_history = mock.Mock()
            tab.view_stack.setCurrentWidget(tab.player_page)
            tab._player_item = {"path": "/tmp/x.mp4"}
            tab._on_player_save(
                {
                    "path": "/tmp/x.mp4",
                    "title": "X",
                    "kind": "movie",
                    "progress_ms": 1000,
                    "duration_ms": 120000,
                }
            )
            tab._load_history.assert_not_called()
            # Y el progreso sí quedó persistido (el guardado no se salta).
            self.assertEqual(
                tab._media_manager._history_records()[0]["progress_ms"], 1000
            )
        finally:
            self._teardown_tab(tab)

    def test_player_save_rebuilds_history_when_not_playing(self) -> None:
        tab = self._make_tab()
        try:
            tab._load_history = mock.Mock()
            tab.view_stack.setCurrentWidget(tab.library_page)
            tab._player_item = None
            tab._on_player_save(
                {
                    "path": "/tmp/x.mp4",
                    "title": "X",
                    "kind": "movie",
                    "progress_ms": 2000,
                    "duration_ms": 120000,
                }
            )
            tab._load_history.assert_called_once_with()
        finally:
            self._teardown_tab(tab)


if __name__ == "__main__":
    unittest.main()
