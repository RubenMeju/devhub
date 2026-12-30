"""Administrador de procesos: lista completa, filtro, orden y acciones.

Ventana no modal que consume los mismos snapshots del ``MonitorThread``
que el Dashboard (sin un segundo sondeo). Permite ordenar por cualquier
columna, filtrar por nombre/PID/usuario/estado y terminar procesos con
confirmación; si un proceso no responde al cierre ordenado se ofrece
«Forzar cierre».
"""

from __future__ import annotations

import logging
from typing import Any

from PySide6.QtCore import QItemSelectionModel, Qt, Signal
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from core.process_actions import protected_reason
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

logger = logging.getLogger(__name__)

#: Anchos iniciales de columnas no elásticas (px).
_COLUMN_WIDTHS: tuple[tuple[int, int], ...] = (
    (COL_PID, 70),
    (COL_CPU, 78),
    (COL_MEMORY, 92),
    (COL_MEMORY_PCT, 68),
    (COL_USER, 112),
    (COL_STATUS, 108),
    (COL_THREADS, 58),
    (COL_GPU, 84),
)


class ProcessManagerDialog(QDialog):
    """Ventana de gestión de procesos en vivo (no modal)."""

    #: Pide al Dashboard un refresco inmediato tras terminar algo.
    refresh_requested = Signal()
    #: La ventana se mostró (True) u ocultó/cerró (False): permite al
    #: shell mantener vivo el monitor aunque el Dashboard no se vea.
    visibility_changed = Signal(bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Administrador de procesos")
        self.setModal(False)
        self.setMinimumSize(760, 460)
        self.resize(960, 600)
        self.setSizeGripEnabled(True)
        self._busy = False
        self._model = ProcessTableModel(self)
        self._proxy = ProcessFilterProxy(self)
        self._proxy.setSourceModel(self._model)
        self._controller = ProcessActionController(self, self._on_refresh_needed)
        self._controller.busy_changed.connect(self._on_busy_changed)
        self._build_ui()
        self._update_actions()
        try:
            app = QApplication.instance()
            if app is not None:
                app.aboutToQuit.connect(self.shutdown)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/process_manager_dialog.py:<módulo> fallo ignorado: %r", exc)

    # ------------------------------------------------------------------
    # Construcción
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)

        heading = QLabel("Administrador de procesos")
        heading.setObjectName("heading")
        layout.addWidget(heading)

        self.summary_label = QLabel("Esperando datos…")
        self.summary_label.setObjectName("muted")
        self.summary_label.setWordWrap(True)
        layout.addWidget(self.summary_label)

        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Buscar por nombre, PID o usuario…")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setAccessibleName("Filtrar procesos")
        self.search_edit.setMinimumWidth(240)
        self.search_edit.textChanged.connect(self._on_filter_changed)
        toolbar.addWidget(self.search_edit, 1)

        self.btn_terminate = QPushButton("Terminar proceso")
        self.btn_terminate.setObjectName("dangerButton")
        self.btn_terminate.setAccessibleName("Terminar el proceso seleccionado")
        self.btn_terminate.setEnabled(False)
        self.btn_terminate.clicked.connect(self._on_terminate_clicked)
        toolbar.addWidget(self.btn_terminate)
        layout.addLayout(toolbar)

        self.table = QTableView()
        self.table.setObjectName("processTable")
        self.table.setModel(self._proxy)
        self.table.setSortingEnabled(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.verticalHeader().setVisible(False)
        self.table.setAccessibleName("Lista de procesos del sistema")
        self.table.setToolTip(
            "Clic en una cabecera para ordenar · clic derecho para terminar o forzar el cierre"
        )
        try:
            vertical = self.table.verticalHeader()
            vertical.setDefaultSectionSize(26)
            vertical.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/process_manager_dialog.py:_build_ui fallo ignorado: %r", exc)

        header = self.table.horizontalHeader()
        header.setSectionResizeMode(COL_NAME, QHeaderView.ResizeMode.Stretch)
        header.setHighlightSections(False)
        for column, width in _COLUMN_WIDTHS:
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Interactive)
            self.table.setColumnWidth(column, width)
        self.table.sortByColumn(COL_CPU, Qt.SortOrder.DescendingOrder)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._show_context_menu)
        try:
            selection = self.table.selectionModel()
            if selection is not None:
                selection.selectionChanged.connect(self._on_selection_changed)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/process_manager_dialog.py:_build_ui fallo ignorado: %r", exc)
        try:
            from PySide6.QtGui import QShortcut

            shortcut = QShortcut(QKeySequence(QKeySequence.StandardKey.Delete), self.table)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(self._on_terminate_clicked)
            self._delete_shortcut = shortcut
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/process_manager_dialog.py:_build_ui fallo ignorado: %r", exc)
        layout.addWidget(self.table, 1)

        hint = QLabel(
            "Selecciona uno o varios procesos. «Terminar proceso» pide un "
            "cierre ordenado; si el proceso no responde se ofrecerá "
            "«Forzar cierre». DevHub y los procesos del sistema no se "
            "pueden terminar."
        )
        hint.setObjectName("muted")
        hint.setWordWrap(True)
        layout.addWidget(hint)

    # ------------------------------------------------------------------
    # Datos
    # ------------------------------------------------------------------
    def set_metrics(self, metrics: Any) -> None:
        """Actualiza la tabla y el resumen con un snapshot del monitor."""
        if not isinstance(metrics, dict):
            return
        processes = metrics.get("processes")
        try:
            self._model.set_processes(processes if isinstance(processes, list) else [])
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/process_manager_dialog.py:set_metrics fallo ignorado: %r", exc)
        self._update_summary(metrics)
        self._update_actions()

    def _update_summary(self, metrics: dict[str, Any]) -> None:
        try:
            processes = metrics.get("processes")
            if isinstance(processes, list):
                count = len(processes)
                total_cpu = 0.0
                for item in processes:
                    if not isinstance(item, dict):
                        continue
                    try:
                        total_cpu += max(0.0, float(item.get("cpu_percent") or 0.0))
                    except (TypeError, ValueError):
                        continue
                total_cpu = max(0.0, min(100.0, total_cpu))
            else:
                count = self._model.rowCount()
                total_cpu = 0.0
            try:
                ram_used = float(metrics.get("ram_used_gb") or 0.0)
                ram_total = float(metrics.get("ram_total_gb") or 0.0)
                ram_pct = float(metrics.get("ram_percent") or 0.0)
            except (TypeError, ValueError):
                ram_used = ram_total = ram_pct = 0.0
            parts = [f"{count} procesos", f"CPU total {total_cpu:.1f} %"]
            if ram_total > 0.0:
                parts.append(f"RAM {ram_used:.1f} / {ram_total:.1f} GB ({ram_pct:.0f} %)")
            self.summary_label.setText("  ·  ".join(parts))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/process_manager_dialog.py:_update_summary fallo ignorado: %r", exc)

    # ------------------------------------------------------------------
    # Selección y acciones
    # ------------------------------------------------------------------
    def _blocked_reason(self, targets: list[dict[str, Any]]) -> str | None:
        if self._busy:
            return "Espera a que termine la acción en curso."
        if not targets:
            return "Selecciona uno o varios procesos."
        for item in targets:
            reason = protected_reason(item.get("pid"))
            if reason is not None:
                return reason
        return None

    def _update_actions(self) -> None:
        try:
            targets = selected_processes(self.table)
            reason = self._blocked_reason(targets)
            self.btn_terminate.setEnabled(reason is None)
            if reason is None:
                self.btn_terminate.setToolTip(
                    "Pedir el cierre ordenado de los procesos seleccionados"
                )
            else:
                self.btn_terminate.setToolTip(reason)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/process_manager_dialog.py:_update_actions fallo ignorado: %r", exc)

    def _on_selection_changed(self, *_args: Any) -> None:
        self._update_actions()

    def _on_filter_changed(self, text: str) -> None:
        try:
            self._proxy.set_search_text(text)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/process_manager_dialog.py:_on_filter_changed fallo ignorado: %r", exc)
        self._update_actions()

    def _on_busy_changed(self, busy: bool) -> None:
        self._busy = bool(busy)
        self._update_actions()

    def _on_terminate_clicked(self, *_args: Any) -> None:
        targets = selected_processes(self.table)
        if not targets:
            return
        self._controller.request(targets, force=False)

    def _on_force_clicked(self, *_args: Any) -> None:
        targets = selected_processes(self.table)
        if not targets:
            return
        self._controller.request(targets, force=True)

    def _show_context_menu(self, pos: Any) -> None:
        try:
            index = self.table.indexAt(pos)
            if not index.isValid():
                return
            selection = self.table.selectionModel()
            if selection is not None and not selection.isSelected(index):
                selection.select(
                    index,
                    QItemSelectionModel.SelectionFlag.ClearAndSelect
                    | QItemSelectionModel.SelectionFlag.Rows,
                )
                self.table.setCurrentIndex(index)
            targets = selected_processes(self.table)
            if not targets:
                return
            blocked = self._blocked_reason(targets)
            menu = QMenu(self)
            act_terminate = menu.addAction("Terminar proceso")
            act_terminate.triggered.connect(self._on_terminate_clicked)
            act_force = menu.addAction("Forzar cierre")
            act_force.triggered.connect(self._on_force_clicked)
            act_terminate.setEnabled(blocked is None)
            act_force.setEnabled(blocked is None)
            if blocked is not None:
                menu.setToolTipsVisible(True)
                act_terminate.setToolTip(blocked)
                act_force.setToolTip(blocked)
            menu.exec(self.table.viewport().mapToGlobal(pos))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/process_manager_dialog.py:_show_context_menu fallo ignorado: %r", exc)

    def _on_refresh_needed(self) -> None:
        try:
            self.refresh_requested.emit()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/process_manager_dialog.py:_on_refresh_needed fallo ignorado: %r", exc)

    # ------------------------------------------------------------------
    # Ciclo de vida
    # ------------------------------------------------------------------
    def _emit_visibility(self, visible: bool) -> None:
        try:
            self.visibility_changed.emit(bool(visible))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/process_manager_dialog.py:_emit_visibility fallo ignorado: %r", exc)

    def showEvent(self, event: Any) -> None:  # noqa: N802 - Qt API
        super().showEvent(event)
        self._emit_visibility(True)

    def hideEvent(self, event: Any) -> None:  # noqa: N802 - Qt API
        super().hideEvent(event)
        self._emit_visibility(False)

    def shutdown(self) -> None:
        """Suelta workers pendientes al cerrar (reabrible después)."""
        try:
            self._controller.shutdown()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/process_manager_dialog.py:shutdown fallo ignorado: %r", exc)

    def closeEvent(self, event: Any) -> None:  # noqa: N802 - Qt API
        self.shutdown()
        try:
            self._update_actions()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/process_manager_dialog.py:closeEvent fallo ignorado: %r", exc)
        super().closeEvent(event)
