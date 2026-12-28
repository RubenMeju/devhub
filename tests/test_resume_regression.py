"""Regression tests for video-resume fixes (R1-R4).

Backend-free: only fictitious local files under temporary directories and
temporary history files. No personal library, vault, secrets or real user
config is touched (explicit ``history_path`` + isolated XDG/DEVHUB env).

Covers the 10 mandatory cases:
1. 02:00 -> Volver -> Reproducir resumes at 02:00.
2. 05:00 -> close DevHub -> reopen resumes at 05:00.
3. Explicit stop restarts once, then new progress resumes again (R1).
4. Two videos keep independent positions.
5. Vacuous open (0, None) never destroys valid progress (R2).
6. External player path never destroys progress (R3).
7. Finished video keeps "vista" and restarts correctly (R4).
8. Fullscreen does not alter progress.
9. App close saves the last valid position.
10. clear_history / delete_history_entry keep working.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from PySide6.QtWidgets import QApplication, QStackedWidget, QWidget  # noqa: E402

from core.history_progress import movie_progress  # noqa: E402
from core.media_manager import MediaManager  # noqa: E402
from ui import ocio_tab as ocio_mod  # noqa: E402
from ui.player_helpers import has_multimedia  # noqa: E402
from ui.player_widget import PlayerWidget  # noqa: E402


def _app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _make_tab(tmp: Path) -> ocio_mod.OcioTab:
    """OcioTab without __init__: tmp history, real player, stacked view."""
    _app()
    tab = ocio_mod.OcioTab.__new__(ocio_mod.OcioTab)
    tab._series_episodes = []
    tab.movies_grid = SimpleNamespace(_all_items=[])
    tab._history_lib_by_path = {}
    tab._history_lib_by_show = {}
    tab._history_poster_cache = {}
    tab._active_series_dialog = None
    tab._media_manager = MediaManager(history_path=tmp / "media_history.json")
    tab._load_history = mock.Mock()  # type: ignore[method-assign]
    tab._player_item = None
    tab._restart_paths = set()
    tab._history_ui_last_ms = None
    tab._scan_thread = None
    tab._poster_thread = None
    tab._open_detail_dialogs = []
    tab._tmdb_client_cache = None
    widget = PlayerWidget()
    widget.back_requested.connect(tab._hide_player)
    widget.save_progress.connect(tab._on_player_save)
    widget.error_message.connect(tab._on_player_error)
    widget.next_requested.connect(tab._on_player_next)
    widget.stopped.connect(tab._on_player_stopped)
    tab._player_widget = widget
    tab.library_page = QWidget()
    tab.player_page = QWidget()
    stack = QStackedWidget()
    stack.addWidget(tab.library_page)
    stack.addWidget(tab.player_page)
    tab.view_stack = stack
    return tab


def _wait_deleted(app, obj, timeout_ms: int = 3000) -> None:
    """Bombea eventos hasta destruir el C++ de ``obj`` o agotar timeout."""
    try:
        import shiboken6
    except Exception:
        shiboken6 = None  # type: ignore[assignment]
    if obj is None:
        return
    try:
        if shiboken6 is not None and not shiboken6.isValid(obj):
            return
    except Exception:
        return
    done: dict[str, bool] = {}
    try:
        obj.destroyed.connect(lambda _o=None: done.__setitem__("ok", True))
    except Exception:
        pass
    try:
        from PySide6.QtCore import QElapsedTimer, QEvent, QCoreApplication

        timer = QElapsedTimer()
        timer.start()
        while not done.get("ok"):
            try:
                if shiboken6 is not None and not shiboken6.isValid(obj):
                    break
            except Exception:
                break
            # Sin event-loop en marcha, processEvents() solo no entrega
            # DeferredDelete (comprobado). Forzar la entrega primero.
            try:
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            except Exception:
                pass
            try:
                app.processEvents()
            except Exception:
                break
            if timer.hasExpired(int(timeout_ms)):
                break
    except Exception:
        try:
            app.processEvents()
        except Exception:
            pass


def _teardown_player_widget(widget, app=None) -> None:
    """Cierre determinista de PlayerWidget (idempotente, sin doble-free)."""
    if widget is None:
        return
    if app is None:
        app = _app()
    try:
        import shiboken6

        if not shiboken6.isValid(widget):
            return
    except Exception:
        pass
    try:
        widget.shutdown()
    except Exception:
        pass
    try:
        if getattr(widget, "_hide_timer", None) is not None:
            widget._hide_timer.stop()
    except Exception:
        pass
    try:
        if getattr(widget, "_poll_timer", None) is not None:
            widget._poll_timer.stop()
    except Exception:
        pass
    # Los tests simulados sustituyen ``widget._player`` por un Mock: no
    # tocar el backend real en ese caso, solo soltar la referencia.
    try:
        player = getattr(widget, "_player", None)
        from unittest.mock import Mock as _Mock

        is_mock = isinstance(player, _Mock)
    except Exception:
        is_mock = False
        player = None
    if is_mock:
        try:
            widget._player = None
        except Exception:
            pass
    else:
        try:
            player = getattr(widget, "_player", None)
            if player is not None:
                try:
                    player.stop()
                except Exception:
                    pass
                try:
                    player.setVideoOutput(None)
                except Exception:
                    pass
                try:
                    from PySide6.QtCore import QUrl

                    player.setSource(QUrl())
                except Exception:
                    pass
        except Exception:
            pass
    try:
        widget.hide()
    except Exception:
        pass
    try:
        widget.deleteLater()
    except Exception:
        return
    _wait_deleted(app, widget)


def _teardown_tab(tab, app=None) -> None:
    """Limpieza determinista de _make_tab: player, stack y tab propio."""
    if tab is None:
        return
    if app is None:
        app = _app()
    try:
        tab.cleanup()
    except Exception:
        pass
    player = getattr(tab, "_player_widget", None)
    try:
        if isinstance(player, PlayerWidget):
            _teardown_player_widget(player, app)
        elif player is not None:
            try:
                player.deleteLater()
            except Exception:
                pass
            try:
                _wait_deleted(app, player)
            except Exception:
                pass
    except Exception:
        pass
    try:
        tab._player_widget = None
    except Exception:
        pass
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
        _wait_deleted(app, stack)
    try:
        tab.deleteLater()
    except Exception:
        pass
    _wait_deleted(app, tab)


class _IsolatedEnv(unittest.TestCase):
    def setUp(self) -> None:
        _app()
        self._tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self._tmpdir.name)
        self._env = mock.patch.dict(
            os.environ,
            {
                "XDG_CONFIG_HOME": str(self.root / "config"),
                "XDG_DATA_HOME": str(self.root / "data"),
                "DEVHUB_CONFIG_DIR": str(self.root / "config" / "devhub"),
                "DEVHUB_DATA_DIR": str(self.root / "data" / "devhub"),
            },
        )
        self._env.start()

    def tearDown(self) -> None:
        self._env.stop()
        self._tmpdir.cleanup()
        _app().processEvents()

    def _write_fake(self, name: str) -> Path:
        target = self.root / name
        target.write_bytes(b"fake-video")
        return target

    def _seed(self, tab: ocio_mod.OcioTab, path: str, progress: int, duration) -> None:
        tab._history_ui_last_ms = None
        tab._on_player_save(
            {
                "path": path,
                "title": "Clip",
                "kind": "movie",
                "progress_ms": progress,
                "duration_ms": duration,
                "year": None,
                "subtitle": None,
            }
        )


class VolverReabreTests(_IsolatedEnv):
    """Case 1: 02:00 -> Volver -> Reproducir continues at 02:00."""

    def test_volver_preserves_02_00(self) -> None:
        tab = _make_tab(self.root)
        try:
            clip = str(self._write_fake("peli.mp4"))
            self._seed(tab, clip, 120000, 600000)
            item = {"path": clip, "title": "Clip", "kind": "movie"}
            self.assertEqual(tab._resume_position_ms(item), 120000)

            widget = tab._player_widget
            widget._item = {"path": clip, "title": "Clip", "kind": "movie"}
            widget._position_ms = 120000
            widget._duration_ms = 600000
            tab._hide_player()  # Volver: conserva para reanudar
            _app().processEvents()

            records = tab._media_manager.get_history()
            self.assertTrue(records)
            self.assertEqual(records[0]["progress_ms"], 120000)
            self.assertEqual(tab._resume_position_ms(item), 120000)
        finally:
            _teardown_tab(tab)


class CierreReaperturaTests(_IsolatedEnv):
    """Case 2: 05:00 -> cerrar DevHub -> abrir DevHub continues at 05:00."""

    def test_close_and_reopen_keeps_05_00(self) -> None:
        tab = _make_tab(self.root)
        try:
            clip = str(self._write_fake("peli.mp4"))
            self._seed(tab, clip, 300000, 600000)
            widget = tab._player_widget
            widget._item = {"path": clip, "title": "Clip", "kind": "movie"}
            widget._position_ms = 300000
            widget._duration_ms = 600000
            tab.cleanup()  # Cerrar DevHub: conserva para reanudar
            _app().processEvents()
        finally:
            _teardown_tab(tab)

        # "Reabrir": nueva instancia sobre el mismo JSON temporal.
        fresh = MediaManager(history_path=self.root / "media_history.json")
        records = fresh.get_history()
        self.assertTrue(records)
        self.assertEqual(records[0]["path"], clip)
        self.assertEqual(records[0]["progress_ms"], 300000)
        self.assertEqual(records[0]["duration_ms"], 600000)


class RestartConsumeTests(_IsolatedEnv):
    """Case 3 (R1): stop restarts ONCE, then new progress resumes again."""

    def test_restart_flag_consumed_on_successful_open(self) -> None:
        tab = _make_tab(self.root)
        orig_player = tab._player_widget
        try:
            clip = str(self._write_fake("peli.mp4"))
            self._seed(tab, clip, 60000, 300000)
            item = {"path": clip, "title": "Clip", "kind": "movie"}
            self.assertEqual(tab._resume_position_ms(item), 60000)

            # Detener expreso: la siguiente vez empieza desde cero.
            tab._on_player_stopped(dict(item))
            self.assertIn(clip, tab._restart_paths)
            self.assertIsNone(tab._resume_position_ms(item))

            # Primera reapertura con éxito (player simulado): reinicia...
            player = SimpleNamespace(_item=None, open_item=mock.Mock(return_value=True))
            tab._player_widget = player
            with mock.patch("ui.ocio_player_bridge.has_multimedia", return_value=True):
                self.assertTrue(tab._open_in_player(dict(item)))
            player.open_item.assert_called_once()
            _first_resume = player.open_item.call_args.kwargs.get("resume_ms")
            self.assertIsNone(_first_resume)
            # ...y la orden queda consumida.
            self.assertNotIn(clip, tab._restart_paths)

            # El usuario avanza hasta 00:30 y sale: se guarda.
            self._seed(tab, clip, 30000, 300000)
            # Segunda reapertura: continúa desde la nueva posición.
            self.assertEqual(tab._resume_position_ms(item), 30000)
        finally:
            # Restaurar el widget real sustituido por el mock: si no, el
            # PlayerWidget original queda huérfano hasta Py_Finalize.
            try:
                tab._player_widget = orig_player
            except Exception:
                pass
            _teardown_tab(tab)

    def test_failed_open_keeps_restart_pending(self) -> None:
        tab = _make_tab(self.root)
        orig_player = tab._player_widget
        try:
            clip = str(self._write_fake("peli.mp4"))
            item = {"path": clip, "title": "Clip", "kind": "movie"}
            tab._on_player_stopped(dict(item))
            player = SimpleNamespace(_item=None, open_item=mock.Mock(return_value=False))
            tab._player_widget = player
            with mock.patch("ui.ocio_player_bridge.has_multimedia", return_value=True):
                # open_item gestionó el error: no hay fallback, pero tampoco
                # se consumió el reinicio (la apertura no tuvo éxito).
                self.assertTrue(tab._open_in_player(dict(item)))
            self.assertIn(clip, tab._restart_paths)
        finally:
            try:
                tab._player_widget = orig_player
            except Exception:
                pass
            _teardown_tab(tab)


class IndependentPositionsTests(_IsolatedEnv):
    """Case 4: two videos keep independent positions."""

    def test_each_file_keeps_own_position(self) -> None:
        tab = _make_tab(self.root)
        try:
            clip_a = str(self._write_fake("a.mp4"))
            clip_b = str(self._write_fake("b.mp4"))
            self._seed(tab, clip_a, 60000, 600000)
            self._seed(tab, clip_b, 240000, 600000)
            self.assertEqual(
                tab._resume_position_ms({"path": clip_a, "title": "A", "kind": "movie"}),
                60000,
            )
            self.assertEqual(
                tab._resume_position_ms({"path": clip_b, "title": "B", "kind": "movie"}),
                240000,
            )
            by_path = {r["path"]: r for r in tab._media_manager.get_history()}
            self.assertEqual(by_path[clip_a]["progress_ms"], 60000)
            self.assertEqual(by_path[clip_b]["progress_ms"], 240000)
        finally:
            _teardown_tab(tab)


class NoDowngradeTests(_IsolatedEnv):
    """Case 5 (R2): vacuous (0, None) never destroys valid progress."""

    def test_zero_without_duration_preserves_progress(self) -> None:
        manager = MediaManager(history_path=self.root / "media_history.json")
        manager.mark_watched(
            path="/tmp/peli.mp4", title="Peli", kind="movie",
            progress_ms=120000, duration_ms=300000,
        )
        # Apertura vacía posterior: recencia sí, progreso no.
        manager.mark_watched(
            path="/tmp/peli.mp4", title="Peli", kind="movie",
            progress_ms=0, duration_ms=None,
        )
        (record,) = manager.get_history()
        self.assertEqual(record["progress_ms"], 120000)
        self.assertEqual(record["duration_ms"], 300000)

    def test_player_initial_save_without_resume_preserves(self) -> None:
        tab = _make_tab(self.root)
        try:
            clip = str(self._write_fake("peli.mp4"))
            self._seed(tab, clip, 120000, 300000)
            tab._history_ui_last_ms = None
            tab._on_player_save(
                {
                    "path": clip, "title": "Peli", "kind": "movie",
                    "progress_ms": 0, "duration_ms": None,
                    "year": None, "subtitle": None,
                }
            )
            (record,) = tab._media_manager.get_history()
            self.assertEqual(record["progress_ms"], 120000)
            self.assertEqual(record["duration_ms"], 300000)
            item = {"path": clip, "title": "Peli", "kind": "movie"}
            self.assertEqual(tab._resume_position_ms(item), 120000)
        finally:
            _teardown_tab(tab)

    def test_explicit_zero_with_duration_still_resets(self) -> None:
        # El reinicio explícito lleva duración conocida: sí resetea.
        manager = MediaManager(history_path=self.root / "media_history.json")
        manager.mark_watched(
            path="/tmp/peli.mp4", title="Peli", kind="movie",
            progress_ms=60000, duration_ms=300000,
        )
        manager.mark_watched(
            path="/tmp/peli.mp4", title="Peli", kind="movie",
            progress_ms=0, duration_ms=300000,
        )
        (record,) = manager.get_history()
        self.assertEqual(record["progress_ms"], 0)
        self.assertEqual(record["duration_ms"], 300000)


class ExternalPathTests(_IsolatedEnv):
    """Case 6 (R3): external playback never destroys progress."""

    def test_external_open_preserves_progress(self) -> None:
        tab = _make_tab(self.root)
        try:
            clip = str(self._write_fake("peli.mp4"))
            self._seed(tab, clip, 120000, 300000)
            item = {"path": clip, "title": "Peli", "kind": "movie"}
            with mock.patch("ui.ocio_player_bridge.has_multimedia", return_value=False):
                tab._open_media_file = mock.Mock(return_value=True)  # type: ignore[method-assign]
                tab._play_item(dict(item))
            tab._open_media_file.assert_called_once_with(clip)
            (record,) = tab._media_manager.get_history()
            self.assertEqual(record["progress_ms"], 120000)
            self.assertEqual(record["duration_ms"], 300000)
            self.assertEqual(tab._resume_position_ms(item), 120000)
        finally:
            _teardown_tab(tab)

    def test_external_first_open_records_entry(self) -> None:
        tab = _make_tab(self.root)
        try:
            clip = str(self._write_fake("nueva.mp4"))
            item = {"path": clip, "title": "Nueva", "kind": "movie"}
            with mock.patch("ui.ocio_player_bridge.has_multimedia", return_value=False):
                tab._open_media_file = mock.Mock(return_value=True)  # type: ignore[method-assign]
                tab._play_item(dict(item))
            (record,) = tab._media_manager.get_history()
            self.assertEqual(record["path"], clip)
            self.assertEqual(record["progress_ms"], 0)
        finally:
            _teardown_tab(tab)


class FinishedVideoTests(_IsolatedEnv):
    """Case 7 (R4): finished video keeps 'vista' and restarts correctly."""

    def test_finished_shows_vista_and_resume_is_none(self) -> None:
        tab = _make_tab(self.root)
        try:
            clip = str(self._write_fake("peli.mp4"))
            self._seed(tab, clip, 96000, 100000)
            (record,) = tab._media_manager.get_history()
            state = movie_progress(
                record["progress_ms"], record["duration_ms"], record["watched_at"]
            )
            self.assertEqual(state["state"], "vista")
            item = {"path": clip, "title": "Peli", "kind": "movie"}
            self.assertIsNone(tab._resume_position_ms(item))
        finally:
            _teardown_tab(tab)

    def test_end_of_media_clamps_to_duration(self) -> None:
        if not has_multimedia():
            self.skipTest("Qt Multimedia unavailable")
        from PySide6.QtMultimedia import QMediaPlayer as _P

        widget = PlayerWidget()
        saves: list[dict] = []
        widget.save_progress.connect(saves.append)
        try:
            clip = str(self._write_fake("peli.mp4"))
            widget._item = {"path": clip, "title": "Peli", "kind": "movie"}
            widget._duration_ms = 100000
            widget._position_ms = 93000  # última señal algo corta
            widget._on_media_status(_P.MediaStatus.EndOfMedia)
            self.assertTrue(saves)
            self.assertEqual(saves[-1]["progress_ms"], 100000)
            state = movie_progress(100000, 100000, "x")
            self.assertEqual(state["state"], "vista")
        finally:
            _teardown_player_widget(widget)


class FullscreenSafetyTests(_IsolatedEnv):
    """Case 8: fullscreen does not alter progress."""

    def test_fullscreen_cycle_keeps_position(self) -> None:
        widget = PlayerWidget()
        saves: list[dict] = []
        widget.save_progress.connect(saves.append)
        try:
            clip = str(self._write_fake("peli.mp4"))
            widget._item = {"path": clip, "title": "Peli", "kind": "movie"}
            widget._position_ms = 90000
            widget._duration_ms = 300000
            widget.toggle_fullscreen()
            _app().processEvents()
            widget.exit_fullscreen()
            _app().processEvents()
            self.assertEqual(widget._position_ms, 90000)
            for payload in saves:
                self.assertNotEqual(
                    (payload["progress_ms"], payload.get("duration_ms")), (0, None)
                )
        finally:
            _teardown_player_widget(widget)


class ShutdownSaveTests(_IsolatedEnv):
    """Case 9: app close saves the last valid position."""

    def test_cleanup_saves_last_position(self) -> None:
        tab = _make_tab(self.root)
        try:
            clip = str(self._write_fake("peli.mp4"))
            widget = tab._player_widget
            widget._item = {"path": clip, "title": "Peli", "kind": "movie"}
            widget._position_ms = 7777
            widget._duration_ms = 300000
            tab.cleanup()
            _app().processEvents()
            (record,) = tab._media_manager.get_history()
            self.assertEqual(record["progress_ms"], 7777)
            self.assertEqual(record["duration_ms"], 300000)
        finally:
            _teardown_tab(tab)


class HistoryDeleteTests(_IsolatedEnv):
    """Case 10: deliberate wipes keep working."""

    def test_delete_entry_and_clear_history(self) -> None:
        manager = MediaManager(history_path=self.root / "media_history.json")
        manager.mark_watched(
            path="/tmp/a.mp4", title="A", kind="movie",
            progress_ms=1000, duration_ms=3000,
        )
        manager.mark_watched(
            path="/tmp/b.mp4", title="B", kind="movie",
            progress_ms=2000, duration_ms=3000,
        )
        self.assertTrue(manager.delete_history_entry("/tmp/a.mp4"))
        remaining = manager.get_history()
        self.assertEqual([r["path"] for r in remaining], ["/tmp/b.mp4"])
        # La guarda R2 no debe impedir el borrado deliberado.
        self.assertFalse(manager.delete_history_entry("/tmp/no-existe.mp4"))
        self.assertEqual(manager.clear_history(), 1)
        self.assertEqual(manager.get_history(), [])


if __name__ == "__main__":
    unittest.main()
