"""Tests de core/mouse_led.py + cableado en PlayerWidget.

Sin ratbagctl/OpenRGB reales: se simulan which/subprocess.run y el
estado del reproductor con dobles. Todo offscreen.
"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["DEVHUB_NO_MOUSE_LED"] = ""

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
_TESTS_DIR = Path(__file__).resolve().parent
if str(_TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(_TESTS_DIR))

from core.mouse_led import (  # noqa: E402
    MouseLedGovernor,
    find_g203_device,
    parse_led_get,
    parse_ratbag_list,
)


def _proc(stdout: bytes = b"", returncode: int = 0):
    proc = mock.Mock()
    proc.stdout = stdout
    proc.returncode = returncode
    return proc


class ParseTests(unittest.TestCase):
    def test_parse_ratbag_list(self) -> None:
        text = (
            "warbling-mara:       Logitech G203 LIGHTSYNC Gaming Mouse\n"
            "neutral-mouse:       Logitech G502 HERO Gaming Mouse\n"
        )
        self.assertEqual(
            parse_ratbag_list(text), ["warbling-mara", "neutral-mouse"]
        )
        self.assertEqual(parse_ratbag_list(""), [])
        self.assertEqual(parse_ratbag_list("sin dos puntos\n"), [])

    def test_parse_led_cycle(self) -> None:
        parsed = parse_led_get(
            "LED: 0, depth: rgb, mode: cycle, duration: 6000, brightness: 127"
        )
        self.assertEqual(parsed.get("mode"), "cycle")
        self.assertEqual(parsed.get("brightness"), "127")
        self.assertEqual(parsed.get("rate"), "6000")

    def test_parse_led_off(self) -> None:
        parsed = parse_led_get("LED: 0, depth: rgb, mode: off")
        self.assertEqual(parsed.get("mode"), "off")
        self.assertNotIn("color", parsed)

    def test_parse_led_color(self) -> None:
        parsed = parse_led_get(
            "LED: 0, depth: rgb, mode: on, color: 2093CF, brightness: 255"
        )
        self.assertEqual(parsed.get("mode"), "on")
        self.assertEqual(parsed.get("color"), "2093cf")
        self.assertEqual(parsed.get("brightness"), "255")

    def test_parse_never_raises(self) -> None:
        self.assertEqual(parse_led_get(""), {})
        self.assertEqual(parse_led_get(None), {})  # type: ignore[arg-type]


class FindDeviceTests(unittest.TestCase):
    def test_no_ratbagctl_is_none(self) -> None:
        with mock.patch("shutil.which", return_value=None):
            self.assertIsNone(find_g203_device())

    def test_empty_list_is_none(self) -> None:
        with mock.patch("shutil.which", return_value="/usr/bin/ratbagctl"):
            with mock.patch(
                "subprocess.run", return_value=_proc(b"", 0)
            ):
                self.assertIsNone(find_g203_device())

    def test_finds_g203_lightsync(self) -> None:
        def _run(argv, **kwargs):
            if argv[-1] == "list":
                return _proc(
                    b"warbling-mara:       Logitech G203 LIGHTSYNC Gaming Mouse\n",
                    0,
                )
            return _proc(
                b"warbling-mara - Logitech G203 LIGHTSYNC Gaming Mouse\n"
                b"             Model: usb:046d:c092:0\n",
                0,
            )

        with mock.patch("shutil.which", return_value="/usr/bin/ratbagctl"):
            with mock.patch("subprocess.run", side_effect=_run):
                self.assertEqual(find_g203_device(), "warbling-mara")

    def test_skips_non_g203(self) -> None:
        def _run(argv, **kwargs):
            if argv[-1] == "list":
                return _proc(b"other:       Logitech G502 HERO Gaming Mouse\n", 0)
            return _proc(b"Model: usb:046d:c08b:0\n", 0)

        with mock.patch("shutil.which", return_value="/usr/bin/ratbagctl"):
            with mock.patch("subprocess.run", side_effect=_run):
                self.assertIsNone(find_g203_device())

    def test_runner_exception_is_none(self) -> None:
        with mock.patch("shutil.which", return_value="/usr/bin/ratbagctl"):
            with mock.patch(
                "subprocess.run", side_effect=OSError("boom")
            ):
                self.assertIsNone(find_g203_device())


class LinuxGovernorTests(unittest.TestCase):
    def setUp(self) -> None:
        os.environ.pop("DEVHUB_NO_MOUSE_LED", None)
        # Sin HID directo: estos tests cubren el respaldo ratbag.
        self._hid_patchers = [
            mock.patch("core.mouse_led_hid.find_g203_hidraw", return_value=None),
            mock.patch("core.mouse_led_hid.windows_find_g203", return_value=None),
        ]
        for patcher in self._hid_patchers:
            patcher.start()

    def tearDown(self) -> None:
        os.environ.pop("DEVHUB_NO_MOUSE_LED", None)
        for patcher in getattr(self, "_hid_patchers", []):
            patcher.stop()

    def _calls(self, run_mock) -> list[list[str]]:
        return [c.args[0] for c in run_mock.call_args_list]

    def test_acquire_captures_and_turns_off_then_restores(self) -> None:
        gov = MouseLedGovernor()
        calls: list[list[str]] = []

        def _run(argv, **kwargs):
            calls.append(list(argv))
            if argv[-1] == "list":
                return _proc(
                    b"warbling-mara:       Logitech G203 LIGHTSYNC Gaming Mouse\n",
                    0,
                )
            if argv[-1] == "info":
                return _proc(b"Model: usb:046d:c092:0\n", 0)
            if argv[-1] == "get":
                return _proc(
                    b"LED: 0, depth: rgb, mode: cycle, "
                    b"duration: 6000, brightness: 127\n",
                    0,
                )
            return _proc(b"", 0)

        with mock.patch(
            "core.platform_utils.is_windows", return_value=False
        ), mock.patch("shutil.which", return_value="/usr/bin/ratbagctl"), mock.patch(
            "subprocess.run", side_effect=_run
        ):
            self.assertTrue(gov.acquire("serie"))
            self.assertTrue(gov.is_active)
            # Estado capturado antes de apagar.
            self.assertEqual(gov._linux_saved.get("mode"), "cycle")
            off_calls = [a for a in calls if a[-2:] == ["mode", "off"]]
            self.assertTrue(off_calls)
            n_calls = len(calls)
            # Idempotente: no reescribe el hardware.
            self.assertTrue(gov.acquire("serie"))
            self.assertEqual(len(calls), n_calls)
            gov.release()
            self.assertFalse(gov.is_active)
            joined = [" ".join(a) for a in calls]
            self.assertTrue(any("mode cycle" in j for j in joined))
            self.assertTrue(any("brightness 127" in j for j in joined))
            self.assertTrue(any("rate 6000" in j for j in joined))

    def test_acquire_already_off_keeps_off_without_saved(self) -> None:
        gov = MouseLedGovernor()

        def _run(argv, **kwargs):
            if argv[-1] == "list":
                return _proc(b"dev:       Logitech G203 Gaming Mouse\n", 0)
            if argv[-1] == "info":
                return _proc(b"Model: usb:046d:c084:0\n", 0)
            if argv[-1] == "get":
                return _proc(b"LED: 0, depth: rgb, mode: off\n", 0)
            return _proc(b"", 0)

        with mock.patch(
            "core.platform_utils.is_windows", return_value=False
        ), mock.patch("shutil.which", return_value="/usr/bin/ratbagctl"), mock.patch(
            "subprocess.run", side_effect=_run
        ):
            self.assertTrue(gov.acquire())
            self.assertTrue(gov.is_active)
            self.assertIsNone(gov._linux_saved)
            gov.release()  # no debe lanzar ni escribir restauración
            self.assertFalse(gov.is_active)

    def test_no_device_is_noop(self) -> None:
        gov = MouseLedGovernor()
        with mock.patch(
            "core.platform_utils.is_windows", return_value=False
        ), mock.patch("shutil.which", return_value="/usr/bin/ratbagctl"), mock.patch(
            "subprocess.run", return_value=_proc(b"", 0)
        ):
            self.assertFalse(gov.acquire())
            self.assertFalse(gov.is_active)
            gov.release()

    def test_no_ratbagctl_is_noop(self) -> None:
        gov = MouseLedGovernor()
        with mock.patch(
            "core.platform_utils.is_windows", return_value=False
        ), mock.patch("shutil.which", return_value=None), mock.patch(
            "subprocess.run"
        ) as run:
            self.assertFalse(gov.acquire())
            run.assert_not_called()
            gov.release()

    def test_hid_not_found_cached_until_release(self) -> None:
        """Sin G203 en hidraw el escaneo se hace UNA vez por sesión de
        cine (no en cada acquire del poll de 200 ms); release() lo
        limpia para el próximo FS."""
        gov = MouseLedGovernor()
        with mock.patch(
            "core.platform_utils.is_windows", return_value=False
        ), mock.patch("shutil.which", return_value=None), mock.patch(
            "core.mouse_led_hid.find_g203_hidraw", return_value=None
        ) as find_hid:
            self.assertFalse(gov.acquire())
            self.assertFalse(gov.acquire())
            self.assertFalse(gov.acquire())
            find_hid.assert_called_once_with()
            gov.release()
            self.assertFalse(gov.acquire())
            self.assertEqual(find_hid.call_count, 2)

    def test_env_opt_out(self) -> None:
        os.environ["DEVHUB_NO_MOUSE_LED"] = "1"
        gov = MouseLedGovernor()
        with mock.patch(
            "core.platform_utils.is_windows", return_value=False
        ), mock.patch("subprocess.run") as run:
            self.assertFalse(gov.acquire())
            run.assert_not_called()

    def test_release_without_acquire_never_raises(self) -> None:
        gov = MouseLedGovernor()
        gov.release()
        self.assertFalse(gov.is_active)


class WindowsGovernorTests(unittest.TestCase):
    def setUp(self) -> None:
        os.environ.pop("DEVHUB_NO_MOUSE_LED", None)
        # Sin HID directo: estos tests cubren el respaldo OpenRGB.
        self._hid_patchers = [
            mock.patch("core.mouse_led_hid.find_g203_hidraw", return_value=None),
            mock.patch("core.mouse_led_hid.windows_find_g203", return_value=None),
        ]
        for patcher in self._hid_patchers:
            patcher.start()

    def tearDown(self) -> None:
        os.environ.pop("DEVHUB_NO_MOUSE_LED", None)
        for patcher in getattr(self, "_hid_patchers", []):
            patcher.stop()

    def test_acquire_uses_off_profile_release_uses_on(self) -> None:
        gov = MouseLedGovernor()
        seen: list[list[str]] = []

        def _run(argv, **kwargs):
            seen.append(list(argv))
            return _proc(b"Profile loaded successfully\n", 0)

        with mock.patch(
            "core.platform_utils.is_windows", return_value=True
        ), mock.patch.object(
            MouseLedGovernor, "_openrgb_exe_get",
            return_value=r"C:\Program Files\OpenRGB\OpenRGB.exe",
        ), mock.patch(
            "subprocess.run", side_effect=_run
        ):
            self.assertTrue(gov.acquire())
            self.assertTrue(gov.is_active)
            self.assertEqual(seen[-1][-2:], ["--profile", "devhub-off"])
            n_calls = len(seen)
            self.assertTrue(gov.acquire())
            self.assertEqual(len(seen), n_calls)
            gov.release()
            self.assertFalse(gov.is_active)
            self.assertEqual(seen[-1][-2:], ["--profile", "devhub-on"])

    def test_no_exe_is_noop(self) -> None:
        gov = MouseLedGovernor()
        with mock.patch(
            "core.platform_utils.is_windows", return_value=True
        ), mock.patch.object(
            MouseLedGovernor, "_openrgb_exe_get", return_value=None
        ), mock.patch(
            "subprocess.run"
        ) as run:
            self.assertFalse(gov.acquire())
            run.assert_not_called()

    def test_openrgb_failure_is_false(self) -> None:
        gov = MouseLedGovernor()
        with mock.patch(
            "core.platform_utils.is_windows", return_value=True
        ), mock.patch.object(
            MouseLedGovernor, "_openrgb_exe_get",
            return_value=r"C:\Program Files\OpenRGB\OpenRGB.exe",
        ), mock.patch(
            "subprocess.run", return_value=_proc(b"failed", 1)
        ):
            self.assertFalse(gov.acquire())
            self.assertFalse(gov.is_active)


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

    def test_sync_acquires_only_fs_plus_playing_or_paused(self) -> None:
        w = self._widget()
        try:
            gov = mock.Mock()
            w._mouse_led = gov
            w._player = mock.Mock()
            _playing, _paused = self._playback_states()
            if _playing is None or _paused is None:
                self.skipTest("Sin QtMultimedia no se puede simular Playing/Paused")
            # Sin FS: restaurar, nunca apagar.
            w._is_fullscreen = False
            w._player.playbackState.return_value = _playing
            w._sync_mouse_led()
            gov.acquire.assert_not_called()
            gov.release.assert_called_once_with()
            gov.reset_mock()
            # FS + pausa: apagar.
            w._is_fullscreen = True
            w._player.playbackState.return_value = _paused
            w._sync_mouse_led()
            gov.acquire.assert_called_once_with()
            gov.release.assert_not_called()
            gov.reset_mock()
            # FS + play: apagar.
            w._player.playbackState.return_value = _playing
            w._sync_mouse_led()
            gov.acquire.assert_called_once_with()
        finally:
            self._teardown(w)

    def test_stopped_in_fs_restores_immediately(self) -> None:
        w = self._widget()
        try:
            gov = mock.Mock()
            w._mouse_led = gov
            w._player = mock.Mock()
            try:
                from PySide6.QtMultimedia import QMediaPlayer as _P

                stopped = _P.PlaybackState.StoppedState
            except ImportError:
                self.skipTest("Sin QtMultimedia no se puede simular Stopped")
            w._is_fullscreen = True
            w._player.playbackState.return_value = stopped
            w._sync_mouse_led()
            gov.acquire.assert_not_called()
            gov.release.assert_called_once_with()
        finally:
            self._teardown(w)

    def test_exit_fullscreen_triggers_restore(self) -> None:
        w = self._widget()
        try:
            gov = mock.Mock()
            w._mouse_led = gov
            # Salir desde FS: al final restaura el LED.
            w._is_fullscreen = True
            w._player = None
            w.exit_fullscreen()
            self.assertFalse(w._is_fullscreen)
            gov.release.assert_called()
        finally:
            self._teardown(w)

    def test_shutdown_releases_led(self) -> None:
        w = self._widget()
        try:
            gov = mock.Mock()
            w._mouse_led = gov
            w._item = {"path": "/tmp/x.mp4"}
            w._position_ms = 0
            w._duration_ms = 0
            with mock.patch.object(w, "stop_and_save", return_value=None), mock.patch.object(
                w, "_close_session", return_value=None
            ), mock.patch.object(w, "_cancel_next_timers", return_value=None), mock.patch.object(
                w, "_cleanup_fs", return_value=None
            ):
                w.shutdown()
            gov.release.assert_called()
        finally:
            self._teardown(w)

    def test_sync_never_raises_without_player(self) -> None:
        w = self._widget()
        try:
            w._player = None
            w._is_fullscreen = True
            w._sync_mouse_led()  # no debe lanzar
        finally:
            self._teardown(w)

    def test_failed_acquire_backs_off(self) -> None:
        """Sin G203 usable el poll de 200 ms no reintenta sin parar
        (escaneos hidraw/spawns en el hilo GUI tumbaban el vídeo);
        reintenta tras la ventana y al salir de FS se limpia."""
        w = self._widget()
        try:
            _playing, _paused = self._playback_states()
            if _playing is None:
                self.skipTest("Sin QtMultimedia no se puede simular Playing")
            gov = mock.Mock()
            gov.acquire.return_value = False
            gov.is_active = False
            w._mouse_led = gov
            w._player = mock.Mock()
            w._player.playbackState.return_value = _playing
            w._is_fullscreen = True
            w._sync_mouse_led()
            gov.acquire.assert_called_once_with()
            self.assertGreater(w._led_retry_at_ms, 0.0)
            w._sync_mouse_led()  # poll: sin reintento en backoff
            gov.acquire.assert_called_once_with()
            w._led_retry_at_ms = 0.0
            w._sync_mouse_led()
            self.assertEqual(gov.acquire.call_count, 2)
            # Salir de FS: limpia el backoff y restaura.
            w._is_fullscreen = False
            w._sync_mouse_led()
            self.assertEqual(w._led_retry_at_ms, 0.0)
            gov.release.assert_called()
        finally:
            self._teardown(w)


if __name__ == "__main__":
    unittest.main()
