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

from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from ui import player_widget as pw  # noqa: E402
from ui.player_widget import PlayerWidget  # noqa: E402


def _app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _make_widget() -> PlayerWidget:
    _app()
    w = PlayerWidget()
    try:
        if getattr(w, "_poll_timer", None) is not None:
            w._poll_timer.stop()
    except Exception:
        pass
    try:
        if getattr(w, "_resume_timer", None) is not None:
            w._resume_timer.stop()
    except Exception:
        pass
    return w


def _teardown_widget(w: PlayerWidget | None) -> None:
    """Cierre determinista: nunca dejar widgets/timers colgando.

    Un PlayerWidget abandonado (solo ``shutdown()``) se destruye en un
    GC arbitrario, a veces mientras otro test bombea eventos: filtros y
    ``deleteLater`` pendientes hacia un C++ a medio destruir = segfault
    (ver ``_cleanup_fs``). Mismo patrón que ``test_player_widget.py``.
    """
    if w is None:
        return
    app = _app()
    try:
        w.shutdown()
    except Exception:
        pass
    for _name in ("_poll_timer", "_resume_timer", "_hide_timer", "_emb_follow_timer"):
        try:
            _timer = getattr(w, _name, None)
            if _timer is not None:
                _timer.stop()
        except Exception:
            pass
    try:
        from unittest.mock import Mock as _Mock

        if isinstance(getattr(w, "_player", None), _Mock):
            w._player = None
        else:
            try:
                if getattr(w, "_player", None) is not None:
                    w._player.stop()
            except Exception:
                pass
            try:
                if getattr(w, "_player", None) is not None:
                    from PySide6.QtCore import QUrl

                    w._player.setSource(QUrl())
            except Exception:
                pass
    except Exception:
        pass
    try:
        w.hide()
    except Exception:
        pass
    try:
        w.deleteLater()
    except Exception:
        return
    try:
        import shiboken6
    except Exception:
        shiboken6 = None  # type: ignore[assignment]
    try:
        from PySide6.QtCore import QCoreApplication, QEvent

        for _ in range(200):
            try:
                if shiboken6 is not None and not shiboken6.isValid(w):
                    break
            except Exception:
                break
            try:
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            except Exception:
                pass
            try:
                app.processEvents()
            except Exception:
                break
    except Exception:
        pass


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
        from ui.main_window import MainWindow

        thread = mock.Mock()
        stub = SimpleNamespace(
            _video_hd_mode=False,
            monitor_thread=thread,
            config={"monitor_interval_ms": 1500},
            _as_int=MainWindow._as_int,
        )
        MainWindow.set_video_hd_mode(stub, True)
        thread.set_interval_ms.assert_called_once_with(5000)
        # Idempotente: segunda llamada no toca el hilo.
        thread.reset_mock()
        MainWindow.set_video_hd_mode(stub, True)
        thread.set_interval_ms.assert_not_called()
        MainWindow.set_video_hd_mode(stub, False)
        thread.set_interval_ms.assert_called_once_with(1500)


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


if __name__ == "__main__":
    unittest.main()
