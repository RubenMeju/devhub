"""Diálogo global de Ajustes de DevHub.

Punto único para la configuración que antes vivía dispersa en la cabecera
de Ocio (carpetas, escanear, portadas) y en la bandeja (autostart,
minimizar). Extensible: cada sección es un tab; para añadir opciones
futuras basta con agregar un nuevo tab o una fila al tab correspondiente.

No contiene lógica de negocio: delega en OcioTab para escanear/descargar
y en ``core.config`` / ``core.autostart`` para persistir. Nunca lee la
clave TMDB (fuente única: TmdbKeyStore en Bóveda/Ocio).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from PySide6.QtGui import QDesktopServices
from PySide6.QtCore import QThread, QUrl, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ui.theme import TEXT_MUTED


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
        except Exception as exc:
            try:
                self.search_failed.emit(str(exc) or "No se pudo buscar la localidad.")
            except RuntimeError:
                pass
            return
        try:
            self.search_ok.emit(payload)
        except RuntimeError:
            pass


class SettingsDialog(QDialog):
    """Ajustes globales con tabs Multimedia / General / Apariencia /
    Mantenimiento."""

    _THEME_LABELS = (("Oscuro", "dark"), ("Oscuro de alto contraste", "dark-high-contrast"))
    _DENSITY_LABELS = (("Cómoda", "comfortable"), ("Compacta", "compact"))

    def __init__(
        self,
        parent: QWidget | None = None,
        config: dict[str, Any] | None = None,
        ocio_tab: Any | None = None,
        on_config_fresh: Callable[[dict[str, Any]], None] | None = None,
        data_dir: Path | str | None = None,
        vault_path: Path | str | None = None,
    ):
        super().__init__(parent)
        self.setWindowTitle("Ajustes")
        self.setMinimumWidth(560)
        self.setMinimumHeight(460)
        self._ocio = ocio_tab
        self._on_config_fresh = on_config_fresh
        self._config: dict[str, Any] = config if isinstance(config, dict) else {}
        # Fase 4: directorios explícitos para poder aislar en pruebas;
        # en producción (None) se resuelven a los reales de la plataforma.
        self._data_dir = Path(data_dir) if data_dir is not None else None
        self._vault_path = Path(vault_path) if vault_path is not None else None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 12)
        layout.setSpacing(12)

        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        layout.addWidget(self.tabs, 1)

        self._build_media_tab()
        self._build_general_tab()
        self._build_appearance_tab()
        self._build_weather_tab()
        self._build_network_tab()
        self._build_maintenance_tab()
        self.tabs.addTab(self._media_tab, "Multimedia")
        self.tabs.addTab(self._general_tab, "General")
        self.tabs.addTab(self._appearance_tab, "Apariencia")
        self.tabs.addTab(self._weather_tab, "Meteorología")
        self.tabs.addTab(self._network_tab, "Red")
        self.tabs.addTab(self._maintenance_tab, "Mantenimiento")

        self._refresh_from_config(self._config)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.button(QDialogButtonBox.StandardButton.Close).setText("Cerrar")
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    # ------------------------------------------------------------------
    # Tab Multimedia
    # ------------------------------------------------------------------
    def _build_media_tab(self) -> None:
        self._media_tab = QWidget()
        layout = QVBoxLayout(self._media_tab)
        layout.setSpacing(10)

        info = QLabel(
            "Carpetas de la biblioteca y acciones de mantenimiento. "
            "Una vez configurado no hace falta tocarlo a diario."
        )
        info.setWordWrap(True)
        info.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
        layout.addWidget(info)

        form = QFormLayout()
        form.setSpacing(8)

        # Películas
        movies_row = QHBoxLayout()
        self.movies_edit = QLineEdit()
        self.movies_edit.setPlaceholderText("Sin carpeta seleccionada")
        self.movies_edit.setReadOnly(True)
        movies_row.addWidget(self.movies_edit, 1)
        self.btn_browse_movies = QPushButton("Examinar…")
        self.btn_browse_movies.clicked.connect(self._browse_movies)
        movies_row.addWidget(self.btn_browse_movies)
        movies_wrap = QWidget()
        movies_wrap.setLayout(movies_row)
        form.addRow("Películas:", movies_wrap)

        # Series
        series_row = QHBoxLayout()
        self.series_edit = QLineEdit()
        self.series_edit.setPlaceholderText("Sin carpeta seleccionada")
        self.series_edit.setReadOnly(True)
        series_row.addWidget(self.series_edit, 1)
        self.btn_browse_series = QPushButton("Examinar…")
        self.btn_browse_series.clicked.connect(self._browse_series)
        series_row.addWidget(self.btn_browse_series)
        series_wrap = QWidget()
        series_wrap.setLayout(series_row)
        form.addRow("Series:", series_wrap)

        layout.addLayout(form)

        # Descargas: directorios elegidos por el usuario para la fila
        # «Descargadas» de Ocio (p. ej. Incoming de eMule, Descargas).
        downloads_label = QLabel(
            "Descargas (aparecen en Ocio → Inicio → Descargadas):"
        )
        downloads_label.setWordWrap(True)
        downloads_label.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
        layout.addWidget(downloads_label)
        downloads_row = QHBoxLayout()
        self.downloads_list = QListWidget()
        self.downloads_list.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.downloads_list.setMinimumHeight(70)
        self.downloads_list.setMaximumHeight(110)
        downloads_row.addWidget(self.downloads_list, 1)
        downloads_btns = QVBoxLayout()
        self.btn_downloads_add = QPushButton("Añadir…")
        self.btn_downloads_add.setToolTip("Añadir una carpeta de descargas")
        self.btn_downloads_add.clicked.connect(self._browse_downloads)
        downloads_btns.addWidget(self.btn_downloads_add)
        self.btn_downloads_remove = QPushButton("Quitar")
        self.btn_downloads_remove.setToolTip("Quitar la carpeta seleccionada")
        self.btn_downloads_remove.clicked.connect(self._remove_downloads_selected)
        downloads_btns.addWidget(self.btn_downloads_remove)
        self.btn_downloads_clear = QPushButton("Quitar todas")
        self.btn_downloads_clear.setToolTip("Vaciar la lista de descargas")
        self.btn_downloads_clear.clicked.connect(self._clear_downloads)
        downloads_btns.addWidget(self.btn_downloads_clear)
        downloads_btns.addStretch(1)
        downloads_btns_wrap = QWidget()
        downloads_btns_wrap.setLayout(downloads_btns)
        downloads_row.addWidget(downloads_btns_wrap)
        downloads_wrap = QWidget()
        downloads_wrap.setLayout(downloads_row)
        layout.addWidget(downloads_wrap)

        self.chk_scan_startup = QCheckBox("Escanear al iniciar")
        self.chk_scan_startup.setToolTip("Si está activo, Ocio escanea solo al arrancar")
        self.chk_scan_startup.toggled.connect(self._on_scan_startup_toggled)
        layout.addWidget(self.chk_scan_startup)

        self.chk_autoplay_next = QCheckBox(
            "Reproducir automáticamente el siguiente episodio"
        )
        self.chk_autoplay_next.setToolTip(
            "Al terminar un capítulo de una serie, cuenta atrás de 8 s "
            "y reproduce el siguiente. Se puede cancelar."
        )
        self.chk_autoplay_next.toggled.connect(self._on_autoplay_next_toggled)
        layout.addWidget(self.chk_autoplay_next)

        hist_row = QHBoxLayout()
        hist_row.addWidget(QLabel("Límite de historial:"))
        self.spin_history = QSpinBox()
        self.spin_history.setMinimum(10)
        self.spin_history.setMaximum(5000)
        self.spin_history.setSingleStep(10)
        self.spin_history.valueChanged.connect(self._on_history_limit_changed)
        hist_row.addWidget(self.spin_history)
        hist_row.addStretch(1)
        hist_wrap = QWidget()
        hist_wrap.setLayout(hist_row)
        layout.addWidget(hist_wrap)

        # Acciones (antes en la cabecera de Ocio)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.btn_scan_now = QPushButton("🔄 Escanear bibliotecas ahora")
        self.btn_scan_now.setToolTip("Vuelve a escanear las carpetas configuradas")
        self.btn_scan_now.clicked.connect(self._on_scan_now)
        actions.addWidget(self.btn_scan_now)

        self.btn_posters_now = QPushButton("🖼️ Descargar portadas…")
        self.btn_posters_now.setToolTip("Busca en TMDB las portadas que falten")
        self.btn_posters_now.clicked.connect(self._on_posters_now)
        actions.addWidget(self.btn_posters_now)
        actions.addStretch(1)
        actions_wrap = QWidget()
        actions_wrap.setLayout(actions)
        layout.addWidget(actions_wrap)

        self.media_status = QLabel("")
        self.media_status.setWordWrap(True)
        self.media_status.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
        layout.addWidget(self.media_status)
        layout.addStretch(1)

    # ------------------------------------------------------------------
    # Tab General
    # ------------------------------------------------------------------
    def _build_general_tab(self) -> None:
        self._general_tab = QWidget()
        layout = QVBoxLayout(self._general_tab)
        layout.setSpacing(10)

        info = QLabel("Comportamiento general de la aplicación.")
        info.setWordWrap(True)
        info.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
        layout.addWidget(info)

        self.chk_close_to_tray = QCheckBox("Minimizar a la bandeja al cerrar")
        self.chk_close_to_tray.setToolTip("Cerrar la ventana deja DevHub en segundo plano")
        self.chk_close_to_tray.toggled.connect(self._on_close_to_tray_toggled)
        layout.addWidget(self.chk_close_to_tray)

        self.chk_autostart = QCheckBox("Iniciar con el sistema")
        self.chk_autostart.setToolTip("Arrancar DevHub al iniciar sesión")
        self.chk_autostart.toggled.connect(self._on_autostart_toggled)
        layout.addWidget(self.chk_autostart)

        self.chk_notifications = QCheckBox("Mostrar notificaciones")
        self.chk_notifications.setToolTip("Avisos de la aplicación (bandeja/sistema)")
        self.chk_notifications.toggled.connect(self._on_notifications_toggled)
        layout.addWidget(self.chk_notifications)

        # Fase 1 (F3): bloqueo automático por inactividad (off por defecto).
        self.chk_autolock = QCheckBox("Bloquear la bóveda automáticamente")
        self.chk_autolock.setToolTip(
            "Bloquea la bóveda tras un periodo sin actividad en ella"
        )
        self.chk_autolock.toggled.connect(self._on_autolock_toggled)
        layout.addWidget(self.chk_autolock)

        autolock_row = QHBoxLayout()
        autolock_row.setSpacing(8)
        self.autolock_label = QLabel("Inactividad para bloquear:")
        autolock_row.addWidget(self.autolock_label)
        self.spin_autolock = QSpinBox()
        self.spin_autolock.setMinimum(1)
        self.spin_autolock.setMaximum(120)
        self.spin_autolock.setSingleStep(1)
        self.spin_autolock.setSuffix(" min")
        self.spin_autolock.setToolTip("De 1 a 120 minutos sin actividad")
        self.spin_autolock.valueChanged.connect(self._on_autolock_minutes_changed)
        autolock_row.addWidget(self.spin_autolock)
        autolock_row.addStretch(1)
        autolock_wrap = QWidget()
        autolock_wrap.setLayout(autolock_row)
        layout.addWidget(autolock_wrap)

        # Fase 2: ayuda de atajos (solo lectura, sin estado).
        self.btn_shortcuts = QPushButton("⌨ Ver atajos de teclado (F1)")
        self.btn_shortcuts.setToolTip("Muestra la lista de atajos de teclado (F1)")
        self.btn_shortcuts.setAccessibleName("Ver atajos de teclado")
        self.btn_shortcuts.clicked.connect(self._show_shortcuts_help)
        layout.addWidget(self.btn_shortcuts)

        # Hueco reservado para futuras opciones (actualizaciones, etc.)
        self.general_status = QLabel("")
        self.general_status.setWordWrap(True)
        self.general_status.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
        layout.addWidget(self.general_status)
        layout.addStretch(1)

    # ------------------------------------------------------------------
    # Tab Apariencia (Fase 4: solo oscuro / alto contraste + densidad)
    # ------------------------------------------------------------------
    def _build_appearance_tab(self) -> None:
        self._appearance_tab = QWidget()
        layout = QVBoxLayout(self._appearance_tab)
        layout.setSpacing(10)

        info = QLabel(
            "Tema oscuro y densidad de la interfaz. "
            "Se aplica al momento y se guarda en la configuración."
        )
        info.setWordWrap(True)
        info.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
        layout.addWidget(info)

        form = QFormLayout()
        form.setSpacing(8)

        self.theme_combo = QComboBox()
        self.theme_combo.setAccessibleName("Tema visual")
        for label, value in self._THEME_LABELS:
            self.theme_combo.addItem(label, value)
        self.theme_combo.setToolTip("Oscuro u oscuro de alto contraste")
        self.theme_combo.currentIndexChanged.connect(self._on_appearance_changed)
        form.addRow("Tema:", self.theme_combo)

        self.density_combo = QComboBox()
        self.density_combo.setAccessibleName("Densidad de interfaz")
        for label, value in self._DENSITY_LABELS:
            self.density_combo.addItem(label, value)
        self.density_combo.setToolTip("Cómoda o compacta")
        self.density_combo.currentIndexChanged.connect(self._on_appearance_changed)
        form.addRow("Densidad:", self.density_combo)

        layout.addLayout(form)

        self.appearance_status = QLabel("")
        self.appearance_status.setWordWrap(True)
        self.appearance_status.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
        layout.addWidget(self.appearance_status)
        layout.addStretch(1)

    # ------------------------------------------------------------------
    # Tab Meteorología (Open-Meteo, sin API key ni bóveda)
    # ------------------------------------------------------------------
    def _build_weather_tab(self) -> None:
        self._weather_tab = QWidget()
        layout = QVBoxLayout(self._weather_tab)
        layout.setSpacing(10)

        info = QLabel(
            "Tarjeta meteorológica del Dashboard con datos de Open-Meteo "
            "(sin API key). Solo se envían latitud y longitud al consultar "
            "el pronóstico. Sin geolocalización automática."
        )
        info.setWordWrap(True)
        info.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
        layout.addWidget(info)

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
        layout.addWidget(self.weather_results, 1)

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

        self.weather_status = QLabel("")
        self.weather_status.setWordWrap(True)
        self.weather_status.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
        layout.addWidget(self.weather_status)

        self._weather_results_data: list[dict] = []
        self._weather_search_thread: _PlaceSearchThread | None = None

    # ------------------------------------------------------------------
    # Tab Red (Fase C: velocidades locales + latencia TCP opt-in)
    # ------------------------------------------------------------------
    def _build_network_tab(self) -> None:
        self._network_tab = QWidget()
        layout = QVBoxLayout(self._network_tab)
        layout.setSpacing(10)

        info = QLabel(
            "Las velocidades de subida/bajada se calculan en este equipo "
            "y siempre están visibles en el Dashboard."
        )
        info.setWordWrap(True)
        info.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
        layout.addWidget(info)

        self.chk_ping = QCheckBox("Medir latencia en el Dashboard")
        self.chk_ping.setToolTip("Opt-in: desactivado no abre ninguna conexión")
        self.chk_ping.setAccessibleName("Medir latencia en el Dashboard")
        self.chk_ping.toggled.connect(self._on_ping_enabled_toggled)
        layout.addWidget(self.chk_ping)

        explain = QLabel(
            "Cuando está activada, DevHub abre una conexión TCP vacía "
            "(sin enviar datos) al host y puerto indicados, cada ~5 s, "
            "solo para medir el tiempo de respuesta. Desactivada por "
            "defecto: cero conexiones."
        )
        explain.setWordWrap(True)
        explain.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
        layout.addWidget(explain)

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

        self.network_status = QLabel("")
        self.network_status.setWordWrap(True)
        self.network_status.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
        layout.addWidget(self.network_status)
        layout.addStretch(1)

    # ------------------------------------------------------------------
    # Tab Mantenimiento (Fase 4: informar + limpiar solo regenerable)
    # ------------------------------------------------------------------
    def _build_maintenance_tab(self) -> None:
        self._maintenance_tab = QWidget()
        layout = QVBoxLayout(self._maintenance_tab)
        layout.setSpacing(10)

        info = QLabel(
            "Uso de almacenamiento y herramientas seguras. "
            "Las limpiezas solo tocan cachés regenerables o pósters "
            "huérfanos, siempre con listado previo y confirmación. "
            "La bóveda, el historial y las tareas nunca se borran aquí. "
            "Los archivos «.corrupt-*» se conservan como recuperación."
        )
        info.setWordWrap(True)
        info.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
        layout.addWidget(info)

        self.storage_table = QTableWidget()
        self.storage_table.setColumnCount(2)
        self.storage_table.setHorizontalHeaderLabels(["Elemento", "Tamaño"])
        self.storage_table.verticalHeader().setVisible(False)
        self.storage_table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )
        self.storage_table.setSelectionMode(
            QAbstractItemView.SelectionMode.NoSelection
        )
        self.storage_table.setShowGrid(False)
        self.storage_table.setAlternatingRowColors(True)
        header = self.storage_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self.storage_table.setColumnWidth(1, 110)
        self.storage_table.setAccessibleName("Uso de almacenamiento")
        layout.addWidget(self.storage_table, 1)

        self.storage_total_label = QLabel("Total: —")
        self.storage_total_label.setObjectName("muted")
        self.storage_total_label.setWordWrap(True)
        layout.addWidget(self.storage_total_label)

        self.corrupt_label = QLabel("")
        self.corrupt_label.setObjectName("muted")
        self.corrupt_label.setWordWrap(True)
        layout.addWidget(self.corrupt_label)

        self.maintenance_status = QLabel("")
        self.maintenance_status.setWordWrap(True)
        self.maintenance_status.setStyleSheet(
            f"color: {TEXT_MUTED}; font-size: 12px;"
        )
        layout.addWidget(self.maintenance_status)

        buttons_row = QHBoxLayout()
        buttons_row.setSpacing(8)
        self.btn_storage_refresh = QPushButton("Actualizar")
        self.btn_storage_refresh.setToolTip("Vuelve a medir el almacenamiento")
        self.btn_storage_refresh.clicked.connect(self._refresh_storage)
        buttons_row.addWidget(self.btn_storage_refresh)
        self.btn_open_folder = QPushButton("Abrir carpeta")
        self.btn_open_folder.setToolTip("Abre la carpeta de datos en el explorador")
        self.btn_open_folder.clicked.connect(self._open_data_folder)
        buttons_row.addWidget(self.btn_open_folder)
        self.btn_verify_backups = QPushButton("Verificar copias")
        self.btn_verify_backups.setToolTip(
            "Comprueba la integridad de las copias de la bóveda"
        )
        self.btn_verify_backups.clicked.connect(self._verify_backups)
        buttons_row.addWidget(self.btn_verify_backups)
        buttons_row.addStretch(1)
        layout.addLayout(buttons_row)

        clean_row = QHBoxLayout()
        clean_row.setSpacing(8)
        self.btn_clean_cache = QPushButton("Limpiar caché TMDB…")
        self.btn_clean_cache.setToolTip(
            "Borra la caché de metadatos TMDB (se regenera al descargar portadas)"
        )
        self.btn_clean_cache.clicked.connect(self._clean_cache)
        clean_row.addWidget(self.btn_clean_cache)
        self.btn_clean_orphans = QPushButton("Limpiar pósters huérfanos…")
        self.btn_clean_orphans.setToolTip(
            "Borra pósters sin referencia (listado previo + confirmación)"
        )
        self.btn_clean_orphans.clicked.connect(self._clean_orphans)
        clean_row.addWidget(self.btn_clean_orphans)
        clean_row.addStretch(1)
        layout.addLayout(clean_row)

    def show_maintenance(self) -> None:
        """Selecciona la pestaña de Mantenimiento (best-effort)."""
        try:
            self.tabs.setCurrentWidget(self._maintenance_tab)
            self._refresh_storage()
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Carga / refresco
    # ------------------------------------------------------------------
    def refresh(self, config: dict[str, Any] | None = None) -> None:
        """Recarga los controles desde ``config`` (o la vigente de Ocio)."""
        cfg = config
        if not isinstance(cfg, dict) and self._ocio is not None:
            try:
                cfg = self._ocio.config
            except Exception:
                cfg = None
        if not isinstance(cfg, dict):
            cfg = self._config
        if isinstance(cfg, dict):
            self._config = cfg
            self._refresh_from_config(cfg)

    def _refresh_from_config(self, cfg: dict[str, Any]) -> None:
        media = cfg.get("media")
        if not isinstance(media, dict):
            media = {}
        self._block_signals(True)
        try:
            self.movies_edit.setText(str(media.get("movies_folder") or ""))
            self.series_edit.setText(str(media.get("series_folder") or ""))
            try:
                self._sync_downloads_list(media.get("download_folders", []))
            except Exception:
                pass
            self.chk_scan_startup.setChecked(bool(media.get("scan_on_startup", True)))
            try:
                from core.config import sanitize_autoplay_next

                autoplay = sanitize_autoplay_next(media.get("autoplay_next"))
            except Exception:
                autoplay = True
            self.chk_autoplay_next.setChecked(bool(autoplay))
            try:
                self.spin_history.setValue(int(media.get("history_limit", 200)))
            except (TypeError, ValueError):
                self.spin_history.setValue(200)
            # Fase 1 (F3): saneado seguro, desactivado por defecto.
            try:
                from core.config import sanitize_vault_autolock_settings

                auto_enabled, auto_minutes = sanitize_vault_autolock_settings(
                    cfg.get("vault_autolock")
                )
            except Exception:
                auto_enabled, auto_minutes = False, 10
            self.chk_autolock.setChecked(bool(auto_enabled))
            try:
                self.spin_autolock.setValue(int(auto_minutes))
            except (TypeError, ValueError):
                self.spin_autolock.setValue(10)
            self.spin_autolock.setEnabled(bool(auto_enabled))
            self.chk_close_to_tray.setChecked(bool(cfg.get("close_to_tray", True)))
            # Fase 4: apariencia saneada (tema oscuro / densidad).
            try:
                from core.config import sanitize_ui_settings

                theme, density = sanitize_ui_settings(cfg.get("ui"))
            except Exception:
                theme, density = "dark", "comfortable"
            self._select_combo_value(self.theme_combo, theme)
            self._select_combo_value(self.density_combo, density)
            notif = cfg.get("notifications")
            enabled = True
            if isinstance(notif, dict):
                enabled = bool(notif.get("enabled", True))
            self.chk_notifications.setChecked(enabled)
            try:
                from core import autostart as _autostart

                self.chk_autostart.setChecked(bool(_autostart.is_enabled()))
            except Exception:
                pass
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
            except Exception:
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
            # Red (Fase C): latencia opt-in, desactivada y sin host por defecto.
            try:
                from core.config import sanitize_network_settings

                ping_enabled, ping_host, ping_port = sanitize_network_settings(
                    cfg.get("network")
                )
            except Exception:
                ping_enabled, ping_host, ping_port = False, "", 443
            self.chk_ping.setChecked(bool(ping_enabled))
            self.ping_host_edit.setText(str(ping_host or ""))
            try:
                self.spin_ping_port.setValue(int(ping_port))
            except (TypeError, ValueError):
                self.spin_ping_port.setValue(443)
            self.ping_host_edit.setEnabled(bool(ping_enabled))
            self.spin_ping_port.setEnabled(bool(ping_enabled))
        finally:
            self._block_signals(False)

    def _block_signals(self, block: bool) -> None:
        for w in (
            getattr(self, "chk_scan_startup", None),
            getattr(self, "chk_autoplay_next", None),
            getattr(self, "spin_history", None),
            getattr(self, "chk_close_to_tray", None),
            getattr(self, "chk_autostart", None),
            getattr(self, "chk_notifications", None),
            getattr(self, "chk_autolock", None),
            getattr(self, "spin_autolock", None),
            getattr(self, "theme_combo", None),
            getattr(self, "density_combo", None),
            getattr(self, "chk_weather", None),
            getattr(self, "spin_weather_minutes", None),
            getattr(self, "chk_weather_update_open", None),
            getattr(self, "chk_weather_show_precip", None),
            getattr(self, "chk_weather_show_humidity", None),
            getattr(self, "chk_weather_show_wind", None),
            getattr(self, "chk_ping", None),
            getattr(self, "ping_host_edit", None),
            getattr(self, "spin_ping_port", None),
        ):
            try:
                if w is not None:
                    w.blockSignals(block)
            except Exception:
                pass

    def _emit_fresh(self, fresh: dict[str, Any]) -> None:
        self._config = fresh
        cb = getattr(self, "_on_config_fresh", None)
        if cb is not None:
            try:
                cb(fresh)
            except Exception:
                pass
        # Mantener Ocio al día aunque el callback falle
        if self._ocio is not None:
            try:
                self._ocio.config = fresh
            except Exception:
                pass

    # ------------------------------------------------------------------
    # Multimedia: carpetas y preferencias
    # ------------------------------------------------------------------
    def _browse_movies(self) -> None:
        start = self.movies_edit.text().strip() or str(Path.home())
        folder = QFileDialog.getExistingDirectory(
            self,
            "Seleccionar carpeta de películas",
            start,
            QFileDialog.Option.ShowDirsOnly | QFileDialog.Option.DontResolveSymlinks,
        )
        if not folder:
            return
        if self._save_media(movies_folder=folder):
            self.movies_edit.setText(folder)
            self._trigger_scan()

    def _browse_series(self) -> None:
        start = self.series_edit.text().strip() or str(Path.home())
        folder = QFileDialog.getExistingDirectory(
            self,
            "Seleccionar carpeta de series",
            start,
            QFileDialog.Option.ShowDirsOnly | QFileDialog.Option.DontResolveSymlinks,
        )
        if not folder:
            return
        if self._save_media(series_folder=folder):
            self.series_edit.setText(folder)
            self._trigger_scan()

    def _current_downloads(self) -> list[str]:
        try:
            widget = getattr(self, "downloads_list", None)
            if widget is None:
                return []
            return [str(widget.item(i).text()) for i in range(widget.count())]
        except Exception:
            return []

    def _sync_downloads_list(self, folders: Any) -> None:
        try:
            from core.config import sanitize_download_folders

            clean = sanitize_download_folders(folders)
        except Exception:
            clean = []
        widget = getattr(self, "downloads_list", None)
        if widget is None:
            return
        try:
            widget.blockSignals(True)
            widget.clear()
            widget.addItems(clean)
        except Exception:
            pass
        finally:
            try:
                widget.blockSignals(False)
            except Exception:
                pass

    def _browse_downloads(self) -> None:
        current = self._current_downloads()
        start = current[-1] if current else str(Path.home())
        folder = QFileDialog.getExistingDirectory(
            self,
            "Añadir carpeta de descargas",
            start,
            QFileDialog.Option.ShowDirsOnly | QFileDialog.Option.DontResolveSymlinks,
        )
        if not folder:
            return
        if folder in current:
            return
        updated = current + [folder]
        if self._save_media(download_folders=updated):
            self._sync_downloads_list(updated)
            self._trigger_scan()

    def _remove_downloads_selected(self) -> None:
        widget = getattr(self, "downloads_list", None)
        if widget is None:
            return
        try:
            row = widget.currentRow()
        except Exception:
            return
        if row < 0:
            return
        current = self._current_downloads()
        try:
            del current[row]
        except IndexError:
            return
        if self._save_media(download_folders=current):
            self._sync_downloads_list(current)
            self._trigger_scan()
        else:
            self.refresh()

    def _clear_downloads(self) -> None:
        if not self._current_downloads():
            return
        if self._save_media(download_folders=[]):
            self._sync_downloads_list([])
            self._trigger_scan()
        else:
            self.refresh()

    def _save_media(self, **kwargs: Any) -> bool:
        # Endurecimiento: no permitir carpetas dentro de config/datos
        # (evita escaneos de vault.enc/config.json y bucles).
        try:
            candidates: list[str] = []
            for key in ("movies_folder", "series_folder"):
                if key in kwargs and kwargs[key] not in (None, ""):
                    candidates.append(str(kwargs[key]))
            raw_downloads = kwargs.get("download_folders", None)
            if isinstance(raw_downloads, (list, tuple)):
                candidates.extend(str(c) for c in raw_downloads if c not in (None, ""))
            for cand_text in candidates:
                if True:
                    from pathlib import Path as _P

                    from core.config import get_config_dir, get_data_dir

                    cand = _P(cand_text).expanduser()
                    try:
                        resolved = cand.resolve()
                    except OSError:
                        QMessageBox.warning(
                            self, "Ajustes",
                            "La carpeta indicada no es válida.",
                        )
                        return False
                    if resolved.is_symlink():
                        QMessageBox.warning(
                            self, "Ajustes",
                            "La carpeta no puede ser un enlace simbólico.",
                        )
                        return False
                    for _root_fn in (get_config_dir, get_data_dir):
                        try:
                            _root = _P(str(_root_fn())).resolve()
                        except Exception:
                            continue
                        try:
                            resolved.relative_to(_root)
                            QMessageBox.warning(
                                self, "Ajustes",
                                "La carpeta no puede estar dentro de "
                                "la configuración o los datos de DevHub.",
                            )
                            return False
                        except ValueError:
                            pass
        except Exception:
            pass
        try:
            from core.config import update_media_preferences

            fresh, _res = update_media_preferences(**kwargs)
        except Exception:
            try:
                from core.config import load_config as _load

                persisted = _load()
                if isinstance(persisted, dict):
                    self._emit_fresh(persisted)
                    self._refresh_from_config(persisted)
            except Exception:
                pass
            QMessageBox.warning(
                self,
                "Ajustes",
                "No se pudo guardar la preferencia. "
                "Se mantiene el último valor guardado.",
            )
            return False
        self._emit_fresh(fresh)
        # Refrescar Ocio (etiquetas internas + estado TMDB intacto)
        if self._ocio is not None:
            try:
                if "history_limit" in kwargs:
                    self._ocio._load_history()
                else:
                    self._ocio._restore_folders()
            except Exception:
                pass
        return True

    def _on_scan_startup_toggled(self, checked: bool) -> None:
        if not self._save_media(scan_on_startup=bool(checked)):
            self.refresh()

    def _on_autoplay_next_toggled(self, checked: bool) -> None:
        if not self._save_media(autoplay_next=bool(checked)):
            self.refresh()

    def _on_history_limit_changed(self, value: int) -> None:
        # valueChanged dispara mucho; persistencia directa (barata, con lock).
        if not self._save_media(history_limit=int(value)):
            self.refresh()

    def _trigger_scan(self) -> None:
        if self._ocio is None:
            self.media_status.setText("Ocio no disponible en este momento.")
            return
        try:
            started = self._ocio._start_scan()
        except Exception:
            return
        # Fase 1 (F2): no dejar «Escaneando…» congelado si nada se inició
        # (otro escaneo en curso o sin carpetas configuradas).
        try:
            if started:
                self.media_status.setText("Escaneando bibliotecas…")
            elif getattr(self._ocio, "_is_scanning", False):
                self.media_status.setText(
                    "Ya hay un escaneo en curso. Espera a que termine."
                )
            else:
                self.media_status.setText(
                    "Sin carpetas configuradas. Elige primero "
                    "dónde están tus películas y series."
                )
        except Exception:
            pass

    def _on_scan_now(self) -> None:
        if self._ocio is None:
            self.media_status.setText("Ocio no disponible en este momento.")
            return
        try:
            started = self._ocio._start_scan()
        except Exception as exc:
            self.media_status.setText(f"No se pudo iniciar el escaneo: {exc}")
            return
        try:
            if started:
                self.media_status.setText("Escaneando bibliotecas…")
            elif getattr(self._ocio, "_is_scanning", False):
                self.media_status.setText(
                    "Ya hay un escaneo en curso. Espera a que termine."
                )
            else:
                self.media_status.setText(
                    "Sin carpetas configuradas. Elige primero "
                    "dónde están tus películas y series."
                )
        except Exception:
            pass

    def _on_posters_now(self) -> None:
        if self._ocio is None:
            self.media_status.setText("Ocio no disponible en este momento.")
            return
        # Cerrar este diálogo antes de abrir el selector de portadas para
        # evitar modales anidados; la descarga sigue en Ocio.
        try:
            self.accept()
        except Exception:
            pass
        try:
            self._ocio._download_missing_posters()
        except Exception:
            pass

    # ------------------------------------------------------------------
    # General
    # ------------------------------------------------------------------
    def _show_shortcuts_help(self) -> None:
        """Abre la ayuda de atajos (Fase 2, solo lectura)."""
        try:
            from ui.shortcuts_help_dialog import show_shortcuts_help

            show_shortcuts_help(self)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Apariencia (Fase 4)
    # ------------------------------------------------------------------
    @staticmethod
    def _select_combo_value(combo: QComboBox, value: str) -> None:
        try:
            row = combo.findData(value)
            if row >= 0:
                combo.setCurrentIndex(row)
        except Exception:
            pass

    @staticmethod
    def _combo_value(combo: QComboBox, fallback: str) -> str:
        try:
            data = combo.currentData()
            if isinstance(data, str) and data:
                return data
        except Exception:
            pass
        return fallback

    def _on_appearance_changed(self) -> None:
        theme = self._combo_value(
            getattr(self, "theme_combo", None), "dark"
        )
        density = self._combo_value(
            getattr(self, "density_combo", None), "comfortable"
        )
        try:
            from core.config import sanitize_ui_settings, update_config

            theme, density = sanitize_ui_settings(
                {"theme": theme, "density": density}
            )
            fresh, _res = update_config(
                lambda c: (c.setdefault("ui", {}).update(
                    {"theme": theme, "density": density}
                ) if isinstance(c.get("ui"), dict)
                    else c.__setitem__("ui", {"theme": theme,
                                              "density": density}))
            )
        except Exception:
            self.appearance_status.setText(
                "No se pudo guardar la apariencia. "
                "Se mantiene el último valor guardado."
            )
            self.refresh()
            return
        self._emit_fresh(fresh)
        self._apply_appearance_live(theme, density)
        self._block_signals(True)
        try:
            self._select_combo_value(self.theme_combo, theme)
            self._select_combo_value(self.density_combo, density)
        finally:
            self._block_signals(False)
        try:
            self.appearance_status.setText(
                f"Apariencia aplicada: {theme}, {density}."
            )
        except Exception:
            pass

    @staticmethod
    def _apply_appearance_live(theme: str, density: str) -> None:
        """Aplica el tema a la app en ejecución (best-effort)."""
        try:
            from ui.theme import apply_theme

            app = QApplication.instance()
            if app is not None:
                apply_theme(app, theme, density)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Meteorología (Open-Meteo, sin API key; nada en la bóveda)
    # ------------------------------------------------------------------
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
        except Exception:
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
                    value = int(minutes)
                except (TypeError, ValueError):
                    from core.config import ConfigWriteError as _CWE2

                    raise _CWE2("Intervalo no válido.")
                if not (WEATHER_MIN_MINUTES <= value <= WEATHER_MAX_MINUTES):
                    from core.config import ConfigWriteError as _CWE3

                    raise _CWE3("Intervalo fuera de rango (10-180).")
                section["refresh_minutes"] = value

        try:
            fresh, _res = update_config(_mut)
        except Exception:
            self.refresh()
            QMessageBox.warning(
                self,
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
        except Exception:
            pass

    def _on_weather_enabled_toggled(self, checked: bool) -> None:
        if not self._save_weather(enabled=bool(checked)):
            self.refresh()
            return
        try:
            if bool(checked):
                self.weather_status.setText(
                    "Tarjeta activada. Busca una localidad para ver el pronóstico."
                )
            else:
                self.weather_status.setText(
                    "Tarjeta desactivada. No se realizará ninguna consulta."
                )
        except Exception:
            pass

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

    # ------------------------------------------------------------------
    # Tab Red (Fase C: latencia TCP opt-in)
    # ------------------------------------------------------------------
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
            _clean, error = validate_ping_target(probe_host, probe_port)
            if error is not None:
                self.refresh()
                try:
                    self.network_status.setText(
                        f"No se pudo guardar: {error}"
                    )
                except Exception:
                    pass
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
        except Exception:
            self.refresh()
            try:
                self.network_status.setText(
                    "No se pudo guardar la preferencia de red. "
                    "Se mantiene el último valor guardado."
                )
            except Exception:
                pass
            QMessageBox.warning(
                self,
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
            except Exception:
                pending_host = ""
            if not pending_host:
                self.refresh()
                try:
                    self.network_status.setText(
                        "Indica primero un host (p. ej. 192.168.1.1) para "
                        "activar la sonda."
                    )
                except Exception:
                    pass
                return
        if not self._save_network(enabled=bool(checked)):
            self.refresh()
            return
        try:
            self.ping_host_edit.setEnabled(bool(checked))
            self.spin_ping_port.setEnabled(bool(checked))
            if bool(checked):
                self.network_status.setText(
                    "Latencia activada: se abrirá una conexión TCP vacía "
                    "al host indicado cada ~5 s."
                )
            else:
                self.network_status.setText(
                    "Latencia desactivada. No se abrirá ninguna conexión."
                )
        except Exception:
            pass

    def _on_ping_target_changed(self, *_args: object) -> None:
        try:
            host = self.ping_host_edit.text().strip()
        except Exception:
            return
        try:
            port = int(self.spin_ping_port.value())
        except (TypeError, ValueError):
            return
        if not self._save_network(host=host, port=port):
            return
        try:
            self.network_status.setText(f"Sonda: {host}:{port}.")
        except Exception:
            pass

    def _on_weather_search(self) -> None:
        query = ""
        try:
            query = self.weather_search_edit.text().strip()
        except Exception:
            pass
        if not query:
            try:
                self.weather_status.setText("Escribe una localidad para buscar.")
            except Exception:
                pass
            return
        if getattr(self, "_weather_search_thread", None) is not None:
            return  # búsqueda ya en curso: sin duplicados
        try:
            self.btn_weather_search.setEnabled(False)
            self.weather_status.setText(f"Buscando «{query}»…")
        except Exception:
            pass
        thread = _PlaceSearchThread(query, self)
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
        except Exception:
            pass
        finally:
            try:
                self.btn_weather_search.setEnabled(True)
            except Exception:
                pass

    def _on_weather_search_failed(self, message: str) -> None:
        try:
            self.weather_status.setText(str(message) or "No se pudo buscar.")
        except Exception:
            pass
        try:
            self.btn_weather_search.setEnabled(True)
        except Exception:
            pass

    def _on_weather_search_finished(self) -> None:
        thread, self._weather_search_thread = self._weather_search_thread, None
        if thread is not None:
            try:
                thread.deleteLater()
            except RuntimeError:
                pass
        try:
            self.btn_weather_search.setEnabled(True)
        except Exception:
            pass

    def _on_weather_pick(self, *args: Any) -> None:
        try:
            row = self.weather_results.currentRow()
        except Exception:
            return
        data = getattr(self, "_weather_results_data", [])
        if row < 0 or row >= len(data):
            try:
                self.weather_status.setText("Selecciona una localidad de la lista.")
            except Exception:
                pass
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
            except Exception:
                pass
            self._update_weather_selected_label(
                label, item.get("latitude"), item.get("longitude")
            )
            self.refresh()

    # ------------------------------------------------------------------
    # Mantenimiento (Fase 4)
    # ------------------------------------------------------------------
    def _data_dir_resolved(self) -> Path | None:
        if self._data_dir is not None:
            return self._data_dir
        try:
            from core.config import get_data_dir

            return get_data_dir()
        except Exception:
            return None

    def _vault_path_resolved(self) -> Path | None:
        if self._vault_path is not None:
            return self._vault_path
        try:
            from core.config import VAULT_FILE

            return VAULT_FILE
        except Exception:
            return None

    def _refresh_storage(self) -> None:
        """Mide el almacenamiento y actualiza tabla + etiquetas."""
        try:
            from core import storage_info
        except Exception:
            return
        data_dir = self._data_dir_resolved()
        config_dir = None
        try:
            from core.config import get_config_dir

            config_dir = get_config_dir()
        except Exception:
            pass
        # En pruebas, la config vive junto a los datos sintéticos.
        if data_dir is not None and config_dir is None:
            config_dir = data_dir
        try:
            info = storage_info.collect_storage_info(config_dir, data_dir)
        except Exception:
            return
        entries = info.get("entries") or []
        try:
            self.storage_table.setRowCount(len(entries))
            for row, entry in enumerate(entries):
                label = str(entry.get("label") or entry.get("key") or "—")
                size = entry.get("bytes")
                text = storage_info.format_bytes(size)
                if not entry.get("exists", False):
                    text = "—"
                name_item = QTableWidgetItem(label)
                name_item.setToolTip(str(entry.get("path") or ""))
                self.storage_table.setItem(row, 0, name_item)
                size_item = QTableWidgetItem(text)
                size_item.setTextAlignment(
                    __import__("PySide6.QtCore", fromlist=["Qt"]).Qt.AlignmentFlag.AlignRight
                    | __import__("PySide6.QtCore", fromlist=["Qt"]).Qt.AlignmentFlag.AlignVCenter
                )
                self.storage_table.setItem(row, 1, size_item)
        except Exception:
            pass
        try:
            total = info.get("total_bytes")
            if total is None:
                self.storage_total_label.setText("Total: No disponible")
            else:
                note = " (medición parcial)" if info.get("truncated") else ""
                self.storage_total_label.setText(
                    f"Total: {storage_info.format_bytes(total)}{note}"
                )
        except Exception:
            pass
        try:
            corrupt = info.get("corrupt_files") or []
            if corrupt:
                shown = ", ".join(corrupt[:5])
                more = f" (+{len(corrupt) - 5} más)" if len(corrupt) > 5 else ""
                self.corrupt_label.setText(
                    "Archivos de recuperación (.corrupt-*): "
                    f"{len(corrupt)} [{shown}{more}]. Se conservan, no se borran."
                )
            else:
                self.corrupt_label.setText(
                    "Archivos de recuperación (.corrupt-*): ninguno."
                )
        except Exception:
            pass

    def _open_data_folder(self) -> None:
        """Abre la carpeta de datos en el explorador (best-effort)."""
        folder = self._data_dir_resolved()
        if folder is None:
            return
        try:
            opened = bool(QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))))
        except Exception:
            opened = False
        if not opened:
            try:
                self.maintenance_status.setText(
                    f"No se pudo abrir la carpeta: {folder}"
                )
            except Exception:
                pass

    def _verify_backups(self) -> None:
        """Verifica las copias de la bóveda y muestra el resultado."""
        vault_path = self._vault_path_resolved()
        if vault_path is None:
            return
        try:
            from core.vault_backup import backup_dir_for_vault, list_backups

            backup_dir = backup_dir_for_vault(vault_path)
            infos = list_backups(backup_dir, verify=True)
        except Exception:
            try:
                self.maintenance_status.setText(
                    "No se pudieron verificar las copias."
                )
            except Exception:
                pass
            return
        ok = sum(1 for i in infos if getattr(i, "status", "") == "ok")
        bad = len(infos) - ok
        try:
            if not infos:
                self.maintenance_status.setText(
                    "Sin copias de la bóveda para verificar."
                )
            elif bad:
                self.maintenance_status.setText(
                    f"Copias: {ok} verificadas, {bad} con error "
                    f"de {len(infos)}. Revisa la tarjeta de copias en Bóveda."
                )
            else:
                self.maintenance_status.setText(
                    f"Copias verificadas: {ok} de {len(infos)} correctas."
                )
        except Exception:
            pass

    def _clean_cache(self) -> None:
        """Limpia la caché TMDB con listado previo y confirmación."""
        try:
            from core import storage_info
            from core.config import MEDIA_TMDB_CACHE_FILE
        except Exception:
            return
        data_dir = self._data_dir_resolved()
        cache_file = (
            Path(data_dir) / "media_tmdb_cache.json"
            if data_dir is not None
            else MEDIA_TMDB_CACHE_FILE
        )
        size: int | None = None
        try:
            if cache_file.is_file() and not cache_file.is_symlink():
                size = cache_file.stat().st_size
        except OSError:
            size = None
        if size is None:
            try:
                self.maintenance_status.setText(
                    "No hay caché TMDB que limpiar."
                )
            except Exception:
                pass
            return
        try:
            answer = QMessageBox.question(
                self,
                "Limpiar caché TMDB",
                "Se borrará:\n"
                f"· {cache_file.name} "
                f"({storage_info.format_bytes(size)})\n\n"
                "Se conserva: biblioteca, historial, pósters y bóveda.\n"
                "La caché se regenera al descargar portadas.\n\n"
                "¿Continuar?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
        except Exception:
            return
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            result = storage_info.clean_tmdb_cache(cache_file)
        except Exception:
            return
        try:
            if result.get("deleted"):
                self.maintenance_status.setText(
                    "Caché TMDB eliminada "
                    f"({storage_info.format_bytes(result.get('freed_bytes', 0))} "
                    "liberados). Se regenerará al descargar portadas."
                )
            else:
                self.maintenance_status.setText(
                    "No se pudo eliminar la caché TMDB."
                )
        except Exception:
            pass
        self._refresh_storage()

    def _maintenance_referenced_names(self) -> set[str]:
        """Nombres de póster que deben conservarse (historial+biblio+caché)."""
        try:
            from core import storage_info
        except Exception:
            return set()
        data_dir = self._data_dir_resolved()
        history: list[dict] = []
        library_paths: list[str] = []
        cache: dict = {}
        ocio = self._ocio
        try:
            manager = getattr(ocio, "_media_manager", None)
            if manager is not None:
                history = list(manager.get_history(limit=5000) or [])
        except Exception:
            history = []
        try:
            for grid_name in ("movies_grid", "series_grid"):
                grid = getattr(ocio, grid_name, None)
                items = getattr(grid, "_all_items", None) if grid else None
                for item in items or []:
                    path = (item or {}).get("path")
                    if isinstance(path, str) and path:
                        library_paths.append(path)
        except Exception:
            pass
        try:
            cache_file = (
                Path(data_dir) / "media_tmdb_cache.json"
                if data_dir is not None
                else None
            )
            cache = storage_info.read_tmdb_cache_keys(cache_file)
        except Exception:
            cache = {}
        try:
            return storage_info.referenced_poster_names(
                history, library_paths, cache
            )
        except Exception:
            return set()

    def _clean_orphans(self) -> None:
        """Limpia pósters huérfanos con listado previo y confirmación."""
        try:
            from core import storage_info
            from core.config import MEDIA_POSTERS_DIR
        except Exception:
            return
        data_dir = self._data_dir_resolved()
        poster_dir = (
            Path(data_dir) / "media_posters"
            if data_dir is not None
            else MEDIA_POSTERS_DIR
        )
        try:
            referenced = self._maintenance_referenced_names()
            orphans = storage_info.find_orphan_posters(poster_dir, referenced)
        except Exception:
            return
        if not orphans:
            try:
                self.maintenance_status.setText(
                    "Sin pósters huérfanos: todo póster está referenciado."
                )
            except Exception:
                pass
            return
        total = 0
        for candidate in orphans:
            try:
                total += candidate.stat().st_size
            except OSError:
                pass
        shown = "\n".join(f"· {p.name}" for p in orphans[:10])
        more = f"\n· …y {len(orphans) - 10} más" if len(orphans) > 10 else ""
        try:
            answer = QMessageBox.question(
                self,
                "Limpiar pósters huérfanos",
                f"Se borrarán {len(orphans)} pósters sin referencia "
                f"({storage_info.format_bytes(total)}):\n{shown}{more}\n\n"
                "Se conserva: pósters referenciados por la biblioteca, "
                "el historial o la caché; bóveda, historial y tareas; "
                "archivos «.corrupt-*» (nunca se tocan).\n\n"
                "¿Continuar?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
        except Exception:
            return
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            result = storage_info.clean_poster_files(orphans, poster_dir)
        except Exception:
            return
        try:
            self.maintenance_status.setText(
                f"Pósters eliminados: {len(result.get('deleted', []))} "
                f"({storage_info.format_bytes(result.get('freed_bytes', 0))} "
                "liberados)."
                + (
                    f" Rechazados por seguridad: "
                    f"{len(result.get('refused', []))}."
                    if result.get("refused")
                    else ""
                )
            )
        except Exception:
            pass
        self._refresh_storage()

    def _on_close_to_tray_toggled(self, checked: bool) -> None:
        try:
            from core.config import update_config

            fresh, _res = update_config(
                lambda c: c.__setitem__("close_to_tray", bool(checked))
            )
        except Exception:
            self.refresh()
            QMessageBox.warning(
                self,
                "Ajustes",
                "No se pudo guardar la preferencia. "
                "Se mantiene el último valor guardado.",
            )
            return
        self._emit_fresh(fresh)

    def _on_autostart_toggled(self, checked: bool) -> None:
        try:
            from core import autostart as _autostart

            ok = bool(_autostart.set_enabled(bool(checked)))
        except Exception:
            ok = False
        if not ok:
            self.refresh()
            QMessageBox.warning(
                self, "Ajustes", "No se pudo cambiar el inicio automático."
            )
            return
        # Espejo en config (best-effort, como la bandeja)
        try:
            window = self.parent()
            saver = getattr(window, "save_autostart_state", None)
            if callable(saver):
                if saver(bool(checked)):
                    try:
                        self._config = dict(window.config)
                    except Exception:
                        pass
                    return
            from core.config import update_config

            fresh, _res = update_config(
                lambda c: c.__setitem__("start_on_boot", bool(checked))
            )
            self._emit_fresh(fresh)
        except Exception:
            pass

    def _on_notifications_toggled(self, checked: bool) -> None:
        try:
            from core.config import update_config

            def _mut(c: dict[str, Any]) -> None:
                notif = c.get("notifications")
                if not isinstance(notif, dict):
                    notif = {}
                    c["notifications"] = notif
                notif["enabled"] = bool(checked)

            fresh, _res = update_config(_mut)
        except Exception:
            self.refresh()
            QMessageBox.warning(
                self,
                "Ajustes",
                "No se pudo guardar la preferencia. "
                "Se mantiene el último valor guardado.",
            )
            return
        self._emit_fresh(fresh)

    # ------------------------------------------------------------------
    # Bloqueo automático (Fase 1, F3)
    # ------------------------------------------------------------------
    def _save_autolock(self, enabled: bool | None = None,
                       minutes: int | None = None) -> bool:
        """Persiste vault_autolock y propaga a la pestaña Bóveda."""
        try:
            from core.config import (
                AUTOLOCK_MAX_MINUTES,
                AUTOLOCK_MIN_MINUTES,
                update_config,
            )
        except Exception:
            return False

        def _mut(c: dict[str, Any]) -> None:
            section = c.get("vault_autolock")
            if not isinstance(section, dict):
                section = {}
                c["vault_autolock"] = section
            if enabled is not None:
                section["enabled"] = bool(enabled)
            if minutes is not None:
                try:
                    value = int(minutes)
                except (TypeError, ValueError):
                    from core.config import ConfigWriteError as _CWE

                    raise _CWE("Minutos no válidos.")
                if not (AUTOLOCK_MIN_MINUTES <= value <= AUTOLOCK_MAX_MINUTES):
                    from core.config import ConfigWriteError as _CWE2

                    raise _CWE2("Minutos fuera de rango (1-120).")
                section["minutes"] = value

        try:
            fresh, _res = update_config(_mut)
        except Exception:
            self.refresh()
            QMessageBox.warning(
                self,
                "Ajustes",
                "No se pudo guardar la preferencia. "
                "Se mantiene el último valor guardado.",
            )
            return False
        self._emit_fresh(fresh)
        # Refresca el temporizador de Bóveda sin reabrir la pestaña.
        try:
            window = self.parent()
            vault_tab = getattr(window, "vault_tab", None)
            if vault_tab is None and self._ocio is not None:
                vault_tab = getattr(
                    getattr(self._ocio, "window", lambda: None)(), "vault_tab", None
                )
            refresher = getattr(vault_tab, "refresh_autolock_settings", None)
            if callable(refresher):
                refresher()
        except Exception:
            pass
        return True

    def _on_autolock_toggled(self, checked: bool) -> None:
        try:
            self.spin_autolock.setEnabled(bool(checked))
        except Exception:
            pass
        if not self._save_autolock(enabled=bool(checked)):
            self.refresh()

    def _on_autolock_minutes_changed(self, value: int) -> None:
        # valueChanged dispara mucho; persistencia directa (barata, con lock).
        if not self._save_autolock(minutes=int(value)):
            self.refresh()


def open_settings(
    parent: QWidget | None = None,
    config: dict[str, Any] | None = None,
    ocio_tab: Any | None = None,
    on_config_fresh: Callable[[dict[str, Any]], None] | None = None,
) -> SettingsDialog:
    """Crea, muestra (modal) y devuelve el diálogo de Ajustes."""
    dlg = SettingsDialog(
        parent=parent,
        config=config,
        ocio_tab=ocio_tab,
        on_config_fresh=on_config_fresh,
    )
    try:
        dlg.exec()
    except Exception:
        pass
    return dlg
