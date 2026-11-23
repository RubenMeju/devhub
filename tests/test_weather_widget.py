"""Tests del WeatherWidget (Qt offscreen, sin red)."""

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


def _snapshot(**over):
    data = {
        "temperature": 21.4,
        "feels_like": 20.1,
        "humidity": 58,
        "wind_kmh": 14.0,
        "precip_prob": 10,
        "precip_kind": "hourly",
        "weather_code": 2,
        "description": "Parcialmente nublado",
        "icon": "⛅",
        "observed_at": "2026-11-23T14:00",
        "place_name": "Sevilla, ES",
        "latitude": 37.38,
        "longitude": -5.98,
    }
    data.update(over)
    return data


class WeatherWidgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        _app()

    def _widget(self):
        from ui.weather_widget import WeatherWidget

        widget = WeatherWidget()
        widget.show()
        _app().processEvents()
        self.addCleanup(widget.deleteLater)
        return widget

    def test_snapshot_renders_all_fields(self):
        widget = self._widget()
        widget.set_snapshot(_snapshot())
        self.assertIn("21,4", widget.temp_label.text())
        self.assertEqual(widget.desc_label.text(), "Parcialmente nublado")
        self.assertIn("20,1", widget.feels_label.text())
        self.assertIn("58", widget.humidity_label.text())
        self.assertIn("14", widget.wind_label.text())
        self.assertIn("10", widget.rain_label.text())
        self.assertIn("14:00", widget.status_label.text())
        self.assertFalse(widget.retry_button.isVisible())
        self.assertTrue(widget.accessibleDescription())

    def test_daily_max_label_differs_from_hourly(self):
        widget = self._widget()
        widget.set_snapshot(_snapshot(precip_kind="daily_max", precip_prob=30))
        self.assertIn("máx", widget.rain_label.text().lower())
        self.assertIn("30", widget.rain_label.text())

    def test_missing_prob_shows_dash(self):
        widget = self._widget()
        widget.set_snapshot(_snapshot(precip_prob=None, precip_kind=None))
        self.assertIn("—", widget.rain_label.text())

    def test_invalid_snapshot_shows_error_and_retry(self):
        widget = self._widget()
        widget.set_snapshot(None)
        self.assertTrue(widget.retry_button.isVisible())
        self.assertIn("inválida", widget.status_label.text().lower())

    def test_error_keeps_last_data(self):
        widget = self._widget()
        widget.set_snapshot(_snapshot())
        widget.set_error("Sin conexión")
        self.assertIn("21,4", widget.temp_label.text())
        self.assertIn("últimos datos", widget.status_label.text())
        self.assertTrue(widget.retry_button.isVisible())

    def test_error_without_data(self):
        widget = self._widget()
        widget.set_error("Sin conexión")
        self.assertIn("Sin conexión", widget.status_label.text())
        self.assertTrue(widget.retry_button.isVisible())

    def test_no_location_state(self):
        widget = self._widget()
        widget.set_no_location()
        self.assertFalse(widget.retry_button.isVisible())
        self.assertIn("Ajustes", widget.status_label.text())

    def test_disabled_state(self):
        widget = self._widget()
        widget.set_snapshot(_snapshot())
        widget.set_disabled()
        self.assertTrue(widget.isVisible())
        self.assertIn("desactivada", widget.status_label.text().lower())
        self.assertFalse(widget.retry_button.isVisible())

    def test_field_visibility(self):
        widget = self._widget()
        widget.set_snapshot(_snapshot())
        widget.set_field_visibility(
            show_precip=False, show_humidity=False, show_wind=True
        )
        self.assertFalse(widget.rain_label.isVisible())
        self.assertFalse(widget.humidity_label.isVisible())
        self.assertTrue(widget.wind_label.isVisible())
        widget.set_field_visibility(True, True, True)
        self.assertTrue(widget.rain_label.isVisible())

    def test_next_update_suffix(self):
        widget = self._widget()
        widget.set_snapshot(_snapshot(), next_update_min=25)
        self.assertIn("Próxima actualización", widget.status_label.text())
        widget.set_snapshot(_snapshot(), next_update_min=None)
        self.assertNotIn("Próxima", widget.status_label.text())

    def test_loading_keeps_previous_temp(self):
        widget = self._widget()
        widget.set_snapshot(_snapshot())
        widget.set_loading()
        self.assertIn("21,4", widget.temp_label.text())
        self.assertIn("Cargando", widget.status_label.text())

    def test_retry_signal(self):
        widget = self._widget()
        fired = []
        widget.retry_requested.connect(lambda: fired.append(True))
        widget.set_error("Error")
        widget.retry_button.click()
        _app().processEvents()
        self.assertEqual(fired, [True])

    def test_never_raises_on_garbage(self):
        widget = self._widget()
        try:
            widget.set_snapshot({"temperature": object()})
            widget.set_error(None)  # type: ignore[arg-type]
            widget.set_snapshot("nope")  # type: ignore[arg-type]
        except Exception as exc:  # noqa: BLE001
            self.fail(f"no debe lanzar: {exc}")

    def _forecast_snapshot(self, **over):
        data = _snapshot(
            today_min=12.0,
            today_max=19.0,
            tomorrow={
                "date": "2026-11-24",
                "tmin": 11.0,
                "tmax": 17.0,
                "weather_code": 63,
                "description": "Lluvia",
                "icon": "🌧",
                "precip_prob_max": 70,
            },
        )
        data.update(over)
        return data

    def test_forecast_renders_today_and_tomorrow(self):
        widget = self._widget()
        widget.set_snapshot(self._forecast_snapshot())
        self.assertIn("12", widget.today_range_label.text())
        self.assertIn("19", widget.today_range_label.text())
        self.assertIn("Lluvia", widget.tomorrow_main_label.text())
        self.assertIn("11", widget.tomorrow_range_label.text())
        self.assertIn("17", widget.tomorrow_range_label.text())
        self.assertIn("70", widget.tomorrow_rain_label.text())
        # La condición de la tarjeta sigue siendo la de hoy.
        from ui.weather_widget import classify_weather_condition

        self.assertEqual(
            widget.condition,
            classify_weather_condition(self._forecast_snapshot()),
        )

    def test_forecast_missing_tomorrow(self):
        widget = self._widget()
        widget.set_snapshot(_snapshot())
        self.assertIn("—", widget.today_range_label.text())
        self.assertIn("Sin previsión", widget.tomorrow_main_label.text())
        self.assertIn("—", widget.tomorrow_rain_label.text())

    def test_forecast_partial_tomorrow(self):
        widget = self._widget()
        widget.set_snapshot(self._forecast_snapshot(
            tomorrow={"tmax": 17.0}))
        self.assertIn("17", widget.tomorrow_range_label.text())
        self.assertIn("—", widget.tomorrow_range_label.text())
        self.assertIn("—", widget.tomorrow_rain_label.text())

    def test_forecast_precip_follows_show_precip(self):
        widget = self._widget()
        widget.set_snapshot(self._forecast_snapshot())
        widget.set_field_visibility(
            show_precip=False, show_humidity=True, show_wind=True
        )
        self.assertFalse(widget.rain_label.isVisible())
        self.assertFalse(widget.tomorrow_rain_label.isVisible())
        self.assertIn("17", widget.tomorrow_range_label.text())
        widget.set_field_visibility(True, True, True)
        self.assertTrue(widget.tomorrow_rain_label.isVisible())

    def test_forecast_reset_on_disabled_and_no_location(self):
        widget = self._widget()
        widget.set_snapshot(self._forecast_snapshot())
        widget.set_disabled()
        self.assertIn("Sin previsión", widget.tomorrow_main_label.text())
        self.assertIn("—", widget.today_range_label.text())
        widget.set_snapshot(self._forecast_snapshot())
        widget.set_no_location()
        self.assertIn("Sin previsión", widget.tomorrow_main_label.text())

    def test_error_keeps_forecast(self):
        widget = self._widget()
        widget.set_snapshot(self._forecast_snapshot())
        widget.set_error("Sin conexión")
        self.assertIn("Lluvia", widget.tomorrow_main_label.text())
        self.assertIn("últimos datos", widget.status_label.text())


if __name__ == "__main__":
    unittest.main()
