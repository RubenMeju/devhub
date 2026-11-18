"""Task Hub tab: live registry of scripts, sessions and terminal jobs."""

from __future__ import annotations

import shutil
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, QTimer, Signal, QDate
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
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
from core.tasks_watcher import TasksWatcher
from ui.theme import ACCENT, DANGER, SUCCESS, TEXT_MUTED, WARNING

PROJECT_ROOT = Path(__file__).resolve().parents[1]
HEADERS = ["Proyecto", "Tarea / Comando", "Estado", "Inicio", "Fin", "Duración", "Código", "PID", "Fuente", "Grupo"]
PLACEHOLDER = "—"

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

    def cleanup(self) -> None:
        self._status_timer.stop()
        self._watcher.stop()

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
