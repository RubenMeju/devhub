"""Dashboard tab: hardware gauges, top processes and Docker containers."""

from __future__ import annotations

from datetime import datetime
from typing import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.monitor import MonitorThread
from ui.drives_widget import DrivesWidget
from ui.theme import DANGER, SUCCESS, TEXT_FAINT, TEXT_MUTED
from ui.weather_widget import WeatherWidget
from ui.widgets import CircularGauge

_PLACEHOLDER = "-"


class DashboardTab(QWidget):
    """Live view of CPU/RAM/GPU usage, heaviest processes and Docker."""

    # Se emite al pulsar «Actualizar ahora»: el shell refresca las
    # unidades sin acoplar este tab a DrivesCache ni al worker.
    refresh_requested = Signal()
    # Se emite al pedir la meteo (reintento o «Actualizar ahora») con el
    # flag ``force``: el shell (propietario de WeatherCache) decide.
    weather_refresh_requested = Signal(bool)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._thread: MonitorThread | None = None
        self.drives_widget: DrivesWidget | None = None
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

        self.last_update = QLabel("Esperando datos...")
        self.last_update.setObjectName("muted")
        header.addWidget(self.last_update)

        self.btn_update = QPushButton("Actualizar ahora")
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

        body = QHBoxLayout(content)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(14)

        left = QVBoxLayout()
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(14)
        right = QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(14)
        body.addLayout(left, 1)
        body.addLayout(right, 1)

        # ---- Gauges (columna izquierda, agrupados en horizontal) -----
        gauge_row = QHBoxLayout()
        gauge_row.setSpacing(14)
        self.cpu_gauge = CircularGauge("CPU", QColor(59, 157, 255))
        self.ram_gauge = CircularGauge("RAM", QColor(52, 199, 89))
        self.gpu_gauge = CircularGauge("GPU", QColor(176, 108, 240))
        for gauge in (self.cpu_gauge, self.ram_gauge, self.gpu_gauge):
            gauge_row.addWidget(gauge, 1)
        left.addLayout(gauge_row)

        # ---- Meteorología (tarjeta pasiva; la red la posee el shell) --
        self.weather_widget = WeatherWidget()
        try:
            self.weather_widget.retry_requested.connect(
                lambda: self.weather_refresh_requested.emit(True)
            )
        except (RuntimeError, TypeError):
            pass
        right.addWidget(self.weather_widget)

        # ---- Almacenamiento por unidades -----------------------------
        self.drives_widget = DrivesWidget()
        right.addWidget(self.drives_widget)

        # ---- Top processes (columna izquierda, apilados) ------------
        processes_group = QGroupBox("Top 3 procesos consumidores")
        processes_layout = QVBoxLayout(processes_group)
        processes_layout.setContentsMargins(14, 16, 14, 14)
        processes_layout.setSpacing(14)

        self.cpu_table = self._make_process_table(["Proceso", "PID", "CPU %"])
        self.ram_table = self._make_process_table(["Proceso", "PID", "RAM GB"])
        self.gpu_table = self._make_process_table(["Proceso", "PID", "GPU GB"])

        processes_layout.addWidget(self._make_section("CPU", self.cpu_table))
        processes_layout.addWidget(self._make_section("RAM", self.ram_table))
        processes_layout.addWidget(self._make_section("GPU", self.gpu_table))
        left.addWidget(processes_group)
        left.addStretch(1)

        # ---- Docker ------------------------------------------------
        docker_group = QGroupBox("Docker")
        docker_layout = QVBoxLayout(docker_group)
        docker_layout.setContentsMargins(14, 16, 14, 14)
        docker_layout.setSpacing(8)

        self.docker_summary = QLabel("Consultando Docker...")
        self.docker_summary.setObjectName("muted")
        docker_layout.addWidget(self.docker_summary)

        self.docker_empty = QLabel("Consultando Docker...")
        self.docker_empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.docker_empty.setStyleSheet(
            f"color: {TEXT_FAINT}; font-size: 14px; padding: 30px;"
        )
        docker_layout.addWidget(self.docker_empty)

        self.docker_table = self._make_docker_table()
        self.docker_table.setVisible(False)
        docker_layout.addWidget(self.docker_table)

        right.addWidget(docker_group)
        right.addStretch(1)

    def _make_section(self, title: str, table: QTableWidget) -> QWidget:
        section = QWidget()
        layout = QVBoxLayout(section)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        label = QLabel(title)
        label.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px; font-weight: 700;")
        layout.addWidget(label)
        layout.addWidget(table)
        return section

    def _make_process_table(self, headers: list[str]) -> QTableWidget:
        table = QTableWidget()
        table.setColumnCount(3)
        table.setHorizontalHeaderLabels(headers)
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        # Fase 2 (accesibilidad): foco por teclado sin selección.
        table.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        table.setAccessibleName("Top 3 de procesos")
        table.setShowGrid(False)
        table.setAlternatingRowColors(True)
        table.setRowCount(3)
        table.setMinimumHeight(142)

        header = table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        table.setColumnWidth(1, 68)
        table.setColumnWidth(2, 82)

        for row in range(3):
            for column in range(3):
                table.setItem(row, column, self._placeholder_item())
        return table

    def _make_docker_table(self) -> QTableWidget:
        table = QTableWidget()
        table.setColumnCount(3)
        table.setHorizontalHeaderLabels(["Proyecto", "Contenedor", "Estado"])
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        # Fase 2 (accesibilidad): foco por teclado sin selección.
        table.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        table.setAccessibleName("Contenedores Docker")
        table.setShowGrid(False)
        table.setAlternatingRowColors(True)
        table.setMinimumHeight(156)

        header = table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        table.setColumnWidth(0, 190)
        table.setColumnWidth(2, 220)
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
            self._thread.request_update()
        try:
            self.refresh_requested.emit()
        except Exception:
            pass
        try:
            self.weather_refresh_requested.emit(True)
        except Exception:
            pass

    def _on_monitor_error(self, message: str) -> None:
        self.last_update.setText(message)
        self.last_update.setStyleSheet(f"color: {DANGER}; font-size: 12px;")

    # ------------------------------------------------------------------
    # Rendering
    # ------------------------------------------------------------------
    def refresh_drives(self, drives: list | None) -> None:
        """Sustituye las filas de unidades. Nunca lanza."""
        try:
            if self.drives_widget is not None:
                self.drives_widget.set_drives(drives or [])
        except Exception:
            pass

    def set_drives_error(self, message: str) -> None:
        """Muestra un estado informativo de unidades. Nunca lanza."""
        try:
            if self.drives_widget is not None:
                self.drives_widget.set_error(message)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Meteorología (pasiva: solo pinta lo que el shell le entrega)
    # ------------------------------------------------------------------
    def set_weather_visible(self, visible: bool) -> None:
        """Muestra u oculta la tarjeta según las preferencias. Nunca lanza."""
        try:
            self.weather_widget.setVisible(bool(visible))
        except Exception:
            pass

    def set_weather_disabled(self) -> None:
        """Meteorología desactivada: tarjeta visible e informativa. Nunca lanza."""
        try:
            self.weather_widget.set_disabled()
        except Exception:
            pass

    def set_weather_no_location(self) -> None:
        """Sin ubicación: estado informativo, sin consultas. Nunca lanza."""
        try:
            self.weather_widget.set_no_location()
        except Exception:
            pass

    def set_weather_loading(self) -> None:
        """Consultando el pronóstico (conserva datos previos). Nunca lanza."""
        try:
            self.weather_widget.set_loading()
        except Exception:
            pass

    def set_weather_snapshot(
        self, snapshot: dict | None, from_cache: bool = False,
        next_update_min: int | None = None,
    ) -> None:
        """Pinta un snapshot válido (o error si es inválido). Nunca lanza."""
        try:
            self.weather_widget.set_snapshot(
                snapshot, from_cache=from_cache, next_update_min=next_update_min
            )
        except Exception:
            pass

    def set_weather_fields(
        self,
        show_precip: bool = True,
        show_humidity: bool = True,
        show_wind: bool = True,
    ) -> None:
        """Visibilidad de lluvia/humedad/viento (solo presenta). Nunca lanza."""
        try:
            self.weather_widget.set_field_visibility(
                show_precip, show_humidity, show_wind
            )
        except Exception:
            pass

    def set_weather_error(self, message: str) -> None:
        """Error de consulta (conserva últimos datos). Nunca lanza."""
        try:
            self.weather_widget.set_error(message)
        except Exception:
            pass

    def apply_metrics(self, metrics: dict) -> None:
        if not isinstance(metrics, dict):
            return

        timestamp = metrics.get("timestamp")
        if isinstance(timestamp, (int, float)):
            clock = datetime.fromtimestamp(timestamp).strftime("%H:%M:%S")
            self.last_update.setText(f"Última actualización: {clock}")
        else:
            self.last_update.setText("Actualizado")
        self.last_update.setStyleSheet("")

        # CPU
        cpu_temp = metrics.get("cpu_temp")
        cpu_temp_text = f"{cpu_temp:.1f} °C" if cpu_temp is not None else "Temp. N/A"
        cores = metrics.get("cpu_cores") or 0
        self.cpu_gauge.set_metrics(
            metrics.get("cpu_percent"),
            cpu_temp_text,
            f"{cores} núcleos lógicos" if cores else "",
        )

        # RAM
        ram_used = float(metrics.get("ram_used_gb") or 0.0)
        ram_total = float(metrics.get("ram_total_gb") or 0.0)
        ram_available = float(metrics.get("ram_available_gb") or 0.0)
        self.ram_gauge.set_metrics(
            metrics.get("ram_percent"),
            f"{ram_used:.1f} / {ram_total:.1f} GB",
            f"Disponible: {ram_available:.1f} GB" if ram_available else "",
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

        # Processes
        self._fill_process_table(
            self.cpu_table, metrics.get("top_cpu") or [], lambda value: f"{value:.1f} %"
        )
        self._fill_process_table(
            self.ram_table, metrics.get("top_ram") or [], lambda value: f"{value:.2f} GB"
        )
        self._fill_process_table(
            self.gpu_table, metrics.get("top_gpu") or [], lambda value: f"{value:.2f} GB"
        )

        # Docker
        docker = metrics.get("docker")
        self._update_docker(docker if isinstance(docker, dict) else {})

    def _fill_process_table(
        self,
        table: QTableWidget,
        rows: list[tuple],
        formatter: Callable[[float], str],
    ) -> None:
        name_alignment = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        right_alignment = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter

        for row in range(3):
            if row < len(rows):
                try:
                    name, pid, value = rows[row]
                except (TypeError, ValueError):
                    name, pid, value = _PLACEHOLDER, _PLACEHOLDER, 0.0

                display_name = str(name)
                tooltip = display_name
                if len(display_name) > 32:
                    display_name = display_name[:29] + "..."

                table.setItem(row, 0, self._item(display_name, name_alignment, tooltip=tooltip))
                table.setItem(row, 1, self._item(str(pid), right_alignment))
                table.setItem(row, 2, self._item(formatter(float(value)), right_alignment))
            else:
                for column in range(3):
                    table.setItem(row, column, self._placeholder_item())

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
            self.docker_summary.setText("Docker no disponible")
            self.docker_table.setVisible(False)
            self.docker_empty.setVisible(True)
            self.docker_empty.setText(docker.get("error") or "Docker no disponible.")
            return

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
        self.docker_table.setRowCount(len(containers))

        for row, container in enumerate(containers):
            project = container.get("project") or "(sin proyecto)"
            name = container.get("name") or ""
            state = container.get("state") or ""
            status = container.get("status") or state

            project_item = self._item(project, tooltip=project)
            name_item = self._item(name, tooltip=f"{name}\n{container.get('image', '')}")
            status_item = self._item(
                status,
                tooltip=f"Estado: {state}" if state else None,
            )

            if state == "running":
                status_item.setForeground(QBrush(QColor(SUCCESS)))
            elif state in {"paused", "restarting"}:
                status_item.setForeground(QBrush(QColor("#ffb020")))
            else:
                status_item.setForeground(QBrush(QColor(TEXT_MUTED)))

            self.docker_table.setItem(row, 0, project_item)
            self.docker_table.setItem(row, 1, name_item)
            self.docker_table.setItem(row, 2, status_item)

    # ------------------------------------------------------------------
    # Item helpers
    # ------------------------------------------------------------------
    @staticmethod
    def _item(
        text: str,
        alignment: Qt.AlignmentFlag = Qt.AlignmentFlag.AlignLeft
        | Qt.AlignmentFlag.AlignVCenter,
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

    @classmethod
    def _placeholder_item(cls) -> QTableWidgetItem:
        return cls._item(_PLACEHOLDER, color=TEXT_MUTED)
