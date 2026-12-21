"""Tarjeta meteorológica pasiva del Dashboard.

``WeatherWidget`` es un ``QGroupBox`` de solo lectura: nunca hace red,
nunca lee configuración y nunca lanza. Recibe snapshots ya
normalizados (``WeatherSnapshot.to_dict()``) desde ``DashboardTab`` /
``MainWindow`` y pinta los siete estados: sin ubicación, cargando,
datos, datos de caché, sin conexión, error y respuesta inválida.

Presentación: el fondo degradado cambia según la condición
meteorológica (ver ``classify_weather_condition``). El estilo vive en
``ui/theme.py`` (bloque ``WEATHER_QSS``); aquí solo se fija la
propiedad dinámica ``condition`` y los ``objectName``
(``weatherCard``, ``weatherTemp``, ``weatherIcon``, ``weatherDesc``,
``weatherPlace``, ``weatherDetail``, ``weatherSeparator``,
``weatherStatus``). Sin QSS inline.
"""

from __future__ import annotations

import logging

from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

# Umbral (km/h) a partir del cual el viento impone su propio estilo.
# Un valor ausente o inválido nunca cuenta como viento: se usa WMO.
logger = logging.getLogger(__name__)

WIND_OVERRIDE_KMH = 30.0

# WMO -> categoría visual. Reutiliza los códigos de
# ``core/weather_client.py`` sin inventar ninguno.
_WMO_CONDITION: dict[int, str] = {
    0: "sunny",
    1: "sunny",
    2: "partly",
    3: "cloudy",
    45: "fog",
    48: "fog",
    51: "drizzle",
    53: "drizzle",
    55: "drizzle",
    56: "drizzle",
    57: "drizzle",
    61: "rain",
    63: "rain",
    65: "rain",
    66: "rain",
    67: "rain",
    80: "rain",
    81: "rain",
    82: "rain",
    71: "snow",
    73: "snow",
    75: "snow",
    77: "snow",
    85: "snow",
    86: "snow",
    95: "storm",
    96: "storm",
    99: "storm",
}

#: Categorías con estilo propio en ``WEATHER_QSS``.
WEATHER_CONDITIONS = (
    "sunny",
    "partly",
    "cloudy",
    "fog",
    "drizzle",
    "rain",
    "snow",
    "storm",
    "wind",
    "unknown",
)

#: Estados neutros (sin degradado meteorológico).
WEATHER_NEUTRAL = ("disabled", "empty", "idle")


def classify_weather_condition(snapshot: dict | None) -> str:
    """Clasifica un snapshot en una categoría visual. Función pura.

    - ``wind_kmh >= 30`` → ``"wind"`` (overlay sobre cualquier WMO).
    - Viento ausente/inválido/negativo-no-numérico → se usa WMO.
    - WMO desconocido/ausente → ``"unknown"``.
    - ``snapshot`` no-dict → ``"unknown"``.
    - Nunca lanza y nunca muta el snapshot.
    """
    try:
        if not isinstance(snapshot, dict):
            return "unknown"
        try:
            wind = snapshot.get("wind_kmh")
            if wind is not None and not isinstance(wind, bool):
                number = float(wind)
                if number == number and number not in (float("inf"), float("-inf")):
                    if number >= WIND_OVERRIDE_KMH:
                        return "wind"
        except (TypeError, ValueError):
            pass
        try:
            code = snapshot.get("weather_code")
            if code is None or isinstance(code, bool):
                return "unknown"
            return _WMO_CONDITION.get(int(code), "unknown")
        except (TypeError, ValueError):
            return "unknown"
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("ui/weather_widget.py:classify_weather_condition fallo ignorado: %r", exc)
        return "unknown"


def _format_temp(value: Any) -> str:
    try:
        if value is None or isinstance(value, bool):
            return "—"
        return f"{float(value):.1f}".replace(".", ",") + " °C"
    except (TypeError, ValueError):
        return "—"


def _format_wind(value: Any) -> str:
    try:
        if value is None or isinstance(value, bool):
            return "—"
        number = float(value)
        if number < 0:
            return "—"
        if number >= 10:
            return f"{int(round(number))} km/h"
        return f"{number:.1f}".replace(".", ",") + " km/h"
    except (TypeError, ValueError):
        return "—"


def _format_percent(value: Any) -> str:
    try:
        if value is None or isinstance(value, bool):
            return "—"
        number = int(round(float(value)))
        if number < 0 or number > 100:
            return "—"
        return f"{number} %"
    except (TypeError, ValueError):
        return "—"


def _format_clock(observed_at: Any) -> str:
    """Extrae HH:MM de un ISO ("2026-11-23T14:00" o con zona)."""
    try:
        text = str(observed_at or "").strip()
        if "T" in text:
            clock = text.split("T", 1)[1][:5]
            if len(clock) == 5 and clock[2] == ":":
                return clock
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("ui/weather_widget.py:_format_clock fallo ignorado: %r", exc)
    return ""


class WeatherWidget(QGroupBox):
    """Tarjeta compacta con el pronóstico actual."""

    retry_requested = Signal()

    def __init__(self, parent: QWidget | None = None, *, compact: bool = False):
        super().__init__("Meteorología", parent)
        self.setObjectName("weatherCard")
        self._compact = bool(compact)
        if self._compact:
            # La capa compacta vive en theme.py (#weatherCard[compact]):
            # el QSS pisa la fuente del widget, así que el tamaño se
            # pide por propiedad dinámica, no con setFont.
            try:
                self.setProperty("compact", "true")
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/weather_widget.py:__init__ fallo ignorado: %r", exc)
        self._has_data = False
        self._condition = "empty"
        layout = QVBoxLayout(self)
        if self._compact:
            # Tira de contexto del Dashboard: márgenes mínimos para
            # que ocupe una sola altura junto al resto de tarjetas.
            layout.setContentsMargins(12, 6, 12, 6)
            layout.setSpacing(2)
        else:
            layout.setContentsMargins(16, 18, 16, 14)
            layout.setSpacing(8)

        # Fila principal: icono generoso + temperatura protagonista.
        hero = QHBoxLayout()
        hero.setSpacing(14)
        self.icon_label = QLabel("📍")
        self.icon_label.setObjectName("weatherIcon")
        self.icon_label.setAccessibleName("Icono meteorológico")
        try:
            font = self.icon_label.font()
            font.setPointSize(18 if self._compact else 48)
            self.icon_label.setFont(font)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/weather_widget.py:__init__ fallo ignorado: %r", exc)
        self.icon_label.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        hero.addWidget(self.icon_label)

        main_col = QVBoxLayout()
        main_col.setSpacing(2)
        self.temp_label = QLabel("—")
        self.temp_label.setObjectName("weatherTemp")
        try:
            temp_font = self.temp_label.font()
            temp_font.setPointSize(20 if self._compact else 32)
            temp_font.setBold(True)
            self.temp_label.setFont(temp_font)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/weather_widget.py:__init__ fallo ignorado: %r", exc)
        main_col.addWidget(self.temp_label)
        self.desc_label = QLabel("Sin ubicación configurada")
        self.desc_label.setObjectName("weatherDesc")
        try:
            desc_font = self.desc_label.font()
            desc_font.setPointSize(12 if self._compact else 14)
            desc_font.setBold(True)
            self.desc_label.setFont(desc_font)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/weather_widget.py:__init__ fallo ignorado: %r", exc)
        # En la tira compacta sin wrap: el alto manda (texto completo
        # en tooltip/accesible, ver _refresh_accessible).
        self.desc_label.setWordWrap(not self._compact)
        main_col.addWidget(self.desc_label)
        if self._compact:
            # Tira de una sola línea: temperatura y descripción en
            # fila (el apilado costaba una altura entera).
            hero.addWidget(self.temp_label)
            hero.addWidget(self.desc_label)
            hero.addStretch(1)
        else:
            hero.addLayout(main_col, 1)

        self.place_label = QLabel("")
        self.place_label.setObjectName("weatherPlace")
        self.place_label.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop
        )
        self.place_label.setWordWrap(not self._compact)
        hero.addWidget(self.place_label)
        layout.addLayout(hero)

        # Separador visual entre hero y datos secundarios.
        separator = QFrame()
        separator.setObjectName("weatherSeparator")
        separator.setFrameShape(QFrame.Shape.HLine)
        separator.setFrameShadow(QFrame.Shadow.Plain)
        separator.setFixedHeight(1)
        self.separator = separator
        layout.addWidget(separator)

        # Fila de detalles: sensación / humedad / viento / lluvia.
        details = QHBoxLayout()
        details.setSpacing(12)
        self.feels_label = self._make_detail("Sensación: —")
        self.humidity_label = self._make_detail("Humedad: —")
        self.wind_label = self._make_detail("Viento: —")
        self.rain_label = self._make_detail("Lluvia: —")
        for widget in (
            self.feels_label,
            self.humidity_label,
            self.wind_label,
            self.rain_label,
        ):
            details.addWidget(widget)
        details.addStretch(1)
        layout.addLayout(details)

        # Sección Hoy/Mañana: dos bloques compactos diferenciados con la
        # previsión diaria (extremas de hoy + previsión de mañana).
        forecast_separator = QFrame()
        forecast_separator.setObjectName("weatherSeparator")
        forecast_separator.setFrameShape(QFrame.Shape.HLine)
        forecast_separator.setFrameShadow(QFrame.Shadow.Plain)
        forecast_separator.setFixedHeight(1)
        self.forecast_separator = forecast_separator
        layout.addWidget(forecast_separator)

        forecast = QHBoxLayout()
        forecast.setSpacing(12)
        today_col = QVBoxLayout()
        today_col.setSpacing(2)
        self.today_title = self._make_forecast_title("HOY")
        self.today_range_label = self._make_detail("Mín. — · Máx. —")
        today_col.addWidget(self.today_title)
        today_col.addWidget(self.today_range_label)
        forecast.addLayout(today_col, 1)

        tomorrow_col = QVBoxLayout()
        tomorrow_col.setSpacing(2)
        self.tomorrow_title = self._make_forecast_title("MAÑANA")
        self.tomorrow_main_label = self._make_detail("Sin previsión")
        self.tomorrow_range_label = self._make_detail("Mín. — · Máx. —")
        self.tomorrow_rain_label = self._make_detail("Prob. lluvia: —")
        tomorrow_col.addWidget(self.tomorrow_title)
        tomorrow_col.addWidget(self.tomorrow_main_label)
        tomorrow_col.addWidget(self.tomorrow_range_label)
        tomorrow_col.addWidget(self.tomorrow_rain_label)
        forecast.addLayout(tomorrow_col, 1)
        layout.addLayout(forecast)
        if self._compact:
            # Tira del Dashboard: la previsión Hoy/Mañana no ocupa
            # sección propia; mañana se resume en la línea de estado
            # (ver set_snapshot). Las etiquetas siguen existiendo y
            # actualizándose (tests y accesibilidad incluidos). El
            # separador hero/detalles también sobra en la tira.
            for _w in (
                separator,
                forecast_separator,
                self.today_title,
                self.today_range_label,
                self.tomorrow_title,
                self.tomorrow_main_label,
                self.tomorrow_range_label,
                self.tomorrow_rain_label,
            ):
                _w.setVisible(False)

        # Fila de estado + reintento.
        status_row = QHBoxLayout()
        status_row.setSpacing(8)
        self.status_label = QLabel("Sin ubicación configurada")
        self.status_label.setObjectName("weatherStatus")
        self.status_label.setWordWrap(not self._compact)
        status_row.addWidget(self.status_label, 1)
        self.retry_button = QPushButton("Reintentar")
        self.retry_button.setObjectName("ghostButton")
        self.retry_button.setToolTip("Volver a consultar el pronóstico")
        self.retry_button.setAccessibleName("Reintentar consulta meteorológica")
        self.retry_button.setVisible(False)
        try:
            self.retry_button.clicked.connect(self.retry_requested.emit)
        except (RuntimeError, TypeError):
            pass
        status_row.addWidget(self.retry_button)
        layout.addLayout(status_row)

        self.setAccessibleName("Información meteorológica")
        self._apply_condition("empty")
        self._refresh_accessible("Sin ubicación configurada")

    # ------------------------------------------------------------------
    # Construcción
    # ------------------------------------------------------------------
    def _make_detail(self, text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("weatherDetail")
        # En compacto las líneas de detalle no envuelven: cada salto
        # añadía una fila entera a la tarjeta inferior del Dashboard.
        label.setWordWrap(not getattr(self, "_compact", False))
        return label

    def _make_forecast_title(self, text: str) -> QLabel:
        label = self._make_detail(text)
        try:
            font = label.font()
            font.setBold(True)
            label.setFont(font)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/weather_widget.py:_make_forecast_title fallo ignorado: %r", exc)
        label.setAccessibleName(f"Previsión para {text.lower()}")
        return label

    def _apply_condition(self, condition: str) -> None:
        """Fija la propiedad dinámica ``condition`` y repinta el estilo.

        Se propaga a la tarjeta y a cada etiqueta con estilo propio para
        que los selectores QSS ``#id[condition="..."]`` de ``theme.py``
        coincidan. Nunca lanza.
        """
        try:
            name = str(condition or "unknown")
            if name not in WEATHER_CONDITIONS and name not in WEATHER_NEUTRAL:
                name = "unknown"
            self._condition = name
            targets = (
                self,
                self.icon_label,
                self.temp_label,
                self.desc_label,
                self.place_label,
                self.separator,
                self.forecast_separator,
                self.feels_label,
                self.humidity_label,
                self.wind_label,
                self.rain_label,
                self.today_title,
                self.today_range_label,
                self.tomorrow_title,
                self.tomorrow_main_label,
                self.tomorrow_range_label,
                self.tomorrow_rain_label,
                self.status_label,
            )
            for target in targets:
                try:
                    target.setProperty("condition", name)
                except (RuntimeError, TypeError):
                    continue
            try:
                style = self.style()
            except RuntimeError:
                return
            for target in targets:
                try:
                    style.unpolish(target)
                    style.polish(target)
                except (RuntimeError, TypeError):
                    continue
            try:
                self.update()
            except RuntimeError:
                pass
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/weather_widget.py:_apply_condition fallo ignorado: %r", exc)

    @property
    def compact(self) -> bool:
        """True si la tarjeta se construyó en modo compacto (Dashboard)."""
        try:
            return bool(getattr(self, "_compact", False))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/weather_widget.py:compact fallo ignorado: %r", exc)
            return False

    @property
    def condition(self) -> str:
        """Última condición visual aplicada (solo lectura)."""
        try:
            return str(self._condition)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/weather_widget.py:condition fallo ignorado: %r", exc)
            return "unknown"

    # ------------------------------------------------------------------
    # Estados (nunca lanzan)
    # ------------------------------------------------------------------
    def set_disabled(self) -> None:
        """Meteorología desactivada: visible, informativa, sin consultas."""
        try:
            self._has_data = False
            self.icon_label.setText("🌦")
            self.temp_label.setText("—")
            self.desc_label.setText("Meteorología desactivada")
            self.place_label.setText("")
            self.feels_label.setText("Sensación: —")
            self.humidity_label.setText("Humedad: —")
            self.wind_label.setText("Viento: —")
            self.rain_label.setText("Lluvia: —")
            self._reset_forecast()
            self.status_label.setText(
                "Meteorología desactivada. Actívala en Ajustes → Meteorología."
            )
            self.retry_button.setVisible(False)
            self._apply_condition("disabled")
            self._refresh_accessible("Meteorología desactivada")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/weather_widget.py:set_disabled fallo ignorado: %r", exc)

    def set_field_visibility(
        self,
        show_precip: bool = True,
        show_humidity: bool = True,
        show_wind: bool = True,
    ) -> None:
        """Muestra u oculta los detalles de lluvia/humedad/viento.

        Solo presentación: no genera consultas. Nunca lanza.
        """
        try:
            self.rain_label.setVisible(bool(show_precip))
            self.tomorrow_rain_label.setVisible(
                bool(show_precip) and not getattr(self, "_compact", False)
            )
            self.humidity_label.setVisible(bool(show_humidity))
            self.wind_label.setVisible(bool(show_wind))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/weather_widget.py:<módulo> fallo ignorado: %r", exc)

    def set_no_location(self) -> None:
        """Sin ubicación configurada: no se consulta nada."""
        try:
            self._has_data = False
            self.icon_label.setText("📍")
            self.temp_label.setText("—")
            self.desc_label.setText("Sin ubicación configurada")
            self.place_label.setText("")
            self.feels_label.setText("Sensación: —")
            self.humidity_label.setText("Humedad: —")
            self.wind_label.setText("Viento: —")
            self.rain_label.setText("Lluvia: —")
            self._reset_forecast()
            self.status_label.setText(
                "Configura una localidad en Ajustes → Meteorología."
            )
            self.retry_button.setVisible(False)
            self._apply_condition("empty")
            self._refresh_accessible("Sin ubicación configurada")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/weather_widget.py:set_no_location fallo ignorado: %r", exc)

    def set_loading(self) -> None:
        """Consultando el pronóstico (conserva datos previos si los hay)."""
        try:
            if not self._has_data:
                self.icon_label.setText("…")
                self.temp_label.setText("—")
                self.desc_label.setText("Consultando el pronóstico…")
                self._apply_condition("idle")
            self.status_label.setText("Cargando…")
            self.retry_button.setVisible(False)
            self._refresh_accessible("Cargando pronóstico")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/weather_widget.py:set_loading fallo ignorado: %r", exc)

    def set_snapshot(
        self,
        snapshot: dict | None,
        from_cache: bool = False,
        next_update_min: int | None = None,
    ) -> None:
        """Pinta un snapshot válido. ``None``/inválido → estado de error.

        ``next_update_min`` indica en cuántos minutos corresponde la
        próxima actualización (solo informativo; ``None`` lo omite).
        """
        try:
            if not isinstance(snapshot, dict):
                self.set_error("Respuesta meteorológica inválida.")
                return
            temp = _format_temp(snapshot.get("temperature"))
            desc = str(snapshot.get("description") or "—")
            icon = str(snapshot.get("icon") or "❓")
            place = str(snapshot.get("place_name") or "")
            clock = _format_clock(snapshot.get("observed_at"))
            self._has_data = True
            self.icon_label.setText(icon)
            self.temp_label.setText(temp)
            self.desc_label.setText(desc)
            self.place_label.setText(place)
            self.feels_label.setText(f"Sensación: {_format_temp(snapshot.get('feels_like'))}")
            self.humidity_label.setText(
                f"Humedad: {_format_percent(snapshot.get('humidity'))}"
            )
            self.wind_label.setText(f"Viento: {_format_wind(snapshot.get('wind_kmh'))}")
            prob = snapshot.get("precip_prob")
            kind = snapshot.get("precip_kind")
            if prob is None:
                self.rain_label.setText("Lluvia: —")
                self.rain_label.setToolTip("Probabilidad de lluvia no disponible")
            elif kind == "daily_max":
                self.rain_label.setText(f"Lluvia máx.: {_format_percent(prob)}")
                self.rain_label.setToolTip("Probabilidad máxima de hoy (diaria)")
            else:
                self.rain_label.setText(f"Lluvia: {_format_percent(prob)}")
                self.rain_label.setToolTip("Probabilidad en la hora actual")
            if from_cache:
                self.status_label.setText(
                    f"Mostrando datos guardados{(' de las ' + clock) if clock else ''}."
                )
            elif clock:
                self.status_label.setText(f"Actualizado {clock}.")
            else:
                self.status_label.setText("Actualizado.")
            try:
                minutes = int(next_update_min) if next_update_min is not None else None
            except (TypeError, ValueError):
                minutes = None
            if minutes is not None and minutes >= 0:
                try:
                    current = self.status_label.text()
                    self.status_label.setText(
                        f"{current} Próxima actualización en ~{minutes} min."
                    )
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/weather_widget.py:<módulo> fallo ignorado: %r", exc)
            self.retry_button.setVisible(False)
            try:
                self.icon_label.setAccessibleName(f"Icono meteorológico: {desc}")
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/weather_widget.py:<módulo> fallo ignorado: %r", exc)
            self._apply_condition(classify_weather_condition(snapshot))
            self._paint_forecast(snapshot)
            if getattr(self, "_compact", False):
                # La sección Hoy/Mañana está oculta en compacto: su
                # resumen («Mañana: …») vive en la línea de estado.
                try:
                    main_text = self.tomorrow_main_label.text()
                    if main_text and "Sin previsión" not in main_text:
                        current = self.status_label.text()
                        rain_text = self.tomorrow_rain_label.text()
                        suffix = (
                            f" Mañana: {main_text} "
                            f"({self.tomorrow_range_label.text()})."
                        )
                        if rain_text and "—" not in rain_text:
                            suffix = (
                                f" Mañana: {main_text} "
                                f"({self.tomorrow_range_label.text()}; "
                                f"{rain_text})."
                            )
                        self.status_label.setText(f"{current}{suffix}")
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/weather_widget.py:<módulo> fallo ignorado: %r", exc)
            self._refresh_accessible(
                f"{temp}, {desc}. Sensación {self.feels_label.text()}. "
                f"Hoy: {self.today_range_label.text()}. "
                f"Mañana: {self.tomorrow_main_label.text()}, "
                f"{self.tomorrow_range_label.text()}. "
                f"{self.status_label.text()}"
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/weather_widget.py:<módulo> fallo ignorado: %r", exc)
            try:
                self.set_error("Respuesta meteorológica inválida.")
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/weather_widget.py:<módulo> fallo ignorado: %r", exc)

    def set_error(self, message: str) -> None:
        """Error de consulta. Conserva los últimos datos válidos si existen."""
        try:
            text = str(message or "").strip() or "No se pudo obtener el pronóstico."
            if self._has_data:
                # Sin conexión: se conserva el último aspecto meteorológico.
                self.status_label.setText(f"{text} (se muestran los últimos datos).")
            else:
                self.icon_label.setText("❓")
                self.temp_label.setText("—")
                self.desc_label.setText("No disponible")
                self.place_label.setText("")
                self._reset_forecast()
                self.status_label.setText(text)
                self._apply_condition("idle")
            self.retry_button.setVisible(True)
            self._refresh_accessible(text)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/weather_widget.py:set_error fallo ignorado: %r", exc)

    def _reset_forecast(self) -> None:
        """Vacía la sección Hoy/Mañana (sin ubicación, off o error inicial)."""
        try:
            self.today_range_label.setText("Mín. — · Máx. —")
            self.tomorrow_main_label.setText("Sin previsión")
            self.tomorrow_range_label.setText("Mín. — · Máx. —")
            self.tomorrow_rain_label.setText("Prob. lluvia: —")
            self.tomorrow_rain_label.setToolTip("")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/weather_widget.py:_reset_forecast fallo ignorado: %r", exc)

    def _paint_forecast(self, snapshot: dict) -> None:
        """Pinta extremas de hoy y previsión de mañana (solo lo disponible).

        Campos ausentes → "—". Sin bloque de mañana → "Sin previsión".
        Nunca lanza.
        """
        try:
            tmin = _format_temp(snapshot.get("today_min"))
            tmax = _format_temp(snapshot.get("today_max"))
            self.today_range_label.setText(f"Mín. {tmin} · Máx. {tmax}")
            tomorrow = snapshot.get("tomorrow")
            if not isinstance(tomorrow, dict):
                self.tomorrow_main_label.setText("Sin previsión")
                self.tomorrow_range_label.setText("Mín. — · Máx. —")
                self.tomorrow_rain_label.setText("Prob. lluvia: —")
                self.tomorrow_rain_label.setToolTip("")
                return
            icon = str(tomorrow.get("icon") or "❓")
            desc = str(tomorrow.get("description") or "—")
            self.tomorrow_main_label.setText(f"{icon} {desc}")
            self.tomorrow_main_label.setToolTip(f"Mañana: {desc}")
            tmin_t = _format_temp(tomorrow.get("tmin"))
            tmax_t = _format_temp(tomorrow.get("tmax"))
            self.tomorrow_range_label.setText(f"Mín. {tmin_t} · Máx. {tmax_t}")
            prob = tomorrow.get("precip_prob_max")
            if prob is None:
                self.tomorrow_rain_label.setText("Prob. lluvia: —")
                self.tomorrow_rain_label.setToolTip(
                    "Probabilidad de lluvia no disponible"
                )
            else:
                self.tomorrow_rain_label.setText(
                    f"Prob. lluvia: {_format_percent(prob)}"
                )
                self.tomorrow_rain_label.setToolTip(
                    "Probabilidad máxima de mañana"
                )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/weather_widget.py:_paint_forecast fallo ignorado: %r", exc)

    def _refresh_accessible(self, description: str) -> None:
        try:
            self.setAccessibleDescription(str(description))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/weather_widget.py:_refresh_accessible fallo ignorado: %r", exc)
        # En la tira compacta la línea de estado puede recortarse:
        # el texto completo va en su tooltip.
        try:
            if getattr(self, "_compact", False):
                self.status_label.setToolTip(str(description))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/weather_widget.py:_refresh_accessible fallo ignorado: %r", exc)
