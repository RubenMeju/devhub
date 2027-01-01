"""Dashboard tab: KPI cards (CPU/RAM/GPU/Disco), processes, network and Docker."""

from __future__ import annotations

import logging
from datetime import datetime

from PySide6.QtCore import QItemSelectionModel, QPoint, Qt, Signal
from PySide6.QtGui import QAction, QBrush, QColor, QIcon
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QProgressBar,
    QScrollArea,
    QSizePolicy,
    QTableView,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.monitor import MonitorThread
from core.process_actions import protected_reason
from ui.drives_widget import DrivesWidget
from ui.process_manager_dialog import ProcessManagerDialog
from ui.process_model import (
    COL_CPU,
    COL_GPU,
    COL_MEMORY,
    COL_MEMORY_PCT,
    COL_NAME,
    COL_PID,
    COL_STATUS,
    COL_THREADS,
    COL_USER,
    ProcessFilterProxy,
    ProcessTableModel,
    selected_processes,
)
from ui.process_worker import ProcessActionController
from ui.theme import ACCENT, SUCCESS, TEXT_MUTED, WARNING
from ui.weather_widget import WeatherWidget
from ui.widgets import CoreBars, KpiCard, Sparkline

logger = logging.getLogger(__name__)

#: Umbrales de color de la batería de auriculares (%).
_HEADSET_LOW_PCT = 20
_HEADSET_WARN_PCT = 50
#: Histéresis: el aviso (<20%) solo se rearma al recuperar de verdad
#: (cargando o ≥30% conectado). Desconectar NO rearma.
_HEADSET_REARM_PCT = 30
#: Lecturas frescas consecutivas <umbral exigidas antes de avisar
#: (una muestra transitoria/residual al reconectar no basta).
_HEADSET_LOW_CONFIRM_READS = 2


def _format_age(seconds: object) -> str:
    """«hace 12 s» / «hace 4 min» / «hace 2 h» / «desactualizado» / «»."""
    try:
        age = int(float(seconds))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return ""
    if age < 0:
        return ""
    if age < 90:
        return f"hace {age} s"
    if age < 5400:
        return f"hace {age // 60} min"
    if age < 172800:
        return f"hace {age // 3600} h"
    return "desactualizado"


#: Muestras del sparkline de red (~60 s a 1,5 s/muestra).
_NET_SPARK_SAMPLES = 40


class _NetSparkline(Sparkline):
    """Mini-gráfica de red de dos series (↓ ACCENT / ↑ SUCCESS).

    Hereda ``push(value)`` (serie 0) del antiguo sparkline de una
    línea; ``push_pair`` alimenta bajada y subida con escala común.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(
            [QColor(ACCENT), QColor(SUCCESS)],
            parent,
            max_samples=_NET_SPARK_SAMPLES,
            minimum_height=42,
        )
        self.setAccessibleName("Tráfico de red reciente (bajada y subida)")

    def push_pair(self, down: float, up: float) -> None:
        self.push_values([down, up])


class DashboardTab(QWidget):
    """Live view of CPU/RAM/GPU/Disk usage, heaviest processes and Docker."""

    # Se emite al pulsar «Actualizar ahora»: el shell refresca las
    # unidades sin acoplar este tab a DrivesCache ni al worker.
    refresh_requested = Signal()
    # Se emite al pedir la meteo (reintento o «Actualizar ahora») con el
    # flag ``force``: el shell (propietario de WeatherCache) decide.
    weather_refresh_requested = Signal(bool)
    # «Ver en Actividad»: el shell cambia a la pestaña de Actividad.
    activity_requested = Signal()
    # El Administrador de procesos se mostró/ocultó: el shell decide si
    # el monitor debe seguir muestreando aunque el Dashboard no se vea.
    process_manager_changed = Signal(bool)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._thread: MonitorThread | None = None
        self._paused: bool = False
        self._last_update_text: str = "Esperando datos..."
        self._last_clock: str = ""
        self.drives_widget: DrivesWidget | None = None
        # Fase D: control Docker (nombres conocidos + acciones en curso).
        self._docker_names: set[str] = set()
        self._docker_running: set[str] = set()
        self._docker_last: dict = {}
        # Auriculares: flanco de aviso de batería baja (una sola vez por
        # descarga; se rearma solo al recuperar conectado —cargando o
        # ≥30%—, nunca al desconectar). La confirmación exige 2 lecturas
        # frescas (read_at distinto) por debajo del umbral.
        self._headset_low_notified: bool = False
        self._headset_low_pending: int = 0
        self._headset_low_last_read_at: object = None
        # Última lectura válida (%, cargando, instante): con los
        # auriculares apagados el dongle no responde y no hay forma de
        # saber si cargan por cable; se muestra la última conocida.
        self._headset_last_known: dict | None = None
        # Administrador de procesos (ventana no modal, se crea al abrir).
        self._process_dialog: ProcessManagerDialog | None = None
        self._last_metrics: dict | None = None
        self._build_ui()

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 16, 16, 16)
        outer.setSpacing(12)

        header = QHBoxLayout()
        header.setSpacing(12)

        titles = QVBoxLayout()
        titles.setSpacing(2)
        heading = QLabel("Dashboard")
        heading.setObjectName("heading")
        self.subtitle = QLabel("Métricas de hardware y Docker en tiempo real")
        self.subtitle.setObjectName("subheading")
        titles.addWidget(heading)
        titles.addWidget(self.subtitle)

        header.addLayout(titles)
        header.addStretch(1)

        # Indicador de frescura: ● en vivo / pausado / error. El texto
        # de hora y estado va junto a él; el dot nunca es el único
        # canal (el texto dice «en vivo» / «Pausado» / el error).
        self.live_dot = QLabel("●")
        self.live_dot.setObjectName("liveDot")
        self.live_dot.setProperty("state", "paused")
        self.live_dot.setAccessibleName("Estado de actualización")
        header.addWidget(self.live_dot)

        self.last_update = QLabel("Esperando datos...")
        self.last_update.setObjectName("muted")
        self.last_update.setWordWrap(False)
        header.addWidget(self.last_update)

        self.btn_pause = QPushButton("Pausar")
        self.btn_pause.setObjectName("pauseButton")
        self.btn_pause.setCheckable(True)
        self.btn_pause.setProperty("paused", "false")
        self.btn_pause.setToolTip("Congela el pintado para inspeccionar los valores")
        self.btn_pause.setAccessibleName("Pausar la actualización visual")
        try:
            from ui.icons import set_button_icon

            set_button_icon(self.btn_pause, "pause", size_px=14)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/dashboard_tab.py:_build_ui fallo ignorado: %r", exc)
        self.btn_pause.toggled.connect(self._on_pause_toggled)
        header.addWidget(self.btn_pause)

        self.btn_update = QPushButton("Actualizar ahora")
        self.btn_update.setObjectName("primaryButton")
        self.btn_update.setToolTip("Refuerza las métricas y refresca unidades, meteo y auriculares")
        self.btn_update.setAccessibleName("Actualizar ahora")
        self.btn_update.setEnabled(False)
        self.btn_update.clicked.connect(self._request_update)
        header.addWidget(self.btn_update)

        outer.addLayout(header)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        content = QWidget()
        scroll.setWidget(content)
        outer.addWidget(scroll, 1)

        # Raíz vertical: fila KPI a ancho completo, cuerpo 3/2
        # (rendimiento · infraestructura) y una franja contextual
        # (meteorología · auriculares) debajo. Todo visible
        # sin ocultar secciones; el scroll es la degradación al
        # reducir la ventana, no la vía normal de lectura.
        root = QVBoxLayout(content)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(10)
        self._content_layout = root

        # Rejilla (no fila): en estrecho pasa a 2×2 sin reparentar
        # fuera del layout (ver resizeEvent / _layout_kpi_cards).
        from PySide6.QtWidgets import QGridLayout

        kpi_row = QGridLayout()
        kpi_row.setContentsMargins(0, 0, 0, 0)
        kpi_row.setHorizontalSpacing(12)
        kpi_row.setVerticalSpacing(12)
        self._kpi_layout = kpi_row
        root.addLayout(kpi_row)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(14)
        self._body_layout = body
        root.addLayout(body)

        bottom = QHBoxLayout()
        bottom.setContentsMargins(0, 0, 0, 0)
        bottom.setSpacing(14)
        self._bottom_layout = bottom
        root.addLayout(bottom)
        # El sobrante vertical va al spacer final, no a estirar las
        # tarjetas de la fila inferior hasta rellenar la ventana.
        root.addStretch(1)

        # Columnas como widgets (no layouts sueltos): resizeEvent
        # puede girar el cuerpo a vertical en estrecho con
        # setDirection, algo imposible con layouts anidados.
        left_widget = QWidget()
        left = QVBoxLayout(left_widget)
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(12)
        right_widget = QWidget()
        right = QVBoxLayout(right_widget)
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(12)
        body.addWidget(left_widget, 3)
        body.addWidget(right_widget, 2)
        self._left_widget = left_widget
        self._right_widget = right_widget

        # ---- KPI (fila superior a ancho completo) --------------------
        # Nombres cpu_gauge/... conservados: set_metrics() es la firma
        # que ejercitan los tests. La forma es % + tendencia (o barra
        # en disco) con nivel semántico ok/warn/crit por tokens.
        self.cpu_gauge = KpiCard("CPU", ACCENT, warn_at=75.0, crit_at=90.0)
        self.ram_gauge = KpiCard("RAM", ACCENT, warn_at=75.0, crit_at=90.0)
        self.gpu_gauge = KpiCard("GPU", ACCENT, warn_at=75.0, crit_at=90.0)
        self.disk_gauge = KpiCard("DISCO", ACCENT, bar=True, warn_at=85.0, crit_at=95.0)
        self.cpu_gauge.setProperty("emphasis", "hero")
        self.cpu_gauge.setMinimumHeight(120)
        self.ram_gauge.setProperty("emphasis", "primary")
        self.ram_gauge.setMinimumHeight(116)
        for _card in (self.gpu_gauge, self.disk_gauge):
            _card.setProperty("emphasis", "compact")
            _card.setMinimumHeight(104)
        self._kpi_two_col = False
        self.cpu_cores_bars = CoreBars()
        _cpu_card_layout = self.cpu_gauge.layout()
        if isinstance(_cpu_card_layout, QVBoxLayout):
            _cpu_card_layout.addWidget(self.cpu_cores_bars)
        else:
            self.cpu_cores_bars.setParent(self.cpu_gauge)
        self._layout_kpi_cards(two_by_two=False)

        # ---- Meteorología (tarjeta pasiva; la red la posee el shell) --
        self.weather_widget = WeatherWidget(compact=True)
        try:
            self.weather_widget.retry_requested.connect(
                lambda: self.weather_refresh_requested.emit(True)
            )
        except (RuntimeError, TypeError):
            pass
        self.weather_widget.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        # Tira contextual: meteorología ocupa la parte amplia y los
        # auriculares una tarjeta secundaria al lado.
        bottom.addWidget(self.weather_widget, 3)

        # ---- Almacenamiento por unidades -----------------------------
        self.drives_widget = DrivesWidget()
        right.addWidget(self.drives_widget)

        # ---- Auriculares (Arctis Nova 5: batería vía HeadsetControl) ---
        headset_group = QGroupBox("Auriculares")
        headset_group.setObjectName("headsetPanel")
        self.headset_group = headset_group
        headset_layout = QVBoxLayout(headset_group)
        headset_layout.setContentsMargins(12, 10, 12, 10)
        headset_layout.setSpacing(6)

        # Pill de carga (⚡ Cargando / ✓ Completado), visible solo mientras
        # carga. El estado (charging/completado) es la propiedad dinámica
        # que consume el QSS de #headsetChargeBadge.
        self.headset_title = QLabel("Arctis Nova 5")
        self.headset_title.setObjectName("headsetTitle")
        self.headset_title.setAccessibleName("Auriculares")

        self.headset_charge_badge = QLabel("")
        self.headset_charge_badge.setObjectName("headsetChargeBadge")
        self.headset_charge_badge.setProperty("state", "charging")
        self.headset_charge_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.headset_charge_badge.setAccessibleName("Estado de carga de los auriculares")
        self.headset_charge_badge.setVisible(False)

        headset_layout.addWidget(self.headset_title)

        # % grande único (fuera de la barra) + pill de carga + estado.
        # La pill va en esta fila (no en la cabecera) para que nunca se
        # solape con el título, que puede ser largo («SteelSeries …»).
        self.headset_percent = QLabel("—")
        self.headset_percent.setObjectName("headsetPercent")
        self.headset_percent.setAccessibleName("Porcentaje de batería de auriculares")

        self.headset_status = QLabel("Consultando auriculares...")
        self.headset_status.setObjectName("muted")
        self.headset_status.setWordWrap(True)
        self.headset_status.setAlignment(Qt.AlignmentFlag.AlignVCenter)

        headset_percent_row = QHBoxLayout()
        headset_percent_row.setSpacing(10)
        headset_percent_row.addWidget(self.headset_percent)
        headset_percent_row.addWidget(self.headset_charge_badge)
        headset_percent_row.addWidget(self.headset_status, 1)
        headset_layout.addLayout(headset_percent_row)

        self.headset_bar = QProgressBar()
        self.headset_bar.setObjectName("headsetBar")
        self.headset_bar.setProperty("level", "ok")
        self.headset_bar.setRange(0, 100)
        self.headset_bar.setValue(0)
        self.headset_bar.setTextVisible(False)
        self.headset_bar.setAccessibleName("Batería de auriculares")
        headset_layout.addWidget(self.headset_bar)

        # El firmware actualiza el % a saltos (captura en vivo 18-12-2026:
        # 52→55% en una muestra cargando, estable 55% tras desenchufar):
        # se muestra el valor crudo y se explica, no se inventa otro.
        _headset_tip = (
            "El porcentaje lo estima el firmware de los auriculares y puede "
            "actualizarse a saltos, sobre todo al empezar a cargar."
        )
        for _widget in (headset_group, self.headset_percent, self.headset_bar):
            try:
                _widget.setToolTip(_headset_tip)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/dashboard_tab.py:_build_ui fallo ignorado: %r", exc)

        self.headset_source = QLabel("")
        self.headset_source.setObjectName("muted")
        self.headset_source.setWordWrap(True)
        headset_layout.addWidget(self.headset_source)
        headset_group.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        bottom.addWidget(headset_group, 2)

        # ---- Red (Fase C: velocidades + sparkline + latencia opt-in) --
        net_group = QGroupBox("Red")
        net_layout = QVBoxLayout(net_group)
        net_layout.setContentsMargins(12, 10, 12, 10)
        net_layout.setSpacing(6)

        rates_row = QHBoxLayout()
        rates_row.setSpacing(6)
        # Dots de leyenda: asocian cada serie del sparkline con su
        # tasa sin depender solo del glifo ↓/↑.
        self.net_down_dot = QLabel("●")
        self.net_down_dot.setObjectName("netDownDot")
        self.net_down_dot.setAccessibleName("Bajada")
        self.net_up_dot = QLabel("●")
        self.net_up_dot.setObjectName("netUpDot")
        self.net_up_dot.setAccessibleName("Subida")
        self.net_down = QLabel("↓ —")
        self.net_down.setObjectName("netRate")
        self.net_down.setToolTip("Tasa de bajada actual")
        self.net_up = QLabel("↑ —")
        self.net_up.setObjectName("netRate")
        self.net_up.setToolTip("Tasa de subida actual")
        for widget in (
            self.net_down_dot,
            self.net_down,
            self.net_up_dot,
            self.net_up,
        ):
            rates_row.addWidget(widget)
        rates_row.addStretch(1)
        self.net_local = QLabel("IP: —")
        self.net_local.setObjectName("muted")
        self.net_local.setToolTip("Interfaz de red activa e IP local")
        self.net_local.setAccessibleName("Interfaz e IP local")
        rates_row.addWidget(self.net_local)
        net_layout.addLayout(rates_row)

        self.net_chart = _NetSparkline()
        self.net_chart.setToolTip(
            "Tráfico de los últimos ~60 s (● bajada · ● subida, escala común al pico)"
        )
        net_layout.addWidget(self.net_chart)

        self.net_latency = QLabel("Latencia: desactivada (opcional en Ajustes)")
        self.net_latency.setObjectName("muted")
        self.net_peak = QLabel("Pico 60 s: —")
        self.net_peak.setObjectName("muted")
        self.net_peak.setAccessibleName("Pico de tráfico de los últimos 60 segundos")
        net_meta_row = QHBoxLayout()
        net_meta_row.setContentsMargins(0, 0, 0, 0)
        net_meta_row.setSpacing(12)
        net_meta_row.addWidget(self.net_latency, 1)
        net_meta_row.addWidget(self.net_peak)
        net_layout.addLayout(net_meta_row)

        net_group.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        left.addWidget(net_group)

        # ---- Procesos: tabla compacta + Administrador ----------------
        processes_group = QGroupBox("Procesos")
        processes_layout = QVBoxLayout(processes_group)
        processes_layout.setContentsMargins(12, 8, 12, 8)
        processes_layout.setSpacing(6)

        self._process_controller = ProcessActionController(self, self._request_process_refresh)
        self._process_controller.busy_changed.connect(self._on_process_busy_changed)

        proc_toolbar = QHBoxLayout()
        proc_toolbar.setContentsMargins(0, 0, 0, 0)
        proc_toolbar.setSpacing(6)

        self.process_filter = QLineEdit()
        self.process_filter.setObjectName("processFilter")
        self.process_filter.setPlaceholderText("Filtrar proceso…")
        self.process_filter.setClearButtonEnabled(True)
        self.process_filter.setAccessibleName("Filtrar procesos por nombre, PID o usuario")
        self.process_filter.setMinimumWidth(110)
        self.process_filter.textChanged.connect(self._on_process_filter_changed)
        proc_toolbar.addWidget(self.process_filter, 1)

        self.btn_terminate = QPushButton("Terminar")
        self.btn_terminate.setObjectName("dangerButton")
        self.btn_terminate.setAccessibleName("Terminar el proceso seleccionado")
        self.btn_terminate.setToolTip("Selecciona un proceso para terminarlo")
        self.btn_terminate.setEnabled(False)
        self.btn_terminate.clicked.connect(self._on_terminate_process)
        proc_toolbar.addWidget(self.btn_terminate)

        self.btn_process_manager = QPushButton("Administrador")
        self.btn_process_manager.setObjectName("ghostButton")
        self.btn_process_manager.setToolTip(
            "Abrir el Administrador de procesos (lista completa, búsqueda y acciones)"
        )
        self.btn_process_manager.setAccessibleName("Abrir Administrador de procesos")
        self.btn_process_manager.clicked.connect(self._open_process_manager)
        proc_toolbar.addWidget(self.btn_process_manager)
        processes_layout.addLayout(proc_toolbar)

        self.process_model = ProcessTableModel(self)
        self.process_proxy = ProcessFilterProxy(self)
        self.process_proxy.setSourceModel(self.process_model)
        self.process_table = QTableView()
        self.process_table.setObjectName("dashProcessTable")
        self.process_table.setModel(self.process_proxy)
        self.process_table.setSortingEnabled(True)
        self.process_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.process_table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.process_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.process_table.setAlternatingRowColors(True)
        self.process_table.setShowGrid(False)
        self.process_table.verticalHeader().setVisible(False)
        self.process_table.setAccessibleName("Procesos del sistema")
        self.process_table.setToolTip(
            "Clic en una cabecera para ordenar · clic derecho para terminar o forzar el cierre"
        )
        try:
            vertical = self.process_table.verticalHeader()
            vertical.setDefaultSectionSize(24)
            vertical.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/dashboard_tab.py:_build_ui fallo ignorado: %r", exc)
        horizontal_header = self.process_table.horizontalHeader()
        horizontal_header.setSectionResizeMode(COL_NAME, QHeaderView.ResizeMode.Stretch)
        horizontal_header.setHighlightSections(False)
        for _column, _width in ((COL_PID, 52), (COL_CPU, 68), (COL_MEMORY, 88)):
            horizontal_header.setSectionResizeMode(_column, QHeaderView.ResizeMode.Interactive)
            self.process_table.setColumnWidth(_column, _width)
        for _hidden in (
            COL_MEMORY_PCT,
            COL_USER,
            COL_STATUS,
            COL_THREADS,
            COL_GPU,
        ):
            self.process_table.setColumnHidden(_hidden, True)
        self.process_table.sortByColumn(COL_CPU, Qt.SortOrder.DescendingOrder)
        self.process_table.setMinimumHeight(128)
        self.process_table.setMaximumHeight(136)
        self.process_table.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.process_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.process_table.customContextMenuRequested.connect(self._on_process_context_menu)
        try:
            selection = self.process_table.selectionModel()
            if selection is not None:
                selection.selectionChanged.connect(self._on_process_selection_changed)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/dashboard_tab.py:_build_ui fallo ignorado: %r", exc)
        processes_layout.addWidget(self.process_table)

        processes_group.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        left.addWidget(processes_group)
        left.addStretch(1)

        # ---- Docker ------------------------------------------------
        docker_group = QGroupBox("Docker")
        docker_layout = QVBoxLayout(docker_group)
        docker_layout.setContentsMargins(12, 10, 12, 10)
        docker_layout.setSpacing(6)

        self.docker_summary = QLabel("Consultando Docker...")
        self.docker_summary.setObjectName("muted")
        docker_layout.addWidget(self.docker_summary)

        self.docker_empty = QLabel("Consultando Docker...")
        self.docker_empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.docker_empty.setObjectName("dashEmptyLabel")
        docker_layout.addWidget(self.docker_empty)

        self.docker_table = self._make_docker_table()
        self.docker_table.setVisible(False)
        docker_layout.addWidget(self.docker_table)

        docker_group.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        right.addWidget(docker_group)
        right.addStretch(1)

    def _make_section(self, title: str, table: QTableWidget) -> QWidget:
        section = QWidget()
        layout = QVBoxLayout(section)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        label = QLabel(title)
        label.setObjectName("sectionCaption")
        layout.addWidget(label)
        layout.addWidget(table)
        return section

    def _make_docker_table(self) -> QTableWidget:
        table = QTableWidget()
        table.setColumnCount(4)
        table.setHorizontalHeaderLabels(["Proyecto", "Contenedor", "Estado", "Acciones"])
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        # Fase 2 (accesibilidad): foco por teclado sin selección.
        table.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        table.setAccessibleName("Contenedores Docker")
        table.setShowGrid(False)
        table.setAlternatingRowColors(True)
        table.setMinimumHeight(88)
        table.setMaximumHeight(220)
        table.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        # Filas fijas de 40 px: caben los botones etiquetados de 34 px
        # + margen vertical sin que el contenido se corte. Con muchas
        # filas la tabla hace scroll interno (maxHeight) en vez de
        # empujar el resto del Dashboard fuera de pantalla.
        try:
            vertical = table.verticalHeader()
            vertical.setDefaultSectionSize(40)
            vertical.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/dashboard_tab.py:_make_docker_table fallo ignorado: %r", exc)

        header = table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        table.setColumnWidth(0, 76)
        # «● En marcha» completo con aire para el contenedor.
        table.setColumnWidth(2, 104)
        # 204: las métricas de fuente en Windows son más anchas y los
        # botones de acción se recortaban con 182.
        table.setColumnWidth(3, 204)
        return table

    # ------------------------------------------------------------------
    # Monitor wiring
    # ------------------------------------------------------------------
    def set_monitor_thread(self, thread: MonitorThread) -> None:
        self._thread = thread
        try:
            from PySide6.QtCore import Qt as _Qt

            thread.metrics_ready.connect(
                self.apply_metrics,
                _Qt.ConnectionType.UniqueConnection,
            )
            thread.error.connect(
                self._on_monitor_error,
                _Qt.ConnectionType.UniqueConnection,
            )
        except (RuntimeError, TypeError):
            thread.metrics_ready.connect(self.apply_metrics)
            thread.error.connect(self._on_monitor_error)
        self.btn_update.setEnabled(True)

    def _request_update(self) -> None:
        if self._thread is not None:
            # Refresco manual: forzar relectura de las fuentes con TTL
            # (auriculares, GPU, sensores) en el próximo ciclo.
            for _invalidate in (
                "invalidate_headset",
                "invalidate_gpu",
                "invalidate_sensors",
            ):
                try:
                    getattr(self._thread.collector, _invalidate)()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/dashboard_tab.py:_request_update fallo ignorado: %r", exc)
            self._thread.request_update()
        try:
            self.refresh_requested.emit()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/dashboard_tab.py:_request_update fallo ignorado: %r", exc)
        try:
            self.weather_refresh_requested.emit(True)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/dashboard_tab.py:_request_update fallo ignorado: %r", exc)

    def _on_pause_toggled(self, checked: bool) -> None:
        self._paused = bool(checked)
        try:
            self.btn_pause.setText("Reanudar" if self._paused else "Pausar")
            self.btn_pause.setProperty("paused", "true" if self._paused else "false")
            style = self.btn_pause.style()
            style.unpolish(self.btn_pause)
            style.polish(self.btn_pause)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/dashboard_tab.py:_on_pause_toggled fallo ignorado: %r", exc)
        try:
            from ui.icons import set_button_icon

            set_button_icon(
                self.btn_pause,
                "play" if self._paused else "pause",
                size_px=14,
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/dashboard_tab.py:_on_pause_toggled fallo ignorado: %r", exc)
        if self._paused:
            clock = getattr(self, "_last_clock", "") or ""
            suffix = f"datos de {clock}" if clock else "sin datos nuevos"
            self._set_last_update_text(f"Pausado · {suffix}")
            self._set_live_state("paused")
        else:
            self._set_last_update_text(self._last_update_text)
            self._set_live_state("live")

    def _set_last_update_text(self, text: str) -> None:
        try:
            self.last_update.setText(text)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/dashboard_tab.py:_set_last_update_text fallo ignorado: %r", exc)

    def _set_last_update_state(self, state: str) -> None:
        try:
            if self.last_update.property("state") != state:
                self.last_update.setProperty("state", state)
                style = self.last_update.style()
                style.unpolish(self.last_update)
                style.polish(self.last_update)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/dashboard_tab.py:_set_last_update_state fallo ignorado: %r", exc)
        # El dot refleja error (estado explícito), pausa o en vivo.
        if state == "error":
            self._set_live_state("error")
        elif getattr(self, "_paused", False):
            self._set_live_state("paused")
        else:
            self._set_live_state("live")

    def _set_live_state(self, state: str) -> None:
        """Pinta el indicador de frescura (live/paused/error). Nunca lanza."""
        try:
            dot = getattr(self, "live_dot", None)
            if dot is None:
                return
            texts = {
                "live": "Datos en vivo",
                "paused": "Actualización pausada",
                "error": "Error de actualización",
            }
            if dot.property("state") != state:
                dot.setProperty("state", state)
                style = dot.style()
                style.unpolish(dot)
                style.polish(dot)
            dot.setAccessibleDescription(texts.get(state, ""))
            dot.setToolTip(texts.get(state, ""))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/dashboard_tab.py:_set_live_state fallo ignorado: %r", exc)

    # ------------------------------------------------------------------
    # Procesos (panel compacto + Administrador)
    # ------------------------------------------------------------------
    def _on_process_filter_changed(self, text: str) -> None:
        try:
            self.process_proxy.set_search_text(text)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/dashboard_tab.py:_on_process_filter_changed fallo ignorado: %r", exc)
        self._update_process_actions()

    def _on_process_selection_changed(self, *_args: object) -> None:
        self._update_process_actions()

    def _on_process_busy_changed(self, _busy: bool) -> None:
        self._update_process_actions()

    def _process_blocked_reason(self, targets: list[dict]) -> str | None:
        if self._process_controller.busy:
            return "Espera a que termine la acción en curso."
        if not targets:
            return "Selecciona un proceso."
        for item in targets:
            reason = protected_reason(item.get("pid"))
            if reason is not None:
                return reason
        return None

    def _update_process_actions(self) -> None:
        try:
            targets = selected_processes(self.process_table)
            reason = self._process_blocked_reason(targets)
            self.btn_terminate.setEnabled(reason is None)
            if reason is None:
                self.btn_terminate.setToolTip("Pedir el cierre ordenado del proceso seleccionado")
            else:
                self.btn_terminate.setToolTip(reason)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/dashboard_tab.py:_update_process_actions fallo ignorado: %r", exc)

    def _on_terminate_process(self, *_args: object) -> None:
        targets = selected_processes(self.process_table)
        if not targets:
            return
        self._process_controller.request(targets, force=False)

    def _on_force_process(self, *_args: object) -> None:
        targets = selected_processes(self.process_table)
        if not targets:
            return
        self._process_controller.request(targets, force=True)

    def _on_process_context_menu(self, pos: QPoint) -> None:
        try:
            index = self.process_table.indexAt(pos)
            if not index.isValid():
                return
            selection = self.process_table.selectionModel()
            if selection is not None and not selection.isSelected(index):
                selection.select(
                    index,
                    QItemSelectionModel.SelectionFlag.ClearAndSelect
                    | QItemSelectionModel.SelectionFlag.Rows,
                )
                self.process_table.setCurrentIndex(index)
            targets = selected_processes(self.process_table)
            if not targets:
                return
            blocked = self._process_blocked_reason(targets)
            menu = QMenu(self)
            act_terminate = menu.addAction("Terminar proceso")
            act_terminate.triggered.connect(self._on_terminate_process)
            act_force = menu.addAction("Forzar cierre")
            act_force.triggered.connect(self._on_force_process)
            act_terminate.setEnabled(blocked is None)
            act_force.setEnabled(blocked is None)
            if blocked is not None:
                menu.setToolTipsVisible(True)
                act_terminate.setToolTip(blocked)
                act_force.setToolTip(blocked)
            menu.exec(self.process_table.viewport().mapToGlobal(pos))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/dashboard_tab.py:_on_process_context_menu fallo ignorado: %r", exc)

    def _request_process_refresh(self) -> None:
        try:
            if self._thread is not None:
                self._thread.request_update()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/dashboard_tab.py:_request_process_refresh fallo ignorado: %r", exc)

    def is_process_manager_open(self) -> bool:
        """True si el Administrador de procesos está visible."""
        try:
            dialog = self._process_dialog
            return dialog is not None and bool(dialog.isVisible())
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/dashboard_tab.py:is_process_manager_open fallo ignorado: %r", exc)
            return False

    def _open_process_manager(self) -> None:
        try:
            dialog = self._process_dialog
            if dialog is None:
                dialog = ProcessManagerDialog(self.window())
                dialog.refresh_requested.connect(self._request_process_refresh)
                dialog.visibility_changed.connect(
                    lambda visible: self.process_manager_changed.emit(bool(visible))
                )
                self._process_dialog = dialog
            if self._last_metrics is not None:
                dialog.set_metrics(self._last_metrics)
            dialog.show()
            dialog.raise_()
            dialog.activateWindow()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/dashboard_tab.py:_open_process_manager fallo ignorado: %r", exc)

    def _layout_kpi_cards(self, two_by_two: bool) -> None:
        """Coloca las 4 tarjetas KPI: 1×4 o 2×2 según el ancho."""
        try:
            grid = getattr(self, "_kpi_layout", None)
            gauges = (
                getattr(self, "cpu_gauge", None),
                getattr(self, "ram_gauge", None),
                getattr(self, "gpu_gauge", None),
                getattr(self, "disk_gauge", None),
            )
            if grid is None or any(g is None for g in gauges):
                return
            for index, gauge in enumerate(gauges):
                if two_by_two:
                    grid.addWidget(gauge, index // 2, index % 2)
                else:
                    grid.addWidget(gauge, 0, index)
            if two_by_two:
                grid.setColumnStretch(0, 1)
                grid.setColumnStretch(1, 1)
                grid.setColumnStretch(2, 0)
                grid.setColumnStretch(3, 0)
                grid.setRowStretch(0, 1)
                grid.setRowStretch(1, 1)
            else:
                # CPU es la tarjeta hero, RAM secundaria y GPU/disco
                # compactas para conservar la lectura rápida.
                for column, stretch in enumerate((5, 4, 3, 3)):
                    grid.setColumnStretch(column, stretch)
                grid.setRowStretch(0, 1)
                grid.setRowStretch(1, 0)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/dashboard_tab.py:_layout_kpi_cards fallo ignorado: %r", exc)

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)
        # Adaptación sin reparentar widgets fuera del árbol:
        # - <880 px: KPI en 2×2 (la línea de detalle elide, no corta).
        # - <980 px: el cuerpo se apila en vertical (izquierda sobre
        #   derecha); el scroll de la pestaña absorbe el alto.
        # - En ancho: KPI 1×4 y cuerpo horizontal 3/2.
        try:
            width = self.width()
            two_by_two = width < 880
            if two_by_two != getattr(self, "_kpi_two_col", False):
                self._kpi_two_col = two_by_two
                self._layout_kpi_cards(two_by_two)
            body = getattr(self, "_body_layout", None)
            if body is None:
                return
            from PySide6.QtWidgets import QBoxLayout

            stacked = width < 980
            if stacked != getattr(self, "_body_stacked", False):
                self._body_stacked = stacked
                body.setDirection(
                    QBoxLayout.Direction.TopToBottom
                    if stacked
                    else QBoxLayout.Direction.LeftToRight
                )
                if stacked:
                    body.setStretch(0, 1)
                    body.setStretch(1, 1)
                else:
                    body.setStretch(0, 3)
                    body.setStretch(1, 2)
            bottom = getattr(self, "_bottom_layout", None)
            if bottom is not None:
                context_stacked = width < 980
                bottom.setDirection(
                    QBoxLayout.Direction.TopToBottom
                    if context_stacked
                    else QBoxLayout.Direction.LeftToRight
                )
                if context_stacked:
                    bottom.setStretch(0, 1)
                    bottom.setStretch(1, 1)
                else:
                    bottom.setStretch(0, 3)
                    bottom.setStretch(1, 2)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/dashboard_tab.py:resizeEvent fallo ignorado: %r", exc)

    def _on_monitor_error(self, message: str) -> None:
        self._set_last_update_state("error")
        self._last_update_text = str(message)
        self._set_last_update_text(str(message))
        # El error puede ser largo: tooltip completo sin romper la
        # cabecera (con «Actualizar ahora» como reintento visible).
        try:
            self.last_update.setToolTip(str(message))
            self.last_update.setAccessibleDescription(str(message))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/dashboard_tab.py:_on_monitor_error fallo ignorado: %r", exc)

    # ------------------------------------------------------------------
    # Rendering
    # ------------------------------------------------------------------
    def refresh_drives(self, drives: list | None) -> None:
        """Sustituye las filas de unidades. Nunca lanza."""
        try:
            if self.drives_widget is not None:
                self.drives_widget.set_drives(drives or [])
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/dashboard_tab.py:refresh_drives fallo ignorado: %r", exc)

    def set_drives_error(self, message: str) -> None:
        """Muestra un estado informativo de unidades. Nunca lanza."""
        try:
            if self.drives_widget is not None:
                self.drives_widget.set_error(message)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/dashboard_tab.py:set_drives_error fallo ignorado: %r", exc)

    # ------------------------------------------------------------------
    # Meteorología (pasiva: solo pinta lo que el shell le entrega)
    # ------------------------------------------------------------------
    def set_weather_visible(self, visible: bool) -> None:
        """Muestra u oculta la tarjeta según las preferencias. Nunca lanza."""
        try:
            self.weather_widget.setVisible(bool(visible))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/dashboard_tab.py:set_weather_visible fallo ignorado: %r", exc)

    def set_weather_disabled(self) -> None:
        """Meteorología desactivada: tarjeta visible e informativa. Nunca lanza."""
        try:
            self.weather_widget.set_disabled()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/dashboard_tab.py:set_weather_disabled fallo ignorado: %r", exc)

    def set_weather_no_location(self) -> None:
        """Sin ubicación: estado informativo, sin consultas. Nunca lanza."""
        try:
            self.weather_widget.set_no_location()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/dashboard_tab.py:set_weather_no_location fallo ignorado: %r", exc)

    def set_weather_loading(self) -> None:
        """Consultando el pronóstico (conserva datos previos). Nunca lanza."""
        try:
            self.weather_widget.set_loading()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/dashboard_tab.py:set_weather_loading fallo ignorado: %r", exc)

    def set_weather_snapshot(
        self,
        snapshot: dict | None,
        from_cache: bool = False,
        next_update_min: int | None = None,
    ) -> None:
        """Pinta un snapshot válido (o error si es inválido). Nunca lanza."""
        try:
            self.weather_widget.set_snapshot(
                snapshot, from_cache=from_cache, next_update_min=next_update_min
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/dashboard_tab.py:<módulo> fallo ignorado: %r", exc)

    def set_weather_fields(
        self,
        show_precip: bool = True,
        show_humidity: bool = True,
        show_wind: bool = True,
    ) -> None:
        """Visibilidad de lluvia/humedad/viento (solo presenta). Nunca lanza."""
        try:
            self.weather_widget.set_field_visibility(show_precip, show_humidity, show_wind)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/dashboard_tab.py:<módulo> fallo ignorado: %r", exc)

    def set_weather_error(self, message: str) -> None:
        """Error de consulta (conserva últimos datos). Nunca lanza."""
        try:
            self.weather_widget.set_error(message)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/dashboard_tab.py:set_weather_error fallo ignorado: %r", exc)

    def apply_metrics(self, metrics: dict) -> None:
        if not isinstance(metrics, dict):
            return
        if getattr(self, "_paused", False):
            # Pausa de inspección: el monitor sigue, el pintado no.
            return

        timestamp = metrics.get("timestamp")
        clock = ""
        if isinstance(timestamp, (int, float)):
            clock = datetime.fromtimestamp(timestamp).strftime("%H:%M:%S")
            fresh_text = f"Última actualización: {clock} · en vivo"
        else:
            fresh_text = "Actualizado · en vivo"
        self._last_clock = clock
        self._last_update_text = fresh_text
        self._set_last_update_text(fresh_text)
        try:
            self.last_update.setToolTip("")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/dashboard_tab.py:apply_metrics fallo ignorado: %r", exc)
        self._set_last_update_state("")

        # CPU
        cpu_temp = metrics.get("cpu_temp")
        cpu_temp_text = f"{cpu_temp:.1f} °C" if cpu_temp is not None else "Temp. N/A"
        cores = metrics.get("cpu_cores") or 0
        self.cpu_gauge.set_metrics(
            metrics.get("cpu_percent"),
            cpu_temp_text,
            f"{cores} núcleos lógicos" if cores else "",
        )
        cores_bars = getattr(self, "cpu_cores_bars", None)
        if cores_bars is not None:
            per_core = metrics.get("cpu_per_core")
            try:
                cores_bars.set_values(per_core if isinstance(per_core, list) else [])
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/dashboard_tab.py:apply_metrics fallo ignorado: %r", exc)

        # RAM (con swap si la hay)
        ram_used = float(metrics.get("ram_used_gb") or 0.0)
        ram_total = float(metrics.get("ram_total_gb") or 0.0)
        ram_available = float(metrics.get("ram_available_gb") or 0.0)
        ram_subdetail = f"Disponible: {ram_available:.1f} GB" if ram_available else ""
        swap_total_raw = metrics.get("swap_total_gb")
        if swap_total_raw is not None:
            try:
                swap_total_f = float(swap_total_raw or 0.0)
                swap_used_f = float(metrics.get("swap_used_gb") or 0.0)
            except (TypeError, ValueError):
                swap_total_f = swap_used_f = 0.0
            if swap_total_f > 0.0:
                swap_text = f"Swap: {swap_used_f:.1f}/{swap_total_f:.1f} GB"
            else:
                swap_text = "Sin swap"
            ram_subdetail = f"{ram_subdetail} · {swap_text}" if ram_subdetail else swap_text
        self.ram_gauge.set_metrics(
            metrics.get("ram_percent"),
            f"{ram_used:.1f} / {ram_total:.1f} GB",
            ram_subdetail,
        )

        # GPU
        gpu = metrics.get("gpu")
        if not isinstance(gpu, dict):
            gpu = {}
        gpu_temp = gpu.get("temperature")
        gpu_used = gpu.get("memory_used")
        gpu_total = gpu.get("memory_total")
        if gpu_temp is not None:
            gpu_detail = f"{gpu_temp:.1f} °C"
        elif gpu.get("source") == "na":
            gpu_detail = "Sin GPU detectada"
        else:
            gpu_detail = "Temp. N/A"

        if gpu_used is not None and gpu_total is not None:
            gpu_memory = f"VRAM {gpu_used:.1f} / {gpu_total:.1f} GB"
        elif gpu_used is not None:
            gpu_memory = f"VRAM {gpu_used:.1f} GB"
        else:
            gpu_memory = ""
        self.gpu_gauge.set_metrics(gpu.get("utilization"), gpu_detail, gpu_memory)

        # Disco (raíz del sistema; «—» si no hay datos)
        disk = metrics.get("disk")
        if not isinstance(disk, dict):
            disk = {}
        disk_percent = disk.get("percent", metrics.get("disk_percent"))
        try:
            disk_used = disk.get("used_gb", metrics.get("disk_used_gb"))
            disk_total = disk.get("total_gb", metrics.get("disk_total_gb"))
            disk_free = disk.get("free_gb", metrics.get("disk_free_gb"))
            disk_path = disk.get("path", metrics.get("disk_path")) or ""
            used_f = float(disk_used) if disk_used is not None else None
            total_f = float(disk_total) if disk_total is not None else None
            free_f = float(disk_free) if disk_free is not None else None
        except (TypeError, ValueError):
            used_f = total_f = free_f = None
            disk_path = ""
        if used_f is not None and total_f is not None:
            disk_detail = f"{used_f:.1f} / {total_f:.1f} GB"
        elif total_f is not None:
            disk_detail = f"{total_f:.1f} GB total"
        elif disk_percent is None:
            disk_detail = "—"
        else:
            disk_detail = ""
        sub_parts: list[str] = []
        try:
            read_bps = disk.get("read_bps")
            write_bps = disk.get("write_bps")
        except Exception:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            read_bps = write_bps = None
        if read_bps is not None and write_bps is not None:
            try:
                from core.netstats import format_rate

                sub_parts.append(f"L {format_rate(read_bps)} · E {format_rate(write_bps)}")
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/dashboard_tab.py:apply_metrics fallo ignorado: %r", exc)
        elif free_f:
            # Sin tasas de E/S (snapshots antiguos): mantener el libre.
            sub_parts.append(f"Libre: {free_f:.1f} GB")
        if not sub_parts and disk_path:
            sub_parts.append(str(disk_path))
        disk_subdetail = " · ".join(sub_parts)
        try:
            self.disk_gauge.set_metrics(disk_percent, disk_detail, disk_subdetail)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/dashboard_tab.py:apply_metrics fallo ignorado: %r", exc)

        # Procesos (panel compacto + Administrador si está abierto)
        self._last_metrics = metrics
        processes = metrics.get("processes")
        if isinstance(processes, list):
            try:
                self.process_model.set_processes(processes)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/dashboard_tab.py:apply_metrics fallo ignorado: %r", exc)
            self._update_process_actions()
        dialog = self._process_dialog
        if dialog is not None and dialog.isVisible():
            try:
                dialog.set_metrics(metrics)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/dashboard_tab.py:apply_metrics fallo ignorado: %r", exc)

        # Docker
        docker = metrics.get("docker")
        self._update_docker(docker if isinstance(docker, dict) else {})

        # Red (Fase C): nunca excepción, sin datos -> placeholder.
        try:
            self._update_net(metrics.get("net"))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/dashboard_tab.py:apply_metrics fallo ignorado: %r", exc)

        # Auriculares: nunca excepción, sin datos -> apagado.
        try:
            self._update_headset(metrics.get("headset"))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/dashboard_tab.py:apply_metrics fallo ignorado: %r", exc)

    def _update_net(self, net: object) -> None:
        """Pinta ↓/↑ y alimenta el sparkline. Nunca lanza."""
        from core.netstats import format_rate

        def _paint_local(info: object) -> None:
            try:
                label = getattr(self, "net_local", None)
                if label is None:
                    return
                if not isinstance(info, dict):
                    label.setText("IP: —")
                    return
                interface = str(info.get("interface") or "").strip()
                ipv4 = str(info.get("ipv4") or "").strip()
                if interface and ipv4:
                    label.setText(f"{interface} · {ipv4}")
                elif ipv4:
                    label.setText(ipv4)
                elif interface:
                    label.setText(interface)
                else:
                    label.setText("IP: —")
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/dashboard_tab.py:_update_net fallo ignorado: %r", exc)

        if not isinstance(net, dict):
            self.net_down.setText("↓ —")
            self.net_up.setText("↑ —")
            try:
                self.net_peak.setText("Pico 60 s: —")
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/dashboard_tab.py:_update_net fallo ignorado: %r", exc)
            _paint_local(None)
            return
        try:
            down = float(net.get("down_bps") or 0.0)
        except (TypeError, ValueError):
            down = 0.0
        try:
            up = float(net.get("up_bps") or 0.0)
        except (TypeError, ValueError):
            up = 0.0
        self.net_down.setText(f"↓ {format_rate(down)}")
        self.net_up.setText(f"↑ {format_rate(up)}")
        _paint_local(net)
        try:
            self.net_chart.push_pair(down, up)
        except RuntimeError:
            pass
        try:
            peak = float(self.net_chart.peak())
            self.net_peak.setText(f"Pico 60 s: {format_rate(peak)}")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/dashboard_tab.py:_update_net fallo ignorado: %r", exc)

    def set_latency(self, ms: float | None, enabled: bool) -> None:
        """Pinta la latencia TCP (solo si el opt-in está activo). Nunca lanza."""
        try:
            if not enabled:
                self.net_latency.setText("Latencia: desactivada (opcional en Ajustes)")
                return
            if ms is None:
                self.net_latency.setText("Latencia: sin respuesta")
                return
            try:
                self.net_latency.setText(f"Latencia: {float(ms):.0f} ms")
            except (TypeError, ValueError):
                self.net_latency.setText("Latencia: sin respuesta")
        except RuntimeError:
            pass

    def _update_headset(self, headset: object) -> None:
        """Pinta la batería Arctis Nova 5 (color por nivel). Nunca lanza."""
        try:
            bar = getattr(self, "headset_bar", None)
            status = getattr(self, "headset_status", None)
            title = getattr(self, "headset_title", None)
            source = getattr(self, "headset_source", None)
            percent_label = getattr(self, "headset_percent", None)
            badge = getattr(self, "headset_charge_badge", None)
            if bar is None or status is None:
                return

            def _paint_off(extra: str = "") -> None:
                try:
                    bar.setValue(0)
                    self._set_headset_level(bar, "ok")
                    if percent_label is not None:
                        percent_label.setText("—")
                    self._set_headset_badge(badge, None)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/dashboard_tab.py:_paint_off fallo ignorado: %r", exc)
                try:
                    status.setText(
                        f"Apagados o desconectados{self._headset_last_known_text()}"
                        if not extra
                        else f"Apagados o desconectados. {extra}"
                    )
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/dashboard_tab.py:_paint_off fallo ignorado: %r", exc)
                self._set_headset_source(source, headset)
                # Desconectado/apagado: NO se rearma el aviso (evita el
                # doble aviso al reconectar con una lectura residual) y
                # se descarta cualquier confirmación a medias.
                try:
                    self._headset_low_pending = 0
                    self._headset_low_last_read_at = None
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/dashboard_tab.py:_paint_off fallo ignorado: %r", exc)

            if not isinstance(headset, dict):
                _paint_off()
                return
            device = str(headset.get("device") or "Arctis Nova 5")
            try:
                if title is not None:
                    title.setText(device)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/dashboard_tab.py:_update_headset fallo ignorado: %r", exc)
            available = bool(headset.get("available"))
            percent_raw = headset.get("percent")
            try:
                percent = int(round(float(percent_raw))) if percent_raw is not None else None
                if percent is not None:
                    percent = max(0, min(100, percent))
            except (TypeError, ValueError):
                percent = None
            if not available or percent is None:
                if available:
                    # Encendidos pero sin % (rara vez): no es apagado ni
                    # lectura baja válida; se descarta confirmación.
                    try:
                        bar.setValue(0)
                        self._set_headset_level(bar, "ok")
                        if percent_label is not None:
                            percent_label.setText("—")
                        self._set_headset_badge(badge, None)
                        status.setText("Encendidos")
                    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                        logger.debug("ui/dashboard_tab.py:_update_headset fallo ignorado: %r", exc)
                    try:
                        self._headset_low_pending = 0
                        self._headset_low_last_read_at = None
                    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                        logger.debug("ui/dashboard_tab.py:_update_headset fallo ignorado: %r", exc)
                    self._set_headset_source(source, headset)
                    return
                needs_tool = bool(headset.get("needs_tool"))
                hint = headset.get("hint")
                if needs_tool and isinstance(hint, str) and hint.strip():
                    _paint_off(extra=hint.strip())
                elif needs_tool:
                    _paint_off(extra="Falta HeadsetControl.")
                else:
                    _paint_off()
                return
            # Lectura válida: color por nivel + texto de estado.
            level = (
                "low"
                if percent < _HEADSET_LOW_PCT
                else "warn"
                if percent < _HEADSET_WARN_PCT
                else "ok"
            )
            try:
                bar.setValue(percent)
                self._set_headset_level(bar, level)
                if percent_label is not None:
                    percent_label.setText(f"{percent}%")
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/dashboard_tab.py:_update_headset fallo ignorado: %r", exc)
            charging = headset.get("charging")
            # Pill de carga: ⚡ Cargando, o ✓ Completado si ya está al 100%.
            # El % no se repite en el texto de estado (etiqueta grande).
            if charging is True and percent >= 100:
                self._set_headset_badge(badge, "completado", "✓ Completado")
                text = ""
            elif charging is True:
                self._set_headset_badge(badge, "charging", "⚡ Cargando")
                text = ""
            else:
                self._set_headset_badge(badge, None)
                if headset.get("source") == "kernel":
                    text = "Encendidos"
                else:
                    text = "En uso"
            try:
                status.setText(text)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/dashboard_tab.py:_update_headset fallo ignorado: %r", exc)
            try:
                import time as _time

                self._headset_last_known = {
                    "percent": percent,
                    "charging": charging is True,
                    "at": _time.time(),
                }
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/dashboard_tab.py:_update_headset fallo ignorado: %r", exc)
            self._set_headset_source(source, headset)
            self._maybe_notify_headset_low(
                percent,
                charging,
                connected=bool(headset.get("connected", available)),
                read_at=headset.get("read_at"),
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/dashboard_tab.py:_update_headset fallo ignorado: %r", exc)

    def _headset_last_known_text(self) -> str:
        """« · último: 1% (cargando) hace 4 min» o «» si no hay memoria."""
        try:
            known = self._headset_last_known
            if not isinstance(known, dict):
                return ""
            percent = known.get("percent")
            if percent is None:
                return ""
            import time as _time

            detail = f"{int(percent)}%"
            if known.get("charging") is True:
                detail += " (cargando)"
            age = _format_age(_time.time() - float(known.get("at") or 0.0))
            return f" · último: {detail} {age}" if age else f" · último: {detail}"
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/dashboard_tab.py:_headset_last_known_text fallo ignorado: %r", exc)
            return ""

    @staticmethod
    def _set_headset_level(bar, level: str) -> None:
        """Aplica el color de la barra (propiedad dinámica + repolish)."""
        try:
            if bar.property("level") != level:
                bar.setProperty("level", level)
                bar.style().unpolish(bar)
                bar.style().polish(bar)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/dashboard_tab.py:_set_headset_level fallo ignorado: %r", exc)

    @staticmethod
    def _set_headset_badge(badge, state: str | None, text: str = "") -> None:
        """Muestra/oculta la pill de carga (propiedad dinámica + repolish).

        ``state=None`` oculta la pill; si no, ``charging``/`completado`
        con el texto dado. Nunca lanza.
        """
        try:
            if badge is None:
                return
            if state is None:
                badge.setVisible(False)
                return
            if text:
                badge.setText(text)
            if badge.property("state") != state:
                badge.setProperty("state", state)
                badge.style().unpolish(badge)
                badge.style().polish(badge)
            badge.setVisible(True)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/dashboard_tab.py:_set_headset_badge fallo ignorado: %r", exc)

    @staticmethod
    def _set_headset_source(source_label, headset: object, extra: str = "") -> None:
        """Línea secundaria: fuente de la lectura y frescura. Nunca lanza."""
        try:
            if source_label is None:
                return
            if extra:
                source_label.setText(extra)
                return
            if not isinstance(headset, dict):
                source_label.setText("")
                return
            origin = headset.get("source")
            origin_text = (
                "vía HeadsetControl"
                if origin == "headsetcontrol"
                else "vía kernel"
                if origin == "kernel"
                else ""
            )
            age_text = ""
            try:
                import time as _time

                read_at = headset.get("read_at")
                if read_at is not None:
                    age_text = _format_age(_time.time() - float(read_at))
            except (TypeError, ValueError):
                age_text = ""
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/dashboard_tab.py:_set_headset_source fallo ignorado: %r", exc)
                age_text = ""
            if origin_text and age_text:
                source_label.setText(f"{origin_text} · {age_text}")
            elif origin_text:
                source_label.setText(origin_text)
            elif age_text:
                # Sin fuente (apagado): la edad es la última comprobación.
                source_label.setText(f"comprobado {age_text}")
            else:
                source_label.setText("")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/dashboard_tab.py:_set_headset_source fallo ignorado: %r", exc)

    def _maybe_notify_headset_low(
        self,
        percent: int,
        charging: object,
        connected: bool = True,
        read_at: object = None,
    ) -> None:
        """Aviso de batería baja: confirmado, conectado y por flanco.

        Solo avisa con 2 lecturas *frescas* consecutivas (``read_at``
        distinto; la caché de 30 s repinta la misma muestra) por debajo
        del umbral, estando conectado y sin cargar. Desconectar no
        rearma: el rearme exige recuperación real (cargando o ≥30%).
        Nunca lanza.
        """
        try:
            if charging is True or percent >= _HEADSET_REARM_PCT:
                self._headset_low_notified = False
                self._headset_low_pending = 0
                self._headset_low_last_read_at = None
                return
            if not connected or percent >= _HEADSET_LOW_PCT:
                # Desconectado (nunca avisar) o zona de histéresis
                # 20-29%: ni aviso ni rearme; confirmación a cero.
                self._headset_low_pending = 0
                self._headset_low_last_read_at = None
                return
            if self._headset_low_notified:
                return
            try:
                from core.notifications import headset_low_notifications_enabled

                if not headset_low_notifications_enabled():
                    self._headset_low_pending = 0
                    self._headset_low_last_read_at = None
                    return
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/dashboard_tab.py:<módulo> fallo ignorado: %r", exc)
            fresh_read_at: float | None = None
            try:
                if read_at is not None:
                    fresh_read_at = float(read_at)  # type: ignore[arg-type]
            except (TypeError, ValueError):
                fresh_read_at = None
            if (
                fresh_read_at is not None
                and self._headset_low_last_read_at is not None
                and fresh_read_at == self._headset_low_last_read_at
            ):
                return  # misma muestra cacheada: no contar dos veces
            if fresh_read_at is not None:
                self._headset_low_last_read_at = fresh_read_at
            self._headset_low_pending += 1
            if self._headset_low_pending < _HEADSET_LOW_CONFIRM_READS:
                return
            self._headset_low_notified = True
            self._headset_low_pending = 0
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/dashboard_tab.py:<módulo> fallo ignorado: %r", exc)
            return
        try:
            from core.notifications import send

            send(
                "Auriculares · batería baja",
                f"Tus Arctis Nova 5 están al {percent}%. Ponlos a cargar.",
                urgency="normal",
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/dashboard_tab.py:<módulo> fallo ignorado: %r", exc)

    def _update_docker(self, docker: dict) -> None:
        available = bool(docker.get("available"))
        containers = docker.get("containers")
        projects = docker.get("projects")
        running = docker.get("running", 0)
        if not isinstance(containers, list):
            containers = []
        if not isinstance(projects, list):
            projects = []

        if not available:
            self._docker_names = set()
            self.docker_summary.setText("Docker no disponible")
            # El texto ya lo dice la etiqueta de vacío: no duplicar.
            try:
                self.docker_summary.setVisible(False)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/dashboard_tab.py:_update_docker fallo ignorado: %r", exc)
            self.docker_table.setVisible(False)
            self.docker_empty.setVisible(True)
            self.docker_empty.setText(docker.get("error") or "Docker no disponible.")
            return

        try:
            self._docker_names = {
                str(c.get("name") or "")
                for c in containers
                if isinstance(c, dict) and str(c.get("name") or "")
            }
            self._docker_last = dict(docker)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/dashboard_tab.py:_update_docker fallo ignorado: %r", exc)

        try:
            self.docker_summary.setVisible(True)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/dashboard_tab.py:_update_docker fallo ignorado: %r", exc)
        self.docker_summary.setText(
            f"Proyectos: {len(projects)}    ·    "
            f"Contenedores: {len(containers)}    ·    "
            f"En ejecución: {running}"
        )

        if not containers:
            self.docker_table.setVisible(False)
            self.docker_empty.setVisible(True)
            self.docker_empty.setText("Sin contenedores")
            return

        self.docker_empty.setVisible(False)
        self.docker_table.setVisible(True)
        # Alto según filas (cabecera ~36 + 40/fila, tope 220 con scroll
        # interno): con 1 contenedor no queda un panel vacío de 220 px.
        try:
            self.docker_table.setMaximumHeight(max(88, min(220, 36 + 40 * len(containers))))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/dashboard_tab.py:_update_docker fallo ignorado: %r", exc)
        self.docker_table.setRowCount(len(containers))

        for row, container in enumerate(containers):
            project = container.get("project") or "(sin proyecto)"
            name = container.get("name") or ""
            state = container.get("state") or ""
            status = container.get("status") or state

            project_item = self._item(project, tooltip=project)
            name_item = self._item(name, tooltip=f"{name}\n{container.get('image', '')}")
            # Estado localizado (el crudo de Docker va en el tooltip):
            # «Up 3 hours» en inglés rompía el resto de la UI en español.
            _state_labels = {
                "running": "En marcha",
                "paused": "Pausado",
                "restarting": "Reiniciando",
                "exited": "Detenido",
                "created": "Creado",
                "dead": "Error",
                "removing": "Eliminando",
            }
            status_label = _state_labels.get(str(state or ""), status)
            status_item = self._item(
                f"● {status_label}",
                tooltip=(f"Estado Docker: {status}" if status else None),
            )

            if state == "running":
                status_item.setForeground(QBrush(QColor(SUCCESS)))
            elif state in {"paused", "restarting"}:
                status_item.setForeground(QBrush(QColor(WARNING)))
            else:
                status_item.setForeground(QBrush(QColor(TEXT_MUTED)))

            self.docker_table.setItem(row, 0, project_item)
            self.docker_table.setItem(row, 1, name_item)
            self.docker_table.setItem(row, 2, status_item)
            # Reutilizar el cell-widget de la fila si ya existe:
            # recrear botones/menús en cada refresco dejaba fantasmas.
            existing = None
            try:
                existing = self.docker_table.cellWidget(row, 3)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/dashboard_tab.py:_update_docker fallo ignorado: %r", exc)
                existing = None
            try:
                if existing is not None:
                    self._make_docker_actions(name, state, existing=existing)
                else:
                    self.docker_table.setCellWidget(row, 3, self._make_docker_actions(name, state))
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/dashboard_tab.py:_update_docker fallo ignorado: %r", exc)

    # ------------------------------------------------------------------
    # Control Docker (Fase D): botones por fila + worker + confirmación.
    # ------------------------------------------------------------------
    def _make_docker_actions(
        self, name: str, state: str, existing: QWidget | None = None
    ) -> QWidget:
        """Acción principal etiquetada + menú «Más». Nunca lanza.

        Antes: cuatro botones de solo icono dependientes del tooltip.
        Ahora la acción válida según el estado va como botón con texto
        («Parar» si corre, «Iniciar» si no) y el resto vive en un menú
        con las mismas entradas y habilitaciones de antes.

        Con ``existing`` se actualiza el cell-widget ya creado (nombre,
        etiqueta, icono y habilitaciones) en vez de recrearlo en cada
        refresco de 1,5 s: recrearlos dejaba widgets fantasma sobre
        otras celdas. Las conexiones se hacen una sola vez y leen el
        nombre/tipo actuales desde el propio widget.
        """
        from ui.icons import player_icon, set_button_icon

        is_running = str(state or "") == "running"
        busy = str(name or "") in self._docker_running
        primary_kind = "stop" if is_running else "start"
        primary_icon = "docker_stop" if is_running else "play"
        primary_label = "Parar" if is_running else "Iniciar"
        specs = (
            ("start", "play", "Iniciar", is_running),
            ("stop", "docker_stop", "Parar", (not is_running)),
            ("restart", "docker_restart", "Reiniciar", (not is_running)),
            ("logs", "docker_logs", "Logs", False),
        )
        disabled_by_kind = {kind: disabled for kind, _, _, disabled in specs}

        if existing is not None:
            try:
                existing._docker_name = str(name)  # type: ignore[attr-defined]
                existing._primary_kind = primary_kind  # type: ignore[attr-defined]
                primary = existing._primary  # type: ignore[attr-defined]
                menu_button = existing._menu_button  # type: ignore[attr-defined]
                primary.setText(primary_label)
                primary.setToolTip(f"{primary_label} \u00ab{name}\u00bb")
                primary.setAccessibleName(f"{primary_label} \u00ab{name}\u00bb")
                try:
                    primary.setIcon(QIcon())
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/dashboard_tab.py:<módulo> fallo ignorado: %r", exc)
                try:
                    set_button_icon(primary, primary_icon, size_px=14)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/dashboard_tab.py:<módulo> fallo ignorado: %r", exc)
                primary.setEnabled(not busy)
                menu_button.setToolTip(f"Más acciones para \u00ab{name}\u00bb")
                menu_button.setAccessibleName(f"Más acciones para \u00ab{name}\u00bb")
                menu_button.setEnabled(not busy)
                for kind, action in existing._menu_actions.items():  # type: ignore[attr-defined]
                    label = next(lbl for k, _, lbl, _ in specs if k == kind)
                    action.setToolTip(f"{label} \u00ab{name}\u00bb")
                    action.setEnabled(not disabled_by_kind.get(kind, False) and not busy)
                return existing
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/dashboard_tab.py:<módulo> fallo ignorado: %r", exc)

        wrap = QWidget()
        wrap._docker_name = str(name)  # type: ignore[attr-defined]
        wrap._primary_kind = primary_kind  # type: ignore[attr-defined]
        row = QHBoxLayout(wrap)
        row.setContentsMargins(4, 3, 4, 3)
        row.setSpacing(6)
        try:
            row.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/dashboard_tab.py:<módulo> fallo ignorado: %r", exc)

        primary = QPushButton(primary_label)
        primary.setObjectName("dockerActionButton")
        primary.setFixedHeight(34)
        primary.setToolTip(f"{primary_label} \u00ab{name}\u00bb")
        primary.setAccessibleName(f"{primary_label} \u00ab{name}\u00bb")
        try:
            set_button_icon(primary, primary_icon, size_px=14)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/dashboard_tab.py:<módulo> fallo ignorado: %r", exc)
        primary.setEnabled(not busy)
        try:
            primary.clicked.connect(
                lambda _=False, w=wrap: self._on_docker_action(
                    getattr(w, "_primary_kind", "start"),
                    getattr(w, "_docker_name", ""),
                )
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/dashboard_tab.py:<módulo> fallo ignorado: %r", exc)
        wrap._primary = primary  # type: ignore[attr-defined]
        row.addWidget(primary)

        menu_button = QPushButton("Más \u25be")
        menu_button.setObjectName("dockerActionButton")
        menu_button.setFixedHeight(34)
        menu_button.setToolTip(f"Más acciones para \u00ab{name}\u00bb")
        menu_button.setAccessibleName(f"Más acciones para \u00ab{name}\u00bb")
        menu_button.setEnabled(not busy)
        wrap._menu_button = menu_button  # type: ignore[attr-defined]
        menu_actions: dict[str, QAction] = {}
        try:
            menu = QMenu(menu_button)
            for kind, icon, fallback, disabled in specs:
                action = QAction(fallback, menu)
                action.setToolTip(f"{fallback} \u00ab{name}\u00bb")
                try:
                    icon_obj = player_icon(icon, size_px=14)
                    if icon_obj is not None:
                        action.setIcon(icon_obj)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/dashboard_tab.py:<módulo> fallo ignorado: %r", exc)
                action.setEnabled(not disabled and not busy)
                try:
                    action.triggered.connect(
                        lambda _checked=False, k=kind, w=wrap: self._on_docker_action(
                            k, getattr(w, "_docker_name", "")
                        )
                    )
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/dashboard_tab.py:<módulo> fallo ignorado: %r", exc)
                menu.addAction(action)
                menu_actions[kind] = action
            menu_button.setMenu(menu)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/dashboard_tab.py:<módulo> fallo ignorado: %r", exc)
        wrap._menu_actions = menu_actions  # type: ignore[attr-defined]
        row.addWidget(menu_button)
        row.addStretch(1)
        return wrap

    def _confirm_docker(self, kind: str, name: str) -> bool:
        """Confirmación obligatoria para parar/reiniciar. Nunca lanza."""
        try:
            verb = "Parar" if kind == "stop" else "Reiniciar"
            answer = QMessageBox.question(
                self,
                "Docker",
                f"¿{verb} el contenedor «{name}»?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            return answer == QMessageBox.StandardButton.Yes
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/dashboard_tab.py:_confirm_docker fallo ignorado: %r", exc)
            return False

    def _on_docker_action(self, kind: str, name: str) -> None:
        """Lanza la acción en 2º plano con botones deshabilitados."""
        try:
            name = str(name or "")
            if not name or name in self._docker_running:
                return
            if kind in ("stop", "restart") and not self._confirm_docker(kind, name):
                return
            if kind == "logs":
                self._open_docker_logs(name)
                return
            from ui.docker_worker import DockerActionWorker

            self._docker_running.add(name)
            try:
                # Repintar la tabla cacheada para deshabilitar los botones.
                try:
                    self._update_docker(dict(self._docker_last))
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/dashboard_tab.py:_on_docker_action fallo ignorado: %r", exc)
                worker = DockerActionWorker(kind, name, known=set(self._docker_names), parent=self)
                worker.action_finished.connect(self._on_docker_action_finished)
                worker.finished.connect(worker.deleteLater)
                worker.start()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/dashboard_tab.py:_on_docker_action fallo ignorado: %r", exc)
                # Sin esta limpieza el contenedor quedaba con los
                # botones deshabilitados para siempre (el worker nunca
                # llegaba a emitir action_finished).
                self._docker_running.discard(name)
                try:
                    self._update_docker(dict(self._docker_last))
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/dashboard_tab.py:_on_docker_action fallo ignorado: %r", exc)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/dashboard_tab.py:_on_docker_action fallo ignorado: %r", exc)

    def _on_docker_action_finished(self, payload: dict) -> None:
        try:
            data = dict(payload or {})
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/dashboard_tab.py:_on_docker_action_finished fallo ignorado: %r", exc)
            data = {}
        name = str(data.get("name") or "")
        try:
            self._docker_running.discard(name)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/dashboard_tab.py:_on_docker_action_finished fallo ignorado: %r", exc)
        try:
            self._update_docker(dict(self._docker_last))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/dashboard_tab.py:_on_docker_action_finished fallo ignorado: %r", exc)
        if not bool(data.get("ok")):
            try:
                QMessageBox.warning(self, "Docker", str(data.get("message") or "Error."))
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug(
                    "ui/dashboard_tab.py:_on_docker_action_finished fallo ignorado: %r", exc
                )
            return
        # Refresco inmediato: invalida la caché de 5 s y pide ciclo nuevo.
        try:
            thread = self._thread
            if thread is not None:
                thread.collector.invalidate_docker()
                thread.request_update()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/dashboard_tab.py:_on_docker_action_finished fallo ignorado: %r", exc)

    def _open_docker_logs(self, name: str) -> None:
        """Abre el diálogo de logs (solo lectura). Nunca lanza."""
        try:
            from ui.docker_logs_dialog import DockerLogsDialog

            dialog = DockerLogsDialog(name, parent=self)
            dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            dialog.set_known(set(self._docker_names))
            dialog.refresh_logs()
            dialog.exec()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/dashboard_tab.py:_open_docker_logs fallo ignorado: %r", exc)

    # ------------------------------------------------------------------
    # Item helpers
    # ------------------------------------------------------------------
    @staticmethod
    def _item(
        text: str,
        alignment: Qt.AlignmentFlag = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
        color: str | None = None,
        tooltip: str | None = None,
    ) -> QTableWidgetItem:
        item = QTableWidgetItem(str(text))
        item.setTextAlignment(alignment)
        if color:
            item.setForeground(QBrush(QColor(color)))
        if tooltip:
            item.setToolTip(tooltip)
        return item
