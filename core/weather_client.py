"""Cliente Open-Meteo: pronóstico actual + geocodificación (sin API key).

Usa ``urllib`` de la stdlib (como ``tmdb_client``/``update_check``) para
no añadir dependencias. Nunca se ejecuta en el hilo GUI directamente:
los llamantes (``WeatherCache``) lo invocan desde un QThread one-shot.

Endpoints:
- Pronóstico: https://api.open-meteo.com/v1/forecast
- Geocodificación: https://geocoding-api.open-meteo.com/v1/search
"""

from __future__ import annotations

import json
import socket
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search"
USER_AGENT = "devhub-weather/1.0 (+https://github.com/RubenMeju/devhub)"
TIMEOUT_S = 9.0
MAX_BODY_BYTES = 256 * 1024


class WeatherError(Exception):
    """Base de errores meteorológicos."""


class WeatherNetworkError(WeatherError):
    """Fallo de red/conexión."""


class WeatherTimeoutError(WeatherNetworkError):
    """Tiempo de espera agotado."""


class WeatherHTTPError(WeatherError):
    """Error HTTP con código de estado."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class WeatherRateLimitError(WeatherHTTPError):
    """HTTP 429: no reintentar en bucle (backoff a cargo del llamante)."""


class WeatherInvalidResponseError(WeatherError):
    """Respuesta inválida o incompleta."""


# WMO Weather interpretation codes -> (descripción ES, icono texto).
_WMO_MAP: dict[int, tuple[str, str]] = {
    0: ("Despejado", "☀"),
    1: ("Casi despejado", "🌤"),
    2: ("Parcialmente nublado", "⛅"),
    3: ("Cubierto", "☁"),
    45: ("Niebla", "🌫"),
    48: ("Niebla con escarcha", "🌫"),
    51: ("Llovizna ligera", "🌧"),
    53: ("Llovizna", "🌧"),
    55: ("Llovizna intensa", "🌧"),
    56: ("Llovizna helada", "🌧"),
    57: ("Llovizna helada", "🌧"),
    61: ("Lluvia débil", "🌧"),
    63: ("Lluvia", "🌧"),
    65: ("Lluvia intensa", "🌧"),
    66: ("Lluvia helada", "🌧"),
    67: ("Lluvia helada", "🌧"),
    71: ("Nieve débil", "❄"),
    73: ("Nieve", "❄"),
    75: ("Nieve intensa", "❄"),
    77: ("Granizo", "❄"),
    80: ("Chubascos débiles", "🌧"),
    81: ("Chubascos", "🌧"),
    82: ("Chubascos fuertes", "🌧"),
    85: ("Chubascos de nieve", "❄"),
    86: ("Chubascos de nieve", "❄"),
    95: ("Tormenta", "⛈"),
    96: ("Tormenta con granizo", "⛈"),
    99: ("Tormenta con granizo", "⛈"),
}


def describe_wmo(code: Any) -> tuple[str, str]:
    """Devuelve (descripción ES, icono) para un código WMO.

    Códigos desconocidos/ausentes → ("—", "❓"). Nunca lanza.
    """
    try:
        number = int(code)
    except (TypeError, ValueError):
        return ("—", "❓")
    return _WMO_MAP.get(number, ("No disponible", "❓"))


def validate_coords(latitude: Any, longitude: Any) -> tuple[float, float]:
    """Valida y normaliza coordenadas. Lanza ``WeatherInvalidResponseError``.

    Rango: latitud [-90, 90], longitud [-180, 180]. No acepta NaN/inf.
    """
    if isinstance(latitude, bool) or isinstance(longitude, bool):
        # float(True) == 1.0 colaría como coordenada válida.
        raise WeatherInvalidResponseError("Coordenadas no válidas.")
    try:
        lat = float(latitude)
        lon = float(longitude)
    except (TypeError, ValueError) as exc:
        raise WeatherInvalidResponseError("Coordenadas no válidas.") from exc
    import math as _math

    if (
        _math.isnan(lat)
        or _math.isnan(lon)
        or _math.isinf(lat)
        or _math.isinf(lon)
        or not (-90.0 <= lat <= 90.0)
        or not (-180.0 <= lon <= 180.0)
    ):
        raise WeatherInvalidResponseError("Coordenadas fuera de rango.")
    return lat, lon


@dataclass(frozen=True)
class WeatherSnapshot:
    """Pronóstico actual normalizado (solo datos, sin secretos)."""

    temperature: float | None = None
    feels_like: float | None = None
    humidity: int | None = None
    wind_kmh: float | None = None
    precip_prob: int | None = None
    # "hourly" (prob. de la hora actual) o "daily_max" (máx. de hoy).
    precip_kind: str | None = None
    weather_code: int | None = None
    description: str = "—"
    icon: str = "❓"
    observed_at: str | None = None
    place_name: str = ""
    latitude: float | None = None
    longitude: float | None = None
    # Mínima/máxima del día actual (Open-Meteo ``daily``, pueden faltar).
    today_min: float | None = None
    today_max: float | None = None
    # Previsión de mañana (dict saneo o None): ``date``, ``tmin``,
    # ``tmax``, ``weather_code``, ``description``, ``icon`` y
    # ``precip_prob_max``. Ausente/parcial → None o solo lo disponible.
    tomorrow: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        try:
            tomorrow = dict(self.tomorrow) if isinstance(self.tomorrow, dict) else None
        except (AttributeError, TypeError, ValueError):
            tomorrow = None
        return {
            "temperature": self.temperature,
            "feels_like": self.feels_like,
            "humidity": self.humidity,
            "wind_kmh": self.wind_kmh,
            "precip_prob": self.precip_prob,
            "precip_kind": self.precip_kind,
            "weather_code": self.weather_code,
            "description": self.description,
            "icon": self.icon,
            "observed_at": self.observed_at,
            "place_name": self.place_name,
            "latitude": self.latitude,
            "longitude": self.longitude,
            "today_min": self.today_min,
            "today_max": self.today_max,
            "tomorrow": tomorrow,
        }

    @classmethod
    def from_dict(cls, data: Any) -> "WeatherSnapshot":
        if not isinstance(data, dict):
            raise WeatherInvalidResponseError("Snapshot sin formato esperado.")
        code = data.get("weather_code")
        try:
            code_int = int(code) if code is not None else None
        except (TypeError, ValueError):
            code_int = None
        desc, icon = describe_wmo(code_int)
        tomorrow = _sanitize_tomorrow(data.get("tomorrow"))
        return cls(
            temperature=_as_float(data.get("temperature")),
            feels_like=_as_float(data.get("feels_like")),
            humidity=_as_int(data.get("humidity")),
            wind_kmh=_as_float(data.get("wind_kmh")),
            precip_prob=_as_int(data.get("precip_prob")),
            precip_kind=data.get("precip_kind")
            if data.get("precip_kind") in ("hourly", "daily_max")
            else None,
            weather_code=code_int,
            description=str(data.get("description") or desc),
            icon=str(data.get("icon") or icon),
            observed_at=str(data.get("observed_at"))
            if data.get("observed_at")
            else None,
            place_name=str(data.get("place_name") or ""),
            latitude=_as_float(data.get("latitude")),
            longitude=_as_float(data.get("longitude")),
            today_min=_as_float(data.get("today_min")),
            today_max=_as_float(data.get("today_max")),
            tomorrow=tomorrow,
        )


def _sanitize_tomorrow(value: Any) -> dict[str, Any] | None:
    """Sanea el bloque de mañana. Parcial → solo lo disponible.

    Todo ausente/inválido → ``None`` (nunca se inventa nada; los ceros
    reales se conservan). Nunca lanza.
    """
    try:
        if not isinstance(value, dict):
            return None
        try:
            code = value.get("weather_code")
            code_int = int(code) if code is not None else None
        except (TypeError, ValueError):
            code_int = None
        desc_default, icon_default = describe_wmo(code_int)
        prob = _as_int(value.get("precip_prob_max"))
        if prob is not None:
            prob = max(0, min(100, prob))
        date = value.get("date")
        date_text = str(date)[:10] if date else None
        result = {
            "date": date_text,
            "tmin": _as_float(value.get("tmin")),
            "tmax": _as_float(value.get("tmax")),
            "weather_code": code_int,
            "description": str(value.get("description") or desc_default),
            "icon": str(value.get("icon") or icon_default),
            "precip_prob_max": prob,
        }
        if all(
            result[key] is None
            for key in ("date", "tmin", "tmax", "precip_prob_max")
        ) and code_int is None:
            return None
        return result
    except Exception:  # noqa: BLE001 - sanitizer total: payload no fiable → None
        return None


def _as_float(value: Any) -> float | None:
    try:
        if value is None or isinstance(value, bool):
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _as_int(value: Any) -> int | None:
    number = _as_float(value)
    if number is None:
        return None
    try:
        return int(round(number))
    except (TypeError, ValueError):
        return None


def _read_json(
    url: str,
    opener: Callable | None = None,
    timeout: float = TIMEOUT_S,
) -> Any:
    """GET + parse JSON con errores tipados. Nunca devuelve parcial."""
    if opener is None:
        # Sin opener inyectado (producción): redirects revalidados por
        # salto, solo hacia el host exacto de la URL inicial.
        from core.http_body import host_of, open_allowed_url

        _host = host_of(url)

        def open_fn(request, timeout=None, _host=_host):  # type: ignore[no-untyped-def]
            return open_allowed_url(request, timeout=timeout, allowed_hosts={_host})

    else:
        open_fn = opener
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})  # noqa: S310 - host exacto via open_allowed_url
    try:
        with open_fn(request, timeout=timeout) as resp:
            try:
                status = int(getattr(resp, "status", 200) or 200)
            except (TypeError, ValueError):
                status = 200
            if status == 429:
                raise WeatherRateLimitError(
                    "Límite de consultas excedido (429).", status=429
                )
            if status < 200 or status >= 300:
                raise WeatherHTTPError(f"Error HTTP {status}.", status=status)
            from core.http_body import deadline_after, read_body_bounded

            raw = read_body_bounded(
                resp, MAX_BODY_BYTES, deadline=deadline_after(timeout * 3)
            )
    except WeatherError:
        raise
    except urllib.error.HTTPError as exc:
        if exc.code == 429:
            raise WeatherRateLimitError(
                "Límite de consultas excedido (429).", status=429
            ) from exc
        raise WeatherHTTPError(f"Error HTTP {exc.code}.", status=exc.code) from exc
    except (TimeoutError, socket.timeout) as exc:
        raise WeatherTimeoutError("Tiempo de espera agotado.") from exc
    except urllib.error.URLError as exc:
        reason = getattr(exc, "reason", None)
        if isinstance(reason, (TimeoutError, socket.timeout)):
            raise WeatherTimeoutError("Tiempo de espera agotado.") from exc
        raise WeatherNetworkError(f"Sin conexión: {reason or exc}.") from exc
    except (OSError, ValueError) as exc:
        raise WeatherNetworkError(f"Error de red: {exc}.") from exc
    if isinstance(raw, (bytes, bytearray)) and len(raw) > MAX_BODY_BYTES:
        raise WeatherInvalidResponseError("Respuesta demasiado grande.")
    try:
        text = bytes(raw).decode("utf-8") if isinstance(raw, (bytes, bytearray)) else str(raw)
        return json.loads(text)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise WeatherInvalidResponseError("Respuesta no es JSON válido.") from exc


def build_forecast_url(latitude: float, longitude: float) -> str:
    """Construye la URL de pronóstico (solo lat/lon + variables mínimas)."""
    lat, lon = validate_coords(latitude, longitude)
    params = {
        "latitude": f"{lat:.4f}",
        "longitude": f"{lon:.4f}",
        "current": (
            "temperature_2m,relative_humidity_2m,apparent_temperature,"
            "weather_code,wind_speed_10m,precipitation"
        ),
        "hourly": "precipitation_probability",
        "daily": (
            "temperature_2m_max,temperature_2m_min,weather_code,"
            "precipitation_probability_max"
        ),
        "timezone": "auto",
        "forecast_days": "2",
        "wind_speed_unit": "kmh",
    }
    return f"{FORECAST_URL}?{urllib.parse.urlencode(params)}"


def parse_forecast(
    payload: Any,
    latitude: float,
    longitude: float,
    place_name: str = "",
) -> WeatherSnapshot:
    """Normaliza la respuesta de /v1/forecast. Lanza ``InvalidResponse``.

    La probabilidad de lluvia se resuelve por prioridad y se etiqueta:
    1. ``hourly.precipitation_probability`` de la hora actual → kind "hourly".
    2. ``daily.precipitation_probability_max[0]`` → kind "daily_max".
    3. Ausente → ``None`` (el widget muestra "—").
    Nunca se mezclan ambas como si fueran el mismo dato.

    Diarios (mín/máx de hoy + previsión de mañana): se validan contra
    la fecha local de ``current.time``. Si ``daily.time[0]`` existe y no
    coincide, se descartan todos los diarios sin invalidar el bloque
    actual. Sin ``daily.time`` se conserva el comportamiento histórico
    (índice 0) para la probabilidad y las extremas de hoy; mañana exige
    fecha y queda en ``None``.
    """
    lat, lon = validate_coords(latitude, longitude)
    if not isinstance(payload, dict):
        raise WeatherInvalidResponseError("Respuesta sin formato esperado.")
    current = payload.get("current")
    if not isinstance(current, dict):
        raise WeatherInvalidResponseError("Respuesta sin bloque 'current'.")
    temperature = _as_float(current.get("temperature_2m"))
    feels_like = _as_float(current.get("apparent_temperature"))
    humidity = _as_int(current.get("relative_humidity_2m"))
    wind = _as_float(current.get("wind_speed_10m"))
    try:
        code = current.get("weather_code")
        code_int = int(code) if code is not None else None
    except (TypeError, ValueError):
        code_int = None
    if (
        temperature is None
        and feels_like is None
        and humidity is None
        and wind is None
        and code_int is None
    ):
        raise WeatherInvalidResponseError("Respuesta 'current' vacía.")
    observed = current.get("time")
    observed_at = str(observed) if observed else None

    precip_prob: int | None = None
    precip_kind: str | None = None
    try:
        hourly = payload.get("hourly")
        if isinstance(hourly, dict):
            times = hourly.get("time")
            probs = hourly.get("precipitation_probability")
            if isinstance(times, list) and isinstance(probs, list) and observed_at:
                # La hora actual de Open-Meteo viene truncada ("YYYY-MM-DDTHH:MM").
                # Comparar prefijo HH:MM es suficiente y tolera segundos/zona.
                needle = str(observed_at)[:16]
                for moment, prob in zip(times, probs):
                    if str(moment)[:16] == needle:
                        value = _as_int(prob)
                        if value is not None:
                            precip_prob = max(0, min(100, value))
                            precip_kind = "hourly"
                        break
    except (AttributeError, TypeError, ValueError):
        pass
    if precip_prob is None:
        try:
            daily = payload.get("daily")
            if isinstance(daily, dict) and _daily_day_ok(daily, observed_at):
                maxima = daily.get("precipitation_probability_max")
                if isinstance(maxima, list) and maxima:
                    value = _as_int(maxima[0])
                    if value is not None:
                        precip_prob = max(0, min(100, value))
                        precip_kind = "daily_max"
        except (AttributeError, TypeError, ValueError):
            pass

    today_min, today_max, tomorrow = _parse_daily(payload, observed_at)

    description, icon = describe_wmo(code_int)
    return WeatherSnapshot(
        temperature=temperature,
        feels_like=feels_like,
        humidity=humidity if humidity is None else max(0, min(100, humidity)),
        wind_kmh=None if wind is None else max(0.0, wind),
        precip_prob=precip_prob,
        precip_kind=precip_kind,
        weather_code=code_int,
        description=description,
        icon=icon,
        observed_at=observed_at,
        place_name=str(place_name or ""),
        latitude=lat,
        longitude=lon,
        today_min=today_min,
        today_max=today_max,
        tomorrow=tomorrow,
    )


def _daily_day_ok(daily: Any, observed_at: str | None) -> bool:
    """Valida ``daily.time[0]`` frente a la fecha local de ``current``.

    Sin array de fechas no hay nada que validar: se conserva el
    comportamiento histórico (índice 0). Nunca lanza.
    """
    try:
        if not isinstance(daily, dict):
            return False
        times = daily.get("time")
        if not isinstance(times, list) or not times:
            return True
        if not observed_at:
            return False
        return str(times[0])[:10] == str(observed_at)[:10]
    except (AttributeError, TypeError, ValueError):
        return False


def _parse_daily(
    payload: Any, observed_at: str | None
) -> tuple[float | None, float | None, dict[str, Any] | None]:
    """Extrae extremas de hoy y previsión de mañana del bloque ``daily``.

    Retorna ``(today_min, today_max, tomorrow)``. Todo ausente o
    fechas inconsistentes → ``(None, None, None)`` sin invalidar el
    bloque actual. Mañana exige fecha propia (índice 1). Nunca lanza.
    """
    try:
        if not isinstance(payload, dict):
            return None, None, None
        daily = payload.get("daily")
        if not isinstance(daily, dict):
            return None, None, None
        if not _daily_day_ok(daily, observed_at):
            return None, None, None
        maxima = daily.get("temperature_2m_max")
        minima = daily.get("temperature_2m_min")
        today_max = (
            _as_float(maxima[0])
            if isinstance(maxima, list) and maxima
            else None
        )
        today_min = (
            _as_float(minima[0])
            if isinstance(minima, list) and minima
            else None
        )
        times = daily.get("time")
        date = (
            str(times[1])[:10]
            if isinstance(times, list) and len(times) > 1 and times[1]
            else None
        )
        codes = daily.get("weather_code")
        try:
            raw_code = codes[1] if isinstance(codes, list) and len(codes) > 1 else None
            code_int = int(raw_code) if raw_code is not None else None
        except (TypeError, ValueError):
            code_int = None
        desc_default, icon_default = describe_wmo(code_int)
        pmax = daily.get("precipitation_probability_max")
        prob = (
            _as_int(pmax[1])
            if isinstance(pmax, list) and len(pmax) > 1
            else None
        )
        if prob is not None:
            prob = max(0, min(100, prob))
        candidate = {
            "date": date,
            "tmin": (
                _as_float(minima[1])
                if isinstance(minima, list) and len(minima) > 1
                else None
            ),
            "tmax": (
                _as_float(maxima[1])
                if isinstance(maxima, list) and len(maxima) > 1
                else None
            ),
            "weather_code": code_int,
            "description": desc_default,
            "icon": icon_default,
            "precip_prob_max": prob,
        }
        if (
            code_int is None
            and candidate["date"] is None
            and candidate["tmin"] is None
            and candidate["tmax"] is None
            and candidate["precip_prob_max"] is None
        ):
            return today_min, today_max, None
        return today_min, today_max, candidate
    except Exception:  # noqa: BLE001 - sanitizer total: payload no fiable → vacío
        return None, None, None


def fetch_current(
    latitude: float,
    longitude: float,
    place_name: str = "",
    opener: Callable | None = None,
    timeout: float = TIMEOUT_S,
) -> WeatherSnapshot:
    """Descarga y normaliza el pronóstico actual (síncrono, para worker)."""
    lat, lon = validate_coords(latitude, longitude)
    url = build_forecast_url(lat, lon)
    payload = _read_json(url, opener=opener, timeout=timeout)
    return parse_forecast(payload, lat, lon, place_name=place_name)


@dataclass(frozen=True)
class PlaceCandidate:
    """Candidato de geocodificación (sin datos personales)."""

    name: str
    latitude: float
    longitude: float
    country: str = ""
    admin1: str = ""

    @property
    def label(self) -> str:
        parts = [self.name]
        if self.admin1:
            parts.append(self.admin1)
        if self.country:
            parts.append(self.country)
        return ", ".join(parts)


def search_places(
    query: str,
    count: int = 5,
    language: str = "es",
    opener: Callable | None = None,
    timeout: float = TIMEOUT_S,
) -> list[PlaceCandidate]:
    """Busca localidades en Open-Meteo Geocoding (sin API key).

    Devuelve candidatos inequívocos con localidad, región y país.
    Query vacía → lista vacía (no es error). Sin resultados → [].
    """
    text = str(query or "").strip()
    if not text:
        return []
    try:
        number = max(1, min(10, int(count)))
    except (TypeError, ValueError):
        number = 5
    params = {
        "name": text,
        "count": str(number),
        "language": str(language or "es"),
        "format": "json",
    }
    url = f"{GEOCODING_URL}?{urllib.parse.urlencode(params)}"
    payload = _read_json(url, opener=opener, timeout=timeout)
    if not isinstance(payload, dict):
        raise WeatherInvalidResponseError("Respuesta sin formato esperado.")
    results = payload.get("results", [])
    if not isinstance(results, list):
        return []
    candidates: list[PlaceCandidate] = []
    for item in results:
        if not isinstance(item, dict):
            continue
        try:
            lat, lon = validate_coords(item.get("latitude"), item.get("longitude"))
        except WeatherInvalidResponseError:
            continue
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        candidates.append(
            PlaceCandidate(
                name=name,
                latitude=lat,
                longitude=lon,
                country=str(item.get("country") or "").strip(),
                admin1=str(item.get("admin1") or "").strip(),
            )
        )
    return candidates


def now_iso() -> str:
    """Momento UTC ISO (para sellos de caché)."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
