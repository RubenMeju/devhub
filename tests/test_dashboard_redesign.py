"""Tests del rediseño del Dashboard (KPI, compactos, segmentación).

Cubre la presentación nueva sin tocar la capa de datos: nivel
semántico de KpiCard, sparkline dual de red, tabla de procesos
segmentada (las tres se siguen rellenando), pausa de inspección,
meteo compacta con resumen de mañana en la línea de estado, acción
principal de Docker según estado y stretch responsive del cuerpo.
Sin hardware, sin red y sin datos reales (offscreen).
"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from PySide6.QtWidgets import QApplication  # noqa: E402


def _app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _tab():
    from ui.dashboard_tab import DashboardTab

    tab = DashboardTab()
    _app().processEvents()
    return tab


_PAYLOAD = {
    "timestamp": 1_700_000_000,
    "cpu_percent": 12.0,
    "cpu_temp": 50.0,
    "cpu_cores": 8,
    "ram_percent": 30.0,
    "ram_used_gb": 4.0,
    "ram_total_gb": 16.0,
    "ram_available_gb": 12.0,
    "gpu": {"utilization": 5.0, "temperature": 45.0},
    "top_cpu": [("proc-a", 111, 9.5), ("proc-b", 112, 5.0)],
    "top_ram": [("proc-c", 113, 1.25)],
    "top_gpu": [("proc-d", 114, 0.5)],
    "net": {"down_bps": 2_000_000.0, "up_bps": 500_000.0},
    "docker": {"available": False, "error": "sin docker"},
}


class KpiCardTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()

    def test_level_warn_crit_and_state_text(self) -> None:
        from ui.widgets import KpiCard

        card = KpiCard("CPU")
        self.addCleanup(card.deleteLater)
        card.show()
        _app().processEvents()
        card.set_metrics(50.0, "50 °C")
        self.assertEqual(card.property("level"), "ok")
        self.assertFalse(card.state_label.isVisible())
        self.assertEqual(card.value_label.text(), "50%")

        card.set_metrics(82.0, "70 °C", "8 núcleos")
        self.assertEqual(card.property("level"), "warn")
        self.assertTrue(card.state_label.isVisible())
        self.assertEqual(card.state_label.text(), "Aviso")
        self.assertEqual(card.value_label.text(), "82%")
        self.assertIn("82%", card.accessibleDescription())
        self.assertIn("aviso", card.accessibleDescription())

        card.set_metrics(97.0, "95 °C")
        self.assertEqual(card.property("level"), "crit")
        self.assertEqual(card.state_label.text(), "Crítico")

    def test_no_data_is_dash_and_ok(self) -> None:
        from ui.widgets import KpiCard

        card = KpiCard("GPU")
        self.addCleanup(card.deleteLater)
        card.set_metrics(None, "Sin GPU detectada")
        self.assertEqual(card.value_label.text(), "—")
        self.assertEqual(card.property("level"), "ok")
        self.assertIn("sin datos", card.accessibleDescription())

    def test_sparkline_accumulates_history(self) -> None:
        from ui.widgets import KpiCard

        card = KpiCard("RAM")
        self.addCleanup(card.deleteLater)
        for value in (10.0, 40.0, 25.0):
            card.set_metrics(value, "x")
        self.assertEqual(card.spark.peak(), 40.0)

    def test_disk_card_uses_bar_with_higher_thresholds(self) -> None:
        from ui.widgets import KpiCard

        card = KpiCard("DISCO", bar=True, warn_at=85.0, crit_at=95.0)
        self.addCleanup(card.deleteLater)
        card.set_metrics(80.0, "80 / 100 GB")
        self.assertEqual(card.property("level"), "ok")
        self.assertEqual(card.bar.value(), 80)
        card.set_metrics(90.0, "90 / 100 GB")
        self.assertEqual(card.property("level"), "warn")
        self.assertEqual(card.bar.property("level"), "warn")


class SparklineTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()

    def test_dual_series_common_peak(self) -> None:
        from ui.widgets import Sparkline

        spark = Sparkline(["#3b9dff", "#34c759"], max_samples=5)
        self.addCleanup(spark.deleteLater)
        spark.push_values([100.0, 25.0])
        spark.push_values([50.0, 10.0])
        self.assertEqual(spark.series_count(), 2)
        self.assertEqual(spark.peak(), 100.0)
        spark.push("no-numero")
        spark.push(5.0, series=9)
        self.assertEqual(spark.peak(), 100.0)


class DashboardRedesignTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()

    def test_segmented_processes_all_tables_filled(self) -> None:
        tab = _tab()
        self.addCleanup(tab.deleteLater)
        tab.show()
        _app().processEvents()
        tab.apply_metrics(dict(_PAYLOAD))
        _app().processEvents()
        # Las tres tablas conservan sus datos aunque solo una se vea.
        self.assertEqual(tab.cpu_table.item(0, 0).text(), "proc-a")
        self.assertEqual(tab.ram_table.item(0, 0).text(), "proc-c")
        self.assertEqual(tab.gpu_table.item(0, 0).text(), "proc-d")
        self.assertTrue(tab.cpu_table.isVisible())
        self.assertFalse(tab.ram_table.isVisible())
        tab._show_process_table("gpu")
        _app().processEvents()
        self.assertTrue(tab.gpu_table.isVisible())
        self.assertFalse(tab.cpu_table.isVisible())
        self.assertTrue(tab._proc_seg_buttons["gpu"].isChecked())

    def test_table_has_level_column(self) -> None:
        tab = _tab()
        self.addCleanup(tab.deleteLater)
        self.assertEqual(tab.cpu_table.columnCount(), 4)
        self.assertEqual(
            tab.cpu_table.horizontalHeaderItem(3).text(), "Nivel"
        )

    def test_pause_freezes_painting(self) -> None:
        tab = _tab()
        self.addCleanup(tab.deleteLater)
        tab.apply_metrics(dict(_PAYLOAD))
        self.assertEqual(tab.cpu_gauge.value_label.text(), "12%")
        tab.btn_pause.setChecked(True)
        payload = dict(_PAYLOAD, cpu_percent=99.0)
        tab.apply_metrics(payload)
        _app().processEvents()
        self.assertEqual(tab.cpu_gauge.value_label.text(), "12%")
        self.assertEqual(tab.btn_pause.text(), "Reanudar")
        tab.btn_pause.setChecked(False)
        tab.apply_metrics(payload)
        self.assertEqual(tab.cpu_gauge.value_label.text(), "99%")

    def test_net_dual_series_and_peak_label(self) -> None:
        tab = _tab()
        self.addCleanup(tab.deleteLater)
        tab.apply_metrics(dict(_PAYLOAD))
        self.assertEqual(tab.net_down.text(), "↓ 1.9 MB/s")
        self.assertIn("Pico 60 s:", tab.net_peak.text())
        self.assertEqual(tab.net_chart.series_count(), 2)
        self.assertEqual(tab.net_chart.peak(), 2_000_000.0)

    def test_weather_compact_in_dashboard(self) -> None:
        tab = _tab()
        self.addCleanup(tab.deleteLater)
        self.assertTrue(tab.weather_widget.compact)
        tab.weather_widget.set_snapshot({
            "temperature": 20.0, "description": "Despejado",
            "icon": "☀", "place_name": "Demo", "feels_like": 20.0,
            "humidity": 40, "wind_kmh": 5, "precip_prob": 0,
            "weather_code": 0, "observed_at": "2026-12-18T10:30",
            "today_min": 10.0, "today_max": 24.0,
            "tomorrow": {
                "icon": "🌧", "description": "Lluvia débil",
                "tmin": 9.0, "tmax": 18.0, "precip_prob_max": 60,
            },
        })
        # Hoy/Mañana ocultos en compacto, pero mañana se resume en
        # la línea de estado y las etiquetas siguen actualizadas.
        self.assertTrue(tab.weather_widget.tomorrow_main_label.isHidden())
        self.assertIn("Mañana:", tab.weather_widget.status_label.text())
        self.assertIn("Lluvia débil", tab.weather_widget.status_label.text())
        self.assertIn("Lluvia", tab.weather_widget.tomorrow_main_label.text())

    def test_weather_default_keeps_forecast(self) -> None:
        from ui.weather_widget import WeatherWidget

        widget = WeatherWidget()
        self.addCleanup(widget.deleteLater)
        self.assertFalse(widget.compact)
        self.assertFalse(widget.tomorrow_main_label.isHidden())

    def test_docker_primary_action_follows_state(self) -> None:
        from PySide6.QtGui import QAction
        from PySide6.QtWidgets import QPushButton

        tab = _tab()
        self.addCleanup(tab.deleteLater)
        base = {
            "available": True, "projects": ["p"], "running": 1,
            "containers": [{
                "name": "web", "image": "img", "state": "running",
                "status": "Up", "project": "p",
            }],
        }
        tab.apply_metrics({"docker": dict(base)})
        cell = tab.docker_table.cellWidget(0, 3)
        texts = [b.text() for b in cell.findChildren(QPushButton)]
        self.assertEqual(texts[0], "Parar")
        actions = {
            a.text(): a.isEnabled()
            for a in cell.findChildren(QAction) if a.text()
        }
        self.assertEqual(
            actions,
            {"Iniciar": False, "Parar": True, "Reiniciar": True,
             "Logs": True},
        )
        tab.apply_metrics({"docker": dict(
            base, running=0,
            containers=[dict(base["containers"][0], state="exited",
                             status="Exited")],
        )})
        cell = tab.docker_table.cellWidget(0, 3)
        texts = [b.text() for b in cell.findChildren(QPushButton)]
        self.assertEqual(texts[0], "Iniciar")

    def test_responsive_stretch_switches(self) -> None:
        tab = _tab()
        self.addCleanup(tab.deleteLater)
        tab.show()
        _app().processEvents()
        tab.resize(1400, 800)
        _app().processEvents()
        self.assertEqual(
            (tab._body_layout.stretch(0), tab._body_layout.stretch(1)),
            (3, 2),
        )
        tab.resize(900, 700)
        _app().processEvents()
        self.assertEqual(
            (tab._body_layout.stretch(0), tab._body_layout.stretch(1)),
            (1, 1),
        )

    def test_no_inline_stylesheets_in_dashboard_files(self) -> None:
        for name in (
            "ui/dashboard_tab.py",
            "ui/drives_widget.py",
            "ui/weather_widget.py",
        ):
            text = (PROJECT_ROOT / name).read_text(encoding="utf-8")
            self.assertNotIn("setStyleSheet", text, name)


if __name__ == "__main__":
    unittest.main()
