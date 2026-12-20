"""Tests de WeatherCache (sin red real; opener/thread simulados)."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from PySide6.QtWidgets import QApplication  # noqa: E402

from core import weather_cache as wcache  # noqa: E402
from core.weather_client import WeatherSnapshot  # noqa: E402

_app = QApplication.instance() or QApplication([])


def _snap_dict(temp=20.0):
    return WeatherSnapshot(
        temperature=temp, feels_like=19.0, humidity=55, wind_kmh=12.0,
        precip_prob=10, precip_kind="hourly", weather_code=2,
        description="Parcialmente nublado", icon="⛅",
        observed_at="2026-11-23T14:00", place_name="Sevilla, ES",
        latitude=37.38, longitude=-5.98,
    ).to_dict()


class WeatherCacheTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.path = Path(self._tmp.name) / "weather_cache.json"

    def tearDown(self):
        self._tmp.cleanup()

    def _cache(self, **kwargs):
        kwargs.setdefault("path", self.path)
        kwargs.setdefault("ttl_s", 1800)
        return wcache.WeatherCache(**kwargs)

    def test_request_without_location_returns_false(self):
        cache = self._cache()
        emitted = []
        cache.weather_ready.connect(lambda d: emitted.append(d))
        self.assertFalse(cache.request())
        self.assertFalse(cache.request(force=True))
        self.assertEqual(emitted, [])

    def test_set_location_validates(self):
        cache = self._cache()
        self.assertTrue(cache.set_location(37.38, -5.98, "Sevilla"))
        self.assertTrue(cache.has_location)
        self.assertFalse(cache.set_location(999, 0))
        self.assertTrue(cache.has_location)  # la anterior se conserva

    def test_location_change_invalidates_memory(self):
        cache = self._cache()
        cache.set_location(37.38, -5.98, "Sevilla")
        cache._snapshot = _snap_dict()
        import time as _t

        cache._snapshot_at = _t.monotonic()
        cache.set_location(40.41, -3.7, "Madrid")
        self.assertIsNone(cache.last_snapshot())

    def test_memory_cache_serves_without_fetch(self):
        cache = self._cache()
        cache.set_location(37.38, -5.98, "Sevilla")
        cache._snapshot = _snap_dict()
        cache._snapshot_at = time.monotonic()
        got = []
        cache.weather_ready.connect(lambda d: got.append(d))
        with mock.patch.object(cache, "_start_fetch") as start:
            self.assertTrue(cache.request())
            start.assert_not_called()
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["temperature"], 20.0)

    def test_disk_cache_serves_when_memory_expired(self):
        cache = self._cache(ttl_s=1800)
        cache.set_location(37.38, -5.98, "Sevilla")
        document = {
            "version": wcache.CACHE_VERSION, "snapshot": _snap_dict(),
            "fetched_epoch": time.time(), "fetched_at": "x",
            "place_name": "Sevilla", "latitude": 37.38, "longitude": -5.98,
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(document), encoding="utf-8")
        got = []
        cache.weather_ready.connect(lambda d: got.append(d))
        with mock.patch.object(cache, "_start_fetch") as start:
            self.assertTrue(cache.request())
            start.assert_not_called()
        self.assertEqual(len(got), 1)

    def test_stale_disk_triggers_fetch(self):
        cache = self._cache(ttl_s=1800)
        cache.set_location(37.38, -5.98, "Sevilla")
        document = {
            "version": wcache.CACHE_VERSION, "snapshot": _snap_dict(),
            "fetched_epoch": time.time() - 7200, "fetched_at": "x",
            "place_name": "Sevilla", "latitude": 37.38, "longitude": -5.98,
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(document), encoding="utf-8")
        with mock.patch.object(cache, "_start_fetch") as start:
            cache.request()
            start.assert_called_once()

    def test_disk_for_other_location_ignored(self):
        cache = self._cache(ttl_s=1800)
        cache.set_location(40.41, -3.7, "Madrid")
        document = {
            "version": wcache.CACHE_VERSION, "snapshot": _snap_dict(),
            "fetched_epoch": time.time(), "fetched_at": "x",
            "place_name": "Sevilla", "latitude": 37.38, "longitude": -5.98,
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(document), encoding="utf-8")
        with mock.patch.object(cache, "_start_fetch") as start:
            cache.request()
            start.assert_called_once()

    def test_corrupt_disk_backed_up_and_fetch_started(self):
        cache = self._cache()
        cache.set_location(37.38, -5.98, "Sevilla")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text("{no json", encoding="utf-8")
        with mock.patch.object(cache, "_start_fetch") as start:
            cache.request()
            start.assert_called_once()
        backups = list(self.path.parent.glob("weather_cache.json.corrupt-*"))
        self.assertEqual(len(backups), 1)

    def test_no_duplicate_fetch_while_fetching(self):
        cache = self._cache()
        cache.set_location(37.38, -5.98, "Sevilla")
        cache._fetching = True
        self.assertFalse(cache.request(force=True))

    def test_rate_limit_sets_backoff(self):
        cache = self._cache()
        cache.set_location(37.38, -5.98, "Sevilla")
        failed = []
        cache.weather_failed.connect(lambda m: failed.append(m))
        cache._on_failed("RATE_LIMIT:429")
        self.assertTrue(failed)
        self.assertIn("Límite", failed[0])
        # Con backoff activo, request() no forzado no lanza fetch.
        with mock.patch.object(cache, "_start_fetch") as start:
            self.assertFalse(cache.request())
            start.assert_not_called()

    def test_on_ok_persists_and_keeps_last_on_failure(self):
        cache = self._cache()
        cache.set_location(37.38, -5.98, "Sevilla")
        got = []
        cache.weather_ready.connect(lambda d: got.append(d))
        cache._on_ok(_snap_dict(22.5))
        self.assertEqual(got[0]["temperature"], 22.5)
        self.assertTrue(self.path.is_file())
        # Un fallo posterior conserva los últimos datos válidos.
        cache._on_failed("Sin conexión")
        self.assertEqual(cache.last_snapshot()["temperature"], 22.5)

    @unittest.skipIf(os.name == "nt", "permisos POSIX 0o600 no aplican en Windows")
    def test_write_disk_permissions(self):
        import os

        cache = self._cache()
        cache.set_location(37.38, -5.98, "Sevilla")
        cache._write_disk(_snap_dict())
        mode = os.stat(self.path).st_mode & 0o777
        self.assertEqual(mode, 0o600)

    def test_legacy_disk_triggers_fetch_but_keeps_data(self):
        """Esquema antiguo en TTL: no evita la consulta, conserva datos."""
        cache = self._cache(ttl_s=1800)
        cache.set_location(37.38, -5.98, "Sevilla")
        legacy = _snap_dict()
        self.assertIsNone(legacy.get("tomorrow"))
        document = {
            "version": 1, "snapshot": legacy,
            "fetched_epoch": time.time(), "fetched_at": "x",
            "place_name": "Sevilla", "latitude": 37.38, "longitude": -5.98,
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(document), encoding="utf-8")
        got = []
        cache.weather_ready.connect(lambda d: got.append(d))
        with mock.patch.object(cache, "_start_fetch") as start:
            self.assertTrue(cache.request())
            start.assert_called_once()
        # Los datos existentes siguen disponibles para mostrar.
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0].get("temperature"), 20.0)
        self.assertIsNotNone(cache.last_snapshot())
        # El archivo no se borra ni se limpia.
        self.assertTrue(self.path.is_file())

    def test_legacy_disk_other_location_ignored(self):
        """Esquema antiguo de otra ubicación: fetch sin emitir nada."""
        cache = self._cache(ttl_s=1800)
        cache.set_location(40.41, -3.7, "Madrid")
        document = {
            "version": 1, "snapshot": _snap_dict(),
            "fetched_epoch": time.time(), "fetched_at": "x",
            "place_name": "Sevilla", "latitude": 37.38, "longitude": -5.98,
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(document), encoding="utf-8")
        got = []
        cache.weather_ready.connect(lambda d: got.append(d))
        with mock.patch.object(cache, "_start_fetch") as start:
            cache.request()
            start.assert_called_once()
        self.assertEqual(got, [])
        self.assertIsNone(cache.last_snapshot())

    def test_current_schema_with_none_forecast_is_fresh(self):
        """Esquema actual con previsión en None: fresco, sin fetch."""
        snap = _snap_dict()
        snap["today_min"] = None
        snap["today_max"] = None
        snap["tomorrow"] = None
        cache = self._cache(ttl_s=1800)
        cache.set_location(37.38, -5.98, "Sevilla")
        document = {
            "version": wcache.CACHE_VERSION, "snapshot": snap,
            "fetched_epoch": time.time(), "fetched_at": "x",
            "place_name": "Sevilla", "latitude": 37.38, "longitude": -5.98,
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(document), encoding="utf-8")
        got = []
        cache.weather_ready.connect(lambda d: got.append(d))
        with mock.patch.object(cache, "_start_fetch") as start:
            self.assertTrue(cache.request())
            start.assert_not_called()
        self.assertEqual(len(got), 1)

    def test_write_then_read_new_schema(self):
        """Escritura y lectura con la versión actual del esquema."""
        snap = WeatherSnapshot(
            temperature=18.2, feels_like=17.0, humidity=55, wind_kmh=12.0,
            precip_prob=10, precip_kind="hourly", weather_code=2,
            description="Parcialmente nublado", icon="⛅",
            observed_at="2026-11-23T14:00", place_name="Sevilla, ES",
            latitude=37.38, longitude=-5.98,
            today_min=12.0, today_max=19.0,
            tomorrow={"date": "2026-11-24", "tmin": 11.0, "tmax": 17.0,
                      "weather_code": 63, "description": "Lluvia",
                      "icon": "🌧", "precip_prob_max": 70},
        ).to_dict()
        writer = self._cache(ttl_s=1800)
        writer.set_location(37.38, -5.98, "Sevilla")
        writer._on_ok(snap)
        stored = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(stored.get("version"), wcache.CACHE_VERSION)
        reader = self._cache(ttl_s=1800)
        reader.set_location(37.38, -5.98, "Sevilla")
        got = []
        reader.weather_ready.connect(lambda d: got.append(d))
        with mock.patch.object(reader, "_start_fetch") as start:
            self.assertTrue(reader.request())
            start.assert_not_called()
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0].get("today_max"), 19.0)
        self.assertEqual(got[0].get("tomorrow", {}).get("tmin"), 11.0)

    def test_disk_with_forecast_roundtrips(self):
        """Caché nueva: la previsión de mañana sobrevive al disco."""
        snap = WeatherSnapshot(
            temperature=18.2, feels_like=17.0, humidity=55, wind_kmh=12.0,
            precip_prob=10, precip_kind="hourly", weather_code=2,
            description="Parcialmente nublado", icon="⛅",
            observed_at="2026-11-23T14:00", place_name="Sevilla, ES",
            latitude=37.38, longitude=-5.98,
            today_min=12.0, today_max=19.0,
            tomorrow={"date": "2026-11-24", "tmin": 11.0, "tmax": 17.0,
                      "weather_code": 63, "description": "Lluvia",
                      "icon": "🌧", "precip_prob_max": 70},
        ).to_dict()
        cache = self._cache(ttl_s=1800)
        cache.set_location(37.38, -5.98, "Sevilla")
        document = {
            "version": wcache.CACHE_VERSION, "snapshot": snap,
            "fetched_epoch": time.time(), "fetched_at": "x",
            "place_name": "Sevilla", "latitude": 37.38, "longitude": -5.98,
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(document), encoding="utf-8")
        got = []
        cache.weather_ready.connect(lambda d: got.append(d))
        with mock.patch.object(cache, "_start_fetch") as start:
            self.assertTrue(cache.request())
            start.assert_not_called()
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0].get("today_max"), 19.0)
        self.assertEqual(got[0].get("tomorrow", {}).get("precip_prob_max"), 70)


if __name__ == "__main__":
    unittest.main()
