"""Tests for the integrated Ocio player (Fase 14).

- ``test_player_progress.py`` covers the Qt-free helpers.
- This module covers :class:`ui.player_widget.PlayerWidget` and its
  integration in :class:`ui.ocio_tab.OcioTab` (stacked view, throttled
  history saves, manual next-episode, fallback without Qt Multimedia).

Real-backend tests use ONLY fictitious clips generated locally in
``/tmp/devhub-player-test/`` (ffmpeg, a few seconds each) and temporary
history files. They are skipped gracefully when the clips or Qt
Multimedia are unavailable. No personal library, vault or config is used.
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

from PySide6.QtCore import QEventLoop, QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication, QStackedWidget, QWidget  # noqa: E402

from core.history_progress import movie_progress  # noqa: E402
from core.media_manager import MediaManager  # noqa: E402
from ui import ocio_tab as ocio_mod  # noqa: E402
from ui import player_widget as pw  # noqa: E402
from ui.player_widget import PlayerWidget  # noqa: E402

CLIP_DIR = Path("/tmp/devhub-player-test")
FORMATS = ["clip_mp4.mp4", "clip_mkv.mkv", "clip_webm.webm", "clip_avi.avi"]


def _app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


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
        from unittest.mock import Mock as _Mock

        is_mock_player = isinstance(getattr(widget, "_player", None), _Mock)
    except Exception:
        is_mock_player = False
    if is_mock_player:
        try:
            widget._player = None
        except Exception:
            pass
    else:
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
    """Limpieza determinista de _make_player_tab: player, stack y tab."""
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
    # tab se creó vía __new__ sin __init__: deleteLater no existe para
    # él (RuntimeError); basta romper referencias para que el GC lo recoja.
    try:
        tab.deleteLater()
    except Exception:
        pass
    _wait_deleted(app, tab)


def _clips_available() -> bool:
    return pw.has_multimedia() and all((CLIP_DIR / name).is_file() for name in FORMATS)


def _wait_for(predicate, timeout_ms: int = 6000) -> bool:
    """Run a nested event loop until ``predicate()`` or timeout."""
    _app()
    loop = QEventLoop()
    done: dict[str, bool] = {}
    timer = QTimer()
    timer.setInterval(100)

    def _check() -> None:
        try:
            if predicate():
                done["ok"] = True
                loop.quit()
        except Exception:
            pass

    timer.timeout.connect(_check)
    timer.start()
    QTimer.singleShot(timeout_ms, loop.quit)
    _check()
    loop.exec()
    timer.stop()
    return done.get("ok", False)


def _make_player_tab(tmp: Path) -> ocio_mod.OcioTab:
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


class RealBackendFormatTests(unittest.TestCase):
    """REAL: each fictitious container reports a real duration."""

    def setUp(self) -> None:
        _app()
        if not _clips_available():
            self.skipTest("Qt Multimedia or /tmp/devhub-player-test clips unavailable")

    def tearDown(self) -> None:
        _app().processEvents()

    def test_each_format_reports_duration(self) -> None:
        for name in FORMATS:
            with self.subTest(fmt=name):
                widget = PlayerWidget()
                saves: list[dict] = []
                widget.save_progress.connect(saves.append)
                item = {"path": str(CLIP_DIR / name), "title": "Clip", "kind": "movie"}
                try:
                    self.assertTrue(widget.open_item(item))
                    ok = _wait_for(lambda: widget._duration_ms > 0)
                    self.assertTrue(ok, f"{name}: no duration reported")
                    self.assertGreater(widget._duration_ms, 1000)
                    payload = widget.stop_and_save()
                    self.assertIsNotNone(payload)
                    assert payload is not None
                    self.assertGreater(payload["duration_ms"] or 0, 1000)
                    self.assertTrue(saves, "opening must emit an initial save")
                finally:
                    _teardown_player_widget(widget)

    def test_pause_resume_seek_volume(self) -> None:
        widget = PlayerWidget()
        try:
            self.assertTrue(
                widget.open_item(
                    {"path": str(CLIP_DIR / "clip_mp4.mp4"), "title": "Clip", "kind": "movie"}
                )
            )
            self.assertTrue(_wait_for(lambda: widget._duration_ms > 0))
            saves: list[dict] = []
            widget.save_progress.connect(saves.append)
            widget.toggle_play()  # pausa
            _app().processEvents()
            widget.toggle_play()  # reanudar
            _app().processEvents()
            widget._on_slider_moved(1000)
            self.assertTrue(saves, "seek must force a save")
            widget.volume_slider.setValue(30)
            widget.toggle_mute()
            self.assertFalse(widget.btn_mute.icon().isNull())
            self.assertIn("(M)", widget.btn_mute.toolTip())
            widget.toggle_mute()
            self.assertFalse(widget.btn_mute.icon().isNull())
        finally:
            _teardown_player_widget(widget)

    def test_corrupt_file_reports_error(self) -> None:
        widget = PlayerWidget()
        errors: list[str] = []
        loop = QEventLoop()
        widget.error_message.connect(lambda msg: (errors.append(msg), loop.quit()))
        try:
            opened = widget.open_item(
                {"path": str(CLIP_DIR / "corrupt.mp4"), "title": "Roto", "kind": "movie"}
            )
            self.assertTrue(opened, "file exists: backend error arrives async")
            QTimer.singleShot(6000, loop.quit)
            loop.exec()
            self.assertTrue(errors, "backend error must surface a message, not crash")
        finally:
            _teardown_player_widget(widget)


class SimulatedWidgetTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _write_fake(self, name: str) -> Path:
        target = self.root / name
        target.write_bytes(b"fake-video")
        return target

    def test_missing_file_returns_false_with_message(self) -> None:
        widget = PlayerWidget()
        errors: list[str] = []
        widget.error_message.connect(errors.append)
        try:
            self.assertFalse(widget.open_item({"path": "/no/existe.mp4", "title": "X"}))
            self.assertTrue(errors)
        finally:
            _teardown_player_widget(widget)

    def test_without_multimedia_open_fails_gracefully(self) -> None:
        widget = PlayerWidget()
        errors: list[str] = []
        widget.error_message.connect(errors.append)
        old_flag, old_player = pw.HAS_MULTIMEDIA, widget._player
        pw.HAS_MULTIMEDIA = False  # type: ignore[assignment]
        widget._player = None
        try:
            self.assertFalse(
                widget.open_item(
                    {"path": str(CLIP_DIR / "clip_mp4.mp4"), "title": "Clip", "kind": "movie"}
                )
            )
            self.assertTrue(errors)
        finally:
            pw.HAS_MULTIMEDIA = old_flag  # type: ignore[assignment]
            widget._player = old_player
            _teardown_player_widget(widget)

    def test_forced_save_bypasses_throttle(self) -> None:
        widget = PlayerWidget()
        saves: list[dict] = []
        widget.save_progress.connect(saves.append)
        try:
            # H3: los saves requieren un archivo existente (sin registros
            # espurios); se usa un fichero ficticio temporal.
            real = self._write_fake("x.mp4")
            widget._item = {"path": str(real), "title": "X", "kind": "movie"}
            widget._position_ms = 1234
            widget._emit_save(force=True)
            widget._emit_save(force=False)  # throttled: suppressed
            self.assertEqual(len(saves), 1)
            widget._emit_save(force=True)
            self.assertEqual(len(saves), 2)
            self.assertEqual(saves[0]["progress_ms"], 1234)
        finally:
            _teardown_player_widget(widget)

    def test_end_of_media_shows_manual_next(self) -> None:
        """Caso autoplay OFF: tarjeta manual, sin cuenta atrás."""
        if not pw.has_multimedia():
            self.skipTest("Qt Multimedia unavailable")
        from PySide6.QtMultimedia import QMediaPlayer as _P

        widget = PlayerWidget()
        widget.set_autoplay_enabled(False)
        nxt: list[dict] = []
        widget.next_requested.connect(nxt.append)
        try:
            widget._item = {"path": "/tmp/a.mp4", "title": "E01", "kind": "series"}
            widget._next_item = {"path": "/tmp/b.mp4", "title": "E02", "kind": "series"}
            widget.show()  # offscreen: necesario para que isVisible() evalúe
            _app().processEvents()
            widget._on_media_status(_P.MediaStatus.EndOfMedia)
            self.assertTrue(widget.btn_next.isVisible())
            self.assertFalse(widget._next_card.is_counting())
            widget.btn_next.click()
            self.assertEqual(len(nxt), 1)
            self.assertEqual(nxt[0]["path"], "/tmp/b.mp4")
        finally:
            _teardown_player_widget(widget)

    def test_end_of_media_autoplay_counts_down_and_fires(self) -> None:
        """Equivalente con autoplay ON: cuenta de 8 s y un solo disparo."""
        if not pw.has_multimedia():
            self.skipTest("Qt Multimedia unavailable")
        from PySide6.QtMultimedia import QMediaPlayer as _P

        from ui.next_episode_card import COUNTDOWN_SECONDS

        widget = PlayerWidget()
        widget.set_autoplay_enabled(True)
        nxt: list[dict] = []
        widget.next_requested.connect(nxt.append)
        try:
            widget._item = {"path": "/tmp/a.mp4", "title": "E01", "kind": "series"}
            widget._next_item = {"path": "/tmp/b.mp4", "title": "E02", "kind": "series"}
            widget.show()
            _app().processEvents()
            widget._on_media_status(_P.MediaStatus.EndOfMedia)
            self.assertTrue(widget._next_card.is_counting())
            for _ in range(COUNTDOWN_SECONDS):
                widget._next_card._on_tick()
            self.assertEqual(len(nxt), 1)
            self.assertEqual(nxt[0]["path"], "/tmp/b.mp4")
        finally:
            _teardown_player_widget(widget)


class OcioPlayerIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_player_save_persists_real_progress(self) -> None:
        tab = _make_player_tab(self.root)
        try:
            tab._on_player_save(
                {
                    "path": "/tmp/peli.mp4",
                    "title": "Peli",
                    "kind": "movie",
                    "progress_ms": 30000,
                    "duration_ms": 100000,
                    "year": 1999,
                    "subtitle": None,
                }
            )
            records = tab._media_manager.get_history()
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0]["progress_ms"], 30000)
            self.assertEqual(records[0]["duration_ms"], 100000)
            self.assertEqual(movie_progress(30000, 100000, "x")["state"], "en_progreso")
        finally:
            _teardown_tab(tab)

    def test_resume_position_and_finished_restart(self) -> None:
        tab = _make_player_tab(self.root)
        try:
            item = {"path": "/tmp/peli.mp4", "title": "Peli", "kind": "movie"}
            self.assertIsNone(tab._resume_position_ms(item))
            tab._on_player_save(
                {"path": "/tmp/peli.mp4", "title": "Peli", "kind": "movie",
                 "progress_ms": 30000, "duration_ms": 100000,
                 "year": None, "subtitle": None}
            )
            self.assertEqual(tab._resume_position_ms(item), 30000)
            tab._on_player_save(
                {"path": "/tmp/peli.mp4", "title": "Peli", "kind": "movie",
                 "progress_ms": 96000, "duration_ms": 100000,
                 "year": None, "subtitle": None}
            )
            self.assertIsNone(tab._resume_position_ms(item))
        finally:
            _teardown_tab(tab)

    def test_next_for_player_finds_e02(self) -> None:
        tab = _make_player_tab(self.root)
        try:
            e01 = str(self.root / "Show.S01E01.mp4")
            e02 = str(self.root / "Show.S01E02.mp4")
            Path(e01).write_bytes(b"fake")
            Path(e02).write_bytes(b"fake")
            tab._series_episodes = [
                {"path": e01, "kind": "series", "title": "Show", "show_key": "show",
                 "season": 1, "episode": 1},
                {"path": e02, "kind": "series", "title": "Show", "show_key": "show",
                 "season": 1, "episode": 2},
            ]
            ocio_mod.OcioTab._rebuild_history_library_index(tab)
            nxt = tab._next_for_player(
                {"path": e01, "title": "Show", "kind": "series", "episode_label": "S01E01"}
            )
            self.assertIsNotNone(nxt)
            assert nxt is not None
            self.assertEqual(nxt["path"], e02)
            # Películas nunca tienen siguiente.
            self.assertIsNone(
                tab._next_for_player({"path": e01, "title": "X", "kind": "movie"})
            )
        finally:
            _teardown_tab(tab)

    def test_on_player_next_plays_explicitly(self) -> None:
        tab = _make_player_tab(self.root)
        try:
            with mock.patch.object(ocio_mod.OcioTab, "_play_item") as play:
                tab._on_player_next({"path": "/tmp/e02.mp4", "kind": "series"})
                play.assert_called_once()
                self.assertEqual(play.call_args[0][0]["path"], "/tmp/e02.mp4")
        finally:
            _teardown_tab(tab)

    def test_fallback_without_multimedia_keeps_external(self) -> None:
        tab = _make_player_tab(self.root)
        video = self.root / "peli.mp4"
        video.write_bytes(b"fake")
        try:
            with mock.patch.object(ocio_mod, "has_multimedia", return_value=False):
                opened: list[str] = []
                tab._open_media_file = lambda p: opened.append(p) or True  # type: ignore[method-assign]
                tab._load_history = mock.Mock()  # type: ignore[method-assign]
                tab._play_item({"path": str(video), "title": "Peli", "kind": "movie"})
                self.assertEqual(opened, [str(video)])
                records = tab._media_manager.get_history()
                self.assertEqual(len(records), 1)
                self.assertEqual(records[0]["progress_ms"], 0)
        finally:
            _teardown_tab(tab)

    def test_record_false_never_touches_player_or_history(self) -> None:
        tab = _make_player_tab(self.root)
        orig_player = tab._player_widget
        video = self.root / "otro.mp4"
        video.write_bytes(b"fake")
        try:
            with mock.patch.object(ocio_mod, "has_multimedia", return_value=True):
                tab._player_widget = mock.Mock()
                opened: list[str] = []
                tab._open_media_file = lambda p: opened.append(p) or True  # type: ignore[method-assign]
                tab._load_history = mock.Mock()  # type: ignore[method-assign]
                tab._play_item(
                    {"path": str(video), "title": "Otro", "kind": "movie"},
                    record_watched=False,
                )
                self.assertEqual(opened, [str(video)])
                tab._player_widget.open_item.assert_not_called()
                self.assertEqual(tab._media_manager.get_history(), [])
        finally:
            try:
                tab._player_widget = orig_player
            except Exception:
                pass
            _teardown_tab(tab)

    def test_integrated_path_used_when_available(self) -> None:
        tab = _make_player_tab(self.root)
        orig_player = tab._player_widget
        orig_stack = tab.view_stack
        video = self.root / "peli.mp4"
        video.write_bytes(b"fake")
        try:
            with mock.patch.object(ocio_mod, "has_multimedia", return_value=True):
                player = mock.Mock()
                player.open_item.return_value = True
                tab._player_widget = player
                tab.view_stack = mock.Mock()
                opened: list[str] = []
                tab._open_media_file = lambda p: opened.append(p) or True  # type: ignore[method-assign]
                tab._play_item({"path": str(video), "title": "Peli", "kind": "movie"})
                player.open_item.assert_called_once()
                self.assertEqual(opened, [])
        finally:
            try:
                tab._player_widget = orig_player
            except Exception:
                pass
            try:
                tab.view_stack = orig_stack
            except Exception:
                pass
            _teardown_tab(tab)

    def test_hide_player_stops_and_returns(self) -> None:
        tab = _make_player_tab(self.root)
        orig_player = tab._player_widget
        try:
            player = mock.Mock()
            tab._player_widget = player
            tab._load_history = mock.Mock()  # type: ignore[method-assign]
            tab.view_stack.setCurrentWidget(tab.player_page)
            tab._hide_player()
            player.stop_and_save.assert_called_once()
            self.assertIs(tab.view_stack.currentWidget(), tab.library_page)
            tab._load_history.assert_called()
        finally:
            try:
                tab._player_widget = orig_player
            except Exception:
                pass
            _teardown_tab(tab)

    def test_cleanup_shuts_down_player(self) -> None:
        tab = _make_player_tab(self.root)
        orig_player = tab._player_widget
        tab._scan_thread = None
        tab._poster_thread = None
        player = mock.Mock()
        tab._player_widget = player
        try:
            tab.cleanup()
            player.shutdown.assert_called_once()
        finally:
            try:
                tab._player_widget = orig_player
            except Exception:
                pass
            _teardown_tab(tab)


class H1OpenPreservesProgressTests(unittest.TestCase):
    """H1 REAL: abrir con progreso previo no lo sobrescribe (backend real)."""

    def setUp(self) -> None:
        _app()
        if not _clips_available():
            self.skipTest("Qt Multimedia or /tmp/devhub-player-test clips unavailable")

    def tearDown(self) -> None:
        _app().processEvents()

    def test_initial_save_uses_resume_and_known_duration(self) -> None:
        widget = PlayerWidget()
        saves: list[dict] = []
        widget.save_progress.connect(saves.append)
        try:
            item = {"path": str(CLIP_DIR / "clip_mp4.mp4"), "title": "Clip", "kind": "movie"}
            # known=9999 difiere de la duración real (3000): permite ver
            # que el save inicial conserva lo previo y el backend manda luego.
            self.assertTrue(widget.open_item(item, resume_ms=2000, known_duration_ms=9999))
            self.assertTrue(saves, "el save inicial debe emitirse al abrir")
            self.assertEqual(saves[0]["progress_ms"], 2000)
            self.assertEqual(saves[0]["duration_ms"], 9999)
            self.assertTrue(_wait_for(lambda: widget._duration_ms > 0))
            # La restauración es sincronizada: el seek se confirma con eco
            # y solo entonces se reproduce y se guarda. Ningún save
            # posterior a la restauración puede llevar un transitorio.
            self.assertTrue(
                _wait_for(lambda: not widget._seeking_resume, timeout_ms=25000),
                "el seek de reanudación debe confirmarse",
            )
            real_saves = [s for s in saves if s["duration_ms"] == widget._duration_ms]
            self.assertTrue(real_saves, "el backend debe imponer su duración real")
            for payload in real_saves:
                self.assertLessEqual(
                    abs(payload["progress_ms"] - 2000), 1000,
                    "el save post-restauración debe llevar el resume, nunca un transitorio",
                )
            self.assertLessEqual(abs(widget._position_ms - 2000), 1000)
            self.assertTrue(widget._seek_issued, "el seek debe haberse enviado una vez")
            for payload in saves:
                self.assertNotEqual(
                    (payload["progress_ms"], payload["duration_ms"]), (0, None),
                    "ningún save debe degradar a apertura vacía",
                )
        finally:
            _teardown_player_widget(widget)

    def test_open_without_resume_starts_zero_but_keeps_format(self) -> None:
        widget = PlayerWidget()
        saves: list[dict] = []
        widget.save_progress.connect(saves.append)
        try:
            item = {"path": str(CLIP_DIR / "clip_mp4.mp4"), "title": "Clip", "kind": "movie"}
            self.assertTrue(widget.open_item(item))
            self.assertTrue(saves)
            self.assertEqual(saves[0]["progress_ms"], 0)
            self.assertIn("path", saves[0])
            self.assertIn("duration_ms", saves[0])
        finally:
            _teardown_player_widget(widget)


class H2NoZeroOverwriteTests(unittest.TestCase):
    """H2 REAL con señales Qt: detener/volver/cerrar no persisten cero."""

    def setUp(self) -> None:
        _app()
        if not _clips_available():
            self.skipTest("Qt Multimedia or /tmp/devhub-player-test clips unavailable")
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()
        _app().processEvents()

    def _open_clip(self, widget: PlayerWidget) -> None:
        item = {"path": str(CLIP_DIR / "clip_mp4.mp4"), "title": "Clip", "kind": "movie"}
        self.assertTrue(widget.open_item(item))
        self.assertTrue(_wait_for(lambda: widget._position_ms >= 800, timeout_ms=25000))

    def test_stop_keeps_valid_position_with_real_signals(self) -> None:
        widget = PlayerWidget()
        saves: list[dict] = []
        stopped: list[dict] = []
        widget.save_progress.connect(saves.append)
        widget.stopped.connect(stopped.append)
        try:
            self._open_clip(widget)
            saves.clear()
            widget.stop()  # Detener expreso con señales reales del backend
            loop = QEventLoop()
            QTimer.singleShot(1500, loop.quit)
            loop.exec()
            _app().processEvents()
            self.assertTrue(saves, "stop() debe guardar la posición válida")
            for payload in saves:
                self.assertGreater(
                    payload["progress_ms"], 0, "ningún save posterior a stop() puede ser cero"
                )
            self.assertEqual(len(stopped), 1, "stop() expreso emite stopped una vez")
        finally:
            _teardown_player_widget(widget)

    def test_pause_does_not_zero_and_resume_continues(self) -> None:
        widget = PlayerWidget()
        saves: list[dict] = []
        widget.save_progress.connect(saves.append)
        try:
            self._open_clip(widget)
            saves.clear()
            widget.toggle_play()  # pausa -> guarda posición válida
            _app().processEvents()
            self.assertTrue(saves)
            self.assertGreater(saves[-1]["progress_ms"], 0)
            widget.toggle_play()  # reanudar
            _app().processEvents()
            for payload in saves:
                self.assertGreaterEqual(payload["progress_ms"], 0)
            self.assertNotIn(0, [s["progress_ms"] for s in saves])
        finally:
            _teardown_player_widget(widget)


class H6StopRestartsVolverKeepsTests(unittest.TestCase):
    """H6 REAL (integración): Detener=reiniciar, Volver/Cerrar=conservar."""

    def setUp(self) -> None:
        _app()
        if not _clips_available():
            self.skipTest("Qt Multimedia or /tmp/devhub-player-test clips unavailable")
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()
        _app().processEvents()

    def _seed(self, tab: ocio_mod.OcioTab, path: str) -> None:
        tab._history_ui_last_ms = None
        tab._on_player_save(
            {"path": path, "title": "Clip", "kind": "movie",
             "progress_ms": 1000, "duration_ms": 3000, "year": None, "subtitle": None}
        )

    def test_stop_marks_restart_next_starts_zero(self) -> None:
        tab = _make_player_tab(self.root)
        clip = str(CLIP_DIR / "clip_mp4.mp4")
        try:
            self._seed(tab, clip)
            item = {"path": clip, "title": "Clip", "kind": "movie"}
            self.assertEqual(tab._resume_position_ms(item), 1000)
            tab._play_item(dict(item))  # abre el reproductor real
            widget = tab._player_widget
            self.assertTrue(_wait_for(lambda: widget._duration_ms > 0))
            widget.stop()  # Detener expreso real
            loop = QEventLoop()
            QTimer.singleShot(800, loop.quit)
            loop.exec()
            _app().processEvents()
            self.assertIn(clip, tab._restart_paths)
            self.assertIsNone(tab._resume_position_ms(item))
            records = tab._media_manager.get_history()
            self.assertTrue(records, "Detener guarda el progreso anterior")
        finally:
            _teardown_tab(tab)

    def test_volver_preserves_position(self) -> None:
        tab = _make_player_tab(self.root)
        clip = str(CLIP_DIR / "clip_mp4.mp4")
        try:
            self._seed(tab, clip)
            item = {"path": clip, "title": "Clip", "kind": "movie"}
            tab._play_item(dict(item))
            widget = tab._player_widget
            self.assertTrue(_wait_for(lambda: widget._duration_ms > 0))
            widget._position_ms = 1500
            saves_before = tab._load_history.call_count
            tab._hide_player()  # Volver: conserva para reanudar
            loop = QEventLoop()
            QTimer.singleShot(1200, loop.quit)
            loop.exec()
            _app().processEvents()
            records = tab._media_manager.get_history()
            self.assertTrue(records)
            self.assertEqual(records[0]["progress_ms"], 1500)
            self.assertNotIn(clip, tab._restart_paths)
            self.assertEqual(tab._resume_position_ms(item), 1500)
            self.assertGreater(tab._load_history.call_count, saves_before)
        finally:
            _teardown_tab(tab)

    def test_close_preserves_position(self) -> None:
        tab = _make_player_tab(self.root)
        tab._scan_thread = None
        tab._poster_thread = None
        clip = str(CLIP_DIR / "clip_mp4.mp4")
        try:
            self._seed(tab, clip)
            item = {"path": clip, "title": "Clip", "kind": "movie"}
            tab._play_item(dict(item))
            widget = tab._player_widget
            self.assertTrue(_wait_for(lambda: widget._duration_ms > 0))
            widget._position_ms = 1500
            tab.cleanup()  # Cerrar DevHub: conserva para reanudar
            loop = QEventLoop()
            QTimer.singleShot(1200, loop.quit)
            loop.exec()
            _app().processEvents()
            records = tab._media_manager.get_history()
            self.assertTrue(records)
            self.assertEqual(records[0]["progress_ms"], 1500)
        finally:
            _teardown_tab(tab)


class H3NoFallbackAfterHandledErrorTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_missing_file_single_dialog_no_record_no_external(self) -> None:
        tab = _make_player_tab(self.root)
        try:
            opened: list[str] = []
            tab._open_media_file = lambda p: opened.append(p) or True  # type: ignore[method-assign]
            with mock.patch.object(ocio_mod.QMessageBox, "information") as info:
                tab._play_item({"path": "/no/existe.mp4", "title": "X", "kind": "movie"})
            info.assert_called_once()
            self.assertEqual(opened, [])
            self.assertEqual(tab._media_manager.get_history(), [])
        finally:
            _teardown_tab(tab)

    def test_handled_open_failure_never_opens_externally(self) -> None:
        tab = _make_player_tab(self.root)
        orig_player = tab._player_widget
        video = self.root / "peli.mp4"
        video.write_bytes(b"fake")
        try:
            with mock.patch.object(ocio_mod, "has_multimedia", return_value=True):
                player = mock.Mock()
                player.open_item.return_value = False  # fallo gestionado por el player
                player._item = None
                tab._player_widget = player
                opened: list[str] = []
                tab._open_media_file = lambda p: opened.append(p) or True  # type: ignore[method-assign]
                tab._play_item({"path": str(video), "title": "Peli", "kind": "movie"})
                self.assertEqual(opened, [], "sin fallback externo tras fallo gestionado")
                self.assertEqual(tab._media_manager.get_history(), [])
        finally:
            try:
                tab._player_widget = orig_player
            except Exception:
                pass
            _teardown_tab(tab)

    def test_save_skips_missing_file(self) -> None:
        widget = PlayerWidget()
        saves: list[dict] = []
        widget.save_progress.connect(saves.append)
        try:
            widget._item = {"path": "/ya/no/existe.mp4", "title": "X", "kind": "movie"}
            widget._position_ms = 5000
            widget._emit_save(force=True)
            self.assertEqual(saves, [])
        finally:
            _teardown_player_widget(widget)


class H4RapidSwitchTests(unittest.TestCase):
    """H4 REAL: cambiar de contenido guarda el anterior sin pérdidas."""

    def setUp(self) -> None:
        _app()
        if not _clips_available():
            self.skipTest("Qt Multimedia or /tmp/devhub-player-test clips unavailable")
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()
        _app().processEvents()

    def test_switch_saves_previous_without_loss(self) -> None:
        tab = _make_player_tab(self.root)
        clip_a = str(CLIP_DIR / "clip_mp4.mp4")
        clip_b = str(CLIP_DIR / "clip_mkv.mkv")
        try:
            tab._history_ui_last_ms = None
            tab._on_player_save(
                {"path": clip_a, "title": "A", "kind": "movie",
                 "progress_ms": 1000, "duration_ms": 3000, "year": None, "subtitle": None}
            )
            tab._play_item({"path": clip_a, "title": "A", "kind": "movie"})
            widget = tab._player_widget
            self.assertTrue(_wait_for(lambda: widget._duration_ms > 0))
            widget._position_ms = 1500
            tab._play_item({"path": clip_b, "title": "B", "kind": "movie"})
            loop = QEventLoop()
            QTimer.singleShot(1500, loop.quit)
            loop.exec()
            _app().processEvents()
            by_path = {r["path"]: r for r in tab._media_manager.get_history()}
            self.assertIn(clip_a, by_path)
            self.assertEqual(by_path[clip_a]["progress_ms"], 1500)
            self.assertEqual(tab._player_item["path"], clip_b)
            self.assertIs(tab.view_stack.currentWidget(), tab.player_page)
        finally:
            _teardown_tab(tab)


class H5UiThrottleTests(unittest.TestCase):
    """H5: el guardado persiste siempre; la vista se reconstruye con límite."""

    def setUp(self) -> None:
        _app()
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_periodic_save_skips_ui_refresh(self) -> None:
        tab = _make_player_tab(self.root)
        try:
            payload = {"path": "/tmp/peli.mp4", "title": "Peli", "kind": "movie",
                       "progress_ms": 1000, "duration_ms": 3000,
                       "year": None, "subtitle": None}
            tab._on_player_save(dict(payload))
            self.assertEqual(tab._load_history.call_count, 1)
            tab._on_player_save(dict(payload))  # guardado periódico: sin rebuild
            self.assertEqual(tab._load_history.call_count, 1)
            records = tab._media_manager.get_history()
            self.assertEqual(records[0]["progress_ms"], 1000)
            tab._hide_player()  # volver sí refresca
            self.assertEqual(tab._load_history.call_count, 2)
        finally:
            _teardown_tab(tab)


class H612ManualNextTests(unittest.TestCase):
    """H6/§12 REAL en señal, simulado en backend: siguiente manual, sin autoplay."""

    def setUp(self) -> None:
        _app()
        if not pw.has_multimedia():
            self.skipTest("Qt Multimedia unavailable")

    def test_end_of_media_does_not_autoplay(self) -> None:
        """Caso autoplay OFF: siguiente manual, sin cuenta ni apertura."""
        from PySide6.QtMultimedia import QMediaPlayer as _P

        widget = PlayerWidget()
        widget.set_autoplay_enabled(False)
        nxt: list[dict] = []
        widget.next_requested.connect(nxt.append)
        try:
            widget._item = {"path": "/tmp/a.mp4", "title": "E01", "kind": "series"}
            widget._next_item = {"path": "/tmp/b.mp4", "title": "E02", "kind": "series"}
            opened_calls: list[dict] = []
            orig_open = widget.open_item
            widget.open_item = lambda *a, **k: opened_calls.append({}) or False  # type: ignore[method-assign]
            try:
                widget._on_media_status(_P.MediaStatus.EndOfMedia)
            finally:
                widget.open_item = orig_open  # type: ignore[method-assign]
            self.assertEqual(nxt, [], "sin click no hay siguiente")
            self.assertEqual(opened_calls, [], "sin autoplay: no se abre nada solo")
            self.assertFalse(widget._next_card.is_counting())
        finally:
            _teardown_player_widget(widget)

    def test_end_of_media_autoplay_fires_next_requested(self) -> None:
        """Equivalente con autoplay ON: la cuenta dispara next_requested."""
        from PySide6.QtMultimedia import QMediaPlayer as _P

        from ui.next_episode_card import COUNTDOWN_SECONDS

        widget = PlayerWidget()
        widget.set_autoplay_enabled(True)
        nxt: list[dict] = []
        widget.next_requested.connect(nxt.append)
        try:
            widget._item = {"path": "/tmp/a.mp4", "title": "E01", "kind": "series"}
            widget._next_item = {"path": "/tmp/b.mp4", "title": "E02", "kind": "series"}
            widget._on_media_status(_P.MediaStatus.EndOfMedia)
            self.assertTrue(widget._next_card.is_counting())
            for _ in range(COUNTDOWN_SECONDS):
                widget._next_card._on_tick()
            self.assertEqual(len(nxt), 1)
            self.assertEqual(nxt[0]["path"], "/tmp/b.mp4")
        finally:
            _teardown_player_widget(widget)


if __name__ == "__main__":
    unittest.main()
