#!/usr/bin/env python3
"""Benchmarks de rendimiento de DevHub (solo desarrollo; no entra en el bundle).

Uso:
    venv/bin/python scripts/perf_bench.py --section monitor
    venv/bin/python scripts/perf_bench.py --section scan --items 1000
    venv/bin/python scripts/perf_bench.py --section gui --seconds 12
    venv/bin/python scripts/perf_bench.py --section all --out /tmp/perf.json

Todos los datos (config, vault, historial, biblioteca sintética) van a un
directorio temporal: nunca se toca el perfil real del usuario. Para la
sección ``gui`` ejecuta con ``QT_QPA_PLATFORM=offscreen`` (o a pantalla
real si quieres medir pintado real; los temporizadores corren igual).
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import statistics
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

_TMP: Path | None = None


def _tmp_root() -> Path:
    global _TMP
    if _TMP is None:
        _TMP = Path(tempfile.mkdtemp(prefix="devhub-perf-"))
        # Aislamiento del perfil real ANTES de importar core.* (las rutas
        # XDG se resuelven al importar/primera llamada según el módulo).
        # Se FUERZAN los overrides DEVHUB_* (no setdefault): en Windows
        # APPDATA/LOCALAPPDATA ya existen y sin esto la sección GUI
        # podría crear/usar la bóveda real del usuario.
        os.environ["XDG_CONFIG_HOME"] = str(_TMP / "config")
        os.environ["XDG_DATA_HOME"] = str(_TMP / "data")
        os.environ["HOME"] = str(_TMP / "home")
        os.environ["DEVHUB_CONFIG_DIR"] = str(_TMP / "config" / "devhub")
        os.environ["DEVHUB_DATA_DIR"] = str(_TMP / "data" / "devhub")
    return _TMP


def bench(fn, repeats: int, warmup: int = 1) -> dict:
    """Mediana/min/media en ms de ``fn()`` repetida ``repeats`` veces."""
    for _ in range(warmup):
        fn()
    samples = []
    for _ in range(repeats):
        t0 = time.perf_counter()
        fn()
        samples.append((time.perf_counter() - t0) * 1000.0)
    samples.sort()
    return {
        "n": repeats,
        "median_ms": round(statistics.median(samples), 3),
        "min_ms": round(samples[0], 3),
        "mean_ms": round(statistics.fmean(samples), 3),
        "p90_ms": round(samples[min(len(samples) - 1, int(len(samples) * 0.9))], 3),
        "samples_ms": [round(s, 3) for s in samples],
    }


def section_monitor(scale: float) -> dict:
    import psutil

    from core.monitor import MetricsCollector

    n_proc = len(psutil.pids())
    col = MetricsCollector()
    col.warmup()
    out: dict = {"process_count": n_proc, "parts": {}}
    parts: list[tuple[str, object, int]] = [
        ("cpu_temp", col._get_cpu_temp, 20),
        ("gpu_nvidia", col._get_gpu_nvidia, 10),
        ("gpu_metrics", col._get_gpu_metrics, 10),
        ("top_processes", col._get_top_processes, 20),
        ("top_processes_gpu", col._get_top_processes_gpu, 10),
        ("nvidia_total_vram", col._nvidia_total_vram_gb, 10),
        ("disk", col._get_disk_metrics, 20),
        ("net_rates", col._get_net_rates, 20),
    ]
    for name, fn, reps in parts:
        reps = max(3, int(reps * scale))
        out["parts"][name] = bench(fn, reps)  # type: ignore[arg-type]

    # Docker: frío (sin caché) vs. caliente (TTL 5 s) y coste efectivo
    # por tick del monitor a 1500 ms.
    def docker_cold():
        col.invalidate_docker()
        return col._get_docker_info()

    out["parts"]["docker_cold"] = bench(docker_cold, max(3, int(8 * scale)))
    out["parts"]["docker_warm"] = bench(col._get_docker_info, max(3, int(20 * scale)))

    def headset_cold():
        col.invalidate_headset()
        return col._get_headset_info()

    out["parts"]["headset_cold"] = bench(headset_cold, max(3, int(8 * scale)))
    out["parts"]["headset_warm"] = bench(col._get_headset_info, max(3, int(20 * scale)))

    out["collect_warmcache"] = bench(col.collect, max(3, int(15 * scale)))
    return out


def section_parse(scale: float) -> dict:
    from core.media_manager import clean_title, is_episode, parse_filename

    names = []
    for i in range(200):
        names.append(f"La Gran Pelicula Numero {i} {1990 + i % 35} 1080p BluRay.mkv")
        names.append(f"Serie Ejemplo S02E{i % 24:02d} Titulo del episodio{i}.mkv")
        names.append(f"Documental.de.la.Naturaleza.4K.WEB-DL.{i}.mkv")

    def run_batch():
        for name in names:
            parse_filename(name)
            clean_title(name)
            is_episode(name)

    batch = bench(run_batch, max(3, int(20 * scale)))
    batch["items_per_batch"] = len(names)
    batch["per_item_median_us"] = round(batch["median_ms"] * 1000.0 / len(names), 2)
    return batch


def section_scan(scale: float, items: int) -> dict:
    from core.media_manager import MediaManager

    root = _tmp_root() / "library"
    movies = root / "Películas"
    series = root / "Series"
    movies.mkdir(parents=True, exist_ok=True)
    series.mkdir(parents=True, exist_ok=True)
    half = items // 2
    for i in range(half):
        (movies / f"Pelicula Numero {i} ({1980 + i % 45}) 1080p.mkv").touch()
        show = series / f"Serie Ejemplo {i % 50}" / "Temporada 1"
        show.mkdir(parents=True, exist_ok=True)
        (show / f"Serie Ejemplo - S01E{i % 24:02d} Episodio {i}.mkv").touch()

    mgr = MediaManager(history_path=_tmp_root() / "hist" / "media_history.json")

    def do_scan():
        movies_out, series_out = mgr.scan_folder(root)
        return len(movies_out) + len(series_out)

    result = bench(do_scan, repeats=max(2, int(3 * scale)), warmup=1)
    result["items_created"] = items
    result["per_item_median_us"] = round(result["median_ms"] * 1000.0 / items, 2)
    return result


def section_vault(scale: float) -> dict:
    from core.vault_manager import KDF_ITERATIONS, VaultManager

    out: dict = {"kdf_iterations": KDF_ITERATIONS}
    salt = os.urandom(16)
    out["derive_key"] = bench(
        lambda: VaultManager._derive_key("contraseña-prueba", salt, KDF_ITERATIONS),
        max(2, int(5 * scale)),
        warmup=1,
    )

    # create+unlock completos sobre fichero temporal (incluye escritura
    # atómica con fsync). unlock tras lock() fuerza una derivación nueva.
    vault_path = _tmp_root() / "vault" / "vault.enc"
    vault_path.parent.mkdir(parents=True, exist_ok=True)

    def create_unlock(i: int):
        vm = VaultManager(vault_path=vault_path.with_name(f"v{i}.enc"))
        vm.create("contraseña-prueba")
        vm.lock()
        vm.unlock("contraseña-prueba")
        return vm

    samples = []
    # No reutilizamos bench(): cada muestra necesita su propio fichero.
    for i in range(max(2, int(5 * scale))):
        t0 = time.perf_counter()
        create_unlock(i)
        samples.append((time.perf_counter() - t0) * 1000.0)
    samples.sort()
    out["create_lock_unlock"] = {
        "n": len(samples),
        "median_ms": round(statistics.median(samples), 1),
        "min_ms": round(samples[0], 1),
        "samples_ms": [round(s, 1) for s in samples],
    }
    return out


def section_history(scale: float, items: int) -> dict:
    from core.media_manager import MediaManager

    path = _tmp_root() / "hist2" / "media_history.json"
    mgr = MediaManager(history_path=path)
    for i in range(items):
        mgr.mark_watched(
            f"/tmp/pelicula-{i}.mkv", f"Pelicula {i}", "movie", progress_ms=1000
        )

    def update_one():
        mgr.mark_watched(
            "/tmp/pelicula-0.mkv", "Pelicula 0", "movie", progress_ms=2000
        )

    result = bench(update_one, max(5, int(20 * scale)), warmup=2)
    result["history_entries"] = items
    result["file_bytes"] = path.stat().st_size if path.exists() else 0
    return result


def section_image(scale: float) -> dict:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage, QImageReader, QPainter

    from core.image_pipeline import _LoadTask  # noqa: F401  (misma ruta que producción)

    # Póster sintético 1200x1800 con gradiente (peor caso habitual TMDB).
    img = QImage(1200, 1800, QImage.Format.Format_RGB32)
    from PySide6.QtGui import QColor

    img.fill(QColor(0x33, 0x66, 0x99))
    painter = QPainter(img)
    for y in range(0, 1800, 60):
        painter.fillRect(0, y, 1200, 60, QColor(0x33 + (y // 60) % 200, 0x66, 0x99))
    painter.end()
    poster = _tmp_root() / "poster.jpg"
    poster.parent.mkdir(parents=True, exist_ok=True)
    img.save(str(poster), "JPEG", 85)

    def via_reader():
        reader = QImageReader(str(poster))
        reader.setScaledSize(reader.size().scaled(300, 450, Qt.AspectRatioMode.KeepAspectRatio))
        image = reader.read()
        return image.size()

    def via_qimage_scaled():
        source = QImage(str(poster))
        return source.scaled(300, 450, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation).size()

    def via_qimage_fast():
        source = QImage(str(poster))
        return source.scaled(300, 450, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.FastTransformation).size()

    reps = max(5, int(20 * scale))
    return {
        "poster_bytes": poster.stat().st_size,
        "reader_scaled_decode": bench(via_reader, reps),
        "qimage_smooth_scaled": bench(via_qimage_scaled, reps),
        "qimage_fast_scaled": bench(via_qimage_fast, reps),
    }


def section_imports(scale: float) -> dict:
    """Tiempo de import de módulos clave (en este mismo proceso; los
    imports se hacen una vez, así que valores orientativos de carga)."""
    import time as _t

    targets = [
        "core.config",
        "core.monitor",
        "core.media_manager",
        "core.vault_manager",
        "ui.theme",
        "ui.dashboard_tab",
        "ui.ocio_tab",
        "ui.player_widget",
        "ui.main_window",
    ]
    out = {}
    for mod in targets:
        t0 = _t.perf_counter()
        __import__(mod)
        out[mod] = round((_t.perf_counter() - t0) * 1000.0, 1)
    return out


def section_gui(seconds: float) -> dict:
    """Construye MainWindow (arranca monitor+tareas+scan diferido) y
    muestrea CPU/RSS/hilos durante ``seconds`` con el event loop activo."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    import psutil
    import threading

    from PySide6.QtCore import QEventLoop, QTimer
    from PySide6.QtWidgets import QApplication

    from core.config import ensure_directories, load_config

    ensure_directories()
    t0 = time.perf_counter()
    app = QApplication(sys.argv)
    t_app = (time.perf_counter() - t0) * 1000.0

    from core.tmdb_worker_registry import TmdbWorkerRegistry
    from ui.main_window import MainWindow

    cfg = load_config()
    cfg.setdefault("media", {})["scan_on_startup"] = False
    # Bóveda pre-creada y DESBLOQUEADA: si no, VaultTab._startup abre el
    # diálogo modal de crear/desbloquear y el bench se queda esperando
    # (comportamiento correcto de la app en primer arranque).
    from core.vault_manager import VaultManager

    vm = VaultManager()
    if vm.is_unlocked:
        pass
    elif vm.exists:
        vm.unlock("perf-bench-password")
    else:
        vm.create("perf-bench-password")
    t0 = time.perf_counter()
    print(f"  [gui] constructing MainWindow...", flush=True)
    win = MainWindow(cfg, vault=vm, tmdb_store=None, worker_registry=TmdbWorkerRegistry(app))
    t_construct = (time.perf_counter() - t0) * 1000.0
    print(f"  [gui] constructed in {t_construct:.1f} ms; showing", flush=True)
    win.show()
    app.processEvents()
    print(f"  [gui] shown; widgets={len(win.findChildren(object))}", flush=True)

    proc = psutil.Process()
    proc.cpu_percent(interval=None)
    samples: list[dict] = []

    def sample():
        samples.append(
            {
                "t_ms": round((time.perf_counter() - t_start) * 1000.0),
                "cpu_percent": proc.cpu_percent(interval=None),
                "rss_mb": round(proc.memory_info().rss / 1048576.0, 1),
                "threads": proc.num_threads(),
                "py_threads": len(threading.enumerate()),
            }
        )

    t_start = time.perf_counter()
    timer = QTimer()
    timer.setInterval(250)
    timer.timeout.connect(sample)
    timer.start()
    loop = QEventLoop()
    QTimer.singleShot(int(seconds * 1000), loop.quit)
    print(f"  [gui] event loop {seconds}s, samples={len(samples)}", flush=True)
    loop.exec()
    timer.stop()
    print(f"  [gui] loop done, samples={len(samples)}", flush=True)

    def agg(key):
        vals = [s[key] for s in samples[3:]] or [s[key] for s in samples]  # descarta warmup
        return {
            "median": round(statistics.median(vals), 2),
            "mean": round(statistics.fmean(vals), 2),
            "max": round(max(vals), 2),
        }

    widget_count = len(win.findChildren(object))
    result = {
        "qapplication_ms": round(t_app, 1),
        "mainwindow_construct_ms": round(t_construct, 1),
        "widget_objects_found": widget_count,
        "tab_count": win.tabs.count(),
        "seconds": seconds,
        "samples": samples,
        "cpu_percent": agg("cpu_percent") if samples else {},
        "rss_mb": agg("rss_mb") if samples else {},
        "threads": agg("threads") if samples else {},
    }
    print("  [gui] shutting down...", flush=True)
    try:
        win.shutdown()
    except Exception:
        pass
    print("  [gui] shutdown done", flush=True)
    win.close()
    app.processEvents()
    return result


SECTIONS = {
    "monitor": lambda a: section_monitor(a.scale),
    "parse": lambda a: section_parse(a.scale),
    "scan": lambda a: section_scan(a.scale, a.items),
    "vault": lambda a: section_vault(a.scale),
    "history": lambda a: section_history(a.scale, a.items),
    "image": lambda a: section_image(a.scale),
    "imports": lambda a: section_imports(a.scale),
    "gui": lambda a: section_gui(a.seconds),
}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--section",
        choices=[*SECTIONS, "all"],
        default="monitor",
    )
    ap.add_argument("--scale", type=float, default=1.0, help="multiplicador de repeticiones")
    ap.add_argument("--items", type=int, default=1000, help="items sintéticos (scan/history)")
    ap.add_argument("--seconds", type=float, default=12.0, help="duración muestreo gui")
    ap.add_argument("--out", help="ruta JSON de salida (además del resumen por stdout)")
    args = ap.parse_args()

    _tmp_root()
    names = list(SECTIONS) if args.section == "all" else [args.section]
    # gui al final: crea QApplication y puede interferir con el resto
    names.sort(key=lambda n: n == "gui")

    results: dict = {
        "environment": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "machine": platform.machine(),
            "cpu_count": os.cpu_count(),
            "tmp_root": str(_tmp_root()),
        },
        "sections": {},
    }
    try:
        import psutil

        results["environment"]["psutil"] = psutil.__version__
    except Exception:
        pass
    try:
        from PySide6.QtCore import qVersion

        results["environment"]["qt"] = qVersion()
    except Exception:
        pass

    for name in names:
        print(f"== {name} ==", flush=True)
        t0 = time.perf_counter()
        try:
            results["sections"][name] = SECTIONS[name](args)
        except Exception as exc:  # informe honesto: sección caída, resto sigue
            results["sections"][name] = {"error": repr(exc)}
            print(f"  ERROR: {exc!r}", flush=True)
            continue
        results["sections"][name]["_wall_ms"] = round((time.perf_counter() - t0) * 1000.0, 1)
        print(f"  ok ({results['sections'][name]['_wall_ms']} ms)", flush=True)

    text = json.dumps(results, indent=2, ensure_ascii=False)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
        print(f"JSON -> {args.out}")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
