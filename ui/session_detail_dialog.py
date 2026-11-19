"""Session detail dialog for OpenCode activity (Fase 2).

Shows metadata and aggregates for one session in five clearly separated
sections: summary, tools, internal todos, affected files and related
sessions. Never displays transcripts, prompts, reasoning, tool
arguments, todo texts or file contents; unavailable values render as
"—" or "No disponible", never invented.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.opencode_source import COST_LABEL
from core.task_manager import format_duration, parse_timestamp

PLACEHOLDER = "—"
NO_DATA = "No disponible"


def _format_tokens(value: Any) -> str:
    if value is None or isinstance(value, bool):
        return PLACEHOLDER
    try:
        return f"{int(value):,}".replace(",", ".")
    except (TypeError, ValueError):
        return PLACEHOLDER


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


def _format_clock(value: Any) -> str:
    moment = parse_timestamp(value) if isinstance(value, str) else None
    if moment is None:
        return PLACEHOLDER
    local = moment.astimezone()
    today = datetime.now().astimezone().date()
    if local.date() == today:
        return local.strftime("%H:%M:%S")
    return local.strftime("%d/%m/%Y %H:%M")


def _format_duration_estimate(session: dict[str, Any]) -> str:
    duration = format_duration(
        session.get("created_at"), session.get("updated_at"))
    if not duration:
        return PLACEHOLDER
    return f"~{duration} (estimación)"


class SessionDetailDialog(QDialog):
    """Detail view for one OpenCode session.

    ``session`` is the cached normalised record (always available when
    opened from the sessions table). ``detail`` is the
    ``get_session_detail()`` result or ``None`` when the enrichment
    query failed; ``error`` carries the fetch error text, if any.
    ``on_open_session`` reloads another session by id (parent/children
    navigation); the current dialog closes first so windows never stack
    and no reference cycles are created.
    """

    def __init__(
        self,
        session: dict[str, Any],
        detail: dict[str, Any] | None = None,
        error: str | None = None,
        on_open_session: Callable[[str], None] | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.setWindowTitle("Detalle de sesión OpenCode")
        self.resize(640, 560)
        self._on_open_session = on_open_session

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 16)
        layout.setSpacing(10)

        heading = QLabel(
            str(session.get("title") or "(sin título)"))
        heading.setObjectName("heading")
        heading.setWordWrap(True)
        layout.addWidget(heading)

        if error:
            banner = QLabel(f"No se pudo ampliar el detalle: {error}")
            banner.setWordWrap(True)
            banner.setObjectName("muted")
            layout.addWidget(banner)

        layout.addWidget(self._build_summary(session))
        layout.addWidget(self._build_tools(detail))
        layout.addWidget(self._build_todos(detail))
        layout.addWidget(self._build_files(detail))
        layout.addWidget(self._build_related(detail))

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        layout.addWidget(buttons)

    # ------------------------------------------------------------------
    # Sections
    # ------------------------------------------------------------------
    def _build_summary(self, session: dict[str, Any]) -> QGroupBox:
        group = QGroupBox("Resumen")
        form = QFormLayout(group)
        form.addRow("Proyecto:", self._label(
            str(session.get("project") or PLACEHOLDER)))
        form.addRow("Directorio:", self._label(
            str(session.get("directory") or PLACEHOLDER)))
        model = str(session.get("model_id") or PLACEHOLDER)
        provider = session.get("provider_id")
        variant = session.get("model_variant")
        if provider:
            model += f" ({provider})"
        if variant:
            model += f" [{variant}]"
        form.addRow("Modelo:", self._label(model))
        form.addRow("Agente:", self._label(
            str(session.get("agent") or PLACEHOLDER)))
        form.addRow("Creada:", self._label(
            _format_clock(session.get("created_at"))))
        form.addRow("Actualizada:", self._label(
            _format_clock(session.get("updated_at"))))
        form.addRow("Duración:", self._label(
            _format_duration_estimate(session)))
        form.addRow("Tokens entrada:", self._label(
            _format_tokens(session.get("tokens_input"))))
        form.addRow("Tokens salida:", self._label(
            _format_tokens(session.get("tokens_output"))))
        form.addRow("Tokens razonamiento:", self._label(
            _format_tokens(session.get("tokens_reasoning"))))
        form.addRow("Caché lectura:", self._label(
            _format_tokens(session.get("tokens_cache_read"))))
        form.addRow("Caché escritura:", self._label(
            _format_tokens(session.get("tokens_cache_write"))))
        form.addRow("Coste estimado:", self._label(
            _format_cost(session.get("cost_estimate"))))
        note = QLabel(COST_LABEL)
        note.setObjectName("muted")
        note.setWordWrap(True)
        form.addRow(note)
        id_edit = QLineEdit(str(session.get("id") or ""))
        id_edit.setReadOnly(True)
        form.addRow("ID de sesión:", id_edit)
        return group

    def _build_tools(self, detail: dict[str, Any] | None) -> QGroupBox:
        group = QGroupBox("Herramientas utilizadas")
        layout = QVBoxLayout(group)
        tools = detail.get("tools") if detail else None
        if tools is None:
            layout.addWidget(self._label(NO_DATA))
            return group
        if not tools:
            layout.addWidget(self._label(
                "Sin operaciones de herramientas registradas."))
            return group
        total = detail.get("tool_ops") if detail else None
        summary = QLabel(f"{total if total is not None else '—'} "
                         "operaciones en total")
        summary.setObjectName("muted")
        layout.addWidget(summary)
        table = QTableWidget(len(tools), 3)
        table.setHorizontalHeaderLabels(
            ["Herramienta", "Invocaciones", "%"])
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(
            table.EditTrigger.NoEditTriggers)
        table.setSelectionMode(
            table.SelectionMode.NoSelection)
        table.setShowGrid(False)
        for row, entry in enumerate(tools):
            table.setItem(row, 0, QTableWidgetItem(
                str(entry.get("tool") or PLACEHOLDER)))
            count_item = QTableWidgetItem(
                _format_tokens(entry.get("count")))
            count_item.setTextAlignment(
                Qt.AlignmentFlag.AlignRight
                | Qt.AlignmentFlag.AlignVCenter)
            table.setItem(row, 1, count_item)
            percent = entry.get("percent")
            percent_text = PLACEHOLDER
            if isinstance(percent, (int, float)) and not isinstance(
                    percent, bool):
                percent_text = f"{percent:.1f} %"
            percent_item = QTableWidgetItem(percent_text)
            percent_item.setTextAlignment(
                Qt.AlignmentFlag.AlignRight
                | Qt.AlignmentFlag.AlignVCenter)
            table.setItem(row, 2, percent_item)
        table.resizeColumnsToContents()
        table.setMaximumHeight(160)
        layout.addWidget(table)
        return group

    def _build_todos(self, detail: dict[str, Any] | None) -> QGroupBox:
        group = QGroupBox("Tareas internas de OpenCode")
        layout = QVBoxLayout(group)
        hint = QLabel("Estados de las tareas internas de la sesión "
                      "(distintas de las tareas manuales de DevHub). "
                      "El contenido no se muestra por privacidad.")
        hint.setObjectName("muted")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        todos = detail.get("todos") if detail else None
        if todos is None:
            layout.addWidget(self._label(NO_DATA))
            return group
        form = QFormLayout()
        form.addRow("Total:", self._label(
            _format_tokens(todos.get("total"))))
        form.addRow("Completadas:", self._label(
            _format_tokens(todos.get("completed"))))
        form.addRow("En curso:", self._label(
            _format_tokens(todos.get("in_progress"))))
        form.addRow("Pendientes:", self._label(
            _format_tokens(todos.get("pending"))))
        form.addRow("Canceladas:", self._label(
            _format_tokens(todos.get("cancelled"))))
        layout.addLayout(form)
        return group

    def _build_files(self, detail: dict[str, Any] | None) -> QGroupBox:
        group = QGroupBox("Archivos afectados")
        layout = QVBoxLayout(group)
        files = detail.get("files") if detail else None
        if files and files.get("available"):
            entries = files.get("files") or []
            layout.addWidget(QLabel(
                f"{len(entries)} archivo(s) afectado(s)."))
            for entry in entries:
                layout.addWidget(self._label(
                    str(entry.get("path") or PLACEHOLDER)))
        else:
            layout.addWidget(self._label(
                "No disponible: sin acceso local al diff de la sesión "
                "(requiere el servidor de OpenCode en ejecución)."))
        return group

    def _build_related(self, detail: dict[str, Any] | None) -> QGroupBox:
        group = QGroupBox("Sesiones relacionadas")
        layout = QVBoxLayout(group)
        parent = detail.get("parent") if detail else None
        children = detail.get("children") if detail else None
        if parent is None and not children:
            if detail is None:
                layout.addWidget(self._label(NO_DATA))
            else:
                layout.addWidget(self._label(
                    "Sin sesión padre ni sesiones hijas."))
            return group
        if parent:
            row = QHBoxLayout()
            row.addWidget(QLabel("Padre:"))
            button = QPushButton(
                str(parent.get("title") or parent.get("id")))
            button.setToolTip(f"Abrir sesión {parent.get('id')}")
            button.clicked.connect(
                lambda _checked=False,
                sid=str(parent.get("id")): self._open_related(sid))
            row.addWidget(button, 1)
            layout.addLayout(row)
        if children:
            layout.addWidget(QLabel(
                f"Sesiones hijas ({len(children)}):"))
            for child in children:
                button = QPushButton(
                    str(child.get("title") or child.get("id")))
                button.setToolTip(f"Abrir sesión {child.get('id')}")
                button.clicked.connect(
                    lambda _checked=False,
                    sid=str(child.get("id")): self._open_related(sid))
                layout.addWidget(button)
        elif parent:
            layout.addWidget(self._label("Sin sesiones hijas."))
        return group

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def _open_related(self, session_id: str) -> None:
        if not session_id or self._on_open_session is None:
            return
        self.accept()
        self._on_open_session(session_id)

    @staticmethod
    def _label(text: str) -> QLabel:
        label = QLabel(text)
        label.setWordWrap(True)
        label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse)
        return label
