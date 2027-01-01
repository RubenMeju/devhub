"""Tests de la ganancia de stream >100 % (core.stream_gain).

Sin pactl real: runner fake que devuelve listados de ejemplo
(formato es/en) y registra los comandos set-sink-input-volume.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

SINKS = (
    "Sink Input #10\n"
    "\tClient: 77\n"
    "\tVolume: front-left: 65536 / 100% / 0.00 dB\n"
    "Sink Input #11\n"
    "\tClient: 78\n"
    "\tVolume: front-left: 65536 / 100% / 0.00 dB\n"
)
# Cabeceras en español (locale del pactl del usuario).
SINKS_ES = SINKS.replace("Sink Input", "Entrada del destino").replace("Client:", "Cliente:")

CLIENTS = (
    "Client #77\n"
    "\tProperties:\n"
    '\t\tapplication.process.id = "4242"\n'
    "Client #78\n"
    "\tProperties:\n"
    '\t\tapplication.process.id = "9999"\n'
)


class _FakeRunner:
    def __init__(self) -> None:
        self.cmds: list[list[str]] = []

    def __call__(self, cmd):
        self.cmds.append(list(cmd))
        if cmd[1:3] == ["list", "sink-inputs"]:
            return SimpleNamespace(returncode=0, stdout=SINKS_ES)
        if cmd[1:3] == ["list", "clients"]:
            return SimpleNamespace(returncode=0, stdout=CLIENTS)
        return SimpleNamespace(returncode=0, stdout="")


class StreamGainTests(unittest.TestCase):
    def setUp(self) -> None:
        import core.stream_gain as sg

        sg._async_busy = False
        sg._async_target = None
        sg._async_boost_active = False

    def test_parse_and_match_by_pid(self) -> None:
        from core.stream_gain import (
            parse_client_pids,
            parse_sink_input_clients,
            stream_ids_for_pid,
        )

        self.assertEqual(parse_sink_input_clients(SINKS_ES), {10: 77, 11: 78})
        self.assertEqual(parse_client_pids(CLIENTS), {77: 4242, 78: 9999})
        self.assertEqual(stream_ids_for_pid(SINKS_ES, CLIENTS, 4242), [10])
        self.assertEqual(stream_ids_for_pid(SINKS_ES, CLIENTS, 1234), [])

    def test_apply_only_above_100_and_only_own_streams(self) -> None:
        from unittest import mock

        import core.stream_gain as sg

        runner = _FakeRunner()
        which = lambda name: "/usr/bin/pactl"  # noqa: E731
        with mock.patch.object(sg.sys, "platform", "linux"):
            # <=100: Qt ya lo aplica; no debe tocar pactl.
            self.assertFalse(sg.apply_stream_gain(100, pid=4242, runner=runner, which=which))
            self.assertEqual(runner.cmds, [])
            # >100: solo el stream del pid propio.
            self.assertTrue(sg.apply_stream_gain(150, pid=4242, runner=runner, which=which))
        sets = [c for c in runner.cmds if c[1] == "set-sink-input-volume"]
        self.assertEqual(sets, [["/usr/bin/pactl", "set-sink-input-volume", "10", "150%"]])

    def test_default_runner_forces_c_locale(self) -> None:
        from unittest import mock

        import core.stream_gain as sg

        captured: dict = {}

        def fake_run(cmd, **kwargs):  # type: ignore[no-untyped-def]
            captured.update(kwargs)
            return SimpleNamespace(returncode=0, stdout="")

        with mock.patch.object(sg.subprocess, "run", fake_run):
            sg._default_runner(["pactl", "list", "sink-inputs"])
        env = captured.get("env") or {}
        self.assertEqual(env.get("LC_ALL"), "C")
        self.assertEqual(env.get("LANG"), "C")

    def test_no_pactl_noop(self) -> None:
        from core.stream_gain import apply_stream_gain

        runner = _FakeRunner()
        self.assertFalse(apply_stream_gain(150, pid=4242, runner=runner, which=lambda n: None))
        self.assertEqual(runner.cmds, [])

    def test_async_applies_in_background_and_coalesces(self) -> None:
        """apply_stream_gain_async no bloquea y solo aplica el último valor."""
        import threading
        import time
        from unittest import mock

        import core.stream_gain as sg

        started = threading.Event()
        release = threading.Event()
        seen: list[int] = []

        def blocking_apply(percent: int) -> bool:
            seen.append(percent)
            if percent == 120:
                started.set()
                release.wait(timeout=5)
            return True

        with mock.patch.object(sg, "_apply_stream_percent", side_effect=blocking_apply):
            with mock.patch.object(sg.sys, "platform", "linux"):
                t0 = time.monotonic()
                sg.apply_stream_gain_async(120)
                self.assertLess(time.monotonic() - t0, 0.5)
                self.assertTrue(started.wait(timeout=2))
                # Mientras el worker está ocupado, solo queda el último pedido.
                sg.apply_stream_gain_async(150)
                sg.apply_stream_gain_async(200)
                release.set()
                deadline = time.monotonic() + 2
                while sg._async_busy and time.monotonic() < deadline:
                    time.sleep(0.01)
        self.assertFalse(sg._async_busy)
        self.assertIsNone(sg._async_target)
        self.assertEqual(seen, [120, 200])
        self.assertTrue(sg._async_boost_active)

    def test_async_reverts_boost_when_volume_drops_le_100(self) -> None:
        """Un 150 % en vuelo no debe pisar el 80 % que fija Qt al bajar."""
        import threading
        import time
        from unittest import mock

        import core.stream_gain as sg

        started = threading.Event()
        release = threading.Event()
        seen: list[int] = []

        def blocking_apply(percent: int) -> bool:
            seen.append(percent)
            if percent == 150:
                started.set()
                release.wait(timeout=5)
            return True

        with mock.patch.object(sg, "_apply_stream_percent", side_effect=blocking_apply):
            with mock.patch.object(sg.sys, "platform", "linux"):
                sg.apply_stream_gain_async(150)
                self.assertTrue(started.wait(timeout=2))
                # El usuario baja a 80 % mientras pactl aún aplica 150 %.
                sg.apply_stream_gain_async(80)
                release.set()
                deadline = time.monotonic() + 2
                while sg._async_busy and time.monotonic() < deadline:
                    time.sleep(0.01)
        self.assertFalse(sg._async_busy)
        self.assertEqual(seen, [150, 80])
        self.assertFalse(sg._async_boost_active)
        # Sin ganancia activa, un <=100 ya no arranca worker.
        with mock.patch.object(sg, "_apply_stream_percent") as apply_mock:
            with mock.patch.object(sg.sys, "platform", "linux"):
                sg.apply_stream_gain_async(60)
        apply_mock.assert_not_called()

    def test_async_ignores_le_100_and_non_linux(self) -> None:
        from unittest import mock

        import core.stream_gain as sg

        with mock.patch.object(sg, "_apply_stream_percent") as apply_mock:
            sg.apply_stream_gain_async(100)
            sg.apply_stream_gain_async(0)
        apply_mock.assert_not_called()
        self.assertFalse(sg._async_busy)
        with (
            mock.patch.object(sg.sys, "platform", "win32"),
            mock.patch.object(sg, "_apply_stream_percent") as apply_mock,
        ):
            sg.apply_stream_gain_async(150)
        apply_mock.assert_not_called()
        self.assertFalse(sg._async_busy)


if __name__ == "__main__":
    unittest.main()
