"""Tests del cliente meteorológico (respuestas simuladas, sin red real)."""

from __future__ import annotations

import io
import json
import sys
import unittest
import urllib.error
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core import weather_client as wc  # noqa: E402


class _FakeResp:
    def __init__(self, payload, status=200):
        self._data = json.dumps(payload).encode("utf-8")
        self.status = status

    def read(self, *args, **kwargs):
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _opener(payload, status=200):
    def _open(request, timeout=None):
        return _FakeResp(payload, status=status)

    return _open


def _forecast_payload():
    return {
        "current": {
            "time": "2026-11-23T14:00",
            "temperature_2m": 21.4,
            "relative_humidity_2m": 58,
            "apparent_temperature": 20.1,
            "weather_code": 2,
            "wind_speed_10m": 14.2,
            "precipitation": 0.0,
        },
        "hourly": {
            "time": ["2026-11-23T13:00", "2026-11-23T14:00"],
            "precipitation_probability": [5, 10],
        },
        "daily": {"precipitation_probability_max": [30]},
    }


def _daily_payload():
    payload = _forecast_payload()
    payload["daily"] = {
        "time": ["2026-11-23", "2026-11-24"],
        "temperature_2m_max": [19.0, 17.0],
        "temperature_2m_min": [12.0, 11.0],
        "weather_code": [2, 63],
        "precipitation_probability_max": [20, 70],
    }
    return payload


class WeatherClientTest(unittest.TestCase):
    def test_fetch_current_ok_hourly_prob(self):
        snap = wc.fetch_current(37.38, -5.98, place_name="Sevilla, ES",
                                opener=_opener(_forecast_payload()))
        self.assertEqual(snap.temperature, 21.4)
        self.assertEqual(snap.feels_like, 20.1)
        self.assertEqual(snap.humidity, 58)
        self.assertEqual(snap.wind_kmh, 14.2)
        self.assertEqual(snap.precip_prob, 10)
        self.assertEqual(snap.precip_kind, "hourly")
        self.assertEqual(snap.description, "Parcialmente nublado")
        self.assertEqual(snap.place_name, "Sevilla, ES")

    def test_fetch_current_falls_back_to_daily_max(self):
        payload = _forecast_payload()
        payload["hourly"] = {"time": [], "precipitation_probability": []}
        snap = wc.fetch_current(37.38, -5.98, opener=_opener(payload))
        self.assertEqual(snap.precip_prob, 30)
        self.assertEqual(snap.precip_kind, "daily_max")

    def test_fetch_current_no_prob_at_all(self):
        payload = _forecast_payload()
        payload.pop("hourly", None)
        payload.pop("daily", None)
        snap = wc.fetch_current(37.38, -5.98, opener=_opener(payload))
        self.assertIsNone(snap.precip_prob)
        self.assertIsNone(snap.precip_kind)

    def test_fetch_current_empty_current_is_invalid(self):
        with self.assertRaises(wc.WeatherInvalidResponseError):
            wc.fetch_current(37.38, -5.98, opener=_opener({"current": {}}))

    def test_fetch_current_not_json(self):
        class _Bad:
            status = 200

            def read(self, *a, **k):
                return b"not json{"

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        with self.assertRaises(wc.WeatherInvalidResponseError):
            wc.fetch_current(37.38, -5.98,
                             opener=lambda r, timeout=None: _Bad())

    def test_network_error_and_timeout(self):
        def _conn_fail(request, timeout=None):
            raise urllib.error.URLError("dns fail")

        with self.assertRaises(wc.WeatherNetworkError):
            wc.fetch_current(37.38, -5.98, opener=_conn_fail)

        def _timeout(request, timeout=None):
            raise TimeoutError("timed out")

        with self.assertRaises(wc.WeatherTimeoutError):
            wc.fetch_current(37.38, -5.98, opener=_timeout)

    def test_http_errors_and_rate_limit(self):
        def _http500(request, timeout=None):
            raise urllib.error.HTTPError("u", 500, "err", {}, io.BytesIO(b"x"))

        with self.assertRaises(wc.WeatherHTTPError):
            wc.fetch_current(37.38, -5.98, opener=_http500)

        def _http429(request, timeout=None):
            raise urllib.error.HTTPError("u", 429, "rate", {}, io.BytesIO(b"x"))

        with self.assertRaises(wc.WeatherRateLimitError):
            wc.fetch_current(37.38, -5.98, opener=_http429)

    def test_coords_out_of_range(self):
        for lat, lon in [(91, 0), (-91, 0), (0, 181), (0, -181), ("x", 0)]:
            with self.assertRaises(wc.WeatherInvalidResponseError):
                wc.fetch_current(lat, lon, opener=_opener(_forecast_payload()))

    def test_search_places_ok_and_empty_query(self):
        payload = {"results": [
            {"name": "Sevilla", "latitude": 37.38, "longitude": -5.98,
             "country": "España", "admin1": "Andalucía"},
            {"name": "Sevilla la Nueva", "latitude": 40.34, "longitude": -4.02,
             "country": "España", "admin1": "Madrid"},
        ]}
        results = wc.search_places("sevilla", opener=_opener(payload))
        self.assertEqual(len(results), 2)
        self.assertEqual(results[0].label, "Sevilla, Andalucía, España")
        self.assertEqual(results[1].latitude, 40.34)
        self.assertEqual(wc.search_places("   "), [])
        self.assertEqual(wc.search_places("zzz", opener=_opener({"results": []})), [])

    def test_search_places_skips_bad_coords(self):
        payload = {"results": [
            {"name": "X", "latitude": 999, "longitude": 0},
            {"name": "", "latitude": 10, "longitude": 10},
            {"name": "Ok", "latitude": 10, "longitude": 10, "country": "C"},
        ]}
        results = wc.search_places("x", opener=_opener(payload))
        self.assertEqual([r.name for r in results], ["Ok"])

    def test_snapshot_roundtrip_and_wmo_unknown(self):
        snap = wc.WeatherSnapshot(temperature=20.0, weather_code=999)
        back = wc.WeatherSnapshot.from_dict(snap.to_dict())
        self.assertEqual(back.temperature, 20.0)
        desc, _icon = wc.describe_wmo(999)
        self.assertEqual(desc, "No disponible")

    def test_build_forecast_url_requests_two_daily_days(self):
        import urllib.parse as _up

        query = dict(_up.parse_qsl(
            _up.urlsplit(wc.build_forecast_url(37.38, -5.98)).query))
        self.assertEqual(query.get("forecast_days"), "2")
        daily = query.get("daily", "")
        for field in ("temperature_2m_max", "temperature_2m_min",
                      "weather_code", "precipitation_probability_max"):
            self.assertIn(field, daily)

    def test_parse_daily_today_and_tomorrow(self):
        snap = wc.fetch_current(37.38, -5.98, opener=_opener(_daily_payload()))
        self.assertEqual(snap.today_max, 19.0)
        self.assertEqual(snap.today_min, 12.0)
        tomorrow = snap.tomorrow
        self.assertIsInstance(tomorrow, dict)
        self.assertEqual(tomorrow.get("date"), "2026-11-24")
        self.assertEqual(tomorrow.get("tmax"), 17.0)
        self.assertEqual(tomorrow.get("tmin"), 11.0)
        self.assertEqual(tomorrow.get("weather_code"), 63)
        self.assertEqual(tomorrow.get("description"), "Lluvia")
        self.assertEqual(tomorrow.get("precip_prob_max"), 70)
        # El bloque actual sigue intacto.
        self.assertEqual(snap.temperature, 21.4)
        self.assertEqual(snap.precip_kind, "hourly")

    def test_parse_daily_date_mismatch_discards_daily_only(self):
        payload = _daily_payload()
        payload["daily"]["time"] = ["2026-11-20", "2026-11-21"]
        snap = wc.fetch_current(37.38, -5.98, opener=_opener(payload))
        self.assertIsNone(snap.today_max)
        self.assertIsNone(snap.today_min)
        self.assertIsNone(snap.tomorrow)
        # El bloque actual no se invalida.
        self.assertEqual(snap.temperature, 21.4)
        self.assertEqual(snap.precip_prob, 10)

    def test_parse_daily_partial_tomorrow(self):
        payload = _daily_payload()
        payload["daily"] = {
            "time": ["2026-11-23", "2026-11-24"],
            "temperature_2m_max": [19.0, None],
            "temperature_2m_min": [None, 11.0],
        }
        snap = wc.fetch_current(37.38, -5.98, opener=_opener(payload))
        self.assertEqual(snap.today_max, 19.0)
        self.assertIsNone(snap.today_min)
        self.assertEqual((snap.tomorrow or {}).get("tmin"), 11.0)
        self.assertIsNone((snap.tomorrow or {}).get("tmax"))

    def test_parse_daily_single_day_has_no_tomorrow(self):
        payload = _daily_payload()
        for key in ("temperature_2m_max", "temperature_2m_min",
                    "weather_code", "precipitation_probability_max"):
            payload["daily"][key] = payload["daily"][key][:1]
        payload["daily"]["time"] = ["2026-11-23"]
        snap = wc.fetch_current(37.38, -5.98, opener=_opener(payload))
        self.assertEqual(snap.today_max, 19.0)
        self.assertIsNone(snap.tomorrow)

    def test_snapshot_roundtrip_with_forecast_and_legacy(self):
        snap = wc.fetch_current(37.38, -5.98, opener=_opener(_daily_payload()))
        back = wc.WeatherSnapshot.from_dict(snap.to_dict())
        self.assertEqual(back.to_dict(), snap.to_dict())
        # Snapshot antiguo (sin claves nuevas): válido, sin previsión.
        legacy = wc.WeatherSnapshot.from_dict({"temperature": 5.0})
        self.assertIsNone(legacy.today_min)
        self.assertIsNone(legacy.today_max)
        self.assertIsNone(legacy.tomorrow)
        # Basura en mañana → None, sin lanzar.
        self.assertIsNone(wc.WeatherSnapshot.from_dict(
            {"tomorrow": "x"}).tomorrow)
        self.assertIsNone(wc.WeatherSnapshot.from_dict(
            {"tomorrow": {}}).tomorrow)


if __name__ == "__main__":
    unittest.main()
