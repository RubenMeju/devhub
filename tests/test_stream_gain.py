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
        from core.stream_gain import apply_stream_gain

        runner = _FakeRunner()
        which = lambda name: "/usr/bin/pactl"  # noqa: E731
        # <=100: Qt ya lo aplica; no debe tocar pactl.
        self.assertFalse(apply_stream_gain(100, pid=4242, runner=runner, which=which))
        self.assertEqual(runner.cmds, [])
        # >100: solo el stream del pid propio.
        self.assertTrue(apply_stream_gain(150, pid=4242, runner=runner, which=which))
        sets = [c for c in runner.cmds if c[1] == "set-sink-input-volume"]
        self.assertEqual(sets, [["/usr/bin/pactl", "set-sink-input-volume", "10", "150%"]])

    def test_no_pactl_noop(self) -> None:
        from core.stream_gain import apply_stream_gain

        runner = _FakeRunner()
        self.assertFalse(apply_stream_gain(150, pid=4242, runner=runner, which=lambda n: None))
        self.assertEqual(runner.cmds, [])


if __name__ == "__main__":
    unittest.main()
