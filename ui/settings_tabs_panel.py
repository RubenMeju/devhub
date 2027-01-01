"""Pestaña Panel (monitor/meteorología/red) de Ajustes.

Extraido tal cual de ``ui.settings_dialog`` (Fase C, troceo de dioses):
mismos metodos/nombres; ``SettingsDialog`` compone este mixin y los
tests/callers siguen usando la API del dialogo sin cambios.
"""

from __future__ import annotations

from ui.settings_host import SettingsHostAttrs

from typing import Any

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ui.settings_tabs_maintenance import _StorageInfoThread  # noqa: F401 - anotación en _build_weather_tab


import logging

logger = logging.getLogger("ui.settings_dialog")

class _PlaceSearchThread(QThread):
    """One-shot: busca localidades en Open-Meteo Geocoding y termina.

    Emite dicts simples (no dataclasses) para que la conexión queued
    entre hilos sea segura. Nunca toca la GUI.
    """

    search_ok = Signal(list)
    search_failed = Signal(str)

    def __init__(self, query: str, parent: QWidget | None = None):
        super().__init__(parent)
        self._query = str(query or "")

    def run(self) -> None:  # noqa: D401 - QThread entry point
        try:
            from core.weather_client import search_places

            results = search_places(self._query)
            payload = [
                {
                    "name": item.name,
                    "latitude": item.latitude,
                    "longitude": item.longitude,
                    "country": item.country,
                    "admin1": item.admin1,
                    "label": item.label,
                }
                for item in results
            ]
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_panel.py:run fallo ignorado: %r", exc)
            try:
                self.search_failed.emit(str(exc) or "No se pudo buscar la localidad.")
            except RuntimeError:
                pass
            return
        try:
            self.search_ok.emit(payload)
        except RuntimeError:
            pass


class PanelTabMixin(SettingsHostAttrs):
    def _build_panel_tab(self) -> None:
        self._panel_tab = QWidget()
        layout = self._scrollable_content(self._panel_tab)
        layout.setSpacing(12)
        layout.addWidget(self._build_weather_tab())
        layout.addWidget(self._build_monitor_tab())
        layout.addWidget(self._build_network_tab())
        layout.addStretch(1)

    def _build_monitor_tab(self) -> QWidget:
        box = QGroupBox("Monitor del sistema")
        layout = QVBoxLayout(box)
        layout.setSpacing(10)

        layout.addWidget(
            self._make_info_label(
                "Frecuencia con la que el Dashboard refresca CPU, "
                "memoria y procesos. Se aplica en caliente."
            )
        )

        form = QFormLayout()
        form.setSpacing(8)
        self.spin_monitor_interval = QSpinBox()
        self.spin_monitor_interval.setMinimum(250)
        self.spin_monitor_interval.setMaximum(10000)
        self.spin_monitor_interval.setSingleStep(250)
        self.spin_monitor_interval.setSuffix(" ms")
        self.spin_monitor_interval.setToolTip(
            "Intervalo de actualización del monitor (250-10000 ms)"
        )
        self.spin_monitor_interval.setAccessibleName(
            "Intervalo de actualización del monitor"
        )
        self.spin_monitor_interval.valueChanged.connect(
            self._on_monitor_interval_changed
        )
        form.addRow("Intervalo:", self.spin_monitor_interval)
        layout.addLayout(form)

        self.monitor_status = self._make_status_label()
        layout.addWidget(self.monitor_status)
        return box

    def _on_monitor_interval_changed(self, value: int) -> None:
        """Guarda ``monitor_interval_ms`` (Panel); aplica en caliente."""
        try:
            from core.config import (
                MONITOR_INTERVAL_MAX_MS,
                MONITOR_INTERVAL_MIN_MS,
                update_config,
            )

            monitor_ms = max(
                MONITOR_INTERVAL_MIN_MS,
                min(MONITOR_INTERVAL_MAX_MS, int(value)),
            )

            def _mut(c: dict[str, Any]) -> None:
                c["monitor_interval_ms"] = monitor_ms

            fresh, _res = update_config(_mut)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_panel.py:_on_monitor_interval_changed fallo ignorado: %r", exc)
            self.refresh()
            QMessageBox.warning(
                self._qwidget(),
                "Ajustes",
                "No se pudo guardar el intervalo del monitor. "
                "Se mantiene el último valor guardado.",
            )
            return
        self._emit_fresh(fresh)
        try:
            self.monitor_status.setText(
                f"Intervalo del monitor: cada {int(value)} ms."
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_panel.py:_on_monitor_interval_changed fallo ignorado: %r", exc)

    def _build_weather_tab(self) -> QWidget:
        box = QGroupBox("Meteorología")
        layout = QVBoxLayout(box)
        layout.setSpacing(10)

        layout.addWidget(
            self._make_info_label(
                "Tarjeta meteorológica del Dashboard con datos de Open-Meteo "
                "(sin API key). Solo se envían latitud y longitud al consultar "
                "el pronóstico. Sin geolocalización automática."
            )
        )

        self.chk_weather = QCheckBox("Mostrar tarjeta meteorológica en el Dashboard")
        self.chk_weather.setToolTip("Si está inactiva no se consulta nada")
        self.chk_weather.setAccessibleName("Mostrar tarjeta meteorológica")
        self.chk_weather.toggled.connect(self._on_weather_enabled_toggled)
        layout.addWidget(self.chk_weather)

        search_row = QHBoxLayout()
        search_row.setSpacing(8)
        self.weather_search_edit = QLineEdit()
        self.weather_search_edit.setPlaceholderText("Localidad (p. ej. Sevilla)")
        self.weather_search_edit.setAccessibleName("Buscar localidad")
        self.weather_search_edit.returnPressed.connect(self._on_weather_search)
        search_row.addWidget(self.weather_search_edit, 1)
        self.btn_weather_search = QPushButton("Buscar")
        self.btn_weather_search.setToolTip("Busca la localidad en Open-Meteo")
        self.btn_weather_search.clicked.connect(self._on_weather_search)
        search_row.addWidget(self.btn_weather_search)
        search_wrap = QWidget()
        search_wrap.setLayout(search_row)
        layout.addWidget(search_wrap)

        self.weather_results = QListWidget()
        self.weather_results.setAccessibleName("Localidades encontradas")
        self.weather_results.itemDoubleClicked.connect(self._on_weather_pick)
        self.weather_results.setMinimumHeight(90)
        self.weather_results.setMaximumHeight(150)
        layout.addWidget(self.weather_results)

        pick_row = QHBoxLayout()
        pick_row.setSpacing(8)
        self.btn_weather_pick = QPushButton("Usar esta localidad")
        self.btn_weather_pick.setToolTip("Guarda la localidad seleccionada")
        self.btn_weather_pick.clicked.connect(self._on_weather_pick)
        pick_row.addWidget(self.btn_weather_pick)
        pick_row.addStretch(1)
        pick_wrap = QWidget()
        pick_wrap.setLayout(pick_row)
        layout.addWidget(pick_wrap)

        self.weather_selected_label = QLabel("Sin localidad seleccionada")
        self.weather_selected_label.setObjectName("muted")
        self.weather_selected_label.setWordWrap(True)
        layout.addWidget(self.weather_selected_label)

        self.chk_weather_update_open = QCheckBox("Actualizar al abrir el Dashboard")
        self.chk_weather_update_open.setToolTip(
            "Si está inactivo, entrar al Dashboard no consulta nada"
        )
        self.chk_weather_update_open.setAccessibleName(
            "Actualizar al abrir el Dashboard"
        )
        self.chk_weather_update_open.toggled.connect(
            self._on_weather_update_open_toggled
        )
        layout.addWidget(self.chk_weather_update_open)

        self.chk_weather_show_precip = QCheckBox("Mostrar probabilidad de lluvia")
        self.chk_weather_show_precip.setToolTip("Solo cambia la presentación")
        self.chk_weather_show_precip.setAccessibleName("Mostrar probabilidad de lluvia")
        self.chk_weather_show_precip.toggled.connect(
            self._on_weather_show_precip_toggled
        )
        layout.addWidget(self.chk_weather_show_precip)

        self.chk_weather_show_humidity = QCheckBox("Mostrar humedad")
        self.chk_weather_show_humidity.setToolTip("Solo cambia la presentación")
        self.chk_weather_show_humidity.setAccessibleName("Mostrar humedad")
        self.chk_weather_show_humidity.toggled.connect(
            self._on_weather_show_humidity_toggled
        )
        layout.addWidget(self.chk_weather_show_humidity)

        self.chk_weather_show_wind = QCheckBox("Mostrar viento")
        self.chk_weather_show_wind.setToolTip("Solo cambia la presentación")
        self.chk_weather_show_wind.setAccessibleName("Mostrar viento")
        self.chk_weather_show_wind.toggled.connect(
            self._on_weather_show_wind_toggled
        )
        layout.addWidget(self.chk_weather_show_wind)

        interval_row = QHBoxLayout()
        interval_row.setSpacing(8)
        interval_row.addWidget(QLabel("Actualizar cada:"))
        self.spin_weather_minutes = QSpinBox()
        self.spin_weather_minutes.setMinimum(10)
        self.spin_weather_minutes.setMaximum(180)
        self.spin_weather_minutes.setSingleStep(5)
        self.spin_weather_minutes.setSuffix(" min")
        self.spin_weather_minutes.setToolTip(
            "De 10 a 180 minutos (también es el TTL de la caché)"
        )
        self.spin_weather_minutes.setAccessibleName("Intervalo de actualización")
        self.spin_weather_minutes.valueChanged.connect(
            self._on_weather_minutes_changed
        )
        interval_row.addWidget(self.spin_weather_minutes)
        interval_row.addStretch(1)
        interval_wrap = QWidget()
        interval_wrap.setLayout(interval_row)
        layout.addWidget(interval_wrap)

        self.weather_status = self._make_status_label()
        layout.addWidget(self.weather_status)

        self._weather_results_data: list[dict] = []
        self._weather_search_thread: _PlaceSearchThread | None = None
        self._storage_thread: _StorageInfoThread | None = None
        return box

    def _save_weather(
        self,
        enabled: bool | None = None,
        place_name: str | None = None,
        latitude: float | None = None,
        longitude: float | None = None,
        minutes: int | None = None,
        update_on_open: bool | None = None,
        show_precip: bool | None = None,
        show_humidity: bool | None = None,
        show_wind: bool | None = None,
    ) -> bool:
        """Persiste la sección ``weather`` (update_config). Retorna éxito."""
        try:
            from core.config import (
                WEATHER_MAX_MINUTES,
                WEATHER_MIN_MINUTES,
                update_config,
            )
            from core.weather_client import validate_coords
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_panel.py:_save_weather fallo ignorado: %r", exc)
            return False

        def _mut(c: dict[str, Any]) -> None:
            section = c.get("weather")
            if not isinstance(section, dict):
                section = {}
                c["weather"] = section
            if enabled is not None:
                section["enabled"] = bool(enabled)
            for key, value in (
                ("update_on_open", update_on_open),
                ("show_precip", show_precip),
                ("show_humidity", show_humidity),
                ("show_wind", show_wind),
            ):
                if value is not None:
                    section[key] = bool(value)
            if place_name is not None or latitude is not None or longitude is not None:
                if latitude is None or longitude is None:
                    from core.config import ConfigWriteError as _CWE

                    raise _CWE("Localidad sin coordenadas.")
                lat, lon = validate_coords(latitude, longitude)
                section["latitude"] = lat
                section["longitude"] = lon
                if place_name is not None:
                    section["place_name"] = str(place_name)[:120]
            if minutes is not None:
                try:
                    minutes_value = int(minutes)
                except (TypeError, ValueError):
                    from core.config import ConfigWriteError as _CWE2

                    raise _CWE2("Intervalo no válido.")
                if not (WEATHER_MIN_MINUTES <= minutes_value <= WEATHER_MAX_MINUTES):
                    from core.config import ConfigWriteError as _CWE3

                    raise _CWE3("Intervalo fuera de rango (10-180).")
                section["refresh_minutes"] = minutes_value

        try:
            fresh, _res = update_config(_mut)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_panel.py:_save_weather fallo ignorado: %r", exc)
            self.refresh()
            QMessageBox.warning(
                self._qwidget(),
                "Ajustes",
                "No se pudo guardar la preferencia meteorológica. "
                "Se mantiene el último valor guardado.",
            )
            return False
        self._emit_fresh(fresh)
        # La ventana principal aplica visibilidad/ubicación/TTL al recibir
        # el objeto fresco (sin red extra si la caché está al día).
        return True

    def _update_weather_selected_label(
        self, place: str, latitude: Any, longitude: Any
    ) -> None:
        try:
            label = getattr(self, "weather_selected_label", None)
            if label is None:
                return
            if latitude is None or longitude is None:
                label.setText("Sin localidad seleccionada")
                return
            coords = f"({float(latitude):.2f}, {float(longitude):.2f})"
            name = str(place or "").strip() or "Localidad seleccionada"
            label.setText(f"Seleccionada: {name} {coords}")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_panel.py:_update_weather_selected_label fallo ignorado: %r", exc)

    def _set_weather_controls_enabled(self, enabled: bool) -> None:
        """Habilita/deshabilita los subcontroles de Meteorología.

        Paridad con Red/Bóveda/Notificaciones: sin la tarjeta activa no
        tiene sentido tocar localidad, intervalo ni flags de muestra.
        """
        for attr in (
            "weather_search_edit",
            "btn_weather_search",
            "weather_results",
            "btn_weather_pick",
            "chk_weather_update_open",
            "chk_weather_show_precip",
            "chk_weather_show_humidity",
            "chk_weather_show_wind",
            "spin_weather_minutes",
        ):
            widget = getattr(self, attr, None)
            try:
                if widget is not None:
                    widget.setEnabled(bool(enabled))
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/settings_tabs_panel.py:_set_weather_controls_enabled fallo ignorado: %r", exc)

    def _on_weather_enabled_toggled(self, checked: bool) -> None:
        if not self._save_weather(enabled=bool(checked)):
            self.refresh()
            return
        self._set_weather_controls_enabled(bool(checked))
        try:
            if bool(checked):
                self.weather_status.setText(
                    "Tarjeta activada. Busca una localidad para ver el pronóstico."
                )
            else:
                self.weather_status.setText(
                    "Tarjeta desactivada. No se realizará ninguna consulta."
                )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_panel.py:_on_weather_enabled_toggled fallo ignorado: %r", exc)

    def _on_weather_minutes_changed(self, value: int) -> None:
        # valueChanged dispara mucho; persistencia directa (barata, con lock).
        if not self._save_weather(minutes=int(value)):
            self.refresh()

    def _on_weather_update_open_toggled(self, checked: bool) -> None:
        if not self._save_weather(update_on_open=bool(checked)):
            self.refresh()

    def _on_weather_show_precip_toggled(self, checked: bool) -> None:
        if not self._save_weather(show_precip=bool(checked)):
            self.refresh()

    def _on_weather_show_humidity_toggled(self, checked: bool) -> None:
        if not self._save_weather(show_humidity=bool(checked)):
            self.refresh()

    def _on_weather_show_wind_toggled(self, checked: bool) -> None:
        if not self._save_weather(show_wind=bool(checked)):
            self.refresh()

    def _on_weather_search(self) -> None:
        query = ""
        try:
            query = self.weather_search_edit.text().strip()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_panel.py:_on_weather_search fallo ignorado: %r", exc)
        if not query:
            try:
                self.weather_status.setText("Escribe una localidad para buscar.")
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/settings_tabs_panel.py:_on_weather_search fallo ignorado: %r", exc)
            return
        if getattr(self, "_weather_search_thread", None) is not None:
            return  # búsqueda ya en curso: sin duplicados
        try:
            self.btn_weather_search.setEnabled(False)
            self.weather_status.setText(f"Buscando «{query}»…")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_panel.py:_on_weather_search fallo ignorado: %r", exc)
        thread = _PlaceSearchThread(query, self._qwidget())
        try:
            thread.search_ok.connect(self._on_weather_search_ok)
            thread.search_failed.connect(self._on_weather_search_failed)
            thread.finished.connect(self._on_weather_search_finished)
        except (RuntimeError, TypeError):
            pass
        self._weather_search_thread = thread
        thread.start()

    def _on_weather_search_ok(self, results: list) -> None:
        try:
            self._weather_results_data = list(results) if isinstance(results, list) else []
            self.weather_results.clear()
            for item in self._weather_results_data:
                label = str((item or {}).get("label") or "?")
                self.weather_results.addItem(label)
            if not self._weather_results_data:
                self.weather_status.setText("Sin resultados. Prueba con otro nombre.")
            else:
                self.weather_status.setText(
                    f"{len(self._weather_results_data)} resultado(s). "
                    "Doble clic o «Usar esta localidad» para guardar."
                )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_panel.py:_on_weather_search_ok fallo ignorado: %r", exc)
        finally:
            try:
                self.btn_weather_search.setEnabled(True)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/settings_tabs_panel.py:_on_weather_search_ok fallo ignorado: %r", exc)

    def _on_weather_search_failed(self, message: str) -> None:
        try:
            self.weather_status.setText(str(message) or "No se pudo buscar.")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_panel.py:_on_weather_search_failed fallo ignorado: %r", exc)
        try:
            self.btn_weather_search.setEnabled(True)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_panel.py:_on_weather_search_failed fallo ignorado: %r", exc)

    def _on_weather_search_finished(self) -> None:
        thread, self._weather_search_thread = self._weather_search_thread, None
        if thread is not None:
            try:
                thread.deleteLater()
            except RuntimeError:
                pass
        try:
            self.btn_weather_search.setEnabled(True)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_panel.py:_on_weather_search_finished fallo ignorado: %r", exc)

    def _on_weather_pick(self, *args: Any) -> None:
        try:
            row = self.weather_results.currentRow()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_panel.py:_on_weather_pick fallo ignorado: %r", exc)
            return
        data = getattr(self, "_weather_results_data", [])
        if row < 0 or row >= len(data):
            try:
                self.weather_status.setText("Selecciona una localidad de la lista.")
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/settings_tabs_panel.py:_on_weather_pick fallo ignorado: %r", exc)
            return
        item = data[row] or {}
        label = str(item.get("label") or item.get("name") or "")
        if self._save_weather(
            place_name=label,
            latitude=item.get("latitude"),
            longitude=item.get("longitude"),
        ):
            try:
                self.weather_status.setText(f"Localidad guardada: {label}.")
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/settings_tabs_panel.py:_on_weather_pick fallo ignorado: %r", exc)
            self._update_weather_selected_label(
                label, item.get("latitude"), item.get("longitude")
            )
            self.refresh()

    def _build_network_tab(self) -> QWidget:
        box = QGroupBox("Red y latencia")
        layout = QVBoxLayout(box)
        layout.setSpacing(10)

        layout.addWidget(
            self._make_info_label(
                "Las velocidades de subida/bajada se calculan en este equipo "
                "y siempre están visibles en el Dashboard."
            )
        )

        self.chk_ping = QCheckBox("Medir latencia en el Dashboard")
        self.chk_ping.setToolTip("Opt-in: desactivado no abre ninguna conexión")
        self.chk_ping.setAccessibleName("Medir latencia en el Dashboard")
        self.chk_ping.toggled.connect(self._on_ping_enabled_toggled)
        layout.addWidget(self.chk_ping)

        layout.addWidget(
            self._make_info_label(
                "Cuando está activada, DevHub abre una conexión TCP vacía "
                "(sin enviar datos) al host y puerto indicados, cada ~5 s, "
                "solo para medir el tiempo de respuesta. Desactivada por "
                "defecto: cero conexiones."
            )
        )

        form = QFormLayout()
        form.setSpacing(8)
        self.ping_host_edit = QLineEdit()
        self.ping_host_edit.setPlaceholderText("p. ej. 192.168.1.1")
        self.ping_host_edit.setAccessibleName("Host para medir latencia")
        self.ping_host_edit.editingFinished.connect(self._on_ping_target_changed)
        host_wrap = QWidget()
        host_row = QHBoxLayout(host_wrap)
        host_row.setContentsMargins(0, 0, 0, 0)
        host_row.addWidget(self.ping_host_edit, 1)
        form.addRow("Host:", host_wrap)

        self.spin_ping_port = QSpinBox()
        self.spin_ping_port.setMinimum(1)
        self.spin_ping_port.setMaximum(65535)
        self.spin_ping_port.setValue(443)
        self.spin_ping_port.setAccessibleName("Puerto para medir latencia")
        self.spin_ping_port.valueChanged.connect(self._on_ping_target_changed)
        port_wrap = QWidget()
        port_row = QHBoxLayout(port_wrap)
        port_row.setContentsMargins(0, 0, 0, 0)
        port_row.addWidget(self.spin_ping_port)
        port_row.addStretch(1)
        form.addRow("Puerto:", port_wrap)
        layout.addLayout(form)

        self.network_status = self._make_status_label()
        layout.addWidget(self.network_status)
        return box

    def _save_network(
        self,
        enabled: bool | None = None,
        host: str | None = None,
        port: int | None = None,
    ) -> bool:
        """Persiste la sección ``network`` (update_config). Retorna éxito."""
        if host is not None or port is not None:
            from core.netstats import validate_ping_target

            current_host = self.ping_host_edit.text()
            current_port = self.spin_ping_port.value()
            probe_host = host if host is not None else current_host
            probe_port = port if port is not None else current_port
            # Sin host y sin activar la sonda no hay nada que validar:
            # los campos son editables antes de activar (puerto/host en
            # preparación) y guardarlos no debe fallar ni revertirlos.
            _validate = bool(str(probe_host or "").strip()) or enabled is True
            _clean, error = (
                validate_ping_target(probe_host, probe_port)
                if _validate
                else (probe_host, None)
            )
            if error is not None:
                self.refresh()
                try:
                    self.network_status.setText(
                        f"No se pudo guardar: {error}"
                    )
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/settings_tabs_panel.py:_save_network fallo ignorado: %r", exc)
                return False

        def _mut(c: dict[str, Any]) -> None:
            section = c.get("network")
            if not isinstance(section, dict):
                section = {}
                c["network"] = section
            if enabled is not None:
                section["ping_enabled"] = bool(enabled)
            if host is not None:
                section["ping_host"] = str(host).strip()
            if port is not None:
                try:
                    section["ping_port"] = int(port)
                except (TypeError, ValueError):
                    from core.config import ConfigWriteError as _CWE

                    raise _CWE("Puerto no válido.")

        try:
            from core.config import update_config

            fresh, _res = update_config(_mut)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_panel.py:_save_network fallo ignorado: %r", exc)
            self.refresh()
            try:
                self.network_status.setText(
                    "No se pudo guardar la preferencia de red. "
                    "Se mantiene el último valor guardado."
                )
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/settings_tabs_panel.py:_save_network fallo ignorado: %r", exc)
            QMessageBox.warning(
                self._qwidget(),
                "Ajustes",
                "No se pudo guardar la preferencia de red. "
                "Se mantiene el último valor guardado.",
            )
            return False
        self._emit_fresh(fresh)
        return True

    def _on_ping_enabled_toggled(self, checked: bool) -> None:
        if bool(checked):
            try:
                pending_host = self.ping_host_edit.text().strip()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/settings_tabs_panel.py:_on_ping_enabled_toggled fallo ignorado: %r", exc)
                pending_host = ""
            if not pending_host:
                self.refresh()
                try:
                    self.network_status.setText(
                        "Indica primero un host (p. ej. 192.168.1.1) para "
                        "activar la sonda."
                    )
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/settings_tabs_panel.py:_on_ping_enabled_toggled fallo ignorado: %r", exc)
                return
        if bool(checked):
            # Guardado atómico host+puerto+enabled: si solo se guardara
            # ``enabled``, el saneado (sin host -> sonda apagada) lo
            # revertiría al refrescar aunque hubiera texto en el campo.
            try:
                pending_port = int(self.spin_ping_port.value())
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/settings_tabs_panel.py:_on_ping_enabled_toggled fallo ignorado: %r", exc)
                pending_port = 443
            if not self._save_network(
                enabled=True, host=pending_host, port=pending_port
            ):
                self.refresh()
                return
        elif not self._save_network(enabled=False):
            self.refresh()
            return
        try:
            # Host/puerto quedan siempre editables (también apagada la
            # sonda) para poder prepararlos antes de la primera activación.
            if bool(checked):
                self.network_status.setText(
                    "Latencia activada: se abrirá una conexión TCP vacía "
                    "al host indicado cada ~5 s."
                )
            else:
                self.network_status.setText(
                    "Latencia desactivada. No se abrirá ninguna conexión."
                )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_panel.py:_on_ping_enabled_toggled fallo ignorado: %r", exc)

    def _on_ping_target_changed(self, *_args: object) -> None:
        try:
            host = self.ping_host_edit.text().strip()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_panel.py:_on_ping_target_changed fallo ignorado: %r", exc)
            return
        try:
            port = int(self.spin_ping_port.value())
        except (TypeError, ValueError):
            return
        if not self._save_network(host=host, port=port):
            return
        try:
            self.network_status.setText(f"Sonda: {host}:{port}.")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_panel.py:_on_ping_target_changed fallo ignorado: %r", exc)

    def _refresh_panel_from_config(self, cfg: dict[str, Any]) -> None:
        # Meteorología (Open-Meteo): saneado seguro, desactivada por defecto.
        try:
            from core.config import sanitize_weather_settings

            (
                weather_enabled,
                weather_place,
                weather_lat,
                weather_lon,
                weather_minutes,
                weather_update_on_open,
                weather_show_precip,
                weather_show_humidity,
                weather_show_wind,
            ) = sanitize_weather_settings(cfg.get("weather"))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_panel.py:_refresh_panel_from_config fallo ignorado: %r", exc)
            weather_enabled, weather_place = False, ""
            weather_lat, weather_lon, weather_minutes = None, None, 30
            (
                weather_update_on_open,
                weather_show_precip,
                weather_show_humidity,
                weather_show_wind,
            ) = (True, True, True, True)
        self.chk_weather.setChecked(bool(weather_enabled))
        self.chk_weather_update_open.setChecked(bool(weather_update_on_open))
        self.chk_weather_show_precip.setChecked(bool(weather_show_precip))
        self.chk_weather_show_humidity.setChecked(bool(weather_show_humidity))
        self.chk_weather_show_wind.setChecked(bool(weather_show_wind))
        try:
            self.spin_weather_minutes.setValue(int(weather_minutes))
        except (TypeError, ValueError):
            self.spin_weather_minutes.setValue(30)
        self._update_weather_selected_label(
            weather_place, weather_lat, weather_lon
        )
        self._set_weather_controls_enabled(bool(weather_enabled))
        # Red (Fase C): latencia opt-in, desactivada y sin host por defecto.
        try:
            from core.config import sanitize_network_settings

            ping_enabled, ping_host, ping_port = sanitize_network_settings(
                cfg.get("network")
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_panel.py:_refresh_panel_from_config fallo ignorado: %r", exc)
            ping_enabled, ping_host, ping_port = False, "", 443
        self.chk_ping.setChecked(bool(ping_enabled))
        self.ping_host_edit.setText(str(ping_host or ""))
        try:
            self.spin_ping_port.setValue(int(ping_port))
        except (TypeError, ValueError):
            self.spin_ping_port.setValue(443)
        # Host/puerto siempre editables: deben poder prepararse antes
        # de la primera activación (si no, activar sería imposible).
