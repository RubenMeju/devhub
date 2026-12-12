"""Tests de core/idle_inhibit.py + cableado en PlayerWidget.

Sin D-Bus ni systemd reales: se simulan which/Popen/run y el estado
del reproductor con dobles. Todo offscreen.
"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["DEVHUB_NO_IDLE_INHIBIT"] = ""

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.idle_inhibit import IdleInhibitor  # noqa: E402


class FakeProc:
    def __init__(self, alive: bool = True) -> None:
        self._alive = alive
        self.terminated = False
        self.killed = False

    def poll(self):
        return None if self._alive else 0

    def terminate(self) -> None:
        self.terminated = True
        self._alive = False

    def wait(self, timeout=None) -> int:
        return 0

    def kill(self) -> None:
        self.killed = True


class InhibitorUnitTests(unittest.TestCase):
    def setUp(self) -> None:
        os.environ.pop("DEVHUB_NO_IDLE_INHIBIT", None)

    def tearDown(self) -> None:
        os.environ.pop("DEVHUB_NO_IDLE_INHIBIT", None)

    def test_systemd_acquire_release(self) -> None:
        inh = IdleInhibitor()
        proc = FakeProc()
        run_out = mock.Mock()
        run_out.stdout = b"method return time=1.0 sender=:1.0\n   uint32 42\n"
        with mock.patch("shutil.which", return_value="/usr/bin/x"), mock.patch(
            "subprocess.Popen", return_value=proc
        ), mock.patch("subprocess.run", return_value=run_out):
            self.assertTrue(inh.acquire("test"))
            self.assertTrue(inh.is_active)
            # systemd + ScreenSaver + GNOME adquiridos a la vez.
            self.assertIs(inh._proc, proc)
            self.assertEqual(inh._dbus_cookie, 42)
            self.assertEqual(inh._gnome_cookie, 42)
            # Idempotente: no crea otro proceso ni re-inhibe por D-Bus.
            with mock.patch("subprocess.Popen") as popen2, mock.patch(
                "subprocess.run"
            ) as run2:
                self.assertTrue(inh.acquire("test"))
                popen2.assert_not_called()
                run2.assert_not_called()
            inh.release()
            self.assertFalse(inh.is_active)
            self.assertTrue(proc.terminated)
            self.assertIsNone(inh._dbus_cookie)
            self.assertIsNone(inh._gnome_cookie)

    def test_release_without_acquire_never_raises(self) -> None:
        inh = IdleInhibitor()
        inh.release()
        self.assertFalse(inh.is_active)

    def test_systemd_missing_falls_back_to_dbus(self) -> None:
        inh = IdleInhibitor()
        run_out = mock.Mock()
        run_out.stdout = b"method return time=1.0 sender=:1.0 -> destination=:1.1\n   uint32 42\n"
        with mock.patch("shutil.which") as which, mock.patch(
            "subprocess.run", return_value=run_out
        ) as run:
            def _which(name: str):
                return None if name == "systemd-inhibit" else "/usr/bin/dbus-send"

            which.side_effect = _which
            self.assertTrue(inh.acquire("serie"))
            self.assertTrue(inh.is_active)
            # ScreenSaver + GNOME (2 Inhibit).
            self.assertEqual(inh._dbus_cookie, 42)
            self.assertEqual(inh._gnome_cookie, 42)
            self.assertIsNone(inh._proc)
            inh.release()
            self.assertFalse(inh.is_active)
            # 2 acquire (Inhibit x2) + 2 release (UnInhibit x2).
            self.assertEqual(run.call_count, 4)

    def test_no_mechanism_is_noop(self) -> None:
        inh = IdleInhibitor()
        with mock.patch("shutil.which", return_value=None):
            self.assertFalse(inh.acquire("x"))
            self.assertFalse(inh.is_active)
            inh.release()

    def test_env_opt_out(self) -> None:
        os.environ["DEVHUB_NO_IDLE_INHIBIT"] = "1"
        inh = IdleInhibitor()
        with mock.patch("subprocess.Popen") as popen:
            self.assertFalse(inh.acquire("x"))
            popen.assert_not_called()


class PlayerWiringTests(unittest.TestCase):
    def _widget(self):
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance() or QApplication([])
        from ui.player_widget import PlayerWidget

        w = PlayerWidget()
        try:
            if getattr(w, "_poll_timer", None) is not None:
                w._poll_timer.stop()
        except Exception:
            pass
        return w

    @staticmethod
    def _teardown(w) -> None:  # type: ignore[no-untyped-def]
        """Destrucción determinista (ver test_player_seek_unified)."""
        if w is None:
            return
        try:
            from PySide6.QtWidgets import QApplication

            app = QApplication.instance()
        except Exception:
            app = None
        try:
            w.shutdown()
        except Exception:
            pass
        for _name in ("_poll_timer", "_resume_timer", "_hide_timer"):
            try:
                _timer = getattr(w, _name, None)
                if _timer is not None:
                    _timer.stop()
            except Exception:
                pass
        try:
            if not isinstance(getattr(w, "_player", None), mock.Mock):
                try:
                    w._player.stop()
                except Exception:
                    pass
        except Exception:
            pass
        try:
            w._player = None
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
        if app is not None:
            try:
                app.processEvents()
            except Exception:
                pass

    @staticmethod
    def _playback_states():  # type: ignore[no-untyped-def]
        """(Playing, Paused) o (None, None) sin QtMultimedia (runner CI)."""
        try:
            from PySide6.QtMultimedia import QMediaPlayer as _P

            return _P.PlaybackState.PlayingState, _P.PlaybackState.PausedState
        except ImportError:
            return None, None

    def test_sync_acquires_only_fs_plus_playing(self) -> None:
        w = self._widget()
        try:
            inh = mock.Mock()
            inh.acquire.return_value = True
            w._idle_inhibitor = inh
            w._player = mock.Mock()
            _playing, _paused = self._playback_states()

            # Sin FS: debe liberar, no adquirir.
            w._is_fullscreen = False
            w._player.playbackState.return_value = _playing
            w._sync_idle_inhibit()
            inh.acquire.assert_not_called()
            inh.release.assert_called()
            inh.reset_mock()
            # FS + pausa: liberar.
            w._is_fullscreen = True
            w._player.playbackState.return_value = _paused
            w._sync_idle_inhibit()
            inh.acquire.assert_not_called()
            inh.release.assert_called()
            inh.reset_mock()
            if _playing is None:
                self.skipTest("Sin QtMultimedia no se puede simular Playing")
            # FS + play: adquirir.
            w._player.playbackState.return_value = _playing
            w._sync_idle_inhibit()
            inh.acquire.assert_called_once_with()
        finally:
            self._teardown(w)

    def test_sync_never_raises_without_player(self) -> None:
        w = self._widget()
        try:
            w._player = None
            w._is_fullscreen = True
            w._sync_idle_inhibit()  # no debe lanzar
        finally:
            self._teardown(w)


if __name__ == "__main__":
    unittest.main()
