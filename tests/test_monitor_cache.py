"""Tests de las cachés TTL del colector de métricas (GPU, VRAM, sensores).

Motivo: cada consulta a `nvidia-smi` es un subprocess de ~25-30 ms y se
lanzaban 2-3 por tick de 1,5 s. Con TTL (5 s por defecto, como Docker)
solo se consulta una vez por ventana; `invalidate_*` fuerza relectura
(refresco manual del Dashboard). Sin red, sin GPU real, sin Qt.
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

from core.monitor import MetricsCollector  # noqa: E402


def _completed(stdout: str, returncode: int = 0) -> SimpleNamespace:
    return SimpleNamespace(stdout=stdout, returncode=returncode)


class GpuMetricsCacheTests(unittest.TestCase):
    def _collector_with_fake_nvidia(self, gpu_ttl: float = 30.0):
        collector = MetricsCollector(gpu_ttl=gpu_ttl)
        calls: list[int] = []
        fake = {
            "utilization": 42.0,
            "temperature": 55.0,
            "memory_used": 1.0,
            "memory_total": 8.0,
            "source": "nvidia",
        }

        def _fake_nvidia():
            calls.append(1)
            return dict(fake)

        collector._get_gpu_nvidia = _fake_nvidia  # type: ignore[method-assign]
        collector._get_gpu_sysfs = lambda: None  # type: ignore[method-assign]
        return collector, calls

    def test_second_call_uses_cache(self) -> None:
        collector, calls = self._collector_with_fake_nvidia()
        first = collector._get_gpu_metrics()
        second = collector._get_gpu_metrics()
        self.assertEqual(first["source"], "nvidia")
        self.assertEqual(second, first)
        self.assertEqual(len(calls), 1)

    def test_invalidate_gpu_forces_reread(self) -> None:
        collector, calls = self._collector_with_fake_nvidia()
        collector._get_gpu_metrics()
        collector.invalidate_gpu()
        collector._get_gpu_metrics()
        self.assertEqual(len(calls), 2)

    def test_zero_ttl_always_rereads(self) -> None:
        collector, calls = self._collector_with_fake_nvidia(gpu_ttl=0.0)
        collector._get_gpu_metrics()
        collector._get_gpu_metrics()
        self.assertEqual(len(calls), 2)

    def test_returned_dict_is_a_copy(self) -> None:
        collector, _calls = self._collector_with_fake_nvidia()
        first = collector._get_gpu_metrics()
        first["utilization"] = -1.0  # mutar lo devuelto no contamina la caché
        self.assertNotEqual(collector._get_gpu_metrics()["utilization"], -1.0)


class TopProcessesGpuCacheTests(unittest.TestCase):
    def _collector_with_fake_run(self, gpu_ttl: float = 30.0):
        collector = MetricsCollector(gpu_ttl=gpu_ttl)
        calls: list[list[str]] = []

        def _fake_run(args, timeout=4.0):
            calls.append(list(args))
            return _completed("4242, juego, 512\n")

        collector._run_command = staticmethod(_fake_run)  # type: ignore[method-assign]
        return collector, calls

    def test_second_call_uses_cache(self) -> None:
        collector, calls = self._collector_with_fake_run()
        first = collector._get_top_processes_gpu()
        second = collector._get_top_processes_gpu()
        self.assertEqual(len(first), 1)
        self.assertEqual(first[0][1], 4242)
        self.assertEqual(second, first)
        self.assertEqual(len(calls), 1)

    def test_invalidate_gpu_forces_reread(self) -> None:
        collector, calls = self._collector_with_fake_run()
        collector._get_top_processes_gpu()
        collector.invalidate_gpu()
        collector._get_top_processes_gpu()
        self.assertEqual(len(calls), 2)


class VramTotalCacheTests(unittest.TestCase):
    def test_cached_permanently_after_first_success(self) -> None:
        collector = MetricsCollector()
        calls: list[int] = []

        def _fake_run(args, timeout=4.0):
            calls.append(1)
            return _completed("8192\n")

        collector._run_command = staticmethod(_fake_run)  # type: ignore[method-assign]
        first = collector._nvidia_total_vram_gb()
        second = collector._nvidia_total_vram_gb()
        self.assertEqual(first, second)
        self.assertEqual(first, 8.0)
        self.assertEqual(len(calls), 1)
        # invalidate_gpu NO borra la VRAM total (propiedad física).
        collector.invalidate_gpu()
        self.assertEqual(collector._nvidia_total_vram_gb(), 8.0)
        self.assertEqual(len(calls), 1)

    def test_failure_is_not_cached(self) -> None:
        collector = MetricsCollector()
        calls: list[int] = []

        def _fake_run(args, timeout=4.0):
            calls.append(1)
            return _completed("", returncode=1)

        collector._run_command = staticmethod(_fake_run)  # type: ignore[method-assign]
        self.assertIsNone(collector._nvidia_total_vram_gb())
        self.assertIsNone(collector._nvidia_total_vram_gb())
        self.assertEqual(len(calls), 2)


class CpuTempCacheTests(unittest.TestCase):
    def _fake_sensors(self, calls: list[int]):
        entry = SimpleNamespace(current=65.0)
        sensors = {"coretemp": [entry]}

        def _read():
            calls.append(1)
            return sensors

        return _read

    def test_second_call_uses_cache(self) -> None:
        calls: list[int] = []
        collector = MetricsCollector(temp_ttl=30.0)
        # create=True: en Windows psutil no expone sensors_temperatures
        # y mock.patch sin él lanzaría AttributeError al parchear.
        with mock.patch("core.monitor.psutil.sensors_temperatures",
                        side_effect=self._fake_sensors(calls), create=True):
            self.assertEqual(collector._get_cpu_temp(), 65.0)
            self.assertEqual(collector._get_cpu_temp(), 65.0)
        self.assertEqual(len(calls), 1)

    def test_invalidate_sensors_forces_reread(self) -> None:
        calls: list[int] = []
        collector = MetricsCollector(temp_ttl=30.0)
        # create=True: en Windows psutil no expone sensors_temperatures
        # y mock.patch sin él lanzaría AttributeError al parchear.
        with mock.patch("core.monitor.psutil.sensors_temperatures",
                        side_effect=self._fake_sensors(calls), create=True):
            collector._get_cpu_temp()
            collector.invalidate_sensors()
            collector._get_cpu_temp()
        self.assertEqual(len(calls), 2)

    def test_none_result_is_cached_too(self) -> None:
        calls: list[int] = []

        def _read():
            calls.append(1)
            return {}

        collector = MetricsCollector(temp_ttl=30.0)
        with mock.patch("core.monitor.psutil.sensors_temperatures",
                        side_effect=_read, create=True):
            self.assertIsNone(collector._get_cpu_temp())
            self.assertIsNone(collector._get_cpu_temp())
        self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
