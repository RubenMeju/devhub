"""Tests de WeatherWidget (tarjeta meteorológica pasiva del Dashboard)."""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


SNAPSHOT = {
    "temperature": 21.4,
    "feels_like": 20.1,
    "description": "Parcialmente nublado",
    "icon": "⛅",
    "place_name": "Madrid",
    "observed_at": "2026-12-30T14:05",
    "humidity": 54.6,
    "wind_kmh": 12.4,
    "precip_prob": 35,
    "precip_kind": "hourly",
    "weather_code": 2,
    "today_min": 8.2,
    "today_max": 16.7,
    "tomorrow": {
        "icon": "🌧",
        "description": "Lluvia",
        "tmin": 9.0,
        "tmax": 14.5,
        "precip_prob_max": 80,
    },
}


class WeatherPureTests(unittest.TestCase):
    def test_classify_conditions(self) -> None:
        from ui.weather_widget import classify_weather_condition

        self.assertEqual(classify_weather_condition(None), "unknown")
        self.assertEqual(classify_weather_condition("x"), "unknown")
        self.assertEqual(classify_weather_condition({"weather_code": 0}), "sunny")
        self.assertEqual(classify_weather_condition({"weather_code": 2}), "partly")
        self.assertEqual(classify_weather_condition({"weather_code": 61}), "rain")
        self.assertEqual(classify_weather_condition({"weather_code": 95}), "storm")
        self.assertEqual(classify_weather_condition({"weather_code": 123}), "unknown")
        self.assertEqual(classify_weather_condition({"weather_code": True}), "unknown")
        self.assertEqual(classify_weather_condition({"weather_code": "x"}), "unknown")
        # Viento >=30 impone "wind" incluso con código soleado.
        self.assertEqual(classify_weather_condition({"weather_code": 0, "wind_kmh": 30}), "wind")
        self.assertEqual(classify_weather_condition({"weather_code": 0, "wind_kmh": 29.9}), "sunny")
        self.assertEqual(
            classify_weather_condition({"weather_code": 0, "wind_kmh": float("nan")}),
            "sunny",
        )
        self.assertEqual(classify_weather_condition({"weather_code": 0, "wind_kmh": True}), "sunny")

    def test_format_helpers(self) -> None:
        from ui.weather_widget import (
            _format_clock,
            _format_percent,
            _format_temp,
            _format_wind,
        )

        self.assertEqual(_format_temp(21.4), "21,4 °C")
        self.assertEqual(_format_temp(None), "—")
        self.assertEqual(_format_temp(True), "—")
        self.assertEqual(_format_temp("x"), "—")
        self.assertEqual(_format_wind(12.4), "12 km/h")
        self.assertEqual(_format_wind(9.4), "9,4 km/h")
        self.assertEqual(_format_wind(34.6), "35 km/h")
        self.assertEqual(_format_wind(-1), "—")
        self.assertEqual(_format_wind(None), "—")
        self.assertEqual(_format_percent(54.6), "55 %")
        self.assertEqual(_format_percent(120), "—")
        self.assertEqual(_format_percent(-1), "—")
        self.assertEqual(_format_percent(True), "—")
        self.assertEqual(_format_clock("2026-12-30T14:05"), "14:05")
        self.assertEqual(_format_clock("2026-12-30T14:05:00Z"), "14:05")
        self.assertEqual(_format_clock("sin-hora"), "")
        self.assertEqual(_format_clock(None), "")


class WeatherWidgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def test_snapshot_and_forecast(self) -> None:
        from ui.weather_widget import WeatherWidget

        w = WeatherWidget()
        w.set_snapshot(SNAPSHOT)
        self.assertEqual(w.condition, "partly")
        self.assertEqual(w.temp_label.text(), "21,4 °C")
        self.assertEqual(w.desc_label.text(), "Parcialmente nublado")
        self.assertEqual(w.place_label.text(), "Madrid")
        self.assertEqual(w.feels_label.text(), "Sensación: 20,1 °C")
        self.assertEqual(w.humidity_label.text(), "Humedad: 55 %")
        self.assertEqual(w.wind_label.text(), "Viento: 12 km/h")
        self.assertEqual(w.rain_label.text(), "Lluvia: 35 %")
        self.assertEqual(w.status_label.text(), "Actualizado 14:05.")
        self.assertIn("Mín. 8,2 °C · Máx. 16,7 °C", w.today_range_label.text())
        self.assertIn("Lluvia", w.tomorrow_main_label.text())
        self.assertIn("80 %", w.tomorrow_rain_label.text())
        self.assertTrue(w.retry_button.isHidden())
        self.assertIn("Parcialmente nublado", w.accessibleDescription())
        # Con caché + próxima actualización.
        w.set_snapshot(SNAPSHOT, from_cache=True, next_update_min=10)
        self.assertIn("Mostrando datos guardados de las 14:05.", w.status_label.text())
        self.assertIn("Próxima actualización en ~10 min.", w.status_label.text())

    def test_snapshot_daily_precip_and_missing_tomorrow(self) -> None:
        from ui.weather_widget import WeatherWidget

        w = WeatherWidget()
        snap = dict(SNAPSHOT)
        snap["precip_kind"] = "daily_max"
        snap["precip_prob"] = None
        snap.pop("tomorrow")
        w.set_snapshot(snap)
        self.assertEqual(w.rain_label.text(), "Lluvia: —")
        self.assertIn("no disponible", w.rain_label.toolTip())
        self.assertEqual(w.tomorrow_main_label.text(), "Sin previsión")
        snap["precip_prob"] = 60
        snap["weather_code"] = 0
        w.set_snapshot(snap)
        self.assertEqual(w.rain_label.text(), "Lluvia máx.: 60 %")
        self.assertEqual(w.condition, "sunny")

    def test_compact_mode_summarises_tomorrow(self) -> None:
        from ui.weather_widget import WeatherWidget

        w = WeatherWidget(compact=True)
        self.assertTrue(w.compact)
        self.assertEqual(w.property("compact"), "true")
        w.set_snapshot(SNAPSHOT)
        self.assertIn("Mañana:", w.status_label.text())
        self.assertIn("Prob. lluvia: 80 %", w.status_label.text())
        self.assertEqual(w.status_label.toolTip(), w.accessibleDescription())

    def test_states_and_visibility(self) -> None:
        from ui.weather_widget import WeatherWidget

        w = WeatherWidget()
        w.set_loading()
        self.assertEqual(w.condition, "idle")
        self.assertEqual(w.status_label.text(), "Cargando…")
        w.set_disabled()
        self.assertEqual(w.condition, "disabled")
        self.assertIn("desactivada", w.status_label.text())
        w.set_no_location()
        self.assertEqual(w.condition, "empty")
        self.assertIn("Configura una localidad", w.status_label.text())
        # Error sin datos previos → estado idle + reintentar visible.
        w.set_error("")
        self.assertEqual(w.condition, "idle")
        self.assertFalse(w.retry_button.isHidden())
        self.assertIn("No se pudo obtener el pronóstico.", w.status_label.text())
        # Error con datos previos → conserva condición y avisa.
        w.set_snapshot(SNAPSHOT)
        w.set_error("Sin conexión")
        self.assertEqual(w.condition, "partly")
        self.assertIn("(se muestran los últimos datos).", w.status_label.text())
        # Snapshot inválido → error.
        w.set_snapshot(None)
        self.assertFalse(w.retry_button.isHidden())
        # Visibilidad de campos.
        w.set_field_visibility(show_precip=False, show_humidity=False, show_wind=True)
        self.assertTrue(w.rain_label.isHidden())
        self.assertTrue(w.humidity_label.isHidden())
        self.assertFalse(w.wind_label.isHidden())
        w.set_field_visibility()

    def test_retry_button_emits_signal(self) -> None:
        from ui.weather_widget import WeatherWidget

        w = WeatherWidget()
        got: list[int] = []
        w.retry_requested.connect(lambda: got.append(1))
        w.set_error("fallo")
        w.retry_button.click()
        self.assertEqual(got, [1])


if __name__ == "__main__":
    unittest.main()
