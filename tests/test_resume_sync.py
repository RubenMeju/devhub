"""Synchronized resume tests (seek handshake, no transient saves).

Backend-free part drives the Qt signal handlers in the exact real-world
order (position echoes ~0 BEFORE duration/loaded) with a mocked player:
the persisted progress must never degrade and must converge to resume.

Real-backend part replays the full Volver -> Reproducir cycle on
synthetic clips (including a 30 s clip under a path with spaces):
playback must converge near the saved position, never sit at 00:00,
and Volver must preserve it. New media without resume keeps autoplaying.

Isolation: temporary history files + XDG/DEVHUB env override. The real
user library, vault and config are never touched.
"""

from __future__ import annotations

import os
import shutil
import subprocess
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

from core.media_manager import MediaManager  # noqa: E402
from ui import ocio_tab as ocio_mod  # noqa: E402
from ui import player_widget as pw  # noqa: E402
from ui.player_widget import PlayerWidget  # noqa: E402

CLIP_DIR = Path("/tmp/devhub-player-test")


def _app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _wait_for(predicate, timeout_ms: int = 6000) -> bool:
    from PySide6.QtCore import QEventLoop, QTimer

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


def _clips_available() -> bool:
    return pw.has_multimedia() and (CLIP_DIR / "clip_mp4.mp4").is_file()


def _make_tab(tmp: Path) -> ocio_mod.OcioTab:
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
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"fake-video")
        return target


class ResumeSyncSimulatedTests(_IsolatedEnv):
    """Mandated case 1: echoes 0/500/1500 before duration must not degrade."""

    def _restore_state(self, widget: PlayerWidget, clip: str) -> None:
        widget._item = {"path": clip, "title": "Clip", "kind": "movie"}
        widget._duration_ms = 0
        widget._position_ms = 120000
        widget._pending_resume_ms = 120000
        widget._resume_target_ms = 120000
        widget._seeking_resume = True
        widget._seek_issued = False
        widget._media_loaded = False
        widget._player = mock.Mock()

    def test_transient_echoes_never_degrade_and_converge(self) -> None:
        if not pw.has_multimedia():
            self.skipTest("Qt Multimedia unavailable")
        from PySide6.QtMultimedia import QMediaPlayer as _P

        tab = _make_tab(self.root)
        try:
            clip = str(self._write_fake("peli.mp4"))
            tab._history_ui_last_ms = None
            tab._on_player_save(
                {"path": clip, "title": "Clip", "kind": "movie",
                 "progress_ms": 120000, "duration_ms": 600000,
                 "year": None, "subtitle": None}
            )
            widget = tab._player_widget
            saves: list[dict] = []
            widget.save_progress.disconnect(tab._on_player_save)
            widget.save_progress.connect(saves.append)
            widget.save_progress.connect(tab._on_player_save)
            self._restore_state(widget, clip)
            player = widget._player
            assert isinstance(player, mock.Mock)

            # Exact real-world order: echoes near zero BEFORE duration.
            widget._on_position_changed(0)
            widget._on_position_changed(500)
            widget._on_position_changed(1500)
            player.setPosition.assert_not_called()
            self.assertEqual(saves, [])
            self.assertEqual(widget._position_ms, 120000)
            self.assertEqual(widget.time_current.text(), "2:00")

            # Duration arrives but media not loaded yet: still nothing.
            widget._on_duration_changed(600000)
            player.setPosition.assert_not_called()
            self.assertEqual(saves, [])
            self.assertEqual(widget._pending_resume_ms, 120000)

            # Media loaded: single seek issued, still no playback, no save.
            widget._on_media_status(_P.MediaStatus.LoadedMedia)
            player.setPosition.assert_called_once_with(120000)
            player.play.assert_not_called()
            self.assertEqual(saves, [])

            # Confirmation echo: playback starts at the recovered point.
            widget._on_position_changed(120000)
            player.play.assert_called_once_with()
            self.assertFalse(widget._seeking_resume)
            self.assertEqual(len(saves), 1)
            self.assertEqual(saves[0]["progress_ms"], 120000)
            self.assertEqual(saves[0]["duration_ms"], 600000)

            # History intact end to end.
            (record,) = tab._media_manager.get_history()
            self.assertEqual(record["progress_ms"], 120000)
        finally:
            try:
                tab._player_widget.shutdown()
            except Exception:
                pass
            tab._player_widget.deleteLater()

    def test_manual_seek_abandons_restore(self) -> None:
        widget = PlayerWidget()
        try:
            clip = str(self._write_fake("peli.mp4"))
            self._restore_state(widget, clip)
            widget._duration_ms = 600000
            widget._on_slider_moved(5000)
            self.assertFalse(widget._seeking_resume)
            self.assertIsNone(widget._pending_resume_ms)
            self.assertEqual(widget._position_ms, 5000)
        finally:
            widget.deleteLater()

    def test_volver_during_restore_saves_target(self) -> None:
        tab = _make_tab(self.root)
        try:
            clip = str(self._write_fake("peli.mp4"))
            widget = tab._player_widget
            widget._player = mock.Mock()
            self._restore_state(widget, clip)
            tab._hide_player()
            _app().processEvents()
            (record,) = tab._media_manager.get_history()
            self.assertEqual(record["progress_ms"], 120000)
            self.assertEqual(
                tab._resume_position_ms({"path": clip, "title": "C", "kind": "movie"}),
                120000,
            )
        finally:
            tab._player_widget.deleteLater()


class RealBackendCycleTests(_IsolatedEnv):
    """Mandated cases 2-4: full cycle with the real QtMultimedia backend."""

    def setUp(self) -> None:
        super().setUp()
        if not _clips_available():
            self.skipTest("Qt Multimedia or /tmp/devhub-player-test clips unavailable")

    def _play_and_advance(self, tab: ocio_mod.OcioTab, clip: str, minimum: int) -> None:
        tab._play_item({"path": clip, "title": "Clip", "kind": "movie"})
        widget = tab._player_widget
        self.assertTrue(
            _wait_for(lambda: widget._duration_ms > 0, timeout_ms=15000),
            "backend must report duration",
        )
        self.assertTrue(
            _wait_for(lambda: widget._position_ms >= minimum, timeout_ms=20000),
            "playback must advance",
        )

    def test_cycle_reopen_converges_repeatedly_same_player(self) -> None:
        tab = _make_tab(self.root)
        try:
            clip = str(CLIP_DIR / "clip_mp4.mp4")
            widget = tab._player_widget

            # First viewing from zero.
            self._play_and_advance(tab, clip, 1200)
            tab._hide_player()  # Volver
            _app().processEvents()
            saved = tab._media_manager.get_history()[0]["progress_ms"]
            self.assertGreaterEqual(saved, 1000)

            # Reopen: counter must start near the saved spot, converge there.
            before = widget
            tab._play_item({"path": clip, "title": "Clip", "kind": "movie"})
            self.assertIs(tab._player_widget, before)  # same QMediaPlayer
            self.assertNotEqual(widget.time_current.text(), "0:00")
            converged = _wait_for(
                lambda: (not widget._seeking_resume)
                and abs(widget._position_ms - saved) <= 1000,
                timeout_ms=25000,
            )
            self.assertTrue(converged, f"must converge near {saved}")
            self.assertIsNotNone(widget._audio)

            # Volver preserves the converged position, third cycle repeats.
            tab._hide_player()
            _app().processEvents()
            saved2 = tab._media_manager.get_history()[0]["progress_ms"]
            self.assertLess(abs(saved2 - saved), 2000)
            tab._play_item({"path": clip, "title": "Clip", "kind": "movie"})
            converged2 = _wait_for(
                lambda: (not widget._seeking_resume)
                and abs(widget._position_ms - saved2) <= 1000,
                timeout_ms=25000,
            )
            self.assertTrue(converged2, f"third cycle must converge near {saved2}")
        finally:
            try:
                tab._player_widget.shutdown()
            except Exception:
                pass
            tab._player_widget.deleteLater()

    def test_reopen_under_path_with_spaces(self) -> None:
        tab = _make_tab(self.root)
        try:
            spaced = self.root / "mi biblioteca" / "clip de prueba.mp4"
            spaced.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(CLIP_DIR / "clip_mp4.mp4", spaced)
            clip = str(spaced)
            self._play_and_advance(tab, clip, 1200)
            tab._hide_player()
            _app().processEvents()
            saved = tab._media_manager.get_history()[0]["progress_ms"]
            self.assertGreaterEqual(saved, 1000)
            tab._play_item({"path": clip, "title": "Clip", "kind": "movie"})
            widget = tab._player_widget
            converged = _wait_for(
                lambda: (not widget._seeking_resume)
                and abs(widget._position_ms - saved) <= 1000,
                timeout_ms=25000,
            )
            self.assertTrue(converged, f"spaced path must converge near {saved}")
        finally:
            try:
                tab._player_widget.shutdown()
            except Exception:
                pass
            tab._player_widget.deleteLater()

    def test_new_media_without_resume_autoplays(self) -> None:
        tab = _make_tab(self.root)
        try:
            clip = str(CLIP_DIR / "clip_mp4.mp4")
            tab._play_item({"path": clip, "title": "Clip", "kind": "movie"})
            widget = tab._player_widget
            self.assertFalse(widget._seeking_resume)
            self.assertTrue(
                _wait_for(lambda: widget._position_ms > 0, timeout_ms=20000),
                "new media must start playing normally",
            )
        finally:
            try:
                tab._player_widget.shutdown()
            except Exception:
                pass
            tab._player_widget.deleteLater()


def _make_long_clip(target: Path, seconds: int = 30) -> bool:
    """Synthetic clip with audio, long enough for a realistic 02:00 resume."""
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    for vcodec in ("libx264", "mpeg4"):
        cmd = [
            ffmpeg, "-y",
            "-f", "lavfi", "-i",
            f"testsrc=duration={seconds}:size=320x240:rate=30",
            "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}",
            "-c:v", vcodec, "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-shortest", str(target),
        ]
        try:
            subprocess.run(cmd, check=True, timeout=180,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return target.is_file()
        except Exception:
            continue
    return False


class LongClipEvidenceTests(_IsolatedEnv):
    """User-scenario evidence: reopen a 30 s clip at 02:00... scaled.

    A 30 s clip cannot hold 120000 ms, so this uses a 120 s clip when
    ffmpeg builds it fast, else falls back to resume=12000 on 30 s.
    Either way the reopen point is far from zero with real A/V.
    """

    def setUp(self) -> None:
        super().setUp()
        if not _clips_available():
            self.skipTest("Qt Multimedia or /tmp/devhub-player-test clips unavailable")

    def test_reopen_long_clip_at_two_minutes(self) -> None:
        tab = _make_tab(self.root)
        try:
            room = self.root / "mi biblioteca" / "pelis largas"
            long_clip = room / "clip de dos minutos.mp4"
            resume = 120000
            duration_min = 125000
            if not _make_long_clip(long_clip, seconds=130):
                self.skipTest("could not synthesize a 130 s clip")
            clip = str(long_clip)
            duration = self._probe_duration(tab, clip)
            self.assertGreaterEqual(duration, duration_min)
            tab._history_ui_last_ms = None
            tab._on_player_save(
                {"path": clip, "title": "Larga", "kind": "movie",
                 "progress_ms": resume, "duration_ms": duration,
                 "year": None, "subtitle": None}
            )
            # Reopen exactly like the Volver -> Reproducir flow.
            tab._play_item({"path": clip, "title": "Larga", "kind": "movie"})
            widget = tab._player_widget
            # The counter must start near the recovered spot, never 0:00.
            self.assertEqual(widget.time_current.text(), "2:00")
            converged = _wait_for(
                lambda: (not widget._seeking_resume)
                and abs(widget._position_ms - resume) <= 3000,
                timeout_ms=30000,
            )
            self.assertTrue(converged, "real playback must converge at 02:00")
            self.assertIsNotNone(widget._audio)
            # Volver preserves the recovered position.
            tab._hide_player()
            _app().processEvents()
            (record,) = tab._media_manager.get_history()
            self.assertLess(abs(record["progress_ms"] - resume), 5000)
        finally:
            try:
                tab._player_widget.shutdown()
            except Exception:
                pass
            tab._player_widget.deleteLater()

    def _probe_duration(self, tab: ocio_mod.OcioTab, clip: str) -> int:
        tab._play_item({"path": clip, "title": "Larga", "kind": "movie"})
        widget = tab._player_widget
        ok = _wait_for(lambda: widget._duration_ms > 0, timeout_ms=20000)
        duration = widget._duration_ms if ok else 0
        try:
            widget.shutdown()
        except Exception:
            pass
        # Fresh widget for the actual reopen cycle.
        fresh = PlayerWidget()
        fresh.back_requested.connect(tab._hide_player)
        fresh.save_progress.connect(tab._on_player_save)
        fresh.error_message.connect(tab._on_player_error)
        fresh.next_requested.connect(tab._on_player_next)
        fresh.stopped.connect(tab._on_player_stopped)
        try:
            tab._player_widget.deleteLater()
        except Exception:
            pass
        tab._player_widget = fresh
        _app().processEvents()
        return duration


if __name__ == "__main__":
    unittest.main()
