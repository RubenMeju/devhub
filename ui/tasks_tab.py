"""Task Hub tab: live registry of scripts, sessions and terminal jobs."""

from __future__ import annotations

import shutil
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, QTimer, Signal, QDate, QThread
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.notifications import notify_task_finished
from core.task_manager import (
    COMPLETED_STATUSES,
    STATUS_CANCELLED,
    STATUS_ERROR,
    STATUS_INFO,
    STATUS_RUNNING,
    STATUS_SUCCESS,
    TaskError,
    TaskManager,
    format_duration,
    parse_timestamp,
)
from core.opencode_cache import OpencodeCache
from core.tasks_watcher import TasksWatcher
from ui.theme import ACCENT, DANGER, SUCCESS, TEXT_MUTED, WARNING
PROJECT_ROOT = Path(__file__).resolve().parents[1]
HEADERS = ["Proyecto", "Tarea / Comando", "Estado", "Inicio", "Fin", "Duración", "Código", "PID", "Fuente", "Grupo"]
OPENCODE_HEADERS = [
    "Actualizada",
    "Título",
    "Proyecto",
    "Modelo",
    "Entrada",
    "Salida",
    "Razon.",
    "Caché lec.",
    "Coste est.",
]
OPENCODE_ROW_LIMIT = 200
OPENCODE_AUTO_SYNC_SECONDS = 300
USAGE_AUTO_SYNC_SECONDS = 60
PLACEHOLDER = "—"
NO_DATA = "No disponible"

STATUS_META: dict[str, tuple[str, str]] = {
    STATUS_RUNNING: ("⏳ En curso", ACCENT),
    STATUS_SUCCESS: ("✅ Éxito", SUCCESS),
    STATUS_ERROR: ("❌ Error", DANGER),
    STATUS_CANCELLED: ("⛔ Cancelada", WARNING),
    STATUS_INFO: ("ℹ️ Aviso", TEXT_MUTED),
}


class TaskDetailDialog(QDialog):
    """Read-only view of every field stored for a task."""

    def __init__(self, text: str, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Detalle de la tarea")
        self.resize(600, 360)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 16)
        layout.setSpacing(12)

        heading = QLabel("Detalle de la tarea")
        heading.setObjectName("heading")
        layout.addWidget(heading)

        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setPlainText(text)
        layout.addWidget(self.text, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        layout.addWidget(buttons)


class UsageWorker(QThread):
    """Fetch the Go subscription usage off the GUI thread.

    Emits ``succeeded(snapshot)`` or ``failed(kind, message)``. The
    bearer key never leaves ``core.opencode_usage`` memory; signals
    carry only percentages, timestamps and sanitised messages.
    """

    succeeded = Signal(dict)
    failed = Signal(str, str)

    def __init__(self, timeout: int = 15,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._timeout = timeout

    def run(self) -> None:
        try:
            from core import opencode_usage

            snapshot = opencode_usage.fetch_usage(timeout=self._timeout)
        except Exception as exc:  # never crash the thread on UI's behalf
            kind = getattr(exc, "kind", "error")
            self.failed.emit(str(kind), str(exc) or "Error desconocido.")
        else:
            self.succeeded.emit(snapshot)


class TasksTab(QWidget):
    """Live table of running and finished tasks from the shared registry."""

    unread_changed = Signal(int)

    def __init__(
        self,
        config: dict[str, Any] | None = None,
        manager: TaskManager | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.config = config if isinstance(config, dict) else {}
        history_limit = self._config_int(self.config.get("task_history_limit"), 500)
        self.manager = manager or TaskManager(history_limit=history_limit)

        notification_config = self.config.get("notifications")
        if not isinstance(notification_config, dict):
            notification_config = {}
        self._notifications_enabled = bool(notification_config.get("enabled", True))
        self._notify_expire_ms = self._config_int(
            notification_config.get("expire_ms"), 8000
        )

        self._tasks: dict[str, dict[str, Any]] = {}
        self._initialized = False
        self._baseline_completed: set[str] = set()
        self._notify_attempted: set[str] = set()
        self._unread = -1
        # Actividad OpenCode (fuente independiente de las tareas manuales).
        self._opencode_cache = OpencodeCache()
        self._opencode_sessions: dict[str, dict[str, Any]] = {}
        self._opencode_status: dict[str, Any] = {"available": None}
        self._opencode_error: str | None = None
        self._opencode_last_sync_attempt: float = 0.0
        # La sincronización automática solo arranca cuando la pestaña ha
        # sido visible alguna vez: evita consultas y escrituras por
        # construir la ventana (p. ej. otros tests o arranque en otra
        # pestaña) sin intención del usuario.
        self._opencode_seen = False
        # Consumo de suscripción Go (Fase 2.1, independiente de sesiones).
        # Solo porcentajes y marcas de tiempo; jamás credenciales.
        self._usage_snapshot: dict[str, Any] | None = None
        self._usage_error: tuple[str, str] | None = None
        self._usage_loading = False
        self._usage_worker: UsageWorker | None = None
        self._usage_last_attempt: float = 0.0

        self._status_timer = QTimer(self)
        self._status_timer.setSingleShot(True)
        self._status_timer.timeout.connect(self._clear_status)

        self._build_ui()

        interval = self._config_int(
            self.config.get("task_poll_interval_ms"), 1000
        )
        self._watcher = TasksWatcher(self.manager, interval, parent=self)
        self._watcher.changed.connect(self._on_tasks)

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    def start(self) -> None:
        self._watcher.start()
        self._load_opencode_cache()
        # Sin singleShot: showEvent ya realiza la primera sincronización
        # al visitar la pestaña (R1: el temporizador era redundante).

    def showEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().showEvent(event)
        if self._opencode_seen:
            return
        self._opencode_seen = True
        # Sincroniza al visitar la pestaña por primera vez.
        self._refresh_opencode()
        self._maybe_fetch_usage()

    def cleanup(self) -> None:
        self._status_timer.stop()
        self._watcher.stop()
        worker, self._usage_worker = self._usage_worker, None
        if worker is not None:
            try:
                worker.succeeded.disconnect(self._on_usage_succeeded)
            except (RuntimeError, TypeError):
                pass
            try:
                worker.failed.disconnect(self._on_usage_failed)
            except (RuntimeError, TypeError):
                pass
            try:
                worker.finished.disconnect(self._on_usage_worker_finished)
            except (RuntimeError, TypeError):
                pass
            if worker.isRunning():
                # Sin wait(): urlopen tiene timeout propio; el hilo se
                # libera solo y se elimina con deleteLater.
                worker.deleteLater()
                self._usage_loading = False

    def mark_seen(self) -> None:
        """Clear the unread badge when the user opens this tab."""
        task_ids = [
            task["id"]
            for task in self._tasks.values()
            if task.get("status") in COMPLETED_STATUSES and not task.get("seen")
        ]
        if not task_ids:
            return
        try:
            changed = self.manager.mark_seen(task_ids)
        except TaskError:
            return
        if changed:
            selected = set(task_ids)
            for task in self._tasks.values():
                if task["id"] in selected:
                    task["seen"] = True
            self._emit_unread()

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
        heading = QLabel("Tareas")
        heading.setObjectName("heading")
        subtitle = QLabel("Actividad de scripts, sesiones y comandos en paralelo")
        subtitle.setObjectName("subheading")
        titles.addWidget(heading)
        titles.addWidget(subtitle)

        header.addLayout(titles)
        header.addStretch(1)

        self.last_update = QLabel("Esperando datos...")
        self.last_update.setObjectName("muted")
        header.addWidget(self.last_update)

        self.btn_refresh = QPushButton("Actualizar")
        self.btn_refresh.clicked.connect(self._refresh)
        header.addWidget(self.btn_refresh)

        outer.addLayout(header)

        self.summary_label = QLabel("Sin actividad registrada")
        self.summary_label.setObjectName("muted")
        outer.addWidget(self.summary_label)

        self._build_opencode_group(outer)

        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)

        self.btn_copy = QPushButton("Copiar comando")
        self.btn_copy.clicked.connect(self._copy_command)
        toolbar.addWidget(self.btn_copy)

        self.btn_retry = QPushButton("Reintentar")
        self.btn_retry.clicked.connect(self._retry_selected)
        toolbar.addWidget(self.btn_retry)

        self.btn_delete = QPushButton("Eliminar")
        self.btn_delete.setObjectName("dangerButton")
        self.btn_delete.clicked.connect(self._delete_selected)
        toolbar.addWidget(self.btn_delete)

        self.btn_clear = QPushButton("Limpiar historial")
        self.btn_clear.setObjectName("dangerButton")
        self.btn_clear.clicked.connect(self._clear_history)
        toolbar.addWidget(self.btn_clear)

        toolbar.addStretch(1)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Buscar proyecto o comando...")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setMaximumWidth(230)
        self.search_edit.textChanged.connect(self._apply_filter)
        toolbar.addWidget(self.search_edit)

        self.state_filter = QComboBox()
        self.state_filter.addItem("Todas", None)
        self.state_filter.addItem("En curso", STATUS_RUNNING)
        self.state_filter.addItem("Éxito", STATUS_SUCCESS)
        self.state_filter.addItem("Errores", STATUS_ERROR)
        self.state_filter.addItem("Canceladas", STATUS_CANCELLED)
        self.state_filter.addItem("Avisos", STATUS_INFO)
        self.state_filter.currentIndexChanged.connect(self._apply_filter)
        toolbar.addWidget(self.state_filter)

        self.project_filter = QComboBox()
        self.project_filter.setEditable(True)
        self.project_filter.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.project_filter.currentIndexChanged.connect(self._apply_filter)
        toolbar.addWidget(self.project_filter)

        self.exit_code_filter = QComboBox()
        self.exit_code_filter.addItem("Todos códigos", None)
        self.exit_code_filter.currentIndexChanged.connect(self._apply_filter)
        toolbar.addWidget(self.exit_code_filter)

        self.date_start = QDateEdit()
        self.date_start.setCalendarPopup(True)
        self.date_start.setDate(QDate.currentDate().addDays(-7))
        self.date_start.setDisplayFormat("dd/MM/yyyy")
        self.date_start.dateChanged.connect(self._apply_filter)
        toolbar.addWidget(QLabel("Desde:"))
        toolbar.addWidget(self.date_start)

        self.date_end = QDateEdit()
        self.date_end.setCalendarPopup(True)
        self.date_end.setDate(QDate.currentDate())
        self.date_end.setDisplayFormat("dd/MM/yyyy")
        self.date_end.dateChanged.connect(self._apply_filter)
        toolbar.addWidget(QLabel("Hasta:"))
        toolbar.addWidget(self.date_end)

        self.group_filter = QComboBox()
        self.group_filter.addItem("Todos los grupos", None)
        self.group_filter.currentIndexChanged.connect(self._apply_filter)
        toolbar.addWidget(self.group_filter)

        outer.addLayout(toolbar)

        self.error_label = QLabel("")
        self.error_label.setWordWrap(True)
        self.error_label.setStyleSheet(
            f"color: {DANGER}; background-color: #3a2425;"
            " border: 1px solid #6b3535; border-radius: 8px; padding: 8px 10px;"
        )
        self.error_label.setVisible(False)
        outer.addWidget(self.error_label)

        self.empty_label = QLabel(
            "Aún no hay tareas registradas.\n"
            "Usa «devhub-task» o «devhub-notify» desde una terminal."
        )
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_label.setStyleSheet(
            "color: #8a8a92; font-size: 14px; padding: 30px;"
        )
        outer.addWidget(self.empty_label)

        self.table = QTableWidget(0, 10)
        self.table.setHorizontalHeaderLabels(HEADERS)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.table.setMinimumHeight(260)
        self.table.itemSelectionChanged.connect(self._on_selection_changed)
        self.table.doubleClicked.connect(self._show_selected_detail)

        table_header = self.table.horizontalHeader()
        table_header.setHighlightSections(False)
        table_header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        table_header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        table_header.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        table_header.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        table_header.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        table_header.setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        table_header.setSectionResizeMode(6, QHeaderView.ResizeMode.Fixed)
        table_header.setSectionResizeMode(7, QHeaderView.ResizeMode.Fixed)
        table_header.setSectionResizeMode(8, QHeaderView.ResizeMode.Fixed)
        table_header.setSectionResizeMode(9, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(0, 155)
        self.table.setColumnWidth(2, 125)
        self.table.setColumnWidth(3, 105)
        self.table.setColumnWidth(4, 105)
        self.table.setColumnWidth(5, 90)
        self.table.setColumnWidth(6, 60)
        self.table.setColumnWidth(7, 60)
        self.table.setColumnWidth(8, 80)
        self.table.setColumnWidth(9, 80)

        outer.addWidget(self.table, 1)

        footer = QHBoxLayout()
        self.count_label = QLabel("")
        self.count_label.setObjectName("muted")
        footer.addWidget(self.count_label)
        footer.addStretch(1)
        self.status_label = QLabel("")
        self.status_label.setObjectName("muted")
        footer.addWidget(self.status_label)

        outer.addLayout(footer)

        self._update_buttons()

    # ------------------------------------------------------------------
    # Watcher callbacks
    # ------------------------------------------------------------------
    def _on_tasks(self, tasks: object, error: object) -> None:
        if error:
            self._show_error(str(error))
            self.last_update.setText("Error de lectura")
            return

        self._hide_error()
        items = [
            task
            for task in tasks
            if isinstance(task, dict) and task.get("id")
        ] if isinstance(tasks, list) else []

        if not self._initialized:
            self._initialized = True
            self._baseline_completed = {
                task["id"]
                for task in items
                if task.get("status") in COMPLETED_STATUSES
            }
        else:
            self._maybe_notify(items)

        self._tasks = {task["id"]: task for task in items}
        self._populate_filters()
        self._update_summary()
        self._rebuild_table()
        self._emit_unread()
        self.last_update.setText(
            f"Última actualización: {datetime.now().strftime('%H:%M:%S')}"
        )
        self._maybe_auto_sync_opencode()

    def _populate_filters(self) -> None:
        """Refresh the dynamic filter combos (project, exit code, group)."""
        projects = set()
        exit_codes = set()
        groups = set()
        for task in self._tasks.values():
            project = task.get("project")
            if project:
                projects.add(project)
            code = task.get("exit_code")
            if code is not None:
                exit_codes.add(str(code))
            batch_id = task.get("batch_id")
            if batch_id:
                groups.add(batch_id)

        # Project filter
        current_project = self.project_filter.currentData()
        self.project_filter.clear()
        self.project_filter.addItem("Todos", None)
        for project in sorted(projects):
            self.project_filter.addItem(project, project)
        if current_project and current_project in projects:
            index = self.project_filter.findData(current_project)
            if index >= 0:
                self.project_filter.setCurrentIndex(index)

        # Exit code filter
        current_code = self.exit_code_filter.currentData()
        self.exit_code_filter.clear()
        self.exit_code_filter.addItem("Todos códigos", None)
        for code in sorted(exit_codes, key=lambda x: int(x) if x.isdigit() else x):
            self.exit_code_filter.addItem(code, int(code))
        if current_code is not None:
            index = self.exit_code_filter.findData(current_code)
            if index >= 0:
                self.exit_code_filter.setCurrentIndex(index)

        # Group filter
        current_group = self.group_filter.currentData()
        self.group_filter.clear()
        self.group_filter.addItem("Todos los grupos", None)
        for group in sorted(groups):
            self.group_filter.addItem(group, group)
        if current_group and current_group in groups:
            index = self.group_filter.findData(current_group)
            if index >= 0:
                self.group_filter.setCurrentIndex(index)

    def _maybe_notify(self, tasks: list[dict[str, Any]]) -> None:
        if not self._notifications_enabled:
            return

        sent: list[str] = []
        for task in tasks:
            task_id = task.get("id")
            if (
                task.get("status") not in COMPLETED_STATUSES
                or task.get("notified")
                or not task_id
                or task_id in self._baseline_completed
                or task_id in self._notify_attempted
            ):
                continue

            self._notify_attempted.add(task_id)
            if notify_task_finished(task, expire_ms=self._notify_expire_ms):
                task["notified"] = True
                sent.append(task_id)

        if not sent:
            return
        try:
            self.manager.mark_notified(sent)
        except TaskError:
            pass

    def _refresh(self) -> None:
        self._watcher.refresh()
        self._flash_status("Registro actualizado.")

    # ------------------------------------------------------------------
    # Rendering
    # ------------------------------------------------------------------
    def _ordered_tasks(self) -> list[dict[str, Any]]:
        def sort_key(task: dict[str, Any]) -> tuple[int, float]:
            running = task.get("status") == STATUS_RUNNING
            moment = parse_timestamp(
                task.get("finished_at") or task.get("started_at")
            )
            stamp = moment.timestamp() if moment else 0.0
            return (0 if running else 1, -stamp)

        return sorted(self._tasks.values(), key=sort_key)

    def _rebuild_table(self) -> None:
        selected = self._selected_id()

        self.table.setUpdatesEnabled(False)
        self.table.blockSignals(True)
        try:
            self.table.setRowCount(0)
            for task in self._ordered_tasks():
                self._append_task_row(task)
        finally:
            self.table.blockSignals(False)
            self.table.setUpdatesEnabled(True)

        self._apply_filter()
        if selected:
            self._select_task(selected)
        self._update_buttons()

    def _append_task_row(self, task: dict[str, Any]) -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)

        project = str(task.get("project") or "(sin proyecto)")
        cwd = str(task.get("cwd") or "")
        project_tooltip = project + (f"\n{cwd}" if cwd else "")
        project_item = self._item(project, tooltip=project_tooltip)
        project_item.setData(Qt.ItemDataRole.UserRole, task["id"])

        command = str(task.get("command") or "").strip()
        message = str(task.get("message") or "").strip()
        display = command or message or PLACEHOLDER
        command_item = self._item(display, tooltip=self._task_tooltip(task))
        if not command:
            command_item.setForeground(QBrush(QColor(TEXT_MUTED)))

        label, color = STATUS_META.get(
            str(task.get("status")), (str(task.get("status")), TEXT_MUTED)
        )
        status_item = self._item(
            label,
            color=color,
            tooltip=self._status_tooltip(task),
        )

        right = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        start_item = self._item(
            self._format_clock(task.get("started_at")),
            alignment=right,
            color=TEXT_MUTED,
        )
        finished = task.get("finished_at")
        finish_text = self._format_clock(finished) if finished else PLACEHOLDER
        finish_item = self._item(finish_text, alignment=right, color=TEXT_MUTED)

        duration_text = ""
        if finished:
            duration_text = format_duration(task.get("started_at"), finished)
        duration_item = self._item(duration_text, alignment=right, color=TEXT_MUTED)

        exit_code_text = str(task.get("exit_code") or PLACEHOLDER)
        exit_item = self._item(exit_code_text, alignment=right, color=TEXT_MUTED)

        pid_text = str(task.get("pid") or PLACEHOLDER)
        pid_item = self._item(pid_text, alignment=right, color=TEXT_MUTED)

        source_text = str(task.get("source") or "external")
        source_item = self._item(source_text, alignment=right, color=TEXT_MUTED)

        batch_id = task.get("batch_id")
        batch_text = batch_id if batch_id else PLACEHOLDER
        batch_item = self._item(batch_text, alignment=right, color=TEXT_MUTED)

        self.table.setItem(row, 0, project_item)
        self.table.setItem(row, 1, command_item)
        self.table.setItem(row, 2, status_item)
        self.table.setItem(row, 3, start_item)
        self.table.setItem(row, 4, finish_item)
        self.table.setItem(row, 5, duration_item)
        self.table.setItem(row, 6, exit_item)
        self.table.setItem(row, 7, pid_item)
        self.table.setItem(row, 8, source_item)
        self.table.setItem(row, 9, batch_item)

    def _update_summary(self) -> None:
        if not self._tasks:
            self.summary_label.setText("Sin actividad registrada")
            return

        counts = Counter(
            str(task.get("status")) for task in self._tasks.values()
        )
        parts = [
            f"⏳ {counts[STATUS_RUNNING]} en curso",
            f"✅ {counts[STATUS_SUCCESS]} completadas",
            f"❌ {counts[STATUS_ERROR]} errores",
        ]
        if counts[STATUS_CANCELLED]:
            parts.append(f"⛔ {counts[STATUS_CANCELLED]} canceladas")
        if counts[STATUS_INFO]:
            parts.append(f"ℹ️ {counts[STATUS_INFO]} avisos")
        self.summary_label.setText("    ·    ".join(parts))

    def _apply_filter(self) -> None:
        term = self.search_edit.text().strip().lower()
        state = self.state_filter.currentData()
        project = self.project_filter.currentData()
        exit_code = self.exit_code_filter.currentData()
        group = self.group_filter.currentData()
        date_from = self.date_start.date().toPython()
        date_to = self.date_end.date().toPython()
        visible = 0

        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            task = self._tasks.get(item.data(Qt.ItemDataRole.UserRole)) if item else None
            show = task is not None
            if show and state:
                show = task.get("status") == state
            if show and term:
                haystack = " ".join(
                    str(task.get(key) or "")
                    for key in ("project", "command", "message", "cwd")
                ).lower()
                show = term in haystack
            if show and project:
                show = task.get("project") == project
            if show and exit_code is not None:
                show = task.get("exit_code") == exit_code
            if show and group:
                show = task.get("batch_id") == group
            if show:
                started = parse_timestamp(task.get("started_at"))
                if started:
                    started_date = started.astimezone().date()
                    show = date_from <= started_date and started_date <= date_to
            self.table.setRowHidden(row, not show)
            if show:
                visible += 1

        total = len(self._tasks)
        has_filter = bool(term or state or project or exit_code is not None or group or date_from != QDate.currentDate().addDays(-7))
        if has_filter:
            self.count_label.setText(f"{visible} de {total} tareas")
        else:
            self.count_label.setText(
                f"{total} tarea{'s' if total != 1 else ''}"
            )

        if total == 0:
            self.empty_label.setText(
                "Aún no hay tareas registradas.\n"
                "Usa «devhub-task» o «devhub-notify» desde una terminal."
            )
            self.empty_label.setVisible(True)
            self.table.setVisible(False)
        elif visible == 0:
            self.empty_label.setText(
                "No hay tareas que coincidan con los filtros actuales."
            )
            self.empty_label.setVisible(True)
            self.table.setVisible(False)
        else:
            self.empty_label.setVisible(False)
            self.table.setVisible(True)

        self._update_buttons()

    def _emit_unread(self) -> None:
        unread = sum(
            1
            for task in self._tasks.values()
            if task.get("status") in COMPLETED_STATUSES and not task.get("seen")
        )
        if unread != self._unread:
            self._unread = unread
            self.unread_changed.emit(unread)

    # ------------------------------------------------------------------
    # Actividad OpenCode (fuente independiente de las tareas manuales)
    # ------------------------------------------------------------------
    def _build_opencode_group(self, outer: QVBoxLayout) -> None:
        from core.opencode_source import COST_LABEL

        group = QGroupBox("Actividad OpenCode")
        layout = QVBoxLayout(group)
        layout.setContentsMargins(12, 12, 12, 10)
        layout.setSpacing(8)

        self.opencode_status_label = QLabel("OpenCode: comprobando…")
        self.opencode_status_label.setObjectName("muted")
        self.opencode_status_label.setWordWrap(True)
        layout.addWidget(self.opencode_status_label)

        self.opencode_summary_label = QLabel("")
        self.opencode_summary_label.setObjectName("muted")
        self.opencode_summary_label.setWordWrap(True)
        layout.addWidget(self.opencode_summary_label)

        cost_note = QLabel(COST_LABEL)
        cost_note.setObjectName("muted")
        cost_note.setWordWrap(True)
        layout.addWidget(cost_note)

        self._build_usage_panel(layout)

        controls = QHBoxLayout()
        controls.setSpacing(8)

        self.opencode_refresh_button = QPushButton("Actualizar OpenCode")
        self.opencode_refresh_button.clicked.connect(
            lambda: self._refresh_opencode(manual=True)
        )
        controls.addWidget(self.opencode_refresh_button)

        self.opencode_period_filter = QComboBox()
        self.opencode_period_filter.addItem("Últimos 7 días", 7)
        self.opencode_period_filter.addItem("Últimos 30 días", 30)
        self.opencode_period_filter.addItem("Todo el historial", None)
        self.opencode_period_filter.currentIndexChanged.connect(
            self._render_opencode
        )
        controls.addWidget(QLabel("Periodo:"))
        controls.addWidget(self.opencode_period_filter)

        self.opencode_project_filter = QComboBox()
        self.opencode_project_filter.addItem("Todos los proyectos", None)
        self.opencode_project_filter.currentIndexChanged.connect(
            self._render_opencode
        )
        controls.addWidget(QLabel("Proyecto:"))
        controls.addWidget(self.opencode_project_filter)

        self.opencode_model_filter = QComboBox()
        self.opencode_model_filter.addItem("Todos los modelos", None)
        self.opencode_model_filter.currentIndexChanged.connect(
            self._render_opencode
        )
        controls.addWidget(QLabel("Modelo:"))
        controls.addWidget(self.opencode_model_filter)

        controls.addStretch(1)
        layout.addLayout(controls)

        self.opencode_table = QTableWidget(0, len(OPENCODE_HEADERS))
        self.opencode_table.setHorizontalHeaderLabels(OPENCODE_HEADERS)
        self.opencode_table.verticalHeader().setVisible(False)
        self.opencode_table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )
        self.opencode_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.opencode_table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.opencode_table.setAlternatingRowColors(True)
        self.opencode_table.setShowGrid(False)
        self.opencode_table.setWordWrap(False)
        self.opencode_table.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.opencode_table.setMinimumHeight(140)
        self.opencode_table.setMaximumHeight(260)
        self.opencode_table.doubleClicked.connect(
            self._show_opencode_detail
        )
        opencode_header = self.opencode_table.horizontalHeader()
        opencode_header.setHighlightSections(False)
        opencode_header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.opencode_table.setColumnWidth(0, 110)
        self.opencode_table.setColumnWidth(2, 140)
        self.opencode_table.setColumnWidth(3, 190)
        layout.addWidget(self.opencode_table)

        self.opencode_count_label = QLabel("")
        self.opencode_count_label.setObjectName("muted")
        layout.addWidget(self.opencode_count_label)

        outer.addWidget(group)
        self.opencode_group = group

    def _build_usage_panel(self, outer: QVBoxLayout) -> None:
        """Panel de consumo de suscripción (Fase 2.1)."""
        from core.opencode_usage import WINDOW_KEYS, WINDOW_LABELS

        group = QGroupBox("Consumo de suscripción OpenCode")
        layout = QVBoxLayout(group)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(6)

        grid = QGridLayout()
        grid.setColumnStretch(1, 1)
        self._usage_bars: dict[str, QProgressBar] = {}
        self._usage_use_labels: dict[str, QLabel] = {}
        self._usage_reset_labels: dict[str, QLabel] = {}
        for row, key in enumerate(WINDOW_KEYS):
            name = QLabel(WINDOW_LABELS[key])
            bar = QProgressBar()
            bar.setRange(0, 100)
            bar.setValue(0)
            bar.setTextVisible(False)
            use_label = QLabel(NO_DATA)
            use_label.setObjectName("muted")
            reset_label = QLabel(NO_DATA)
            reset_label.setObjectName("muted")
            grid.addWidget(name, row, 0)
            grid.addWidget(bar, row, 1)
            grid.addWidget(use_label, row, 2)
            grid.addWidget(reset_label, row, 3)
            self._usage_bars[key] = bar
            self._usage_use_labels[key] = use_label
            self._usage_reset_labels[key] = reset_label
        layout.addLayout(grid)

        footer = QHBoxLayout()
        footer.setSpacing(8)
        self.usage_plan_label = QLabel("")
        self.usage_plan_label.setObjectName("muted")
        footer.addWidget(self.usage_plan_label)
        self.usage_updated_label = QLabel("Sin datos de consumo.")
        self.usage_updated_label.setObjectName("muted")
        self.usage_updated_label.setWordWrap(True)
        footer.addWidget(self.usage_updated_label, 1)
        footer.addStretch(1)
        self.usage_refresh_button = QPushButton("Actualizar consumo")
        self.usage_refresh_button.clicked.connect(self._fetch_usage)
        footer.addWidget(self.usage_refresh_button)
        layout.addLayout(footer)

        outer.addWidget(group)
        self.usage_group = group

    def _usage_worker_alive(self) -> bool:
        worker = self._usage_worker
        return worker is not None and worker.isRunning()

    def _maybe_fetch_usage(self) -> None:
        """Consulta inicial/throttled al abrir la actividad (hilo aparte)."""
        import time

        if not self._opencode_seen or self._usage_loading:
            return
        if self._usage_worker_alive():
            return
        now = time.monotonic()
        if now - self._usage_last_attempt < USAGE_AUTO_SYNC_SECONDS:
            return
        self._fetch_usage()

    def _fetch_usage(self) -> None:
        """Inicia una consulta de consumo (manual o automática)."""
        import time

        from core import opencode_usage

        if self._usage_loading or self._usage_worker_alive():
            return
        if opencode_usage.load_go_key() is None:
            self._usage_loading = False
            self._usage_error = (
                "no_credential",
                "No se encontró credencial de OpenCode Go.",
            )
            self._render_usage()
            return
        self._usage_last_attempt = time.monotonic()
        self._usage_loading = True
        self._render_usage()
        worker = UsageWorker(parent=self)
        worker.succeeded.connect(self._on_usage_succeeded)
        worker.failed.connect(self._on_usage_failed)
        worker.finished.connect(self._on_usage_worker_finished)
        self._usage_worker = worker
        worker.start()

    def _on_usage_worker_finished(self) -> None:
        worker, self._usage_worker = self._usage_worker, None
        if worker is not None:
            try:
                worker.deleteLater()
            except RuntimeError:
                pass

    def _on_usage_succeeded(self, snapshot: dict[str, Any]) -> None:
        self._usage_snapshot = snapshot if isinstance(snapshot, dict) else None
        self._usage_error = None
        self._usage_loading = False
        self._render_usage()

    def _on_usage_failed(self, kind: str, message: str) -> None:
        self._usage_error = (str(kind), str(message))
        self._usage_loading = False
        self._render_usage()

    def _render_usage(self) -> None:
        from core.opencode_usage import WINDOW_KEYS, WINDOW_LABELS

        snapshot = self._usage_snapshot
        error = self._usage_error
        windows = snapshot.get("windows") if isinstance(snapshot, dict) \
            else None
        for key in WINDOW_KEYS:
            window = windows.get(key) if isinstance(windows, dict) else None
            bar = self._usage_bars[key]
            use_label = self._usage_use_labels[key]
            reset_label = self._usage_reset_labels[key]
            if not isinstance(window, dict):
                bar.setValue(0)
                use_label.setText(NO_DATA)
                reset_label.setText(
                    f"Reinicio {WINDOW_LABELS[key].lower()}: {NO_DATA}")
                continue
            used = window.get("used")
            remaining = window.get("remaining")
            bar.setValue(int(used) if isinstance(used, int) else 0)
            use_label.setText(f"{used}% usado · {remaining}% restante")
            resets_at = window.get("resets_at")
            moment = parse_timestamp(resets_at) \
                if isinstance(resets_at, str) else None
            if moment is None:
                reset_text = NO_DATA
            else:
                reset_text = moment.astimezone().strftime("%d/%m/%Y %H:%M")
            status = window.get("status")
            extra = ""
            if isinstance(status, str) and status not in ("ok", "desconocido"):
                extra = f" ({status})"
            reset_label.setText(f"Reinicio: {reset_text}{extra}")

        if isinstance(snapshot, dict):
            plan = snapshot.get("plan") or "OpenCode Go"
            self.usage_plan_label.setText(f"Plan: {plan}")
            fetched = parse_timestamp(snapshot.get("fetched_at")) \
                if isinstance(snapshot.get("fetched_at"), str) else None
            if fetched is None:
                self.usage_updated_label.setText("Datos de consumo.")
            else:
                stamp = fetched.astimezone().strftime("%d/%m/%Y %H:%M:%S")
                self.usage_updated_label.setText(
                    f"Última actualización correcta: {stamp}")
        else:
            self.usage_plan_label.setText("")

        self.usage_refresh_button.setEnabled(not self._usage_loading)
        if self._usage_loading:
            self.usage_updated_label.setText("Cargando consumo…")
            return
        if error is not None and snapshot is None:
            self.usage_updated_label.setText(self._usage_error_text(error))
        elif error is not None:
            base = self.usage_updated_label.text()
            self.usage_updated_label.setText(
                f"{base} — datos antiguos "
                f"({self._usage_error_text(error)})")

    @staticmethod
    def _usage_error_text(error: tuple[str, str]) -> str:
        kind, message = error
        if kind == "no_credential":
            return ("Sin credencial de OpenCode Go configurada; "
                    "no se realizó ninguna consulta.")
        if kind == "forbidden":
            return ("Plan o proveedor no compatible: la credencial no "
                    "tiene suscripción Go asociada.")
        if kind == "auth":
            return "Error de autenticación al consultar el consumo (401)."
        if kind == "network":
            return "Sin conexión al servicio de consumo."
        if kind == "server":
            return f"El servicio de consumo falló ({message})."
        if kind == "format":
            return "Respuesta de consumo incompleta o inválida."
        return message or "No se pudo actualizar el consumo."

    def _load_opencode_cache(self) -> None:
        sessions, error = self._opencode_cache.load_safe()
        self._opencode_sessions = sessions
        if error:
            self._opencode_error = error
        self._render_opencode()

    def _maybe_auto_sync_opencode(self) -> None:
        """Sincronización automática aprovechando el watcher existente.

        Solo reintenta cuando la pestaña ya ha sido visible y han pasado
        OPENCODE_AUTO_SYNC_SECONDS desde el último intento; nunca crea
        hilos ni procesos residentes, solo una consulta puntual al CLI/BD
        local.
        """
        import time

        if not self._opencode_seen:
            return
        now = time.monotonic()
        if now - self._opencode_last_sync_attempt < OPENCODE_AUTO_SYNC_SECONDS:
            return
        self._refresh_opencode(manual=False)

    def _refresh_opencode(self, manual: bool = False) -> None:
        # Mejora pendiente (R2/R5): las consultas CLI y SQLite corren en
        # el hilo principal y pueden congelar brevemente la interfaz.
        # Futuro: worker QThread/QRunnable con señales (fuera de Fase 1).
        import time

        from core import opencode_source

        if not manual:
            if not self._opencode_seen:
                return
            now = time.monotonic()
            if (
                now - self._opencode_last_sync_attempt
                < OPENCODE_AUTO_SYNC_SECONDS
            ):
                return
        self._opencode_last_sync_attempt = time.monotonic()
        try:
            sessions, status = opencode_source.collect()
        except Exception as exc:  # nunca romper la pestaña Tareas
            self._opencode_error = f"No se pudo consultar OpenCode: {exc}"
            self._opencode_status = {"available": False, "reason": "error"}
            self._render_opencode()
            return
        self._opencode_status = status
        self._opencode_error = status.get("warning")
        if sessions or status.get("complete_inventory"):
            try:
                self._opencode_cache.sync_from_source(
                    sessions,
                    prune_missing=bool(
                        status.get("complete_inventory")),
                )
            except Exception as exc:
                if not self._opencode_error:
                    self._opencode_error = (
                        f"No se pudo guardar la caché OpenCode: {exc}"
                    )
        cached, cache_error = self._opencode_cache.load_safe()
        self._opencode_sessions = cached
        if cache_error and not self._opencode_error:
            self._opencode_error = cache_error
        self._render_opencode()

    def _opencode_filtered(self) -> list[dict[str, Any]]:
        from core import opencode_source

        sessions = list(self._opencode_sessions.values())
        days = self.opencode_period_filter.currentData()
        project = self.opencode_project_filter.currentData()
        model = self.opencode_model_filter.currentData()
        filtered = opencode_source.filter_sessions(
            sessions, days=days, project=project, model=model
        )

        def sort_key(item: dict[str, Any]) -> float:
            moment = parse_timestamp(item.get("updated_at"))
            return -(moment.timestamp() if moment else 0.0)

        return sorted(filtered, key=sort_key)

    def _populate_opencode_filters(self) -> None:
        projects = sorted(
            {str(s.get("project") or "") for s in
             self._opencode_sessions.values() if s.get("project")}
        )
        models = sorted(
            {str(s.get("model_id") or "") for s in
             self._opencode_sessions.values() if s.get("model_id")}
        )
        current_project = self.opencode_project_filter.currentData()
        self.opencode_project_filter.blockSignals(True)
        try:
            self.opencode_project_filter.clear()
            self.opencode_project_filter.addItem("Todos los proyectos", None)
            for project in projects:
                self.opencode_project_filter.addItem(project, project)
            if current_project in projects:
                index = self.opencode_project_filter.findData(current_project)
                if index >= 0:
                    self.opencode_project_filter.setCurrentIndex(index)
        finally:
            self.opencode_project_filter.blockSignals(False)
        current_model = self.opencode_model_filter.currentData()
        self.opencode_model_filter.blockSignals(True)
        try:
            self.opencode_model_filter.clear()
            self.opencode_model_filter.addItem("Todos los modelos", None)
            for model in models:
                self.opencode_model_filter.addItem(model, model)
            if current_model in models:
                index = self.opencode_model_filter.findData(current_model)
                if index >= 0:
                    self.opencode_model_filter.setCurrentIndex(index)
        finally:
            self.opencode_model_filter.blockSignals(False)

    def _render_opencode(self) -> None:
        from core import opencode_source

        status = self._opencode_status or {}
        available = status.get("available")
        if available is False:
            reason = status.get("reason")
            if reason == "not_installed":
                self.opencode_status_label.setText(
                    "OpenCode no detectado en este equipo. "
                    "Se muestran solo las tareas de DevHub."
                )
            else:
                self.opencode_status_label.setText(
                    "OpenCode no disponible en este momento. "
                    "Se muestran los últimos datos guardados."
                )
        elif available is True:
            version = status.get("version")
            synced = self._opencode_cache.synced_at()
            parts = ["OpenCode disponible"]
            if version:
                parts.append(f"v{version}")
            if synced:
                parts.append(f"sincronizado {synced}")
            self.opencode_status_label.setText(" · ".join(parts))
        else:
            self.opencode_status_label.setText(
                "OpenCode: comprobando…")

        if self._opencode_error:
            self.opencode_status_label.setText(
                self.opencode_status_label.text()
                + f" — Aviso: {self._opencode_error}"
            )

        self._populate_opencode_filters()
        visible = self._opencode_filtered()
        summary = opencode_source.summarize(visible)
        self.opencode_summary_label.setText(
            self._format_opencode_summary(summary))

        table = self.opencode_table
        table.setUpdatesEnabled(False)
        table.blockSignals(True)
        try:
            table.setRowCount(0)
            for session in visible[:OPENCODE_ROW_LIMIT]:
                self._append_opencode_row(session)
        finally:
            table.blockSignals(False)
            table.setUpdatesEnabled(True)

        total = len(self._opencode_sessions)
        if not total:
            self.opencode_count_label.setText(
                "Sin sesiones OpenCode en la caché local.")
        elif len(visible) > OPENCODE_ROW_LIMIT:
            self.opencode_count_label.setText(
                f"Mostrando {OPENCODE_ROW_LIMIT} de {len(visible)} sesiones "
                f"(total en caché: {total}).")
        else:
            self.opencode_count_label.setText(
                f"{len(visible)} de {total} sesiones OpenCode.")

    def _append_opencode_row(self, session: dict[str, Any]) -> None:
        row = self.opencode_table.rowCount()
        self.opencode_table.insertRow(row)
        right = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        title = str(session.get("title") or PLACEHOLDER)
        title_item = self._item(title, tooltip=self._format_opencode_detail(
            session))
        title_item.setData(Qt.ItemDataRole.UserRole, session.get("id"))
        model_text = str(session.get("model_id") or PLACEHOLDER)
        provider = session.get("provider_id")
        if provider:
            model_text = f"{model_text} ({provider})"
        values = [
            self._item(self._format_clock(session.get("updated_at")),
                       alignment=right, color=TEXT_MUTED),
            title_item,
            self._item(str(session.get("project") or PLACEHOLDER)),
            self._item(model_text, color=TEXT_MUTED),
            self._item(self._format_tokens(session.get("tokens_input")),
                       alignment=right, color=TEXT_MUTED),
            self._item(self._format_tokens(session.get("tokens_output")),
                       alignment=right, color=TEXT_MUTED),
            self._item(self._format_tokens(session.get("tokens_reasoning")),
                       alignment=right, color=TEXT_MUTED),
            self._item(self._format_tokens(
                session.get("tokens_cache_read")),
                alignment=right, color=TEXT_MUTED),
            self._item(self._format_cost(session.get("cost_estimate")),
                       alignment=right, color=TEXT_MUTED),
        ]
        for column, item in enumerate(values):
            self.opencode_table.setItem(row, column, item)

    @staticmethod
    def _format_tokens(value: Any) -> str:
        if value is None or isinstance(value, bool):
            return PLACEHOLDER
        try:
            number = int(value)
        except (TypeError, ValueError):
            return PLACEHOLDER
        return f"{number:,}".replace(",", ".")

    @staticmethod
    def _format_cost(value: Any) -> str:
        if value is None or isinstance(value, bool):
            return PLACEHOLDER
        try:
            number = float(value)
        except (TypeError, ValueError):
            return PLACEHOLDER
        if abs(number) < 0.01 and number != 0:
            return f"${number:.4f}"
        return f"${number:.2f}"

    @staticmethod
    def _format_opencode_summary(summary: dict[str, Any]) -> str:
        def tokens(value: Any) -> str:
            if value is None:
                return PLACEHOLDER
            return f"{int(value):,}".replace(",", ".")

        parts = [f"{summary.get('sessions', 0)} sesiones"]
        parts.append(f"entrada {tokens(summary.get('tokens_input'))}")
        parts.append(f"salida {tokens(summary.get('tokens_output'))}")
        parts.append(f"razonamiento {tokens(summary.get('tokens_reasoning'))}")
        parts.append(
            f"caché lectura {tokens(summary.get('tokens_cache_read'))}")
        cost = summary.get("cost_estimate")
        if cost is None:
            parts.append("coste estimado no disponible")
        else:
            parts.append(
                f"coste estimado "
                f"{TasksTab._format_cost(cost)}")
        return " · ".join(parts)

    @staticmethod
    def _format_opencode_detail(session: dict[str, Any]) -> str:
        lines = [
            f"Título: {session.get('title') or PLACEHOLDER}",
            f"Proyecto: {session.get('project') or PLACEHOLDER}",
            f"Directorio: {session.get('directory') or PLACEHOLDER}",
            f"Modelo: {session.get('model_id') or PLACEHOLDER}",
            f"Proveedor: {session.get('provider_id') or PLACEHOLDER}",
            f"Agente: {session.get('agent') or PLACEHOLDER}",
            f"Inicio: {TasksTab._format_full(session.get('created_at'))}",
            f"Actualizada: {TasksTab._format_full(session.get('updated_at'))}",
            f"Tokens entrada: {TasksTab._format_tokens(session.get('tokens_input'))}",
            f"Tokens salida: {TasksTab._format_tokens(session.get('tokens_output'))}",
            f"Tokens razonamiento: {TasksTab._format_tokens(session.get('tokens_reasoning'))}",
            f"Caché lectura: {TasksTab._format_tokens(session.get('tokens_cache_read'))}",
            f"Caché escritura: {TasksTab._format_tokens(session.get('tokens_cache_write'))}",
            f"Coste estimado: {TasksTab._format_cost(session.get('cost_estimate'))}",
            f"ID: {session.get('id') or PLACEHOLDER}",
        ]
        return "\n".join(lines)

    def _show_opencode_detail(self) -> None:
        row = self.opencode_table.currentRow()
        if row < 0:
            return
        item = self.opencode_table.item(row, 1)
        if item is None:
            return
        session_id = item.data(Qt.ItemDataRole.UserRole)
        if not session_id:
            return
        self._open_opencode_session(str(session_id))

    def _open_opencode_session(self, session_id: str) -> None:
        """Open the Fase 2 detail dialog for one OpenCode session.

        The enrichment query is bounded to a single indexed session and
        runs synchronously with a wait cursor (no background workers in
        this phase); any failure degrades to the cached summary with
        "No disponible" sections instead of blocking or crashing.
        """
        from ui.session_detail_dialog import SessionDetailDialog

        session = self._opencode_sessions.get(str(session_id))
        if session is None:
            return
        detail = None
        error = None
        db_path = (self._opencode_status or {}).get("db_path")
        if not db_path:
            try:
                from core import opencode_source

                resolved = opencode_source.resolve_db_path()
                db_path = str(resolved) if resolved else None
            except Exception:
                db_path = None
        if db_path:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                from core import opencode_source

                detail = opencode_source.get_session_detail(
                    db_path, str(session_id))
            except Exception as exc:  # degrade, never break the tab
                error = str(exc)
            finally:
                QApplication.restoreOverrideCursor()
        else:
            error = "Base de datos de OpenCode no localizada."
        SessionDetailDialog(
            session,
            detail=detail,
            error=error,
            on_open_session=self._open_opencode_session,
            parent=self,
        ).exec()

    # ------------------------------------------------------------------
    # Selection and actions
    # ------------------------------------------------------------------
    def _selected_id(self) -> str | None:
        row = self.table.currentRow()
        if row < 0:
            return None
        item = self.table.item(row, 0)
        if item is None:
            return None
        value = item.data(Qt.ItemDataRole.UserRole)
        return str(value) if value else None

    def _selected_task(self) -> dict[str, Any] | None:
        task_id = self._selected_id()
        return self._tasks.get(task_id) if task_id else None

    def _select_task(self, task_id: str) -> None:
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item is None or item.data(Qt.ItemDataRole.UserRole) != task_id:
                continue
            if self.table.isRowHidden(row):
                return
            self.table.selectRow(row)
            self.table.scrollToItem(item)
            return

    def _on_selection_changed(self) -> None:
        """Highlight all rows sharing the same batch_id as the selected task."""
        self._update_buttons()
        task = self._selected_task()
        batch_id = task.get("batch_id") if task else None
        if not batch_id:
            # Clear previous highlight
            for row in range(self.table.rowCount()):
                item = self.table.item(row, 0)
                if item is None:
                    continue
                item.setData(Qt.ItemDataRole.BackgroundRole, None)
            return

        # Build set of rows belonging to the same batch
        selected_rows = set()
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item is None:
                continue
            row_task = self._tasks.get(item.data(Qt.ItemDataRole.UserRole))
            if row_task and row_task.get("batch_id") == batch_id:
                selected_rows.add(row)

        # Apply highlight
        highlight = QBrush(QColor(ACCENT).lighter(185))
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item is None:
                continue
            if row in selected_rows:
                item.setData(Qt.ItemDataRole.BackgroundRole, highlight)
            else:
                item.setData(Qt.ItemDataRole.BackgroundRole, None)

    def _update_buttons(self) -> None:
        task = self._selected_task()
        has_task = task is not None
        command = bool(task and str(task.get("command") or "").strip())

        self.btn_copy.setEnabled(command)
        self.btn_retry.setEnabled(
            command and task.get("status") != STATUS_RUNNING
        )
        self.btn_delete.setEnabled(has_task)
        self.btn_clear.setEnabled(
            any(
                item.get("status") != STATUS_RUNNING
                for item in self._tasks.values()
            )
        )

    def _copy_command(self) -> None:
        task = self._selected_task()
        if task is None:
            return
        command = str(task.get("command") or "").strip()
        if not command:
            return
        QApplication.clipboard().setText(command)
        self._flash_status("Comando copiado al portapapeles.")

    def _retry_selected(self) -> None:
        task = self._selected_task()
        if task is None:
            return
        command = str(task.get("command") or "").strip()
        if not command:
            return

        project = str(task.get("project") or "(sin proyecto)")
        cwd = str(task.get("cwd") or "").strip() or str(Path.home())
        if not Path(cwd).expanduser().is_dir():
            QMessageBox.warning(
                self,
                "No se puede reintentar",
                f"El directorio de la tarea ya no existe:\n{cwd}",
            )
            return

        from core.platform_utils import (
            build_terminal_command,
            find_terminal,
            is_windows,
            launch_detached,
        )

        launcher = shutil.which("devhub-task")
        if launcher is None:
            candidate = PROJECT_ROOT / "bin" / "devhub-task"
            if candidate.exists():
                launcher = str(candidate)
        if launcher is None and is_windows():
            # Instalación Windows: devhub-task.exe junto al ejecutable.
            candidate_exe = Path(sys.executable).with_name("devhub-task.exe")
            if candidate_exe.is_file():
                launcher = str(candidate_exe)
        if launcher is None:
            QMessageBox.critical(
                self,
                "devhub-task no encontrado",
                "No se encontró el ejecutable «devhub-task». "
                "En Linux: crea el enlace en ~/.local/bin. "
                "En Windows: reinstala DevHub.",
            )
            return

        terminal = find_terminal()
        if terminal is None:
            QMessageBox.critical(
                self,
                "Terminal no disponible",
                "No se encontró ninguna terminal compatible "
                "(Linux: x-terminal-emulator o gnome-terminal; "
                "Windows: Windows Terminal, CMD o PowerShell).",
            )
            return

        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle("Reintentar tarea")
        box.setText(f"¿Reintentar la tarea de «{project}»?")
        box.setInformativeText(
            f"Comando:\n{command}\n\nSe abrirá una terminal nueva en:\n{cwd}"
        )
        retry_button = box.addButton("Reintentar", QMessageBox.ButtonRole.AcceptRole)
        cancel_button = box.addButton("Cancelar", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel_button)
        box.exec()
        if box.clickedButton() is not retry_button:
            return

        arguments = build_terminal_command(
            terminal,
            launcher,
            ["run", "--project", project, "--cwd", cwd, "--shell", command],
        )
        try:
            launch_detached(arguments, cwd=cwd)
        except OSError as exc:
            QMessageBox.critical(
                self,
                "No se pudo reintentar",
                f"No se pudo abrir la terminal:\n{exc}",
            )
            return

        self._flash_status("Tarea relanzada en una terminal nueva.")

    def _delete_selected(self) -> None:
        task = self._selected_task()
        if task is None:
            return
        project = str(task.get("project") or "(sin proyecto)")

        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Eliminar tarea")
        box.setText(f"¿Eliminar la tarea de «{project}»?")
        box.setInformativeText("Esta acción no se puede deshacer.")
        delete_button = box.addButton(
            "Eliminar", QMessageBox.ButtonRole.DestructiveRole
        )
        cancel_button = box.addButton(
            "Cancelar", QMessageBox.ButtonRole.RejectRole
        )
        box.setDefaultButton(cancel_button)
        box.exec()
        if box.clickedButton() is not delete_button:
            return

        try:
            deleted = self.manager.delete_task(task["id"])
        except TaskError as exc:
            QMessageBox.critical(self, "No se pudo eliminar", str(exc))
            return

        self._watcher.refresh()
        if deleted:
            self._flash_status("Tarea eliminada.")
        else:
            self._flash_status("La tarea ya no existía.", DANGER)

    def _clear_history(self) -> None:
        finished = sum(
            1 for task in self._tasks.values() if task.get("status") != STATUS_RUNNING
        )
        if finished == 0:
            self._flash_status("No hay tareas finalizadas que limpiar.")
            return

        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Limpiar historial")
        box.setText(f"¿Eliminar {finished} tarea{'s' if finished != 1 else ''} finalizada{'s' if finished != 1 else ''}?")
        box.setInformativeText("Las tareas en curso se conservarán.")
        clear_button = box.addButton(
            "Limpiar", QMessageBox.ButtonRole.DestructiveRole
        )
        cancel_button = box.addButton(
            "Cancelar", QMessageBox.ButtonRole.RejectRole
        )
        box.setDefaultButton(cancel_button)
        box.exec()
        if box.clickedButton() is not clear_button:
            return

        try:
            removed = self.manager.clear(include_running=False)
        except TaskError as exc:
            QMessageBox.critical(self, "No se pudo limpiar", str(exc))
            return

        self._watcher.refresh()
        self._flash_status(
            f"Historial limpiado: {removed} tarea{'s' if removed != 1 else ''} eliminada{'s' if removed != 1 else ''}."
        )

    def _show_selected_detail(self) -> None:
        task = self._selected_task()
        if task is None:
            return
        TaskDetailDialog(self._format_detail(task), self).exec()

    # ------------------------------------------------------------------
    # Formatting helpers
    # ------------------------------------------------------------------
    def _task_tooltip(self, task: dict[str, Any]) -> str:
        parts = [f"Proyecto: {task.get('project') or '(sin proyecto)'}"]
        command = str(task.get("command") or "").strip()
        if command:
            parts.append(f"Comando: {command}")
        cwd = str(task.get("cwd") or "").strip()
        if cwd:
            parts.append(f"Directorio: {cwd}")
        label, _ = STATUS_META.get(
            str(task.get("status")), (str(task.get("status")), TEXT_MUTED)
        )
        parts.append(f"Estado: {label}")
        message = str(task.get("message") or "").strip()
        if message and message != command:
            parts.append(f"Mensaje: {message}")
        if task.get("exit_code") is not None:
            parts.append(f"Código de salida: {task.get('exit_code')}")
        return "\n".join(parts)

    def _status_tooltip(self, task: dict[str, Any]) -> str:
        status = str(task.get("status"))
        label, _ = STATUS_META.get(status, (status, TEXT_MUTED))
        parts = [label]
        if status == STATUS_RUNNING:
            elapsed = format_duration(task.get("started_at"))
            if elapsed:
                parts.append(f"En curso desde hace {elapsed}")
        else:
            duration = format_duration(
                task.get("started_at"), task.get("finished_at")
            )
            if duration:
                parts.append(f"Duración: {duration}")
        message = str(task.get("message") or "").strip()
        if message:
            parts.append(message)
        return "\n".join(parts)

    def _format_detail(self, task: dict[str, Any]) -> str:
        status = str(task.get("status"))
        label, _ = STATUS_META.get(status, (status, TEXT_MUTED))
        running = status == STATUS_RUNNING
        duration = format_duration(
            task.get("started_at"),
            None if running else task.get("finished_at"),
        )
        lines = [
            f"Proyecto: {task.get('project') or '(sin proyecto)'}",
            f"Estado: {label}",
            f"Tarea / comando: {task.get('command') or task.get('message') or PLACEHOLDER}",
            f"Directorio: {task.get('cwd') or PLACEHOLDER}",
            f"Inicio: {self._format_full(task.get('started_at'))}",
            f"Fin: {self._format_full(task.get('finished_at')) if not running else PLACEHOLDER}",
            f"{'Tiempo en curso' if running else 'Duración'}: {duration or PLACEHOLDER}",
            f"Código de salida: {task.get('exit_code') if task.get('exit_code') is not None else PLACEHOLDER}",
            f"PID: {task.get('pid') if task.get('pid') is not None else PLACEHOLDER}",
            f"Origen: {task.get('source') or 'external'}",
            f"ID: {task.get('id') or PLACEHOLDER}",
        ]
        message = str(task.get("message") or "").strip()
        if message:
            lines.extend(["", f"Mensaje:\n{message}"])
        return "\n".join(lines)

    @staticmethod
    def _format_clock(value: Any) -> str:
        moment = parse_timestamp(value)
        if moment is None:
            return PLACEHOLDER
        local = moment.astimezone()
        today = datetime.now().astimezone().date()
        if local.date() == today:
            return local.strftime("%H:%M:%S")
        return local.strftime("%d/%m %H:%M")

    @staticmethod
    def _format_full(value: Any) -> str:
        moment = parse_timestamp(value)
        if moment is None:
            return PLACEHOLDER
        return moment.astimezone().strftime("%d/%m/%Y %H:%M:%S")

    @staticmethod
    def _item(
        text: str,
        *,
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

    # ------------------------------------------------------------------
    # Status feedback
    # ------------------------------------------------------------------
    def _show_error(self, message: str) -> None:
        self.error_label.setText(f"No se pudo leer el registro de tareas: {message}")
        self.error_label.setVisible(True)
        self.last_update.setStyleSheet(f"color: {DANGER}; font-size: 12px;")

    def _hide_error(self) -> None:
        if self.error_label.isVisible():
            self.error_label.setVisible(False)
        self.last_update.setStyleSheet("")

    def _flash_status(
        self,
        message: str,
        color: str = SUCCESS,
        timeout: int = 3000,
    ) -> None:
        self.status_label.setText(message)
        self.status_label.setStyleSheet(f"color: {color}; font-size: 12px;")
        self._status_timer.start(timeout)

    def _clear_status(self) -> None:
        self.status_label.setText("")

    @staticmethod
    def _config_int(value: Any, fallback: int) -> int:
        try:
            return int(value)
        except (TypeError, ValueError):
            return fallback
