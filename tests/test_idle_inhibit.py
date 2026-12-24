"""Tests de core/idle_inhibit.py + cableado en PlayerWidget.

Sin D-Bus ni systemd reales: se simulan which/Popen/run, la interfaz
QDBus (fakes con la misma forma que QDBusMessage) y el estado del
reproductor con dobles. Todo offscreen. El seam QDBus viene parcheado
a None por defecto en estos tests para no tocar nunca el bus real.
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
_TESTS_DIR = Path(__file__).resolve().parent
if str(_TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(_TESTS_DIR))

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


class FakeQDBusReply:
    """Reply con la forma que consume _qdbus_call_cookie/_void."""

    def __init__(self, cookie: int = 42, error: bool = False) -> None:
        self._cookie = cookie
        self._error = error

    def type(self):  # noqa: A003 - nombre de la API Qt
        try:
            from PySide6.QtDBus import QDBusMessage

            if self._error:
                return QDBusMessage.MessageType.ErrorMessage
            return QDBusMessage.MessageType.NormalMessage
        except Exception:
            return 1 if self._error else 0

    def arguments(self):
        return [] if self._error else [self._cookie]


class FakeQDBusInterface:
    def __init__(self, cookie: int = 42, error: bool = False) -> None:
        self._cookie = cookie
        self._error = error
        self.calls: list = []
        self.timeout = None

    def setTimeout(self, ms) -> None:  # noqa: N802 - API Qt
        self.timeout = ms

    def call(self, method, *args):
        self.calls.append((method, args))
        return FakeQDBusReply(cookie=self._cookie, error=self._error)


def _fake_qdbus_factory(fakes: dict):
    """side_effect para _qdbus_interface según el servicio pedido."""

    def _make(service, path, iface):
        return fakes.get(service)

    return _make


@unittest.skipIf(os.name == "nt", "mecanismos dbus/systemd solo existen en Linux")
class InhibitorUnitTests(unittest.TestCase):
    def setUp(self) -> None:
        os.environ.pop("DEVHUB_NO_IDLE_INHIBIT", None)
        # Por defecto: sin QtDBus (fallback dbus-send); ningún test
        # toca el bus de sesión real de la máquina.
        patcher = mock.patch(
            "core.idle_inhibit._qdbus_interface", return_value=None
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self) -> None:
        os.environ.pop("DEVHUB_NO_IDLE_INHIBIT", None)

    def test_systemd_acquire_release_qdbus(self) -> None:
        inh = IdleInhibitor()
        proc = FakeProc()
        ss = FakeQDBusInterface(cookie=42)
        gnome = FakeQDBusInterface(cookie=7)
        fakes = {
            "org.freedesktop.ScreenSaver": ss,
            "org.gnome.SessionManager": gnome,
        }
        with mock.patch(
            "core.idle_inhibit._qdbus_interface",
            side_effect=_fake_qdbus_factory(fakes),
        ), mock.patch("shutil.which", return_value="/usr/bin/x"), mock.patch(
            "subprocess.Popen", return_value=proc
        ), mock.patch("subprocess.run") as run:
            self.assertTrue(inh.acquire("test"))
            self.assertTrue(inh.is_active)
            # systemd + ScreenSaver + GNOME adquiridos a la vez, por QDBus.
            self.assertIs(inh._proc, proc)
            self.assertEqual(inh._dbus_cookie, 42)
            self.assertEqual(inh._gnome_cookie, 7)
            self.assertTrue(inh._dbus_via_qdbus)
            self.assertTrue(inh._gnome_via_qdbus)
            run.assert_not_called()
            self.assertEqual(ss.calls[0][0], "Inhibit")
            self.assertEqual(ss.calls[0][1][0], "DevHub")
            self.assertEqual(gnome.calls[0][0], "Inhibit")
            self.assertEqual(gnome.calls[0][1][3], 12)  # flags suspend|idle
            # Idempotente: no crea otro proceso ni re-inhibe por D-Bus.
            with mock.patch("subprocess.Popen") as popen2:
                self.assertTrue(inh.acquire("test"))
                popen2.assert_not_called()
            self.assertEqual(len(ss.calls), 1)
            self.assertEqual(len(gnome.calls), 1)
            inh.release()
            self.assertFalse(inh.is_active)
            self.assertTrue(proc.terminated)
            self.assertIsNone(inh._dbus_cookie)
            self.assertIsNone(inh._gnome_cookie)
            self.assertFalse(inh._dbus_via_qdbus)
            self.assertFalse(inh._gnome_via_qdbus)
            # UnInhibit por la misma conexión QDBus y con su cookie.
            self.assertIn(("UnInhibit", (42,)), ss.calls)
            self.assertIn(("UnInhibit", (7,)), gnome.calls)
            run.assert_not_called()

    def test_release_without_acquire_never_raises(self) -> None:
        inh = IdleInhibitor()
        inh.release()
        self.assertFalse(inh.is_active)

    def test_systemd_missing_falls_back_to_qdbus(self) -> None:
        inh = IdleInhibitor()
        ss = FakeQDBusInterface(cookie=42)
        gnome = FakeQDBusInterface(cookie=7)
        fakes = {
            "org.freedesktop.ScreenSaver": ss,
            "org.gnome.SessionManager": gnome,
        }
        with mock.patch(
            "core.idle_inhibit._qdbus_interface",
            side_effect=_fake_qdbus_factory(fakes),
        ), mock.patch("shutil.which") as which, mock.patch(
            "subprocess.Popen"
        ) as popen, mock.patch("subprocess.run") as run:
            which.side_effect = (
                lambda name: None if name == "systemd-inhibit" else "/usr/bin/x"
            )
            self.assertTrue(inh.acquire("serie"))
            self.assertTrue(inh.is_active)
            self.assertEqual(inh._dbus_cookie, 42)
            self.assertEqual(inh._gnome_cookie, 7)
            self.assertIsNone(inh._proc)
            popen.assert_not_called()
            run.assert_not_called()
            inh.release()
            self.assertFalse(inh.is_active)

    def test_qdbus_unavailable_falls_back_to_dbus_send(self) -> None:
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
            # ScreenSaver + GNOME (2 Inhibit) por el fallback.
            self.assertEqual(inh._dbus_cookie, 42)
            self.assertEqual(inh._gnome_cookie, 42)
            self.assertFalse(inh._dbus_via_qdbus)
            self.assertFalse(inh._gnome_via_qdbus)
            self.assertIsNone(inh._proc)
            inh.release()
            self.assertFalse(inh.is_active)
            # 2 acquire (Inhibit x2) + 2 release (UnInhibit x2).
            self.assertEqual(run.call_count, 4)

    def test_qdbus_error_falls_back_to_dbus_send(self) -> None:
        inh = IdleInhibitor()
        ss = FakeQDBusInterface(error=True)
        gnome = FakeQDBusInterface(error=True)
        fakes = {
            "org.freedesktop.ScreenSaver": ss,
            "org.gnome.SessionManager": gnome,
        }
        run_out = mock.Mock()
        run_out.stdout = b"method return time=1.0 sender=:1.0\n   uint32 42\n"
        with mock.patch(
            "core.idle_inhibit._qdbus_interface",
            side_effect=_fake_qdbus_factory(fakes),
        ), mock.patch("shutil.which") as which, mock.patch(
            "subprocess.run", return_value=run_out
        ):
            which.side_effect = (
                lambda name: None if name == "systemd-inhibit" else "/usr/bin/dbus-send"
            )
            self.assertTrue(inh.acquire("serie"))
            self.assertEqual(inh._dbus_cookie, 42)
            self.assertEqual(inh._gnome_cookie, 42)
            self.assertFalse(inh._dbus_via_qdbus)
            self.assertFalse(inh._gnome_via_qdbus)
            inh.release()
            self.assertFalse(inh.is_active)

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
        from helpers import qapp, stop_timers
        from ui.player_widget import PlayerWidget

        qapp()
        w = PlayerWidget()
        stop_timers(w, ("_poll_timer",))
        return w

    @staticmethod
    def _teardown(w) -> None:  # type: ignore[no-untyped-def]
        from helpers import teardown_player_widget

        teardown_player_widget(w)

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

            # Sin FS: no adquirir; la suelta queda en gracia (no inmediata).
            w._is_fullscreen = False
            w._player.playbackState.return_value = _playing
            w._sync_idle_inhibit()
            inh.acquire.assert_not_called()
            inh.release.assert_not_called()
            self.assertTrue(w._inhibit_grace_timer.isActive())
            w._inhibit_grace_timer.stop()
            inh.reset_mock()
            if _paused is None:
                self.skipTest("Sin QtMultimedia no se puede simular Paused")
            # FS + pausa: MANTENER (adquirir), no liberar.
            w._is_fullscreen = True
            w._player.playbackState.return_value = _paused
            w._sync_idle_inhibit()
            inh.acquire.assert_called_once_with()
            inh.release.assert_not_called()
            self.assertFalse(w._inhibit_grace_timer.isActive())
            inh.reset_mock()
            if _playing is None:
                self.skipTest("Sin QtMultimedia no se puede simular Playing")
            # FS + play: adquirir.
            w._player.playbackState.return_value = _playing
            w._sync_idle_inhibit()
            inh.acquire.assert_called_once_with()
        finally:
            self._teardown(w)

    def test_idle_modes_playing_and_never(self) -> None:
        w = self._widget()
        try:
            inh = mock.Mock()
            inh.acquire.return_value = True
            w._idle_inhibitor = inh
            w._player = mock.Mock()
            playing, _paused = self._playback_states()
            if playing is None:
                self.skipTest("Sin QtMultimedia no se puede simular Playing")
            # Modo "playing": embebido reproduciendo también adquiere.
            w._is_fullscreen = False
            w._player.playbackState.return_value = playing
            w.set_idle_inhibit_mode("playing")
            self.assertEqual(w._idle_inhibit_mode, "playing")
            inh.acquire.assert_called_once_with()
            inh.release.assert_not_called()
            inh.reset_mock()
            # Modo "never": no adquiere y libera al instante (sin gracia).
            w.set_idle_inhibit_mode("never")
            self.assertEqual(w._idle_inhibit_mode, "never")
            inh.acquire.assert_not_called()
            inh.release.assert_called_once_with()
            self.assertFalse(w._inhibit_grace_timer.isActive())
            # Valor inválido: vuelve al histórico "fullscreen".
            w.set_idle_inhibit_mode("basura")
            self.assertEqual(w._idle_inhibit_mode, "fullscreen")
        finally:
            self._teardown(w)

    def test_stopped_in_fs_releases_only_after_grace(self) -> None:
        w = self._widget()
        try:
            inh = mock.Mock()
            w._idle_inhibitor = inh
            w._player = mock.Mock()
            _playing, _paused = self._playback_states()
            stopped = None
            try:
                from PySide6.QtMultimedia import QMediaPlayer as _P

                stopped = _P.PlaybackState.StoppedState
            except ImportError:
                self.skipTest("Sin QtMultimedia no se puede simular Stopped")
            # FS + stop: ni adquiere ni suelta al instante; arma la gracia.
            w._is_fullscreen = True
            w._player.playbackState.return_value = stopped
            w._sync_idle_inhibit()
            inh.acquire.assert_not_called()
            inh.release.assert_not_called()
            self.assertTrue(w._inhibit_grace_timer.isActive())
            # Al expirar la gracia sin re-hold: suelta inmediata.
            w._inhibit_grace_timer.timeout.emit()
            inh.release.assert_called_once_with()
            self.assertFalse(w._inhibit_grace_timer.isActive())
        finally:
            self._teardown(w)

    def test_rehold_cancels_pending_grace(self) -> None:
        w = self._widget()
        try:
            inh = mock.Mock()
            w._idle_inhibitor = inh
            w._player = mock.Mock()
            try:
                from PySide6.QtMultimedia import QMediaPlayer as _P

                stopped = _P.PlaybackState.StoppedState
                playing = _P.PlaybackState.PlayingState
            except ImportError:
                self.skipTest("Sin QtMultimedia")
            # Fin de episodio en FS (autoplay en 8 s): gracia armada.
            w._is_fullscreen = True
            w._player.playbackState.return_value = stopped
            w._sync_idle_inhibit()
            self.assertTrue(w._inhibit_grace_timer.isActive())
            # Siguiente episodio arranca antes de expirar: cancela gracia.
            w._player.playbackState.return_value = playing
            w._sync_idle_inhibit()
            inh.acquire.assert_called()
            self.assertFalse(w._inhibit_grace_timer.isActive())
            inh.release.assert_not_called()
        finally:
            self._teardown(w)

    def test_shutdown_releases_immediately(self) -> None:
        w = self._widget()
        try:
            inh = mock.Mock()
            w._idle_inhibitor = inh
            # Simular gracia pendiente y forzar apagado.
            w._inhibit_grace_timer.start()
            self.assertTrue(w._inhibit_grace_timer.isActive())
            w._item = {"path": "/tmp/x.mp4"}
            w._position_ms = 0
            w._duration_ms = 0
            with mock.patch.object(w, "stop_and_save", return_value=None), mock.patch.object(
                w, "_close_session", return_value=None
            ), mock.patch.object(w, "_cancel_next_timers", return_value=None), mock.patch.object(
                w, "_cleanup_fs", return_value=None
            ):
                w.shutdown()
            inh.release.assert_called()
            self.assertFalse(w._inhibit_grace_timer.isActive())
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

    def test_failed_acquire_backs_off(self) -> None:
        """Si ningún mecanismo adquiere, el poll de 200 ms NO reintenta
        en cada tick (spawns bloqueantes); reintenta tras la ventana
        de backoff y al salir de FS se limpia."""
        w = self._widget()
        try:
            _playing, _paused = self._playback_states()
            if _playing is None:
                self.skipTest("Sin QtMultimedia no se puede simular Playing")
            inh = mock.Mock()
            inh.acquire.return_value = False
            inh.is_active = False
            w._idle_inhibitor = inh
            w._player = mock.Mock()
            w._player.playbackState.return_value = _playing
            w._is_fullscreen = True
            w._sync_idle_inhibit()
            inh.acquire.assert_called_once_with()
            self.assertGreater(w._inhibit_retry_at_ms, 0.0)
            # Segundo sync inmediato (poll): sin reintento.
            w._sync_idle_inhibit()
            inh.acquire.assert_called_once_with()
            # Ventana agotada: reintenta.
            w._inhibit_retry_at_ms = 0.0
            w._sync_idle_inhibit()
            self.assertEqual(inh.acquire.call_count, 2)
            # Salir de FS limpia el backoff para el próximo ciclo.
            w._is_fullscreen = False
            w._sync_idle_inhibit()
            self.assertEqual(w._inhibit_retry_at_ms, 0.0)
            self.assertTrue(w._inhibit_grace_timer.isActive())
        finally:
            self._teardown(w)

    def test_fs_poll_retries_led_while_paused(self) -> None:
        """El vigía de FS reintentaba el LED solo en Playing; la
        condición de hold incluye Paused, así que en pausa también
        debe reintentarlo (p. ej. primer intento fallido al entrar
        en FS pausado)."""
        w = self._widget()
        try:
            _playing, _paused = self._playback_states()
            if _paused is None:
                self.skipTest("Sin QtMultimedia no se puede simular Paused")
            from PySide6.QtGui import QCursor

            inh = mock.Mock()
            inh.is_active = True
            w._idle_inhibitor = inh
            led = mock.Mock()
            led.is_active = False
            w._mouse_led = led
            w._player = mock.Mock()
            w._is_fullscreen = True
            w._fs_window = mock.Mock()
            w._fs_last_cursor_pos = QCursor.pos()
            with mock.patch.object(w, "_sync_mouse_led") as sync_led:
                # Paused: reintenta el LED aunque no «reproduzca».
                w._player.playbackState.return_value = _paused
                w._on_fs_poll()
                sync_led.assert_called_once_with()
                sync_led.reset_mock()
                # Stopped: sin hold, no reintenta.
                from PySide6.QtMultimedia import QMediaPlayer as _P

                w._player.playbackState.return_value = _P.PlaybackState.StoppedState
                w._on_fs_poll()
                sync_led.assert_not_called()
        finally:
            self._teardown(w)

    def test_led_failure_warns_once_per_fs_session(self) -> None:
        """Si apagar el LED falla en FS se avisa UNA vez por log
        (nunca en cada poll); al adquirir bien se rearme."""
        w = self._widget()
        try:
            _playing, _paused = self._playback_states()
            if _playing is None:
                self.skipTest("Sin QtMultimedia no se puede simular Playing")
            gov = mock.Mock()
            gov.is_active = False
            gov.acquire.return_value = False
            w._mouse_led = gov
            w._player = mock.Mock()
            w._player.playbackState.return_value = _playing
            w._is_fullscreen = True
            w._led_retry_at_ms = 0.0
            with self.assertLogs("ui.player_widget", level="WARNING") as logs:
                w._sync_mouse_led()
            self.assertEqual(len(logs.records), 1)
            self.assertTrue(bool(getattr(w, "_led_fail_warned", False)))
            # Backoff agotado a mano: sigue fallando pero SIN repetir
            # el aviso en la misma sesión de FS.
            w._led_retry_at_ms = 0.0
            with self.assertNoLogs("ui.player_widget", level="WARNING"):
                w._sync_mouse_led()
            # Al adquirir bien, el aviso se rearme.
            gov.acquire.return_value = True
            w._led_retry_at_ms = 0.0
            w._sync_mouse_led()
            self.assertFalse(bool(getattr(w, "_led_fail_warned", False)))
        finally:
            self._teardown(w)

    def test_mouse_led_pref_off_never_acquires(self) -> None:
        """Con mouse_led_off_in_fullscreen=False: FS+Playing no apaga
        el LED (sin acquire); con la preferencia ON, FS+Paused sí."""
        w = self._widget()
        try:
            _playing, _paused = self._playback_states()
            if _playing is None or _paused is None:
                self.skipTest("Sin QtMultimedia no se puede simular estado")
            gov = mock.Mock()
            gov.is_active = False
            gov.acquire.return_value = True
            w._mouse_led = gov
            w._player = mock.Mock()
            w._is_fullscreen = True
            w._led_retry_at_ms = 0.0
            # Preferencia OFF: nunca adquirir; liberar por si estaba.
            w._mouse_led_off_in_fullscreen = False
            w._player.playbackState.return_value = _playing
            w._sync_mouse_led()
            gov.acquire.assert_not_called()
            gov.release.assert_called_once_with()
            gov.reset_mock()
            gov.is_active = False
            # Preferencia ON + pausa en FS: hold tambien en Paused.
            w._mouse_led_off_in_fullscreen = True
            w._player.playbackState.return_value = _paused
            w._sync_mouse_led()
            gov.acquire.assert_called_once_with()
        finally:
            self._teardown(w)

    def test_mouse_led_setter_applies_immediately_in_fs(self) -> None:
        """El setter re-sincroniza al momento: apagar la preferencia
        a media reproduccion en FS restaura el LED; reactivarla lo
        vuelve a apagar sin salir de FS."""
        w = self._widget()
        try:
            _playing, _paused = self._playback_states()
            if _playing is None:
                self.skipTest("Sin QtMultimedia no se puede simular Playing")
            gov = mock.Mock()
            gov.is_active = False
            gov.acquire.return_value = True
            w._mouse_led = gov
            w._player = mock.Mock()
            w._player.playbackState.return_value = _playing
            w._is_fullscreen = True
            w._led_retry_at_ms = 0.0
            w.set_mouse_led_off_in_fullscreen(False)
            gov.acquire.assert_not_called()
            gov.release.assert_called_once_with()
            gov.reset_mock()
            gov.is_active = False
            w._led_retry_at_ms = 0.0
            w.set_mouse_led_off_in_fullscreen(True)
            gov.acquire.assert_called_once_with()
            self.assertTrue(w._mouse_led_off_in_fullscreen)
        finally:
            self._teardown(w)


class ReapTests(unittest.TestCase):
    """_reap cosecha al hijo también cuando hay que matarlo (sin zombies)."""

    def test_killed_child_is_waited_again(self) -> None:
        import subprocess

        from core.idle_inhibit import IdleInhibitor

        calls: list = []

        class _FakeProc:
            def terminate(self):
                calls.append("terminate")

            def kill(self):
                calls.append("kill")

            def wait(self, timeout=None):
                calls.append("wait")
                if calls.count("wait") == 1:
                    raise subprocess.TimeoutExpired("x", timeout)
                return 0

        IdleInhibitor._reap(_FakeProc())
        self.assertEqual(calls, ["terminate", "wait", "kill", "wait"])

    def test_cooperative_child_not_killed(self) -> None:
        from core.idle_inhibit import IdleInhibitor

        calls: list = []

        class _FakeProc:
            def terminate(self):
                calls.append("terminate")

            def kill(self):
                calls.append("kill")

            def wait(self, timeout=None):
                calls.append("wait")
                return 0

        IdleInhibitor._reap(_FakeProc())
        self.assertEqual(calls, ["terminate", "wait"])


if __name__ == "__main__":
    unittest.main()
