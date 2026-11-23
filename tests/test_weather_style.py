"""Tests del rediseño visual dinámico de la tarjeta meteorológica.

Qt offscreen, sin red. Cubre la clasificación WMO -> estilo, el overlay
de viento, la conservación del estilo ante errores y la compatibilidad
con los cuatro modos de tema/densidad. Nunca toca la config real.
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


# Código WMO -> condición esperada (tabla del alcance).
WMO_CASES = [
    (0, "sunny"), (1, "sunny"),
    (2, "partly"),
    (3, "cloudy"),
    (45, "fog"), (48, "fog"),
    (51, "drizzle"), (53, "drizzle"), (55, "drizzle"),
    (56, "drizzle"), (57, "drizzle"),
    (61, "rain"), (63, "rain"), (65, "rain"),
    (66, "rain"), (67, "rain"),
    (80, "rain"), (81, "rain"), (82, "rain"),
    (71, "snow"), (73, "snow"), (75, "snow"),
    (77, "snow"), (85, "snow"), (86, "snow"),
    (95, "storm"), (96, "storm"), (99, "storm"),
]


class ClassifyTests(unittest.TestCase):
    def test_all_wmo_codes(self):
        from ui.weather_widget import classify_weather_condition

        for code, expected in WMO_CASES:
            with self.subTest(code=code):
                self.assertEqual(
                    classify_weather_condition(
                        _snapshot(weather_code=code, wind_kmh=5.0)
                    ),
                    expected,
                )

    def test_wind_override_at_and_above_30(self):
        from ui.weather_widget import classify_weather_condition

        for wind in (30, 30.0, 45, 120):
            with self.subTest(wind=wind):
                self.assertEqual(
                    classify_weather_condition(
                        _snapshot(weather_code=0, wind_kmh=wind)
                    ),
                    "wind",
                )

    def test_wind_below_threshold_uses_wmo(self):
        from ui.weather_widget import classify_weather_condition

        for wind in (0, 5.5, 29.9):
            with self.subTest(wind=wind):
                self.assertEqual(
                    classify_weather_condition(
                        _snapshot(weather_code=0, wind_kmh=wind)
                    ),
                    "sunny",
                )

    def test_missing_or_invalid_wind_uses_wmo(self):
        from ui.weather_widget import classify_weather_condition

        for wind in (None, "x", object(), True):
            with self.subTest(wind=repr(wind)):
                self.assertEqual(
                    classify_weather_condition(
                        _snapshot(weather_code=63, wind_kmh=wind)
                    ),
                    "rain",
                )

    def test_unknown_wmo_code(self):
        from ui.weather_widget import classify_weather_condition

        for code in (999, -1, None, "x"):
            with self.subTest(code=repr(code)):
                self.assertEqual(
                    classify_weather_condition(
                        _snapshot(weather_code=code, wind_kmh=5.0)
                    ),
                    "unknown",
                )

    def test_non_dict_snapshot(self):
        from ui.weather_widget import classify_weather_condition

        for bad in (None, "x", 42, [1]):
            with self.subTest(bad=repr(bad)):
                self.assertEqual(classify_weather_condition(bad), "unknown")

    def test_pure_and_never_raises(self):
        from ui.weather_widget import classify_weather_condition

        payload = _snapshot(weather_code=2, wind_kmh=12.0)
        before = dict(payload)
        try:
            result = classify_weather_condition(payload)
        except Exception as exc:  # noqa: BLE001
            self.fail(f"no debe lanzar: {exc}")
        self.assertEqual(result, "partly")
        self.assertEqual(payload, before)


class WidgetStyleTests(unittest.TestCase):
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

    def test_condition_property_updates_per_snapshot(self):
        widget = self._widget()
        for code, expected in WMO_CASES:
            with self.subTest(code=code):
                widget.set_snapshot(_snapshot(weather_code=code, wind_kmh=5.0))
                self.assertEqual(widget.condition, expected)
                self.assertEqual(widget.property("condition"), expected)

    def test_wind_snapshot_applies_wind_style(self):
        widget = self._widget()
        widget.set_snapshot(_snapshot(weather_code=0, wind_kmh=55.0))
        self.assertEqual(widget.condition, "wind")
        self.assertIn("55", widget.wind_label.text())

    def test_error_keeps_last_condition_and_data(self):
        widget = self._widget()
        widget.set_snapshot(_snapshot(weather_code=95, wind_kmh=10.0))
        self.assertEqual(widget.condition, "storm")
        widget.set_error("Sin conexión")
        self.assertEqual(widget.condition, "storm")
        self.assertIn("21,4", widget.temp_label.text())
        self.assertTrue(widget.retry_button.isVisible())

    def test_loading_keeps_last_condition(self):
        widget = self._widget()
        widget.set_snapshot(_snapshot(weather_code=71, wind_kmh=5.0))
        self.assertEqual(widget.condition, "snow")
        widget.set_loading()
        self.assertEqual(widget.condition, "snow")
        self.assertIn("21,4", widget.temp_label.text())

    def test_snapshot_updates_condition(self):
        widget = self._widget()
        widget.set_snapshot(_snapshot(weather_code=0, wind_kmh=5.0))
        self.assertEqual(widget.condition, "sunny")
        widget.set_snapshot(_snapshot(weather_code=65, wind_kmh=5.0))
        self.assertEqual(widget.condition, "rain")

    def test_snapshot_does_not_mutate_original(self):
        widget = self._widget()
        payload = _snapshot(weather_code=2)
        before = dict(payload)
        widget.set_snapshot(payload)
        self.assertEqual(payload, before)
        # Los formateadores originales se conservan.
        self.assertIn("21,4", widget.temp_label.text())
        self.assertIn("14", widget.wind_label.text())

    def test_neutral_states(self):
        widget = self._widget()
        widget.set_no_location()
        self.assertEqual(widget.condition, "empty")
        widget.set_disabled()
        self.assertEqual(widget.condition, "disabled")
        self.assertTrue(widget.isVisible())
        fresh = self._widget()
        fresh.set_loading()
        self.assertEqual(fresh.condition, "idle")
        fresh.set_error("Fallo")
        self.assertEqual(fresh.condition, "idle")
        self.assertTrue(fresh.retry_button.isVisible())

    def test_card_always_visible(self):
        widget = self._widget()
        for action in (
            widget.set_disabled,
            widget.set_no_location,
            widget.set_loading,
        ):
            action()
            self.assertTrue(widget.isVisible())
        widget.set_snapshot(_snapshot())
        self.assertTrue(widget.isVisible())
        widget.set_error("Sin conexión")
        self.assertTrue(widget.isVisible())

    def test_field_preferences_still_work(self):
        widget = self._widget()
        widget.set_snapshot(_snapshot(weather_code=1, wind_kmh=5.0))
        self.assertEqual(widget.condition, "sunny")
        widget.set_field_visibility(
            show_precip=False, show_humidity=False, show_wind=True
        )
        self.assertFalse(widget.rain_label.isVisible())
        self.assertFalse(widget.humidity_label.isVisible())
        self.assertTrue(widget.wind_label.isVisible())
        widget.set_field_visibility(True, True, True)
        self.assertTrue(widget.rain_label.isVisible())

    def test_style_property_never_raises(self):
        widget = self._widget()
        try:
            for code, _expected in WMO_CASES:
                widget.set_snapshot(_snapshot(weather_code=code))
            widget.set_snapshot(_snapshot(weather_code=0, wind_kmh=99.0))
            widget.set_error(None)  # type: ignore[arg-type]
            widget.set_snapshot("nope")  # type: ignore[arg-type]
            widget.set_snapshot({"temperature": object()})
        except Exception as exc:  # noqa: BLE001
            self.fail(f"no debe lanzar: {exc}")


class ThemeDensityTests(unittest.TestCase):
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

    def test_four_theme_density_modes(self):
        from ui.theme import apply_theme

        app = _app()
        for theme, density in (
            ("dark", "comfortable"),
            ("dark", "compact"),
            ("dark-high-contrast", "comfortable"),
            ("dark-high-contrast", "compact"),
        ):
            with self.subTest(theme=theme, density=density):
                try:
                    apply_theme(app, theme=theme, density=density)
                except Exception as exc:  # noqa: BLE001
                    self.fail(f"apply_theme no debe lanzar: {exc}")
                widget = self._widget()
                widget.set_snapshot(_snapshot(weather_code=95, wind_kmh=8.0))
                _app().processEvents()
                self.assertEqual(widget.condition, "storm")
                self.assertIn("21,4", widget.temp_label.text())
                self.assertTrue(widget.isVisible())
        # Restaura el tema base para el resto de la suite.
        try:
            apply_theme(app, theme="dark", density="comfortable")
        except Exception:
            pass

    def test_weather_qss_covers_all_conditions(self):
        from ui import theme as theme_mod

        for name in (
            "sunny", "partly", "cloudy", "rain", "drizzle", "storm",
            "snow", "fog", "wind", "disabled", "empty", "idle", "unknown",
        ):
            with self.subTest(condition=name):
                self.assertIn(f'[condition="{name}"]', theme_mod.WEATHER_QSS)
        self.assertIn("weatherCard", theme_mod.WEATHER_QSS)
        self.assertIn("weatherTemp", theme_mod.WEATHER_QSS)


if __name__ == "__main__":
    unittest.main()
