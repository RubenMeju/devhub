"""Capturas de las pestañas para el README (solo desarrollo, no se distribuye).

Genera ``docs/screenshots/{dashboard,actividad,boveda,ocio}.png`` con un
perfil temporal y datos 100 % ficticios:

- ``HOME``/XDG apuntan a un temporal creado antes del primer import de
  ``core.*`` (``DATA_DIR`` se congela al importar ``core.config``).
- Sin red: monitor/drives parcheados a no-op (patrón de
  ``tests/test_activity_navigation.py``), latencia y weather desactivados,
  novedades TMDB en no-op, y la Actividad con throttles marcados para que
  nunca ejecute el ``collect()`` síncrono real (``ui/opencode_tab.py:322``).
- Bóveda demo creada en el temporal (contraseña ficticia); la captura es la
  vista bloqueada. La etiqueta con la ruta absoluta del temporal se
  sustituye por texto genérico antes de capturar.
- Biblioteca Ocio demo: ficheros vacíos con nombres parseables + pósters
  ``QImage`` sintéticos sidecar (sin arte de terceros).

Uso:
    venv/bin/python scripts/capture_screenshots.py [--only dashboard,ocio]
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

OUTPUT_DIR = PROJECT_ROOT / "docs" / "screenshots"

# Tamaño de captura por pestaña (lógico, escala 1:1).
SIZES = {
    # El Dashboard rediseñado cabe sin scroll a 1280x820 (todo visible);
    # se captura a ese tamaño para que llene el marco del README.
    "dashboard": (1280, 820),
    # 950 de alto: a 800 el pliegue corta el placeholder de detalle.
    "actividad": (1280, 950),
    "boveda": (1280, 800),
    "ocio": (1440, 900),
}


def _prepare_environment() -> Path:
    """Fija el entorno ANTES de importar core.*/ui.* y devuelve el temporal."""
    root = Path(tempfile.mkdtemp(prefix="devhub-shots-"))
    home = root / "home"
    config_home = home / ".config"
    data_home = home / ".local" / "share"
    for path in (config_home / "devhub", data_home / "devhub"):
        path.mkdir(parents=True, exist_ok=True)
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    os.environ["QT_SCALE_FACTOR"] = "1"
    os.environ["TZ"] = "UTC"
    os.environ["HOME"] = str(home)
    os.environ["XDG_CONFIG_HOME"] = str(config_home)
    os.environ["XDG_DATA_HOME"] = str(data_home)
    os.environ["DEVHUB_CONFIG_DIR"] = str(config_home / "devhub")
    os.environ["DEVHUB_DATA_DIR"] = str(data_home / "devhub")
    return root


def _seed_config(tmp_root: Path) -> dict:
    """Escribe config.json demo en el temporal y lo recarga ya fusionado."""
    import copy
    import json

    from core.config import CONFIG_FILE, DEFAULT_CONFIG, load_config

    config = copy.deepcopy(DEFAULT_CONFIG)
    demo_media = tmp_root / "demo-media"
    config["close_to_tray"] = False
    config["window"] = {
        "width": 1280,
        "height": 800,
        "min_width": 850,
        "min_height": 600,
    }
    config["ui"] = {"theme": "dark", "density": "comfortable"}
    config["notifications"] = {"enabled": False, "expire_ms": 8000}
    config["update_check"]["auto_check_enabled"] = False
    config["network"] = {"ping_enabled": False, "ping_host": "", "ping_port": 443}
    config["weather"]["enabled"] = False
    config["weather"]["update_on_open"] = False
    config["media"].update(
        {
            "movies_folder": str(demo_media / "peliculas"),
            "series_folder": str(demo_media / "series"),
            "music_folder": "",
            "download_folders": [],
            "scan_on_startup": True,
        }
    )
    CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(json.dumps(config, indent=2, ensure_ascii=False), encoding="utf-8")
    return load_config()


def _seed_opencode_cache() -> None:
    """Caché de sesiones OpenCode ficticia (dentro del filtro «7 días»)."""
    import json
    from datetime import datetime, timedelta, timezone

    from core.config import DATA_DIR

    now = datetime.now(timezone.utc)

    def record(sid: str, title: str, project: str, hours_ago: float) -> dict:
        updated = now - timedelta(hours=hours_ago)
        return {
            "id": sid,
            "source": "opencode",
            "title": title,
            "project": project,
            "directory": "/demo/proyecto",
            "model_id": "demo-model",
            "provider_id": "opencode",
            "agent": "build",
            "created_at": (updated - timedelta(hours=2)).replace(microsecond=0).isoformat(),
            "updated_at": updated.replace(microsecond=0).isoformat(),
            "tokens_input": 12000,
            "tokens_output": 3400,
            "tokens_reasoning": 800,
            "tokens_cache_read": 45000,
            "tokens_cache_write": 0,
            "cost_estimate": 0.0,
        }

    sessions = {
        "demo-1": record("demo-1", "Refactor del panel de métricas", "devhub-demo", 2),
        "demo-2": record("demo-2", "Corregir el escaneo de biblioteca", "devhub-demo", 26),
        "demo-3": record("demo-3", "Añadir atajos de teclado", "otra-app-demo", 50),
        "demo-4": record("demo-4", "Revisar textos de la interfaz", "devhub-demo", 90),
        "demo-5": record("demo-5", "Prototipo de estadísticas", "otra-app-demo", 150),
    }
    path = Path(DATA_DIR) / "opencode_sessions.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "version": 1,
                "synced_at": now.replace(microsecond=0).isoformat(),
                "sessions": sessions,
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def _seed_demo_vault() -> None:
    """Bóveda demo bloqueada en el temporal (contraseña ficticia)."""
    from core.vault_manager import VaultManager

    VaultManager().create("contrasena-demo-solo-capturas")


# (título, año, color1, color2) de los pósters sintéticos de la biblioteca demo.
_MOVIES = [
    ("La casa del faro", 2024, (18, 64, 84), (45, 130, 160)),
    ("Medianoche en el puerto", 2023, (32, 34, 84), (96, 84, 180)),
    ("El último tren", 2025, (96, 44, 24), (196, 110, 52)),
    ("Jardín de invierno", 2022, (28, 78, 46), (84, 160, 100)),
    ("Códice secreto", 2024, (66, 30, 88), (150, 84, 180)),
    ("Horizonte perdido", 2021, (52, 62, 78), (130, 150, 180)),
]
_SERIES = [
    ("Mareas del sur", [(1, 1), (1, 2), (1, 3)], (14, 72, 96), (52, 150, 170)),
    ("El taller de Leo", [(1, 1), (1, 2)], (110, 74, 28), (210, 150, 66)),
]


def _poster_image(title: str, color1: tuple, color2: tuple):
    """Póster sintético 400×600: degradado + inicial + título (sin arte real)."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QColor, QFont, QImage, QLinearGradient, QPainter

    image = QImage(400, 600, QImage.Format.Format_RGB32)
    gradient = QLinearGradient(0, 0, 400, 600)
    gradient.setColorAt(0.0, QColor(*color1))
    gradient.setColorAt(1.0, QColor(*color2))
    image.fill(QColor(*color1))
    painter = QPainter(image)
    painter.fillRect(image.rect(), gradient)
    painter.setPen(QColor(255, 255, 255, 220))
    font = QFont("Noto Sans", 150, QFont.Weight.Bold)
    painter.setFont(font)
    painter.drawText(image.rect(), Qt.AlignmentFlag.AlignCenter, title[0].upper())
    font = QFont("Noto Sans", 27, QFont.Weight.Bold)
    painter.setFont(font)
    rect = image.rect().adjusted(24, 0, -24, -40)
    painter.drawText(
        rect,
        Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignHCenter | Qt.TextFlag.TextWordWrap,
        title,
    )
    painter.end()
    return image


def _seed_media_library(tmp_root: Path) -> None:
    """Biblioteca demo: ficheros vacíos parseables + pósters sidecar JPG."""
    movies_dir = tmp_root / "demo-media" / "peliculas"
    series_dir = tmp_root / "demo-media" / "series"
    movies_dir.mkdir(parents=True, exist_ok=True)
    series_dir.mkdir(parents=True, exist_ok=True)

    for title, year, color1, color2 in _MOVIES:
        stem = f"{title} ({year})"
        (movies_dir / f"{stem}.mkv").touch()
        image = _poster_image(title, color1, color2)
        image.save(str(movies_dir / f"{stem}.jpg"), "JPG", 85)

    for show, episodes, color1, color2 in _SERIES:
        image = _poster_image(show, color1, color2)
        for season, episode in episodes:
            stem = f"{show} S{season:02d}E{episode:02d}"
            (series_dir / f"{stem}.mkv").touch()
            image.save(str(series_dir / f"{stem}.jpg"), "JPG", 85)


def _pump_until(app, condition, timeout_s: float = 25.0) -> bool:
    """Bombea eventos hasta que ``condition()`` sea cierta o expire el plazo."""
    import time

    from PySide6.QtCore import QElapsedTimer

    timer = QElapsedTimer()
    timer.start()
    while timer.elapsed() < int(timeout_s * 1000):
        app.processEvents()
        try:
            if condition():
                return True
        except Exception:
            pass
        time.sleep(0.01)
    app.processEvents()
    try:
        return bool(condition())
    except Exception:
        return False


def _grab(window, name: str) -> Path:
    """Captura la ventana, valida el píxmap y guarda el PNG."""
    from PySide6.QtCore import QRect

    pixmap = window.grab()
    assert not pixmap.isNull(), f"{name}: grab() devolvió un píxmap nulo"
    expected = window.size()
    assert (pixmap.width(), pixmap.height()) == (expected.width(), expected.height()), (
        f"{name}: tamaño inesperado {pixmap.width()}x{pixmap.height()} "
        f"!= {expected.width()}x{expected.height()}"
    )
    # Autochequeo: el lienzo no puede ser plano (offscreen mudo).
    image = pixmap.toImage().copy(QRect(0, 0, pixmap.width(), pixmap.height()))
    colors = set()
    for x in range(0, image.width(), 23):
        for y in range(0, image.height(), 23):
            colors.add(image.pixel(x, y))
    assert len(colors) > 20, f"{name}: imagen sospechosamente plana ({len(colors)} colores)"
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUTPUT_DIR / f"{name}.png"
    assert pixmap.save(str(out), "PNG"), f"{name}: no se pudo guardar {out}"
    print(
        f"{name}: {out} ({pixmap.width()}x{pixmap.height()}, "
        f"{out.stat().st_size // 1024} KB, {len(colors)} colores muestrales)"
    )
    return out


def _seed_dashboard(window) -> None:
    """Métricas, unidades, meteo y Docker ficticios en el Dashboard."""
    from datetime import datetime

    from core.drives_info import DriveInfo
    from core.weather_client import WeatherSnapshot

    tab = window.dashboard_tab
    gib = 1024**3
    metrics = {
        "timestamp": datetime(2026, 1, 15, 10, 32, 14).timestamp(),
        "cpu_percent": 34.0,
        "cpu_per_core": [18.0, 44.0, 27.0, 61.0, 12.0, 52.0, 33.0, 22.0],
        "cpu_temp": 57.3,
        "cpu_cores": 8,
        "ram_percent": 58.0,
        "ram_used_gb": 9.3,
        "ram_total_gb": 16.0,
        "ram_available_gb": 6.7,
        "swap_percent": 15.0,
        "swap_used_gb": 1.2,
        "swap_total_gb": 8.0,
        "gpu": {
            "utilization": 41.0,
            "temperature": 63.0,
            "memory_used": 3.1,
            "memory_total": 8.0,
        },
        "disk": {
            "percent": 57.0,
            "used_gb": 262.0,
            "total_gb": 460.0,
            "free_gb": 198.0,
            "read_bps": 12_500_000.0,
            "write_bps": 1_800_000.0,
        },
        "processes": [
            {
                "pid": 4210,
                "ppid": 1,
                "name": "gcc",
                "username": "mejudev",
                "status": "running",
                "cpu_percent": 12.4,
                "memory_gb": 0.86,
                "memory_percent": 5.4,
                "num_threads": 6,
                "create_time": 0.0,
                "gpu_memory_gb": 0.0,
            },
            {
                "pid": 2874,
                "ppid": 1,
                "name": "firefox",
                "username": "mejudev",
                "status": "sleeping",
                "cpu_percent": 8.1,
                "memory_gb": 1.21,
                "memory_percent": 7.6,
                "num_threads": 48,
                "create_time": 0.0,
                "gpu_memory_gb": 0.18,
            },
            {
                "pid": 1902,
                "ppid": 1,
                "name": "python3",
                "username": "mejudev",
                "status": "running",
                "cpu_percent": 3.7,
                "memory_gb": 0.86,
                "memory_percent": 5.4,
                "num_threads": 4,
                "create_time": 0.0,
                "gpu_memory_gb": 0.0,
            },
            {
                "pid": 4680,
                "ppid": 1,
                "name": "code",
                "username": "mejudev",
                "status": "sleeping",
                "cpu_percent": 2.1,
                "memory_gb": 1.84,
                "memory_percent": 11.5,
                "num_threads": 22,
                "create_time": 0.0,
                "gpu_memory_gb": 0.42,
            },
            {
                "pid": 3311,
                "ppid": 1,
                "name": "mpv",
                "username": "mejudev",
                "status": "sleeping",
                "cpu_percent": 0.8,
                "memory_gb": 0.34,
                "memory_percent": 2.1,
                "num_threads": 9,
                "create_time": 0.0,
                "gpu_memory_gb": 0.09,
            },
            {
                "pid": 912,
                "ppid": 1,
                "name": "systemd",
                "username": "root",
                "status": "sleeping",
                "cpu_percent": 0.1,
                "memory_gb": 0.04,
                "memory_percent": 0.3,
                "num_threads": 1,
                "create_time": 0.0,
                "gpu_memory_gb": 0.0,
            },
        ],
        "top_cpu": [
            ("gcc", 4210, 12.4),
            ("firefox", 2874, 8.1),
            ("python3", 1902, 3.7),
        ],
        "top_ram": [
            ("code", 4210, 1.84),
            ("firefox", 2874, 1.21),
            ("gcc", 1902, 0.86),
        ],
        "top_gpu": [
            ("code", 4210, 0.42),
            ("firefox", 2874, 0.18),
            ("mpv", 3311, 0.09),
        ],
        "docker": {
            "available": True,
            "projects": ["demo"],
            "running": 1,
            "containers": [
                {
                    "project": "demo",
                    "name": "web-demo",
                    "state": "running",
                    "status": "Up 3 hours",
                    "image": "nginx:alpine",
                }
            ],
        },
        "net": {
            "down_bps": 12_500_000.0,
            "up_bps": 3_200_000.0,
            "interface": "eth0",
            "ipv4": "192.168.1.42",
        },
        "headset": {
            "device": "Arctis Nova 5",
            "available": True,
            "percent": 72,
            "charging": False,
            "source": "headsetcontrol",
        },
    }
    tab.apply_metrics(metrics)
    # Tendencia KPI:series cortas que terminan en los valores semilla
    # para que las minigráficas de CPU/RAM/GPU se vean en la captura.
    for cpu_v, ram_v, gpu_v in (
        (26.0, 52.0, 35.0),
        (31.0, 56.0, 44.0),
        (38.0, 61.0, 38.0),
    ):
        tab.apply_metrics(
            {
                **metrics,
                "cpu_percent": cpu_v,
                "ram_percent": ram_v,
                "gpu": {**metrics["gpu"], "utilization": gpu_v},
            }
        )
    tab.apply_metrics(metrics)
    # Sparkline con relieve: alimenta la gráfica de red con una serie.
    import math

    for i in range(16):
        wave = 0.55 + 0.45 * math.sin(i / 2.6)
        tab._update_net(
            {
                "down_bps": 4_000_000.0 + 14_000_000.0 * wave,
                "up_bps": 1_200_000.0 + 3_500_000.0 * (1.0 - wave),
            }
        )
    tab._update_net(metrics["net"])

    tab.refresh_drives(
        [
            DriveInfo(
                device="",
                mount="/",
                fstype="ext4",
                label="Demo",
                total=460 * gib,
                used=262 * gib,
                free=198 * gib,
                percent=57.0,
            ).to_dict(),
            DriveInfo(
                device="",
                mount="/mnt/datos",
                fstype="ext4",
                label="Datos",
                total=1024 * gib,
                used=410 * gib,
                free=614 * gib,
                percent=40.0,
            ).to_dict(),
        ]
    )

    # Tormenta: degradado oscuro (el título claro del grupo se lee mejor
    # que sobre el degradado diurno claro).
    tab.set_weather_snapshot(
        WeatherSnapshot(
            temperature=18.4,
            feels_like=17.9,
            humidity=78,
            wind_kmh=24.0,
            precip_prob=85,
            precip_kind="hourly",
            weather_code=95,
            description="Tormenta eléctrica",
            icon="⛈",
            today_min=13.0,
            today_max=21.0,
            tomorrow={
                "date": "2026-01-16",
                "tmin": 12.0,
                "tmax": 22.0,
                "weather_code": 61,
                "description": "Lluvia débil",
                "icon": "🌦",
                "precip_prob_max": 70,
            },
        ).to_dict()
    )


def _seed_activity(window) -> None:
    """Throttles + estado/snapshot de consumo ficticios (sin red ni BD real)."""
    import time
    from datetime import datetime, timedelta, timezone

    tab = window.tasks_tab
    now_mono = time.monotonic()
    tab._opencode_last_sync_attempt = now_mono
    tab._usage_last_attempt = now_mono
    tab._opencode_status = {"available": True}
    now = datetime.now(timezone.utc)

    def resets(delta: timedelta) -> str:
        return (now + delta).replace(microsecond=0).isoformat()

    tab._usage_snapshot = {
        "plan": "OpenCode Go",
        "fetched_at": (now - timedelta(minutes=35)).replace(microsecond=0).isoformat(),
        "windows": {
            "monthly": {
                "used": 42,
                "remaining": 58,
                "resets_at": resets(timedelta(days=12, hours=4)),
                "status": "ok",
            },
            "weekly": {
                "used": 68,
                "remaining": 32,
                "resets_at": resets(timedelta(days=3, hours=2)),
                "status": "ok",
            },
            "rolling": {
                "used": 23,
                "remaining": 77,
                "resets_at": resets(timedelta(hours=2, minutes=15)),
                "status": "ok",
            },
        },
    }
    tab._usage_error = None
    tab._render_usage()
    tab._render_sessions()


def main(argv: list[str] | None = None) -> int:
    import argparse
    import shutil
    import time
    from unittest import mock

    parser = argparse.ArgumentParser(description="Capturas README de DevHub")
    parser.add_argument(
        "--only",
        default="dashboard,actividad,boveda,ocio",
        help="Lista separada por comas de pestañas a capturar",
    )
    args = parser.parse_args(argv)
    wanted = [name.strip() for name in args.only.split(",") if name.strip()]

    tmp_root = _prepare_environment()
    try:
        from PySide6.QtCore import QSettings
        from PySide6.QtWidgets import QApplication

        from ui.drives_worker import DrivesCache
        from ui.main_window import MainWindow
        from ui.ocio_tab import OcioTab
        from ui.theme import apply_theme
        from ui.vault_tab import VaultTab

        config = _seed_config(tmp_root)
        _seed_opencode_cache()
        _seed_demo_vault()

        app = QApplication([])
        app.setApplicationName("devhub")
        app.setApplicationDisplayName("devhub")
        app.setOrganizationName("devhub")
        QSettings("DevHub", "DevHub").clear()
        apply_theme(app, "dark", "comfortable")

        _seed_media_library(tmp_root)

        patches = [
            mock.patch.object(VaultTab, "_startup", lambda self: None),
            mock.patch("ui.main_window.MonitorThread.start", lambda self: None),
            mock.patch.object(DrivesCache, "request", lambda self, force=False: None),
            mock.patch.object(
                OcioTab,
                "_schedule_novedades_refresh",
                lambda self, force=False: None,
            ),
        ]
        for patcher in patches:
            patcher.start()
        try:
            window = MainWindow(config=config)
            _seed_activity(window)
            # La ruta absoluta del temporal no debe salir en la captura.
            try:
                window.vault_tab.locked_info.setText("Archivo cifrado: vault.enc")
            except Exception:
                pass

            def show_tab(tab, size):
                width, height = size
                window.resize(width, height)
                window.show()
                window.tabs.setCurrentWidget(tab)
                app.processEvents()

            # Dashboard primero: es la pestaña inicial y su estado
            # sembrado no debe re-pintarse al volver a ella.
            if "dashboard" in wanted:
                tab = window.dashboard_tab
                show_tab(tab, SIZES["dashboard"])
                _seed_dashboard(window)
                _pump_until(app, lambda: True, timeout_s=0.6)
                _grab(window, "dashboard")

            if "actividad" in wanted:
                show_tab(window.tasks_tab, SIZES["actividad"])
                _pump_until(app, lambda: True, timeout_s=0.6)
                _grab(window, "actividad")

            if "boveda" in wanted:
                show_tab(window.vault_tab, SIZES["boveda"])
                _pump_until(app, lambda: True, timeout_s=0.6)
                _grab(window, "boveda")

            if "ocio" in wanted:
                show_tab(window.ocio_tab, SIZES["ocio"])
                # El escaneo de arranque ahora es diferido (MainWindow):
                # dispararlo explícitamente antes de esperar a que acabe.
                try:
                    window.ocio_tab.maybe_start_scan_on_startup()
                except Exception:
                    pass
                scanned = _pump_until(
                    app,
                    lambda: not getattr(window.ocio_tab, "_is_scanning", True),
                    timeout_s=30.0,
                )
                print(f"ocio: escaneo terminado = {scanned}")
                # Deja que la pipeline de imágenes entregue los pósters.
                _pump_until(app, lambda: True, timeout_s=2.5)
                _grab(window, "ocio")
        finally:
            for patcher in reversed(patches):
                patcher.stop()
            try:
                window.shutdown()
            except Exception:
                pass
            app.processEvents()
            try:
                from PySide6.QtCore import QCoreApplication, QEvent

                window.deleteLater()
                QCoreApplication.sendPostedEvents(window, QEvent.Type.DeferredDelete)
            except Exception:
                pass
            app.processEvents()
        return 0
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
