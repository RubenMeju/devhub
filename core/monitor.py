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

GIB = 1024**3
MIB = 1024**2

#: Tope de procesos devueltos en ``processes`` (payload acotado; en
#: equipos normales hay 150-400 procesos).
MAX_PROCESSES = 500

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

    def __init__(
        self,
        docker_ttl: float = 5.0,
        process_limit: int = 3,
        headset_ttl: float = 30.0,
        gpu_ttl: float = 5.0,
        temp_ttl: float = 5.0,
    ):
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
        # Procesos GPU completos (pid -> (nombre, GB)) cacheados con el
        # mismo TTL que las métricas GPU: de aquí sale ``top_gpu`` y la
        # columna GPU de la tabla de procesos.
        self._gpu_processes_cache: dict[int, tuple[str, float]] | None = None
        self._gpu_processes_last = 0.0
        self._vram_total_cache: float | None = None
        # Caché de nombre de usuario por PID (clave: create_time) para
        # no resolver la cuenta en cada tick de 1,5 s.
        self._user_cache: dict[int, tuple[float, str]] = {}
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
        # E/S de disco agregada (lectura/escritura B/s): delta entre
        # muestras; la primera emite 0/0.
        self._disk_io_prev: tuple[float, int, int] | None = None
        # Interfaz/IP local: cambia rara vez; caché con TTL propio.
        self._net_info_ttl = 30.0
        self._net_info_cache: dict[str, str] | None = None
        self._net_info_last = 0.0

    # ------------------------------------------------------------------
    # Warm-up
    # ------------------------------------------------------------------
    def warmup(self, delay: float = 0.3) -> None:
        """Prime psutil CPU counters so the first per-process read is valid."""
        try:
            try:
                psutil.cpu_percent(interval=None, percpu=True)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                _logger.debug("core/monitor.py:warmup fallo ignorado: %r", exc)
            psutil.cpu_percent(interval=None)
            for proc in psutil.process_iter(["pid"]):
                try:
                    proc.cpu_percent(interval=None)
                except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                    continue
            time.sleep(delay)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            _logger.debug("core/monitor.py:warmup fallo ignorado: %r", exc)

    def _get_cpu_per_core(self) -> list[float]:
        """Uso por núcleo lógico (0-100). Lista vacía si falla."""
        try:
            raw = psutil.cpu_percent(interval=None, percpu=True)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            _logger.debug("core/monitor.py:_get_cpu_per_core fallo ignorado: %r", exc)
            return []
        values: list[float] = []
        try:
            for item in raw:
                try:
                    values.append(max(0.0, min(100.0, float(item))))
                except (TypeError, ValueError):
                    values.append(0.0)
        except TypeError:
            return []
        return values

    def _get_swap_metrics(self) -> dict[str, Any]:
        """Uso de swap (GB y %). Nunca lanza; sin datos -> None."""
        fallback: dict[str, Any] = {
            "swap_percent": None,
            "swap_used_gb": None,
            "swap_total_gb": None,
        }
        try:
            sm = psutil.swap_memory()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            _logger.debug("core/monitor.py:_get_swap_metrics fallo ignorado: %r", exc)
            return fallback
        try:
            return {
                "swap_percent": float(sm.percent),
                "swap_used_gb": round(float(sm.used) / GIB, 1),
                "swap_total_gb": round(float(sm.total) / GIB, 1),
            }
        except (TypeError, ValueError, AttributeError):
            return fallback

    def _get_disk_io_rates(self) -> tuple[float, float]:
        """Tasas agregadas de lectura/escritura de disco en B/s.

        Primera muestra: baseline (0, 0). Deltas negativos (reinicio o
        desbordamiento de contador) se tratan como 0. Nunca lanza.
        """
        try:
            io = psutil.disk_io_counters()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            _logger.debug("core/monitor.py:_get_disk_io_rates fallo ignorado: %r", exc)
            return 0.0, 0.0
        if io is None:
            return 0.0, 0.0
        try:
            read_bytes = max(0, int(getattr(io, "read_bytes", 0) or 0))
            write_bytes = max(0, int(getattr(io, "write_bytes", 0) or 0))
            now = time.monotonic()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            _logger.debug("core/monitor.py:_get_disk_io_rates fallo ignorado: %r", exc)
            return 0.0, 0.0
        prev = self._disk_io_prev
        self._disk_io_prev = (now, read_bytes, write_bytes)
        if prev is None:
            return 0.0, 0.0
        dt = now - prev[0]
        if dt <= 0:
            return 0.0, 0.0
        read_bps = max(0, read_bytes - prev[1]) / dt
        write_bps = max(0, write_bytes - prev[2]) / dt
        return float(read_bps), float(write_bps)

    def _get_net_info(self) -> dict[str, str]:
        """Interfaz activa e IPv4 local con caché de ``_net_info_ttl``."""
        now = time.monotonic()
        if self._net_info_cache is not None and now - self._net_info_last < self._net_info_ttl:
            return dict(self._net_info_cache)
        try:
            from core.netstats import collect_net_info

            info = collect_net_info()
            if not isinstance(info, dict):
                info = {}
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            _logger.debug("core/monitor.py:_get_net_info fallo ignorado: %r", exc)
            info = {}
        result = {
            "interface": str(info.get("interface") or ""),
            "ipv4": str(info.get("ipv4") or ""),
        }
        self._net_info_cache = dict(result)
        self._net_info_last = now
        return result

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
        result = self._run_command(
            [
                "nvidia-smi",
                "--query-gpu=utilization.gpu,temperature.gpu,memory.used,memory.total",
                "--format=csv,noheader,nounits",
            ]
        )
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
    def _process_username(self, proc: Any, pid: int, create_time: float) -> str:
        """Nombre de usuario del proceso con caché por (PID, create_time)."""
        cached = self._user_cache.get(pid)
        if cached is not None and cached[0] == create_time:
            return cached[1]
        try:
            username = str(proc.username() or "")
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            username = ""
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            _logger.debug("core/monitor.py:_process_username fallo ignorado: %r", exc)
            username = ""
        self._user_cache[pid] = (create_time, username)
        return username

    def _get_processes(self, total_ram_bytes: int | None = None) -> list[dict[str, Any]]:
        """Snapshot de todos los procesos legibles (CPU más alta primero).

        Un único ``process_iter`` por tick alimenta tanto la tabla
        completa como ``top_cpu``/``top_ram``: llamar a ``cpu_percent``
        dos veces por proceso y tick duplicaría el delta de tiempo y
        falsearía el porcentaje.
        """
        logical_cpus = psutil.cpu_count(logical=True) or 1
        try:
            total_ram = int(total_ram_bytes or psutil.virtual_memory().total or 0)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            _logger.debug("core/monitor.py:_get_processes fallo ignorado: %r", exc)
            total_ram = 0
        processes: list[dict[str, Any]] = []
        seen: set[int] = set()

        try:
            iterator = psutil.process_iter(
                [
                    "pid",
                    "ppid",
                    "name",
                    "cpu_percent",
                    "memory_info",
                    "status",
                    "num_threads",
                    "create_time",
                ]
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            _logger.debug("core/monitor.py:_get_processes fallo ignorado: %r", exc)
            return []

        for proc in iterator:
            try:
                info = proc.info
                pid = int(info.get("pid") or 0)
                if pid <= 0:
                    continue

                name = str(info.get("name") or f"PID {pid}").strip()
                raw_cpu = info.get("cpu_percent") or 0.0
                try:
                    cpu = max(0.0, float(raw_cpu) / logical_cpus)
                except (TypeError, ValueError):
                    cpu = 0.0

                memory_info = info.get("memory_info")
                try:
                    rss_bytes = float(memory_info.rss) if memory_info is not None else 0.0
                except (AttributeError, TypeError, ValueError):
                    rss_bytes = 0.0
                rss_bytes = max(0.0, rss_bytes)
                rss_gb = rss_bytes / GIB
                memory_percent = rss_bytes / total_ram * 100.0 if total_ram > 0 else 0.0

                try:
                    create_time = float(info.get("create_time") or 0.0)
                except (TypeError, ValueError):
                    create_time = 0.0
                try:
                    ppid = int(info.get("ppid") or 0)
                except (TypeError, ValueError):
                    ppid = 0
                try:
                    num_threads = int(info.get("num_threads") or 0)
                except (TypeError, ValueError):
                    num_threads = 0
                status = str(info.get("status") or "")
                username = self._process_username(proc, pid, create_time)

                processes.append(
                    {
                        "pid": pid,
                        "ppid": ppid,
                        "name": name,
                        "username": username,
                        "status": status,
                        "cpu_percent": cpu,
                        "memory_gb": rss_gb,
                        "memory_percent": memory_percent,
                        "num_threads": num_threads,
                        "create_time": create_time,
                        "gpu_memory_gb": 0.0,
                    }
                )
                seen.add(pid)
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                _logger.debug("core/monitor.py:_get_processes fallo ignorado: %r", exc)
                continue

        # Purga de la caché de usuarios de procesos ya desaparecidos.
        if len(self._user_cache) > len(seen):
            for stale_pid in [p for p in self._user_cache if p not in seen]:
                self._user_cache.pop(stale_pid, None)

        processes.sort(
            key=lambda item: (
                -float(item.get("cpu_percent") or 0.0),
                -float(item.get("memory_gb") or 0.0),
                str(item.get("name") or "").lower(),
                int(item.get("pid") or 0),
            )
        )
        return processes[:MAX_PROCESSES]

    def _split_top_processes(
        self, processes: list[dict[str, Any]]
    ) -> tuple[list[tuple[str, int, float]], list[tuple[str, int, float]]]:
        """Deriva ``top_cpu``/``top_ram`` (sin DevHub) del snapshot completo."""
        by_cpu: list[tuple[str, int, float]] = []
        by_ram: list[tuple[str, int, float]] = []
        for item in processes:
            try:
                pid = int(item.get("pid") or 0)
            except (TypeError, ValueError):
                continue
            if pid <= 0 or pid == self._self_pid:
                continue
            name = str(item.get("name") or f"PID {pid}").strip()
            try:
                cpu = float(item.get("cpu_percent") or 0.0)
            except (TypeError, ValueError):
                cpu = 0.0
            if cpu > 0.0:
                by_cpu.append((name, pid, cpu))
            try:
                rss_gb = float(item.get("memory_gb") or 0.0)
            except (TypeError, ValueError):
                rss_gb = 0.0
            if rss_gb > 0.0:
                by_ram.append((name, pid, rss_gb))

        by_cpu.sort(key=lambda item: item[2], reverse=True)
        by_ram.sort(key=lambda item: item[2], reverse=True)
        return by_cpu[: self.process_limit], by_ram[: self.process_limit]

    def _get_top_processes(
        self,
    ) -> tuple[list[tuple[str, int, float]], list[tuple[str, int, float]]]:
        """Return the top CPU and RAM consumers in a single process scan."""
        return self._split_top_processes(self._get_processes())

    def _nvidia_total_vram_gb(self) -> float | None:
        """VRAM total de la GPU: constante física, caché permanente
        tras la primera lectura con éxito (un subprocess menos)."""
        if self._vram_total_cache is not None:
            return self._vram_total_cache
        result = self._run_command(
            [
                "nvidia-smi",
                "--query-gpu=memory.total",
                "--format=csv,noheader,nounits",
            ]
        )
        if result is None or result.returncode != 0:
            return None
        first = next((line for line in result.stdout.splitlines() if line.strip()), "")
        total_mib = _as_float(first)
        if total_mib is None:
            return None
        self._vram_total_cache = total_mib * MIB / GIB
        return self._vram_total_cache

    def _get_gpu_processes(self) -> dict[int, tuple[str, float]]:
        """Procesos con VRAM (pid -> (nombre, GB)) con caché de ``gpu_ttl``."""
        now = time.monotonic()
        _cache = self._gpu_processes_cache
        _last = self._gpu_processes_last
        if _cache is not None and now - _last < self._gpu_ttl:
            return dict(_cache)
        result = self._collect_gpu_processes()
        self._gpu_processes_cache = dict(result)
        self._gpu_processes_last = now
        return result

    def _get_top_processes_gpu(self) -> list[tuple[str, int, float]]:
        """Top de procesos GPU con caché de ``gpu_ttl`` (la consulta a
        `nvidia-smi` cuesta ~25 ms por tick)."""
        items = [
            (name, pid, memory_gb)
            for pid, (name, memory_gb) in self._get_gpu_processes().items()
            if memory_gb > 0.0
        ]
        items.sort(key=lambda item: item[2], reverse=True)
        return items[: self.process_limit]

    def _collect_gpu_processes(self) -> dict[int, tuple[str, float]]:
        """Return every process using VRAM (NVIDIA only): pid -> (name, GB)."""
        processes: dict[int, tuple[str, float]] = {}

        result = self._run_command(
            [
                "nvidia-smi",
                "--query-compute-apps=pid,process_name,used_memory",
                "--format=csv,noheader,nounits",
            ]
        )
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
                processes[pid] = (name, memory_mib * MIB / GIB)

        if processes:
            return processes

        # Fallback for drivers where --query-compute-apps is empty.
        # NOTE: `nvidia-smi pmon` solo existe en Linux; en Windows el
        # comando falla y _run_command retorna None -> lista vacía (N/A).
        from core.platform_utils import is_windows

        if is_windows():
            return {}
        pmon = self._run_command(["nvidia-smi", "pmon", "-c", "1"])
        if pmon is None or pmon.returncode != 0:
            return {}
        total_gb = self._nvidia_total_vram_gb()
        if not total_gb:
            return {}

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
            processes[pid] = (name, mem_percent / 100.0 * total_gb)

        return processes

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
            self._gpu_processes_cache = None
            self._gpu_processes_last = 0.0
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
                snapshot = {
                    "available": False,
                    "connected": False,
                    "percent": None,
                    "device": "Arctis Nova 5",
                    "source": "none",
                    "needs_tool": False,
                }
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
            "{{.Names}}\t{{.Image}}\t{{.State}}\t{{.Status}}\t"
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
                    containers.append(
                        {
                            "name": name.strip(),
                            "image": image.strip(),
                            "state": state.strip(),
                            "status": status.strip(),
                            "project": project,
                        }
                    )

                containers.sort(key=lambda c: (c["project"].lower(), c["name"].lower()))
                result.update(
                    {
                        "available": True,
                        "projects": sorted(projects, key=str.lower),
                        "containers": containers,
                        "running": sum(1 for c in containers if c["state"] == "running"),
                    }
                )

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

            down, up = self._net_tracker.update(collect_net_counters(), time.monotonic())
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
        swap = self._get_swap_metrics()
        processes = self._get_processes(total_ram_bytes=int(getattr(vm, "total", 0) or 0))
        top_cpu, top_ram = self._split_top_processes(processes)
        gpu_processes = self._get_gpu_processes()
        if gpu_processes:
            for item in processes:
                entry = gpu_processes.get(int(item.get("pid") or 0))
                if entry is not None:
                    item["gpu_memory_gb"] = float(entry[1])
        read_bps, write_bps = self._get_disk_io_rates()
        disk = self._get_disk_metrics()
        if isinstance(disk, dict):
            disk["read_bps"] = read_bps
            disk["write_bps"] = write_bps
        net = self._get_net_rates()
        net.update(self._get_net_info())

        return {
            "timestamp": time.time(),
            "cpu_percent": float(psutil.cpu_percent(interval=None)),
            "cpu_per_core": self._get_cpu_per_core(),
            "cpu_temp": self._get_cpu_temp(),
            "cpu_cores": psutil.cpu_count(logical=True) or 0,
            "ram_percent": float(vm.percent),
            "ram_used_gb": round(vm.used / GIB, 1),
            "ram_total_gb": round(vm.total / GIB, 1),
            "ram_available_gb": round(vm.available / GIB, 1),
            "swap_percent": swap.get("swap_percent"),
            "swap_used_gb": swap.get("swap_used_gb"),
            "swap_total_gb": swap.get("swap_total_gb"),
            "disk_percent": disk.get("percent"),
            "disk_used_gb": disk.get("used_gb"),
            "disk_total_gb": disk.get("total_gb"),
            "disk_free_gb": disk.get("free_gb"),
            "disk_path": disk.get("path"),
            "disk": disk,
            "gpu": self._get_gpu_metrics(),
            "processes": processes,
            "process_count": len(processes),
            "top_cpu": top_cpu,
            "top_ram": top_ram,
            "top_gpu": self._get_top_processes_gpu(),
            "docker": self._get_docker_info(),
            "net": net,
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
        # Suspensión por visibilidad: el Dashboard no está visible y el
        # Administrador de procesos está cerrado (ver set_inactive()).
        # Independiente de _paused: cualquiera de los dos duerme el hilo.
        self._inactive = False

    @property
    def collector(self) -> MetricsCollector:
        return self._collector

    def run(self) -> None:  # noqa: D401 - QThread entry point
        self._collector.warmup()
        while self._running:
            if self._paused or self._inactive:
                # Modo cine o Dashboard oculto: dormir sin recolectar ni
                # emitir (nada de trabajo de fondo compite con el
                # decodificador ni despierta al hilo UI). Sondeo barato
                # cada 250 ms para honrar stop()/set_paused(False)/
                # set_inactive(False) sin esperas largas.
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

    def set_inactive(self, inactive: bool) -> None:
        """Suspende/reanuda la recolección según visibilidad (hilo seguro).

        Independiente de ``set_paused`` (modo cine): con cualquiera de
        los dos activo el hilo no recolecta ni emite. Al volver a activo
        despierta al hilo para emitir de inmediato. Nunca lanza.
        """
        try:
            value = bool(inactive)
            was = self._inactive
            self._inactive = value
            if was and not value and not self._paused:
                self._wake.set()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            _logger.debug("core/monitor.py:set_inactive fallo ignorado: %r", exc)

    @property
    def is_inactive(self) -> bool:
        try:
            return bool(self._inactive)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            _logger.debug("core/monitor.py:is_inactive fallo ignorado: %r", exc)
            return False

    def stop(self) -> None:
        """Stop the thread cooperatively and wait for it to finish."""
        self._running = False
        self._wake.set()
        if self.isRunning():
            self.wait(6000)
