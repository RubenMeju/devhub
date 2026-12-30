"""Modelo y proxy Qt de la tabla de procesos del Dashboard/Administrador.

``ProcessTableModel`` actualiza las filas por PID en su sitio (sin
``reset`` salvo la carga inicial) para conservar la selección y el
scroll entre ticks de 1,5 s; ``ProcessFilterProxy`` aporta filtro por
texto (nombre, PID, usuario o estado) y ordenación numérica real por
columna.
"""

from __future__ import annotations

import logging
from typing import Any

from PySide6.QtCore import (
    QAbstractTableModel,
    QModelIndex,
    QObject,
    QPersistentModelIndex,
    QSortFilterProxyModel,
    Qt,
)
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import QTableView

from ui.theme import TEXT_MUTED, WARNING

logger = logging.getLogger(__name__)

#: Rol para que el proxy ordene por valor real y no por el texto visible.
SORT_ROLE = Qt.ItemDataRole.UserRole

COL_NAME = 0
COL_PID = 1
COL_CPU = 2
COL_MEMORY = 3
COL_MEMORY_PCT = 4
COL_USER = 5
COL_STATUS = 6
COL_THREADS = 7
COL_GPU = 8

COLUMNS: tuple[str, ...] = (
    "Proceso",
    "PID",
    "CPU %",
    "RAM",
    "RAM %",
    "Usuario",
    "Estado",
    "Hilos",
    "GPU",
)
_KEYS: tuple[str, ...] = (
    "name",
    "pid",
    "cpu_percent",
    "memory_gb",
    "memory_percent",
    "username",
    "status",
    "num_threads",
    "gpu_memory_gb",
)
_RIGHT_ALIGNED = frozenset(
    {
        COL_PID,
        COL_CPU,
        COL_MEMORY,
        COL_MEMORY_PCT,
        COL_THREADS,
        COL_GPU,
    }
)

_STATUS_LABELS: dict[str, str] = {
    "running": "En ejecución",
    "sleeping": "Durmiendo",
    "disk-sleep": "Espera disco",
    "idle": "Inactivo",
    "stopped": "Detenido",
    "tracing-stop": "Depurando",
    "zombie": "Zombi",
    "dead": "Muerto",
    "waking": "Despertando",
    "wired": "Residente",
    "paging": "Paginando",
}


def _as_float(value: Any) -> float:
    try:
        return max(0.0, float(value))
    except (TypeError, ValueError):
        return 0.0


def _as_int(value: Any) -> int:
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


def format_cpu(value: Any) -> str:
    return f"{_as_float(value):.1f} %"


def format_memory_gb(value: Any) -> str:
    gb = _as_float(value)
    if gb <= 0.0:
        return "0 MB"
    if gb >= 1.0:
        return f"{gb:.2f} GB"
    return f"{gb * 1024.0:.0f} MB"


def format_percent(value: Any) -> str:
    return f"{_as_float(value):.1f} %"


def format_gpu_memory(value: Any) -> str:
    gb = _as_float(value)
    return format_memory_gb(gb) if gb > 0.0 else "—"


def status_label(value: Any) -> str:
    raw = str(value or "").strip()
    if not raw:
        return "—"
    return _STATUS_LABELS.get(raw.lower(), raw)


class ProcessTableModel(QAbstractTableModel):
    """Filas de procesos actualizadas por PID en su sitio."""

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._rows: list[dict[str, Any]] = []

    def rowCount(self, parent: QModelIndex | QPersistentModelIndex = QModelIndex()) -> int:
        if parent.isValid():
            return 0
        return len(self._rows)

    def columnCount(self, parent: QModelIndex | QPersistentModelIndex = QModelIndex()) -> int:
        if parent.isValid():
            return 0
        return len(COLUMNS)

    def headerData(
        self,
        section: int,
        orientation: Qt.Orientation,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> Any:
        if (
            orientation == Qt.Orientation.Horizontal
            and int(role) == int(Qt.ItemDataRole.DisplayRole)
            and 0 <= section < len(COLUMNS)
        ):
            return COLUMNS[section]
        if (
            orientation == Qt.Orientation.Horizontal
            and int(role) == int(Qt.ItemDataRole.TextAlignmentRole)
            and 0 <= section < len(COLUMNS)
        ):
            if section in _RIGHT_ALIGNED:
                return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            return int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        return None

    def data(  # noqa: C901 - tabla con muchas columnas/roles en un solo punto
        self,
        index: QModelIndex | QPersistentModelIndex,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> Any:
        if not index.isValid():
            return None
        row = index.row()
        column = index.column()
        if row < 0 or row >= len(self._rows):
            return None
        if column < 0 or column >= len(_KEYS):
            return None
        item = self._rows[row]
        key = _KEYS[column]
        role_int = int(role)
        if role_int == int(Qt.ItemDataRole.DisplayRole):
            return self._display_value(key, item)
        if role_int == int(SORT_ROLE):
            return self._sort_value(key, item)
        if role_int == int(Qt.ItemDataRole.TextAlignmentRole):
            if column in _RIGHT_ALIGNED:
                return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            return int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        if role_int == int(Qt.ItemDataRole.ToolTipRole):
            return self._tooltip(item)
        if role_int == int(Qt.ItemDataRole.ForegroundRole):
            if key == "cpu_percent" and _as_float(item.get(key)) >= 75.0:
                return QBrush(QColor(WARNING))
            if key == "status" and str(item.get(key) or "") in {"zombie", "dead"}:
                return QBrush(QColor(TEXT_MUTED))
        return None

    def flags(self, index: QModelIndex | QPersistentModelIndex) -> Qt.ItemFlag:
        if not index.isValid():
            return Qt.ItemFlag.NoItemFlags
        return Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable

    @staticmethod
    def _display_value(key: str, item: dict[str, Any]) -> str:
        value = item.get(key)
        if key == "name":
            return str(value or f"PID {item.get('pid') or '?'}")
        if key == "pid":
            return str(_as_int(value))
        if key == "cpu_percent":
            return format_cpu(value)
        if key == "memory_gb":
            return format_memory_gb(value)
        if key == "memory_percent":
            return format_percent(value)
        if key == "username":
            return str(value or "—")
        if key == "status":
            return status_label(value)
        if key == "num_threads":
            return str(_as_int(value))
        if key == "gpu_memory_gb":
            return format_gpu_memory(value)
        return "" if value is None else str(value)

    @staticmethod
    def _sort_value(key: str, item: dict[str, Any]) -> Any:
        value = item.get(key)
        if key in {"name", "username"}:
            return str(value or "").lower()
        if key == "status":
            return status_label(value).lower()
        if key in {"pid", "num_threads"}:
            return _as_int(value)
        return _as_float(value)

    @staticmethod
    def _tooltip(item: dict[str, Any]) -> str:
        name = str(item.get("name") or "PID")
        pid = _as_int(item.get("pid"))
        ppid = _as_int(item.get("ppid"))
        user = str(item.get("username") or "—")
        status = status_label(item.get("status"))
        cpu = format_cpu(item.get("cpu_percent"))
        memory = format_memory_gb(item.get("memory_gb"))
        memory_pct = format_percent(item.get("memory_percent"))
        threads = _as_int(item.get("num_threads"))
        lines = [
            f"{name} (PID {pid}, PPID {ppid})",
            f"Usuario: {user} · Estado: {status}",
            f"CPU: {cpu} · RAM: {memory} ({memory_pct}) · Hilos: {threads}",
        ]
        gpu = _as_float(item.get("gpu_memory_gb"))
        if gpu > 0.0:
            lines.append(f"GPU: {format_memory_gb(gpu)}")
        return "\n".join(lines)

    def set_processes(self, processes: Any) -> None:
        """Sincroniza las filas con una lista de dicts de procesos."""
        incoming: dict[int, dict[str, Any]] = {}
        try:
            raw_iter = list(processes or [])
        except TypeError:
            raw_iter = []
        for raw in raw_iter:
            if not isinstance(raw, dict):
                continue
            try:
                pid = int(raw.get("pid") or 0)
            except (TypeError, ValueError):
                continue
            if pid <= 0 or pid in incoming:
                continue
            item = dict(raw)
            item["pid"] = pid
            incoming[pid] = item

        if not self._rows:
            if not incoming:
                return
            self.beginResetModel()
            self._rows = list(incoming.values())
            self.endResetModel()
            return

        # Quitar los procesos desaparecidos (de abajo arriba).
        for row in range(len(self._rows) - 1, -1, -1):
            try:
                pid = int(self._rows[row].get("pid") or 0)
            except (TypeError, ValueError):
                pid = 0
            if pid not in incoming:
                self.beginRemoveRows(QModelIndex(), row, row)
                del self._rows[row]
                self.endRemoveRows()

        known: set[int] = set()
        for row in range(len(self._rows)):
            try:
                pid = int(self._rows[row].get("pid") or 0)
            except (TypeError, ValueError):
                pid = 0
            current_item: dict[str, Any] | None = incoming.get(pid)
            if current_item is None:
                continue
            known.add(pid)
            if current_item == self._rows[row]:
                continue
            self._rows[row] = current_item
            self.dataChanged.emit(
                self.index(row, 0),
                self.index(row, len(COLUMNS) - 1),
            )

        additions = [item for pid, item in incoming.items() if pid not in known]
        if additions:
            start = len(self._rows)
            self.beginInsertRows(QModelIndex(), start, start + len(additions) - 1)
            self._rows.extend(additions)
            self.endInsertRows()

    def process_at(self, row: int) -> dict[str, Any] | None:
        if 0 <= row < len(self._rows):
            return self._rows[row]
        return None

    def pids(self) -> list[int]:
        return [_as_int(item.get("pid")) for item in self._rows]


class ProcessFilterProxy(QSortFilterProxyModel):
    """Filtro por texto y ordenación por rol ``SORT_ROLE``."""

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._needle = ""
        self.setDynamicSortFilter(True)
        self.setSortRole(SORT_ROLE)

    def set_search_text(self, text: str) -> None:
        needle = str(text or "").strip().lower()
        if needle == self._needle:
            return
        self._needle = needle
        try:
            if hasattr(self, "beginFilterChange") and hasattr(self, "endFilterChange"):
                self.beginFilterChange()
                self.endFilterChange()
            else:
                self.invalidateFilter()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/process_model.py:set_search_text fallo ignorado: %r", exc)

    def filterAcceptsRow(
        self,
        source_row: int,
        source_parent: QModelIndex | QPersistentModelIndex,
    ) -> bool:
        if not self._needle:
            return True
        model = self.sourceModel()
        getter = getattr(model, "process_at", None)
        if not callable(getter):
            return True
        item = getter(source_row)
        if not isinstance(item, dict):
            return False
        haystack = " ".join(
            (
                str(item.get("name") or ""),
                str(item.get("pid") or ""),
                str(item.get("username") or ""),
                str(item.get("status") or ""),
                status_label(item.get("status")),
            )
        ).lower()
        return self._needle in haystack


def selected_processes(view: QTableView) -> list[dict[str, Any]]:
    """Devuelve los procesos de las filas seleccionadas (sin duplicados)."""
    try:
        selection = view.selectionModel()
        model = view.model()
    except Exception:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        return []
    if selection is None or model is None:
        return []
    result: list[dict[str, Any]] = []
    seen: set[int] = set()
    try:
        indexes = selection.selectedRows(0)
    except Exception:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        return []
    for index in indexes:
        try:
            source_index = (
                model.mapToSource(index) if isinstance(model, QSortFilterProxyModel) else index
            )
            source_model = source_index.model()
            getter = getattr(source_model, "process_at", None)
            if not callable(getter):
                continue
            item = getter(source_index.row())
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/process_model.py:selected_processes fallo ignorado: %r", exc)
            continue
        if not isinstance(item, dict):
            continue
        pid = _as_int(item.get("pid"))
        if pid <= 0 or pid in seen:
            continue
        seen.add(pid)
        result.append(item)
    return result
