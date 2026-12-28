"""Asynchronous hardware, process and Docker monitoring.

``MetricsCollector`` contains all the (blocking) data collection.  The
``MonitorThread`` wraps it in a QThread so the GUI never freezes while
``psutil``, ``nvidia-smi`` or ``docker`` are queried.
"""

from __future__ import annotations

import logging
import os
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

import psutil
from PySide6.QtCore import QThread, Signal

GIB = 1024 ** 3
MIB = 1024 ** 2

_logger = logging.getLogger(__name__)


def _as_float(value: Any) -> float | None:
    """Parse a value coming from sysfs/nvidia-smi, tolerating N/A entries."""
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.upper() in {"N/A", "NA", "[N/A]", "[NOT SUPPORTED]"}:
        return None
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


def _as_int(value: Any) -> int | None:
    number = _as_float(value)
    return int(number) if number is not None else None


def _read_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return None


class MetricsCollector:
    """Collects a complete snapshot of hardware, process and Docker state."""

    def __init__(self, docker_ttl: float = 5.0, process_limit: int = 3,
                 headset_ttl: float = 30.0, gpu_ttl: float = 5.0,
                 temp_ttl: float = 5.0):
        self.process_limit = max(1, process_limit)
        self._docker_ttl = max(0.0, float(docker_ttl))
        self._docker_cache: dict[str, Any] | None = None
        self._docker_last = 0.0
        # Auriculares (Arctis Nova 5 vía HeadsetControl/sysfs): el HID no
        # debe sondearse cada 1,5 s; caché propia de ~30 s.
        self._headset_ttl = max(0.0, float(headset_ttl))
        self._headset_cache: dict[str, Any] | None = None
        self._headset_last = 0.0
        # GPU (nvidia-smi): cada consulta es un subprocess (~25-30 ms);
        # sin TTL se lanzaban 2-3 por tick. Caché de ~5 s como Docker,
        # tanto para las métricas como para el top de procesos GPU.
        # La VRAM total es una propiedad física de la GPU: se cachea
        # para siempre tras la primera lectura con éxito.
        self._gpu_ttl = max(0.0, float(gpu_ttl))
        self._gpu_cache: dict[str, Any] | None = None
        self._gpu_last = 0.0
        self._top_gpu_cache: list[tuple[str, int, float]] | None = None
        self._top_gpu_last = 0.0
        self._vram_total_cache: float | None = None
        # Sensores de temperatura: lectura sysfs por tick (~10 ms);
        # la temperatura de CPU no cambia apreciablemente en 5 s.
        self._temp_ttl = max(0.0, float(temp_ttl))
        self._temp_cache: float | None = None
        self._temp_last = 0.0
        self._temp_cached = False
        self._self_pid = os.getpid()
        # Fase C: tasas de red (B/s por delta entre muestras). El tracker
        # guarda el baseline; la primera muestra emite 0/0.
        self._net_tracker: Any = None

    # ------------------------------------------------------------------
    # Warm-up
    # ------------------------------------------------------------------
    def warmup(self, delay: float = 0.3) -> None:
        """Prime psutil CPU counters so the first per-process read is valid."""
        try:
            psutil.cpu_percent(interval=None)
            for proc in psutil.process_iter(["pid"]):
                try:
                    proc.cpu_percent(interval=None)
                except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                    continue
            time.sleep(delay)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            _logger.debug("core/monitor.py:warmup fallo ignorado: %r", exc)

    # ------------------------------------------------------------------
    # Temperatures and GPU
    # ------------------------------------------------------------------
    def _get_cpu_temp(self) -> float | None:
        """Return the best available CPU package/core temperature in °C.

        Cachea el resultado (también `None`) durante ``temp_ttl``: las
        lecturas sysfs cuestan ~10 ms por tick y la temperatura no
        cambia apreciablemente en esa ventana.
        """
        now = time.monotonic()
        if self._temp_cached and now - self._temp_last < self._temp_ttl:
            return self._temp_cache
        result = self._read_cpu_temp_once()
        self._temp_cache = result
        self._temp_last = now
        self._temp_cached = True
        return result

    def _read_cpu_temp_once(self) -> float | None:
        try:
            sensors = psutil.sensors_temperatures()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            _logger.debug("core/monitor.py:_read_cpu_temp_once fallo ignorado: %r", exc)
            return None
        if not sensors:
            return None

        preferred = ("coretemp", "k10temp", "zenpower", "cpu_thermal", "acpitz")
        for key in preferred:
            for name, entries in sensors.items():
                if key not in name.lower():
                    continue
                values = [
                    entry.current
                    for entry in entries
                    if entry.current is not None and entry.current > 0
                ]
                if values:
                    return float(max(values))

        # Last resort: any sensor reporting a reasonable value.
        for entries in sensors.values():
            for entry in entries:
                if entry.current is not None and entry.current > 0:
                    return float(entry.current)
        return None

    @staticmethod
    def _run_command(args: list[str], timeout: float = 4.0) -> subprocess.CompletedProcess | None:
        try:
            return subprocess.run(  # noqa: S603 - argv interno fijo, sin shell
                args, capture_output=True, text=True, timeout=timeout, check=False
            )
        except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
            return None

    def _get_gpu_nvidia(self) -> dict[str, Any] | None:
        """Read utilization, temperature and VRAM usage from nvidia-smi."""
        result = self._run_command([
            "nvidia-smi",
            "--query-gpu=utilization.gpu,temperature.gpu,memory.used,memory.total",
            "--format=csv,noheader,nounits",
        ])
        if result is None or result.returncode != 0:
            return None

        lines = [line for line in result.stdout.splitlines() if line.strip()]
        if not lines:
            return None
        parts = [part.strip() for part in lines[0].split(",")]
        if len(parts) < 4:
            return None

        utilization = _as_float(parts[0])
        temperature = _as_float(parts[1])
        used_mib = _as_float(parts[2])
        total_mib = _as_float(parts[3])

        if utilization is None and temperature is None and total_mib is None:
            return None

        return {
            "utilization": utilization,
            "temperature": temperature,
            "memory_used": (used_mib * MIB / GIB) if used_mib is not None else None,
            "memory_total": (total_mib * MIB / GIB) if total_mib is not None else None,
            "source": "nvidia",
        }

    def _get_gpu_sysfs(self) -> dict[str, Any] | None:
        """Best-effort GPU data for AMD/Intel via /sys/class/drm (Linux only)."""
        from core.platform_utils import is_windows

        if is_windows():
            # Sin equivalente implementado en Windows (fase 2): N/A elegante.
            return None
        try:
            devices = sorted(Path("/sys/class/drm").glob("card[0-9]*/device"))
        except OSError:
            return None

        for device in devices:
            temperature = None
            try:
                for hwmon in sorted((device / "hwmon").glob("hwmon*")):
                    raw = _as_float(_read_text(hwmon / "temp1_input"))
                    if raw is not None and raw > 0:
                        temperature = raw / 1000.0
                        break
            except OSError:
                pass

            utilization = _as_float(_read_text(device / "gpu_busy_percent"))
            used_bytes = _as_float(_read_text(device / "mem_info_vram_used"))
            total_bytes = _as_float(_read_text(device / "mem_info_vram_total"))

            if temperature is None and utilization is None and used_bytes is None:
                continue

            return {
                "utilization": utilization,
                "temperature": temperature,
                "memory_used": (used_bytes / GIB) if used_bytes is not None else None,
                "memory_total": (total_bytes / GIB) if total_bytes is not None else None,
                "source": "amd_intel",
            }
        return None

    def _get_gpu_metrics(self) -> dict[str, Any]:
        """Métricas GPU con caché de ``gpu_ttl`` (evita 1-2 subprocess
        `nvidia-smi` por tick). Devuelve una copia de la caché."""
        now = time.monotonic()
        # Snapshot por referencia local única: invalidate_gpu() desde
        # el hilo GUI pone la caché a None entre el chequeo y la copia
        # (dict(None) tragado como error de métricas). Una sola lectura
        # elimina la ventana.
        _cache = self._gpu_cache
        _last = self._gpu_last
        if _cache is not None and now - _last < self._gpu_ttl:
            return dict(_cache)
        gpu = self._get_gpu_nvidia()
        if gpu is None:
            gpu = self._get_gpu_sysfs()
        if gpu is None:
            gpu = {
                "utilization": None,
                "temperature": None,
                "memory_used": None,
                "memory_total": None,
                "source": "na",
            }
        self._gpu_cache = dict(gpu)
        self._gpu_last = now
        return gpu

    # ------------------------------------------------------------------
    # Processes
    # ------------------------------------------------------------------
    def _get_top_processes(self) -> tuple[list[tuple[str, int, float]], list[tuple[str, int, float]]]:
        """Return the top CPU and RAM consumers in a single process scan."""
        logical_cpus = psutil.cpu_count(logical=True) or 1
        by_cpu: list[tuple[str, int, float]] = []
        by_ram: list[tuple[str, int, float]] = []

        try:
            iterator = psutil.process_iter(["pid", "name", "cpu_percent", "memory_info"])
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            _logger.debug("core/monitor.py:_get_top_processes fallo ignorado: %r", exc)
            return [], []

        for proc in iterator:
            try:
                info = proc.info
                pid = int(info.get("pid") or 0)
                if pid <= 0 or pid == self._self_pid:
                    continue

                name = (info.get("name") or f"PID {pid}").strip()
                raw_cpu = info.get("cpu_percent") or 0.0
                cpu = max(0.0, float(raw_cpu) / logical_cpus)
                if cpu > 0.0:
                    by_cpu.append((name, pid, cpu))

                memory_info = info.get("memory_info")
                rss_gb = (
                    memory_info.rss / GIB if memory_info is not None else 0.0
                )
                if rss_gb > 0.0:
                    by_ram.append((name, pid, rss_gb))
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                _logger.debug("core/monitor.py:_get_top_processes fallo ignorado: %r", exc)
                continue

        by_cpu.sort(key=lambda item: item[2], reverse=True)
        by_ram.sort(key=lambda item: item[2], reverse=True)
        return by_cpu[: self.process_limit], by_ram[: self.process_limit]

    def _nvidia_total_vram_gb(self) -> float | None:
        """VRAM total de la GPU: constante física, caché permanente
        tras la primera lectura con éxito (un subprocess menos)."""
        if self._vram_total_cache is not None:
            return self._vram_total_cache
        result = self._run_command([
            "nvidia-smi",
            "--query-gpu=memory.total",
            "--format=csv,noheader,nounits",
        ])
        if result is None or result.returncode != 0:
            return None
        first = next((line for line in result.stdout.splitlines() if line.strip()), "")
        total_mib = _as_float(first)
        if total_mib is None:
            return None
        self._vram_total_cache = total_mib * MIB / GIB
        return self._vram_total_cache

    def _get_top_processes_gpu(self) -> list[tuple[str, int, float]]:
        """Top de procesos GPU con caché de ``gpu_ttl`` (la consulta a
        `nvidia-smi` cuesta ~25 ms por tick)."""
        now = time.monotonic()
        _top_cache = self._top_gpu_cache
        _top_last = self._top_gpu_last
        if (
            _top_cache is not None
            and now - _top_last < self._gpu_ttl
        ):
            return list(_top_cache)
        result = self._collect_top_processes_gpu()
        self._top_gpu_cache = list(result)
        self._top_gpu_last = now
        return result

    def _collect_top_processes_gpu(self) -> list[tuple[str, int, float]]:
        """Return the processes using the most VRAM (NVIDIA only)."""
        processes: list[tuple[str, int, float]] = []

        result = self._run_command([
            "nvidia-smi",
            "--query-compute-apps=pid,process_name,used_memory",
            "--format=csv,noheader,nounits",
        ])
        if result is not None and result.returncode == 0:
            for line in result.stdout.splitlines():
                if not line.strip():
                    continue
                parts = [part.strip() for part in line.split(",")]
                if len(parts) < 3:
                    continue
                pid = _as_int(parts[0])
                memory_mib = _as_float(parts[2])
                if pid is None or memory_mib is None or memory_mib <= 0:
                    continue
                name = os.path.basename(parts[1].strip().strip('"')) or f"PID {pid}"
                processes.append((name, pid, memory_mib * MIB / GIB))

        if processes:
            processes.sort(key=lambda item: item[2], reverse=True)
            return processes[: self.process_limit]

        # Fallback for drivers where --query-compute-apps is empty.
        # NOTE: `nvidia-smi pmon` solo existe en Linux; en Windows el
        # comando falla y _run_command retorna None -> lista vacía (N/A).
        from core.platform_utils import is_windows

        if is_windows():
            return []
        pmon = self._run_command(["nvidia-smi", "pmon", "-c", "1"])
        if pmon is None or pmon.returncode != 0:
            return []
        total_gb = self._nvidia_total_vram_gb()
        if not total_gb:
            return []

        for line in pmon.stdout.splitlines():
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            parts = line.split()
            # gpu, pid, type, sm%, mem%, enc%, dec%, jpg%, ofa%, command...
            if len(parts) < 10:
                continue
            pid = _as_int(parts[1])
            mem_percent = _as_float(parts[4])
            if pid is None or mem_percent is None or mem_percent <= 0:
                continue
            name = os.path.basename(" ".join(parts[9:]).strip()) or f"PID {pid}"
            processes.append((name, pid, mem_percent / 100.0 * total_gb))

        processes.sort(key=lambda item: item[2], reverse=True)
        return processes[: self.process_limit]

    # ------------------------------------------------------------------
    # Docker
    # ------------------------------------------------------------------
    def invalidate_docker(self) -> None:
        """Olvida la caché de Docker para que el próximo collect() consulte
        de nuevo (Fase D: refresco tras una acción). Nunca lanza."""
        try:
            self._docker_last = 0.0
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            _logger.debug("core/monitor.py:invalidate_docker fallo ignorado: %r", exc)

    def invalidate_headset(self) -> None:
        """Olvida la caché de auriculares (forzar relectura). Nunca lanza."""
        try:
            self._headset_last = 0.0
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            _logger.debug("core/monitor.py:invalidate_headset fallo ignorado: %r", exc)

    def invalidate_gpu(self) -> None:
        """Olvida las cachés de GPU (métricas y top de procesos) para
        forzar reconsulta a `nvidia-smi`. La VRAM total cacheada se
        conserva: es una propiedad física de la GPU. Nunca lanza."""
        try:
            self._gpu_cache = None
            self._gpu_last = 0.0
            self._top_gpu_cache = None
            self._top_gpu_last = 0.0
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            _logger.debug("core/monitor.py:invalidate_gpu fallo ignorado: %r", exc)

    def invalidate_sensors(self) -> None:
        """Olvida la caché de temperatura de CPU (forzar relectura).
        Nunca lanza."""
        try:
            self._temp_cached = False
            self._temp_last = 0.0
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            _logger.debug("core/monitor.py:invalidate_sensors fallo ignorado: %r", exc)

    def _get_headset_info(self) -> dict[str, Any]:
        """Batería Arctis Nova 5 con caché de ~30 s. Nunca lanza."""
        now = time.monotonic()
        _hs_cache = self._headset_cache
        _hs_last = self._headset_last
        if _hs_cache is not None and now - _hs_last < self._headset_ttl:
            # Copia: el llamante no debe poder mutar la caché.
            return dict(_hs_cache)
        try:
            from core.headset_battery import get_headset_snapshot

            snapshot = get_headset_snapshot()
            if not isinstance(snapshot, dict):
                snapshot = {}
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            _logger.debug("core/monitor.py:_get_headset_info fallo ignorado: %r", exc)
            snapshot = {}
        if not snapshot:
            try:
                from core.headset_battery import empty_snapshot

                snapshot = empty_snapshot("off")
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                _logger.debug("core/monitor.py:_get_headset_info fallo ignorado: %r", exc)
                snapshot = {"available": False, "connected": False,
                            "percent": None, "device": "Arctis Nova 5",
                            "source": "none", "needs_tool": False}
        # Solo muestras frescas (fuera de caché): diagnóstico de
        # transiciones on/off con lecturas residuales.
        try:
            _logger.debug(
                "headset fresh: available=%s connected=%s percent=%s "
                "charging=%s source=%s raw_status=%s read_at=%s",
                snapshot.get("available"),
                snapshot.get("connected"),
                snapshot.get("percent"),
                snapshot.get("charging"),
                snapshot.get("source"),
                snapshot.get("raw_status"),
                snapshot.get("read_at"),
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            _logger.debug("core/monitor.py:_get_headset_info fallo ignorado: %r", exc)
        self._headset_cache = dict(snapshot)
        self._headset_last = now
        return dict(snapshot)

    def _get_docker_info(self) -> dict[str, Any]:
        """List Docker containers grouped by compose project (briefly cached)."""
        now = time.monotonic()
        if self._docker_cache is not None and now - self._docker_last < self._docker_ttl:
            return self._docker_cache

        result: dict[str, Any] = {
            "available": False,
            "projects": [],
            "containers": [],
            "running": 0,
            "error": None,
        }

        fmt = (
            '{{.Names}}\t{{.Image}}\t{{.State}}\t{{.Status}}\t'
            '{{.Label "com.docker.compose.project"}}'
        )
        try:
            proc = subprocess.run(  # noqa: S603 - argv interno fijo, sin shell
                ["docker", "ps", "-a", "--format", fmt],  # noqa: S607 - binario fijo del sistema
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
        except FileNotFoundError:
            result["error"] = "Docker no está instalado."
        except subprocess.TimeoutExpired:
            result["error"] = "Docker no respondió a tiempo."
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            _logger.debug("core/monitor.py:_get_docker_info fallo ignorado: %r", exc)
            result["error"] = f"No se pudo consultar Docker: {exc}"
        else:
            if proc.returncode != 0:
                stderr = (proc.stderr or "").strip()
                result["error"] = stderr[:512] or "No se pudo consultar Docker."
            else:
                containers: list[dict[str, str]] = []
                projects: set[str] = set()
                for line in proc.stdout.splitlines():
                    if not line.strip():
                        continue
                    parts = line.split("\t")
                    while len(parts) < 5:
                        parts.append("")
                    name, image, state, status, project = parts[:5]
                    project = project.strip() or "(sin proyecto)"
                    projects.add(project)
                    containers.append({
                        "name": name.strip(),
                        "image": image.strip(),
                        "state": state.strip(),
                        "status": status.strip(),
                        "project": project,
                    })

                containers.sort(key=lambda c: (c["project"].lower(), c["name"].lower()))
                result.update({
                    "available": True,
                    "projects": sorted(projects, key=str.lower),
                    "containers": containers,
                    "running": sum(1 for c in containers if c["state"] == "running"),
                })

        self._docker_cache = result
        self._docker_last = now
        return result

    def _get_disk_metrics(self) -> dict[str, Any]:
        """Uso del disco del sistema (raíz). Nunca lanza; sin datos -> None."""
        fallback = {
            "percent": None,
            "used_gb": None,
            "total_gb": None,
            "free_gb": None,
            "path": None,
        }
        try:
            anchor = os.path.abspath(os.sep)  # "/" en Linux, "C:\\" en Windows
            try:
                usage = psutil.disk_usage(anchor)
                path = anchor
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                _logger.debug("core/monitor.py:_get_disk_metrics fallo ignorado: %r", exc)
                try:
                    usage = psutil.disk_usage("/")
                    path = "/"
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    _logger.debug("core/monitor.py:_get_disk_metrics fallo ignorado: %r", exc)
                    return fallback
            try:
                percent = max(0.0, min(100.0, float(usage.percent)))
            except (TypeError, ValueError):
                percent = None
            try:
                total_gb = round(float(usage.total) / GIB, 1)
                used_gb = round(float(usage.used) / GIB, 1)
                free_gb = round(float(usage.free) / GIB, 1)
            except (TypeError, ValueError, AttributeError):
                return {**fallback, "percent": percent, "path": path}
            return {
                "percent": percent,
                "used_gb": used_gb,
                "total_gb": total_gb,
                "free_gb": free_gb,
                "path": path,
            }
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            _logger.debug("core/monitor.py:_get_disk_metrics fallo ignorado: %r", exc)
            return fallback

    def _get_net_rates(self) -> dict[str, Any]:
        """Tasas de subida/bajada en B/s. Nunca lanza; sin datos -> 0/0."""
        try:
            if self._net_tracker is None:
                from core.netstats import NetRateTracker

                self._net_tracker = NetRateTracker()
            from core.netstats import collect_net_counters

            down, up = self._net_tracker.update(
                collect_net_counters(), time.monotonic()
            )
            return {"down_bps": max(0.0, float(down)), "up_bps": max(0.0, float(up))}
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            _logger.debug("core/monitor.py:_get_net_rates fallo ignorado: %r", exc)
            return {"down_bps": 0.0, "up_bps": 0.0}

    # ------------------------------------------------------------------
    # Snapshot
    # ------------------------------------------------------------------
    def collect(self) -> dict[str, Any]:
        """Collect a complete metrics snapshot."""
        vm = psutil.virtual_memory()
        top_cpu, top_ram = self._get_top_processes()
        disk = self._get_disk_metrics()

        return {
            "timestamp": time.time(),
            "cpu_percent": float(psutil.cpu_percent(interval=None)),
            "cpu_temp": self._get_cpu_temp(),
            "cpu_cores": psutil.cpu_count(logical=True) or 0,
            "ram_percent": float(vm.percent),
            "ram_used_gb": round(vm.used / GIB, 1),
            "ram_total_gb": round(vm.total / GIB, 1),
            "ram_available_gb": round(vm.available / GIB, 1),
            "disk_percent": disk.get("percent"),
            "disk_used_gb": disk.get("used_gb"),
            "disk_total_gb": disk.get("total_gb"),
            "disk_free_gb": disk.get("free_gb"),
            "disk_path": disk.get("path"),
            "disk": disk,
            "gpu": self._get_gpu_metrics(),
            "top_cpu": top_cpu,
            "top_ram": top_ram,
            "top_gpu": self._get_top_processes_gpu(),
            "docker": self._get_docker_info(),
            "net": self._get_net_rates(),
            "headset": self._get_headset_info(),
        }


class MonitorThread(QThread):
    """Background thread that emits fresh metrics every ``interval_ms``."""

    metrics_ready = Signal(dict)
    error = Signal(str)

    def __init__(
        self,
        interval_ms: int = 1500,
        collector: MetricsCollector | None = None,
        parent=None,
    ):
        super().__init__(parent)
        self._interval_s = max(0.25, interval_ms / 1000.0)
        self._collector = collector or MetricsCollector()
        self._running = True
        self._wake = threading.Event()
        # Modo cine (FS + Playing/Paused): el hilo duerme sin recolectar
        # ni emitir; ver set_paused(). False por defecto.
        self._paused = False

    @property
    def collector(self) -> MetricsCollector:
        return self._collector

    def run(self) -> None:  # noqa: D401 - QThread entry point
        self._collector.warmup()
        while self._running:
            if self._paused:
                # Modo cine: dormir sin recolectar ni emitir (nada de
                # trabajo de fondo compite con el decodificador ni
                # despierta al hilo UI). Sondeo barato cada 250 ms para
                # honrar stop()/set_paused(False) sin esperas largas.
                if self._wake.wait(0.25):
                    self._wake.clear()
                continue
            self._collect_once()
            if not self._running:
                break
            self._wake.wait(self._interval_s)
            self._wake.clear()

    def _collect_once(self) -> None:
        if not self._running:
            return
        try:
            metrics = self._collector.collect()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            _logger.debug("core/monitor.py:_collect_once fallo ignorado: %r", exc)
            self.error.emit(f"Error al recopilar métricas: {exc}")
            return
        if self._running:
            self.metrics_ready.emit(metrics)

    def request_update(self) -> None:
        """Ask the thread to refresh immediately (used by the UI button)."""
        if self.isRunning():
            self._wake.set()

    def set_interval_ms(self, interval_ms: int) -> None:
        """Cambia la cadencia de muestreo en caliente (hilo seguro).

        No despierta al hilo a propósito: el nuevo intervalo aplica
        desde el siguiente ciclo. Nunca lanza. (En modo cine se usa
        `set_paused` en lugar de relajar la cadencia: ver más abajo.)
        """
        try:
            self._interval_s = min(30.0, max(0.25, float(interval_ms) / 1000.0))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            _logger.debug("core/monitor.py:set_interval_ms fallo ignorado: %r", exc)

    def set_paused(self, paused: bool) -> None:
        """Suspende/reanuda la recolección (modo cine, hilo seguro).

        Pausado el hilo no recolecta, no emite `metrics_ready` y por
        tanto el dashboard no repinta: cero trabajo de fondo mientras
        hay vídeo a pantalla completa. Al reanudar despierta al hilo
        para que emita en el siguiente ciclo de inmediato. Nunca lanza.
        """
        try:
            self._paused = bool(paused)
            if not self._paused:
                self._wake.set()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            _logger.debug("core/monitor.py:set_paused fallo ignorado: %r", exc)

    @property
    def is_paused(self) -> bool:
        try:
            return bool(self._paused)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            _logger.debug("core/monitor.py:is_paused fallo ignorado: %r", exc)
            return False

    def stop(self) -> None:
        """Stop the thread cooperatively and wait for it to finish."""
        self._running = False
        self._wake.set()
        if self.isRunning():
            self.wait(6000)
