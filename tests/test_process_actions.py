"""Tests de acciones seguras sobre procesos (core/process_actions.py)."""

from __future__ import annotations

import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

import psutil

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core import process_actions as pa  # noqa: E402
from core.platform_utils import is_windows  # noqa: E402


class FakeProc:
    """Proceso falso configurable para probar la lógica pura."""

    def __init__(
        self,
        name: str = "demo",
        create_time: float = 100.0,
        *,
        wait_result: str = "exit",
        still_running: bool = False,
        access_denied: str = "",
    ) -> None:
        self._name = name
        self._create_time = create_time
        self.wait_result = wait_result
        self.running_after = still_running
        self.access_denied = access_denied
        self.terminated = 0
        self.killed = 0
        self.wait_timeouts: list[float] = []

    def create_time(self) -> float:
        return self._create_time

    def name(self) -> str:
        return self._name

    def terminate(self) -> None:
        if self.access_denied == "terminate":
            raise psutil.AccessDenied(pid=4242)
        self.terminated += 1
        if self.wait_result != "timeout":
            self.running_after = False

    def kill(self) -> None:
        if self.access_denied == "kill":
            raise psutil.AccessDenied(pid=4242)
        self.killed += 1
        if self.wait_result != "timeout":
            self.running_after = False

    def wait(self, timeout: float | None = None) -> int:
        self.wait_timeouts.append(float(timeout or 0.0))
        if self.wait_result == "timeout":
            raise psutil.TimeoutExpired(timeout or 0.0)
        if self.wait_result == "nosuch":
            raise psutil.NoSuchProcess(4242)
        return 0

    def is_running(self) -> bool:
        return self.running_after

    def status(self) -> str:
        return psutil.STATUS_SLEEPING if self.running_after else psutil.STATUS_ZOMBIE


class CoerceAndProtectionTests(unittest.TestCase):
    def test_coerce_pid(self) -> None:
        self.assertEqual(pa.coerce_pid(123), 123)
        self.assertEqual(pa.coerce_pid("456"), 456)
        for bad in (0, -3, None, "abc", True, False, [], {}):
            self.assertIsNone(pa.coerce_pid(bad), bad)

    def test_self_parent_and_system_are_protected(self) -> None:
        self.assertIn("DevHub", pa.protected_reason(os.getpid()) or "")
        self.assertIsNotNone(pa.protected_reason(os.getppid()))
        system_pid = 4 if is_windows() else 1
        self.assertIsNotNone(pa.protected_reason(system_pid))
        self.assertEqual(pa.protected_reason(None), "PID no válido.")

    def test_protected_rejected_before_touching_psutil(self) -> None:
        with mock.patch.object(pa.psutil, "Process") as ctor:
            result = pa.terminate_process(os.getpid())
        self.assertFalse(result.ok)
        ctor.assert_not_called()


class TerminateIdentityTests(unittest.TestCase):
    def test_create_time_mismatch_aborts(self) -> None:
        fake = FakeProc(create_time=200.0)
        with mock.patch.object(pa.psutil, "Process", return_value=fake):
            result = pa.terminate_process(4242, expected_name="demo", expected_create_time=100.0)
        self.assertFalse(result.ok)
        self.assertIn("reutilizado", result.message)
        self.assertEqual(fake.terminated, 0)

    def test_name_mismatch_aborts(self) -> None:
        fake = FakeProc(name="otro")
        with mock.patch.object(pa.psutil, "Process", return_value=fake):
            result = pa.terminate_process(4242, expected_name="demo")
        self.assertFalse(result.ok)
        self.assertIn("reutilizado", result.message)
        self.assertEqual(fake.terminated, 0)

    def test_graceful_terminate_success(self) -> None:
        fake = FakeProc()
        with mock.patch.object(pa.psutil, "Process", return_value=fake):
            result = pa.terminate_process(
                4242,
                expected_name="demo",
                expected_create_time=100.0,
                wait_s=0.4,
            )
        self.assertTrue(result.ok)
        self.assertEqual(result.message, "Proceso terminado.")
        self.assertEqual(fake.terminated, 1)
        self.assertEqual(fake.killed, 0)
        self.assertEqual(fake.wait_timeouts, [0.4])

    def test_timeout_reports_still_running(self) -> None:
        fake = FakeProc(wait_result="timeout", still_running=True)
        with mock.patch.object(pa.psutil, "Process", return_value=fake):
            result = pa.terminate_process(4242, wait_s=0.1)
        self.assertFalse(result.ok)
        self.assertTrue(result.still_running)
        self.assertIn("no respondió", result.message)
        self.assertEqual(fake.killed, 0)

    def test_force_kill_uses_kill(self) -> None:
        fake = FakeProc()
        with mock.patch.object(pa.psutil, "Process", return_value=fake):
            result = pa.terminate_process(4242, force=True, wait_s=0.1)
        self.assertTrue(result.ok)
        self.assertIn("fuerza", result.message)
        self.assertEqual(fake.killed, 1)
        self.assertEqual(fake.terminated, 0)

    def test_force_terminate_helper(self) -> None:
        fake = FakeProc()
        with mock.patch.object(pa.psutil, "Process", return_value=fake):
            result = pa.force_terminate(4242, wait_s=0.1)
        self.assertTrue(result.ok)
        self.assertEqual(fake.killed, 1)

    def test_force_timeout_reports_still_running(self) -> None:
        fake = FakeProc(wait_result="timeout", still_running=True)
        with mock.patch.object(pa.psutil, "Process", return_value=fake):
            result = pa.terminate_process(4242, force=True, wait_s=0.1)
        self.assertFalse(result.ok)
        self.assertTrue(result.still_running)
        self.assertIn("sigue en ejecución", result.message)

    def test_access_denied_maps_permission_message(self) -> None:
        fake = FakeProc(access_denied="terminate")
        with mock.patch.object(pa.psutil, "Process", return_value=fake):
            result = pa.terminate_process(4242)
        self.assertFalse(result.ok)
        self.assertIn("Sin permisos", result.message)
        self.assertFalse(result.still_running)

    def test_missing_process_is_reported_as_gone(self) -> None:
        with mock.patch.object(pa.psutil, "Process", side_effect=psutil.NoSuchProcess(4242)):
            result = pa.terminate_process(4242)
        self.assertTrue(result.ok)
        self.assertIn("ya no existe", result.message)

    def test_process_disappears_during_wait(self) -> None:
        fake = FakeProc(wait_result="nosuch")
        with mock.patch.object(pa.psutil, "Process", return_value=fake):
            result = pa.terminate_process(4242, wait_s=0.1)
        self.assertTrue(result.ok)
        self.assertIn("ya no existe", result.message)

    def test_invalid_pid_rejected(self) -> None:
        result = pa.terminate_process("abc")
        self.assertFalse(result.ok)
        self.assertEqual(result.message, "PID no válido.")

    def test_real_child_process_terminates(self) -> None:
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        try:
            ps = psutil.Process(proc.pid)
            name = ps.name()
            create_time = ps.create_time()
            result = pa.terminate_process(
                proc.pid,
                expected_name=name,
                expected_create_time=create_time,
                wait_s=5.0,
            )
            self.assertTrue(result.ok, result.message)
            proc.wait(timeout=5)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)


if __name__ == "__main__":
    unittest.main()
