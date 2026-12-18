"""Integración meteorológica: config, DashboardTab, MainWindow y Ajustes.

Qt offscreen, config y red simuladas. Nunca toca la config ni la
bóveda reales.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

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


class WeatherConfigTest(unittest.TestCase):
    def test_defaults_opt_in(self):
        from core.config import DEFAULT_CONFIG

        section = DEFAULT_CONFIG.get("weather")
        self.assertIsInstance(section, dict)
        self.assertFalse(section["enabled"])
        self.assertEqual(section["place_name"], "")
        self.assertIsNone(section["latitude"])
        self.assertIsNone(section["longitude"])
        self.assertEqual(section["refresh_minutes"], 30)
        self.assertTrue(section["update_on_open"])
        self.assertTrue(section["show_precip"])
        self.assertTrue(section["show_humidity"])
        self.assertTrue(section["show_wind"])

    def test_sanitize_valid(self):
        from core.config import sanitize_weather_settings

        prefs = sanitize_weather_settings(
            {"enabled": True, "place_name": "Sevilla, ES",
             "latitude": 37.38, "longitude": -5.98, "refresh_minutes": 30}
        )
        enabled, place, lat, lon, minutes = prefs[:5]
        self.assertTrue(enabled)
        self.assertEqual(place, "Sevilla, ES")
        self.assertEqual(lat, 37.38)
        self.assertEqual(minutes, 30)
        self.assertTrue(prefs[5])  # update_on_open
        self.assertTrue(prefs[6])  # show_precip
        self.assertTrue(prefs[7])  # show_humidity
        self.assertTrue(prefs[8])  # show_wind

    def test_sanitize_new_flags(self):
        from core.config import sanitize_weather_settings

        prefs = sanitize_weather_settings(
            {"enabled": True, "latitude": 37.38, "longitude": -5.98,
             "update_on_open": False, "show_precip": False,
             "show_humidity": "x", "show_wind": 0}
        )
        self.assertFalse(prefs[5])
        self.assertFalse(prefs[6])
        self.assertTrue(prefs[7])  # tipo inválido → defecto
        self.assertTrue(prefs[8])  # tipo inválido → defecto

    def test_sanitize_enabled_without_location_forces_off(self):
        from core.config import sanitize_weather_settings

        prefs = sanitize_weather_settings({"enabled": True})
        self.assertFalse(prefs[0])
        self.assertIsNone(prefs[2])
        self.assertIsNone(prefs[3])

    def test_sanitize_bad_coords_and_minutes(self):
        from core.config import sanitize_weather_settings

        prefs = sanitize_weather_settings(
            {"enabled": True, "latitude": 999, "longitude": "x",
             "refresh_minutes": 5}
        )
        self.assertFalse(prefs[0])
        self.assertIsNone(prefs[2])
        self.assertIsNone(prefs[3])
        self.assertEqual(prefs[4], 30)
        prefs2 = sanitize_weather_settings(
            {"enabled": False, "latitude": 10, "longitude": 10,
             "refresh_minutes": 500}
        )
        self.assertEqual(prefs2[4], 30)

    def test_sanitize_never_raises(self):
        from core.config import sanitize_weather_settings

        for raw in (None, "x", 42, {"latitude": float("nan")}, {"minutes": True}):
            try:
                sanitize_weather_settings(raw)
            except Exception as exc:  # noqa: BLE001
                self.fail(f"no debe lanzar con {raw!r}: {exc}")


class DashboardWeatherTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        _app()

    def _tab(self):
        from ui.dashboard_tab import DashboardTab

        tab = DashboardTab()
        tab.show()
        _app().processEvents()
        self.addCleanup(tab.deleteLater)
        return tab

    def test_widget_exists_and_order(self):
        tab = self._tab()
        self.assertTrue(hasattr(tab, "weather_widget"))
        # Rediseño: la meteo compacta vive en la fila inferior junto a
        # los auriculares; las unidades quedan en la columna derecha.
        right = tab._body_layout.itemAt(1).layout()
        right_order = [
            right.itemAt(i).widget() for i in range(right.count())
        ]
        self.assertIn(tab.drives_widget, right_order)
        bottom_order = [
            tab._bottom_layout.itemAt(i).widget()
            for i in range(tab._bottom_layout.count())
        ]
        self.assertIn(tab.weather_widget, bottom_order)
        self.assertLess(
            bottom_order.index(tab.weather_widget),
            bottom_order.index(tab.headset_group),
        )
        for gauge in (tab.cpu_gauge, tab.ram_gauge, tab.gpu_gauge):
            self.assertTrue(hasattr(gauge, "set_metrics"))

    def test_visibility_and_states(self):
        tab = self._tab()
        # La tarjeta es siempre visible, incluso desactivada.
        tab.set_weather_visible(True)
        self.assertTrue(tab.weather_widget.isVisible())
        tab.set_weather_disabled()
        self.assertTrue(tab.weather_widget.isVisible())
        self.assertIn("desactivada", tab.weather_widget.status_label.text().lower())
        tab.set_weather_no_location()
        self.assertIn("Ajustes", tab.weather_widget.status_label.text())
        tab.set_weather_loading()
        tab.set_weather_snapshot(None)
        self.assertTrue(tab.weather_widget.retry_button.isVisible())
        tab.set_weather_error("Sin conexión")
        self.assertIn("Sin conexión", tab.weather_widget.status_label.text())

    def test_retry_and_update_emit_weather_signal(self):
        tab = self._tab()
        fired = []
        tab.weather_refresh_requested.connect(lambda force: fired.append(force))
        tab.weather_widget.retry_requested.emit()
        _app().processEvents()
        self.assertEqual(fired, [True])
        fired.clear()
        tab._request_update()
        _app().processEvents()
        self.assertIn(True, fired)


class MainWindowWeatherLogicTest(unittest.TestCase):
    """Ejercita MainWindow._refresh_weather sin instanciar la ventana."""

    @classmethod
    def setUpClass(cls) -> None:
        _app()

    def _harness(self, config_weather):
        from ui.dashboard_tab import DashboardTab
        from ui.main_window import MainWindow
        from core.weather_cache import WeatherCache

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        tab = DashboardTab()
        tab.show()
        _app().processEvents()
        self.addCleanup(tab.deleteLater)
        cache = WeatherCache(
            path=Path(tmp.name) / "weather_cache.json", ttl_s=1800
        )
        self.addCleanup(cache.deleteLater)
        stub = mock.Mock(spec=MainWindow)
        stub.config = {"weather": config_weather}
        stub.dashboard_tab = tab
        stub.weather_cache = cache
        # _weather_prefs solo lee self.config: usar la implementación real.
        stub._weather_prefs = lambda: MainWindow._weather_prefs(stub)  # noqa: E731
        stub._paint_weather_state = lambda: MainWindow._paint_weather_state(stub)  # noqa: E731
        return stub, tab, cache

    def test_disabled_hides_and_no_request(self):
        from ui.main_window import MainWindow

        stub, tab, cache = self._harness({"enabled": False})
        with mock.patch.object(cache, "request") as req:
            MainWindow._refresh_weather(stub, False)
            req.assert_not_called()
        # La tarjeta siempre está visible, con estado de desactivada.
        self.assertTrue(tab.weather_widget.isVisible())
        self.assertIn("desactivada", tab.weather_widget.status_label.text().lower())

    def test_disabled_abandons_inflight_and_ignores_results(self):
        from ui.main_window import MainWindow

        stub, tab, cache = self._harness({"enabled": False})
        cache._fetching = True
        MainWindow._refresh_weather(stub, False)
        got = []
        cache.weather_ready.connect(lambda d: got.append(d))
        cache._on_ok({"temperature": 99.0}, generation=cache._generation - 1)
        self.assertEqual(got, [])
        self.assertIn("desactivada", tab.weather_widget.status_label.text().lower())

    def test_disabled_manual_retry_generates_no_network(self):
        from ui.main_window import MainWindow

        stub, tab, cache = self._harness({"enabled": False})
        with mock.patch.object(cache, "request") as req:
            MainWindow._on_weather_refresh_requested(stub, True)
            MainWindow._refresh_weather(stub, True)
            req.assert_not_called()

    def test_old_config_without_weather_section(self):
        from ui.main_window import MainWindow

        stub, tab, cache = self._harness({})
        stub.config = {}
        with mock.patch.object(cache, "request") as req:
            MainWindow._refresh_weather(stub, False)
            req.assert_not_called()
        self.assertTrue(tab.weather_widget.isVisible())
        self.assertIn("desactivada", tab.weather_widget.status_label.text().lower())

    def test_no_location_state_and_no_request(self):
        from ui.main_window import MainWindow

        stub, tab, cache = self._harness({"enabled": True})
        with mock.patch.object(cache, "request") as req:
            MainWindow._refresh_weather(stub, False)
            req.assert_not_called()
        self.assertTrue(tab.weather_widget.isVisible())
        self.assertIn("Ajustes", tab.weather_widget.status_label.text())

    def test_with_location_requests_once(self):
        from ui.main_window import MainWindow

        stub, tab, cache = self._harness(
            {"enabled": True, "place_name": "Sevilla, ES",
             "latitude": 37.38, "longitude": -5.98, "refresh_minutes": 30}
        )
        with mock.patch.object(cache, "request", return_value=True) as req:
            MainWindow._refresh_weather(stub, False)
            self.assertEqual(req.call_count, 1)
        self.assertTrue(tab.weather_widget.isVisible())
        self.assertTrue(cache.has_location)

    def test_ready_and_failed_handlers(self):
        from ui.main_window import MainWindow

        stub, tab, cache = self._harness(
            {"enabled": True, "place_name": "S", "latitude": 37.38,
             "longitude": -5.98, "refresh_minutes": 30}
        )
        snapshot = {
            "temperature": 21.4, "feels_like": 20.0, "humidity": 50,
            "wind_kmh": 10.0, "precip_prob": 5, "precip_kind": "hourly",
            "weather_code": 1, "description": "Casi despejado", "icon": "🌤",
            "observed_at": "2026-11-23T14:00", "place_name": "S",
            "latitude": 37.38, "longitude": -5.98,
        }
        MainWindow._on_weather_ready(stub, snapshot)
        self.assertIn("21,4", tab.weather_widget.temp_label.text())
        MainWindow._on_weather_failed(stub, "Sin conexión")
        self.assertIn("Sin conexión", tab.weather_widget.status_label.text())


class SettingsWeatherTabTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        _app()

    def _dialog(self):
        import core.config as config_mod
        from ui.settings_dialog import SettingsDialog

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        fake_file = Path(tmp.name) / "config.json"
        patcher = mock.patch.object(config_mod, "CONFIG_FILE", fake_file)
        patcher.start()
        self.addCleanup(patcher.stop)
        dlg = SettingsDialog(parent=None, config={}, ocio_tab=None,
                             on_config_fresh=None)
        dlg.show()
        _app().processEvents()
        self.addCleanup(dlg.deleteLater)
        return dlg

    def test_weather_tab_exists(self):
        dlg = self._dialog()
        labels = [
            dlg.tabs.tabText(i) for i in range(dlg.tabs.count())
        ]
        self.assertIn("Panel", labels)
        titles = [
            g.title() for g in dlg.findChildren(
                __import__(
                    "PySide6.QtWidgets", fromlist=["QGroupBox"]
                ).QGroupBox
            )
        ]
        self.assertIn("Meteorología", titles)

    def test_enable_toggle_persists(self):
        import json

        import core.config as config_mod

        dlg = self._dialog()
        tab_index = [
            dlg.tabs.tabText(i) for i in range(dlg.tabs.count())
        ].index("Panel")
        dlg.tabs.setCurrentIndex(tab_index)
        # Sin ubicación, activar se sanea a desactivado (sin consultas).
        dlg.chk_weather.setChecked(True)
        _app().processEvents()
        saved = json.loads(config_mod.CONFIG_FILE.read_text(encoding="utf-8"))
        self.assertIn("weather", saved)
        # Intervalo válido sí persiste.
        dlg.spin_weather_minutes.setValue(45)
        _app().processEvents()
        saved = json.loads(config_mod.CONFIG_FILE.read_text(encoding="utf-8"))
        self.assertEqual(saved["weather"]["refresh_minutes"], 45)

    def test_search_thread_emits_dicts(self):
        from ui.settings_dialog import _PlaceSearchThread

        with mock.patch(
            "core.weather_client.search_places"
        ) as search:
            from core.weather_client import PlaceCandidate

            search.return_value = [
                PlaceCandidate(name="Sevilla", latitude=37.38,
                               longitude=-5.98, country="España",
                               admin1="Andalucía")
            ]
            thread = _PlaceSearchThread("sevilla")
            got = []
            thread.search_ok.connect(lambda payload: got.append(payload))
            thread.run()
            self.assertEqual(len(got), 1)
            self.assertEqual(got[0][0]["label"], "Sevilla, Andalucía, España")

    def test_new_display_flags_persist(self):
        import json

        import core.config as config_mod

        dlg = self._dialog()
        dlg.chk_weather_show_precip.setChecked(False)
        dlg.chk_weather_show_humidity.setChecked(False)
        dlg.chk_weather_show_wind.setChecked(False)
        dlg.chk_weather_update_open.setChecked(False)
        _app().processEvents()
        saved = json.loads(config_mod.CONFIG_FILE.read_text(encoding="utf-8"))
        section = saved.get("weather", {})
        self.assertFalse(section.get("show_precip"))
        self.assertFalse(section.get("show_humidity"))
        self.assertFalse(section.get("show_wind"))
        self.assertFalse(section.get("update_on_open"))


class WeatherVisibilityAndFieldsTest(unittest.TestCase):
    """Tarjeta siempre visible + flags de presentación."""

    @classmethod
    def setUpClass(cls) -> None:
        _app()

    def _harness(self, config_weather):
        from ui.dashboard_tab import DashboardTab
        from ui.main_window import MainWindow
        from core.weather_cache import WeatherCache

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        tab = DashboardTab()
        tab.show()
        _app().processEvents()
        self.addCleanup(tab.deleteLater)
        cache = WeatherCache(
            path=Path(tmp.name) / "weather_cache.json", ttl_s=1800
        )
        self.addCleanup(cache.deleteLater)
        stub = mock.Mock(spec=MainWindow)
        stub.config = {"weather": config_weather}
        stub.dashboard_tab = tab
        stub.weather_cache = cache
        # _weather_prefs solo lee self.config: usar la implementación real.
        stub._weather_prefs = lambda: MainWindow._weather_prefs(stub)  # noqa: E731
        stub._paint_weather_state = lambda: MainWindow._paint_weather_state(stub)  # noqa: E731
        stub._refresh_weather = lambda force=False: MainWindow._refresh_weather(stub, force)  # noqa: E731
        return stub, tab, cache

    def test_enabled_no_location_shows_notice(self):
        from ui.main_window import MainWindow

        stub, tab, cache = self._harness({"enabled": True})
        with mock.patch.object(cache, "request") as req:
            MainWindow._refresh_weather(stub, False)
            req.assert_not_called()
        self.assertTrue(tab.weather_widget.isVisible())
        self.assertIn("Ajustes", tab.weather_widget.status_label.text())

    def test_field_flags_hide_details(self):
        from ui.main_window import MainWindow

        stub, tab, cache = self._harness(
            {"enabled": True, "place_name": "S", "latitude": 37.38,
             "longitude": -5.98, "refresh_minutes": 30,
             "show_precip": False, "show_humidity": False,
             "show_wind": True}
        )
        with mock.patch.object(cache, "request", return_value=True):
            MainWindow._refresh_weather(stub, False)
        self.assertFalse(tab.weather_widget.rain_label.isVisible())
        self.assertFalse(tab.weather_widget.humidity_label.isVisible())
        self.assertTrue(tab.weather_widget.wind_label.isVisible())

    def test_next_update_shown_with_cached_data(self):
        import time as _time

        from ui.main_window import MainWindow
        from core.weather_client import WeatherSnapshot

        stub, tab, cache = self._harness(
            {"enabled": True, "place_name": "S", "latitude": 37.38,
             "longitude": -5.98, "refresh_minutes": 30}
        )
        snap = WeatherSnapshot(
            temperature=20.0, feels_like=19.0, humidity=50, wind_kmh=10.0,
            precip_prob=5, precip_kind="hourly", weather_code=1,
            description="X", icon="☀", observed_at="2026-11-23T14:00",
            place_name="S", latitude=37.38, longitude=-5.98,
        ).to_dict()
        cache.set_location(37.38, -5.98, "S")
        cache._snapshot = dict(snap)
        cache._snapshot_at = _time.monotonic()
        with mock.patch.object(cache, "request", return_value=True):
            MainWindow._refresh_weather(stub, False)
        self.assertIn("Próxima actualización", tab.weather_widget.status_label.text())

    def test_tab_enter_respects_update_on_open(self):
        from ui.main_window import MainWindow

        for flag, expect_request in ((True, True), (False, False)):
            stub, tab, cache = self._harness(
                {"enabled": True, "place_name": "S", "latitude": 37.38,
                 "longitude": -5.98, "refresh_minutes": 30,
                 "update_on_open": flag}
            )
            stub.tabs = mock.Mock()
            stub.tabs.indexOf.side_effect = lambda w: {
                id(tab): 0,
            }.get(id(w), 99)
            stub.tabs.currentWidget.return_value = tab
            stub._tasks_tab_index = 7
            stub._previous_tab_index = 99
            stub.tasks_tab = mock.Mock()
            stub.vault_tab = mock.Mock()
            stub.ocio_tab = mock.Mock()
            with mock.patch.object(
                cache, "request", return_value=True
            ) as req:
                MainWindow._on_tab_changed(stub, 0)
                self.assertEqual(req.call_count, 1 if expect_request else 0,
                                 f"update_on_open={flag}")
                # Al entrar al Dashboard también se refrescan las unidades.
                self.assertEqual(stub.request_drives_refresh.call_count, 1)
            # En ambos casos la tarjeta sigue visible.
            self.assertTrue(tab.weather_widget.isVisible())


class WeatherAbandonTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        _app()

    def test_stale_generation_results_ignored(self):
        import tempfile as _tf

        from core.weather_cache import WeatherCache

        tmp = _tf.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cache = WeatherCache(path=Path(tmp.name) / "w.json")
        self.addCleanup(cache.deleteLater)
        cache.set_location(37.38, -5.98, "Sevilla")
        gen = cache._generation
        cache.abandon()
        got, failed = [], []
        cache.weather_ready.connect(lambda d: got.append(d))
        cache.weather_failed.connect(lambda m: failed.append(m))
        cache._on_ok({"temperature": 1.0}, generation=gen)
        cache._on_failed("boom", generation=gen)
        self.assertEqual(got, [])
        self.assertEqual(failed, [])
        # La generación actual sí procesa.
        cache._on_ok({"temperature": 2.0}, generation=cache._generation)
        self.assertEqual(len(got), 1)

    def test_location_change_invalidates_inflight(self):
        import tempfile as _tf

        from core.weather_cache import WeatherCache

        tmp = _tf.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cache = WeatherCache(path=Path(tmp.name) / "w.json")
        self.addCleanup(cache.deleteLater)
        cache.set_location(37.38, -5.98, "Sevilla")
        gen = cache._generation
        cache.set_location(40.41, -3.7, "Madrid")
        got = []
        cache.weather_ready.connect(lambda d: got.append(d))
        cache._on_ok({"temperature": 1.0}, generation=gen)
        self.assertEqual(got, [])


if __name__ == "__main__":
    unittest.main()
