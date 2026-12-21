"""Grupo «Almacenamiento por unidades» del Dashboard.

Tabla de solo lectura: una fila por unidad con nombre/dispositivo,
punto de montaje, barra de ocupación con porcentaje, espacio libre
y capacidad total. Toda la fila es clicable y abre la raíz real de
la unidad. Sin QSS inline: solo ``objectName`` definidos en
``ui/theme.py``.
"""

from __future__ import annotations

import logging

from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QGroupBox,
    QHeaderView,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ui.theme import TEXT_MUTED


logger = logging.getLogger(__name__)
def _format_drive_size(num: Any) -> str:
    """Capacidad legible: enteros si >= 10, un decimal si < 10.

    Base 1024 con conversión automática MB/GB/TB y coma decimal.
    ``None``, negativos o inválidos → ``—`` (nunca se inventa).
    """
    try:
        size = int(num)
    except (TypeError, ValueError):
        return "—"
    if size < 0:
        return "—"
    value = float(size) / (1024.0 ** 2)
    for unit in ("MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            if value >= 10:
                return f"{int(round(value))} {unit}"
            text = f"{value:.1f}".replace(".", ",")
            if text.endswith(",0"):
                text = text[:-2]
            return f"{text} {unit}"
        value /= 1024.0
    return "—"  # pragma: no cover - inalcanzable


class DrivesWidget(QGroupBox):
    """Tabla de unidades con apertura de su raíz en el explorador."""

    open_requested = Signal(str)

    def __init__(self, parent: QWidget | None = None):
        super().__init__("Almacenamiento por unidades", parent)
        self._drives: list[dict[str, Any]] = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 16, 14, 14)
        layout.setSpacing(8)

        self.table = QTableWidget()
        self.table.setColumnCount(5)
        self.table.setHorizontalHeaderLabels(
            ["Unidad", "Montaje", "Uso", "Libre", "Total"]
        )
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.table.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.table.setObjectName("drivesTable")
        # Toda la fila abre la unidad: mano + hover lo hacen evidente.
        try:
            self.table.setCursor(Qt.CursorShape.PointingHandCursor)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/drives_widget.py:__init__ fallo ignorado: %r", exc)
        self.table.setAccessibleName("Almacenamiento por unidades")
        self.table.setToolTip("Clic en una unidad para abrirla en el explorador")
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.table.setMinimumHeight(88)
        self.table.setMaximumHeight(150)
        self.table.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum
        )
        self.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum
        )
        try:
            vertical = self.table.verticalHeader()
            vertical.setDefaultSectionSize(32)
            vertical.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/drives_widget.py:__init__ fallo ignorado: %r", exc)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(1, 92)
        self.table.setColumnWidth(2, 118)
        self.table.setColumnWidth(3, 76)
        self.table.setColumnWidth(4, 76)
        try:
            self.table.cellClicked.connect(self._on_cell_clicked)
            self.table.cellDoubleClicked.connect(self._on_cell_clicked)
        except (RuntimeError, TypeError):
            pass
        layout.addWidget(self.table)

        self.empty_label = QLabel("Sin unidades accesibles")
        self.empty_label.setObjectName("muted")
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_label.setVisible(False)
        layout.addWidget(self.empty_label)

        self.status_label = QLabel("Cargando unidades…")
        self.status_label.setObjectName("muted")
        self.status_label.setWordWrap(True)
        self.status_label.setVisible(True)
        layout.addWidget(self.status_label)

    # ------------------------------------------------------------------
    # Datos
    # ------------------------------------------------------------------
    def set_drives(self, drives: list[Any]) -> None:
        """Sustituye las filas (acepta DriveInfo o dicts). Nunca lanza."""
        try:
            rows = [self._as_dict(d) for d in (drives or [])]
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/drives_widget.py:set_drives fallo ignorado: %r", exc)
            rows = []
        self._drives = rows
        try:
            # Tope por nº de filas (cabecera ~38 + 32/fila, máx. 190):
            # con 1-2 unidades la tabla no estira a su sizeHint de 192.
            self.table.setMaximumHeight(
                max(88, min(190, 38 + 32 * len(rows)))
            )
            self.table.setRowCount(len(rows))
            for row, drive in enumerate(rows):
                self._fill_row(row, drive)
            has_rows = len(rows) > 0
            self.table.setVisible(has_rows)
            self.empty_label.setVisible(not has_rows)
            self.clear_status()
            try:
                self.table.setAccessibleDescription(
                    f"{len(rows)} unidades detectadas"
                )
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/drives_widget.py:set_drives fallo ignorado: %r", exc)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/drives_widget.py:set_drives fallo ignorado: %r", exc)

    def set_error(self, message: str) -> None:
        """Estado informativo ante fallo global (conserva filas)."""
        try:
            text = str(message or "").strip() or "No se pudieron leer las unidades."
            self.status_label.setText(text)
            self.status_label.setVisible(True)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/drives_widget.py:set_error fallo ignorado: %r", exc)

    def clear_status(self) -> None:
        try:
            self.status_label.setText("")
            self.status_label.setVisible(False)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/drives_widget.py:clear_status fallo ignorado: %r", exc)

    @staticmethod
    def _as_dict(drive: Any) -> dict[str, Any]:
        if isinstance(drive, dict):
            return dict(drive)
        to_dict = getattr(drive, "to_dict", None)
        if callable(to_dict):
            try:
                data = to_dict()
                if isinstance(data, dict):
                    return dict(data)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/drives_widget.py:_as_dict fallo ignorado: %r", exc)
        return {}

    # ------------------------------------------------------------------
    # Render
    # ------------------------------------------------------------------
    def _fill_row(self, row: int, drive: dict[str, Any]) -> None:
        available = bool(drive.get("available", True))
        device = str(drive.get("device") or "")
        mount = str(drive.get("mount") or "")
        label = drive.get("label")
        fstype = str(drive.get("fstype") or "")
        if label:
            # Solo la etiqueta: el dispositivo va en el tooltip. Con
            # «Demo (/dev/sda1)» la columna Unidad se elidía siempre
            # en la columna derecha estrecha del Dashboard.
            unit_text = str(label)
        else:
            unit_text = device or mount or "—"
        muted = QBrush(QColor(TEXT_MUTED))

        def item(text: str, tooltip: str | None = None) -> QTableWidgetItem:
            it = QTableWidgetItem(str(text))
            it.setTextAlignment(
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
            )
            if not available:
                it.setForeground(muted)
            if tooltip:
                it.setToolTip(tooltip)
            return it

        used = drive.get("used")
        free = drive.get("free")
        total = drive.get("total")
        used_text = _format_drive_size(used) if available else "—"
        free_text = _format_drive_size(free) if available else "—"
        total_text = _format_drive_size(total) if available else "—"
        if available:
            tooltip = f"{device}\n{mount}"
            if fstype:
                tooltip += f"\n{fstype}"
            tooltip += (
                f"\nUsado: {used_text} · Libre: {free_text}"
                f" · Total: {total_text}"
                "\nClic para abrir en el explorador"
            )
        else:
            tooltip = f"{device or mount}\nNo disponible"
        self.table.setItem(row, 0, item(unit_text, tooltip=tooltip))
        self.table.setItem(row, 1, item(mount or "—", tooltip=tooltip))

        # Columna Uso: barra + porcentaje.
        try:
            percent = drive.get("percent")
            value = int(round(float(percent))) if percent is not None else 0
            value = max(0, min(100, value))
        except (TypeError, ValueError):
            value = 0
            percent = None
        bar = QProgressBar()
        bar.setObjectName("driveBar")
        bar.setRange(0, 100)
        bar.setValue(value if available else 0)
        bar.setTextVisible(False)
        if available and percent is not None:
            level = "crit" if value >= 95 else "warn" if value >= 85 else "ok"
        else:
            level = "ok"
        bar.setProperty("level", level)
        bar.setToolTip(tooltip)
        try:
            bar.setAccessibleName(f"Uso de {unit_text}: {value}%")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/drives_widget.py:_fill_row fallo ignorado: %r", exc)
        if not available:
            usage = "No disponible"
        elif percent is None:
            usage = "—"
        else:
            usage = f"{value}%"
        caption = QLabel(usage)
        caption.setObjectName("muted")
        caption.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        caption.setToolTip(tooltip)
        cell = QWidget()
        # Una sola línea: barra + % a la derecha (antes el % quedaba
        # bajo la barra y se truncaba en filas estrechas).
        cell_layout = QHBoxLayout(cell)
        cell_layout.setContentsMargins(4, 4, 4, 4)
        cell_layout.setSpacing(8)
        cell_layout.addWidget(bar, 1)
        cell_layout.addWidget(caption)
        # La celda entera debe ser clicable: la barra/etiqueta no
        # consumen el ratón, el clic llega al QTableWidget.
        for widget in (cell, bar, caption):
            try:
                widget.setAttribute(
                    Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
                )
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/drives_widget.py:_fill_row fallo ignorado: %r", exc)
        self.table.setCellWidget(row, 2, cell)

        free_item = item(free_text, tooltip=tooltip)
        free_item.setTextAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        self.table.setItem(row, 3, free_item)

        total_item = item(total_text, tooltip=tooltip)
        total_item.setTextAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        self.table.setItem(row, 4, total_item)

    # ------------------------------------------------------------------
    # Interacción
    # ------------------------------------------------------------------
    def _on_cell_clicked(self, row: int, _column: int) -> None:
        self.open_drive(row)

    def open_drive(self, row: int) -> bool:
        """Abre la raíz de la fila indicada. Devuelve éxito."""
        try:
            if row < 0 or row >= len(self._drives):
                return False
            drive = self._drives[row]
            if not bool(drive.get("available", True)):
                self.set_error("Unidad no disponible.")
                return False
            mount = str(drive.get("mount") or "")
            if not mount:
                self.set_error("Unidad sin punto de montaje.")
                return False
            from core.platform_utils import open_path_in_explorer

            try:
                opened = bool(open_path_in_explorer(mount))
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/drives_widget.py:open_drive fallo ignorado: %r", exc)
                opened = False
            if opened:
                self.clear_status()
                try:
                    self.open_requested.emit(mount)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/drives_widget.py:open_drive fallo ignorado: %r", exc)
                return True
            self.set_error(f"No se pudo abrir {mount}.")
            return False
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/drives_widget.py:open_drive fallo ignorado: %r", exc)
            try:
                self.set_error("No se pudo abrir la unidad.")
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/drives_widget.py:open_drive fallo ignorado: %r", exc)
            return False
