"""Independent visual components for the Tasks redesign (Fase 1).

Purely presentational gallery pieces: no business logic, no ``core``
imports, no IO and no persistence. They are reviewed in an isolated
demo before being wired into the real tab (Fase 2).

Styling contract: every widget sets an ``objectName`` whose rules live
in ``ui.theme`` under the "Tasks redesign: scoped components" block.
No base selector is touched, so Dashboard / Vault / Ocio render
exactly as before.
"""

from __future__ import annotations

from typing import Sequence

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QStyledItemDelegate,
    QTableWidget,
    QVBoxLayout,
    QWidget,
)

# Role used to carry the status key for StatusPillDelegate. DisplayRole
# stays human-readable; the key never leaks into visible text.
STATUS_ROLE = Qt.ItemDataRole.UserRole + 1

# Fallback pill when a key has no entry in the meta mapping.
_FALLBACK = ("—", "#9a9aa4", "#2b2b2e", "#47474f")

#: Thresholds shared by UsageMeter: <70 ok, 70-89 warn, >=90 crit.
WARN_AT = 70
CRIT_AT = 90


class StatusPillDelegate(QStyledItemDelegate):
    """Paints a status cell as a rounded pill (no emoji).

    ``meta`` maps a status key to ``(label, foreground, background,
    border)`` hex colours. The key is read from ``STATUS_ROLE`` so the
    visible text can stay clean.
    """

    def __init__(
        self,
        meta: dict[str, tuple[str, str, str, str]],
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self._meta = {
            key: (
                label,
                QColor(fg),
                QColor(bg),
                QColor(border),
            )
            for key, (label, fg, bg, border) in meta.items()
        }

    def paint(self, painter, option, index) -> None:  # noqa: N802 - Qt API
        key = index.data(STATUS_ROLE)
        if key is None:
            key = index.data(Qt.ItemDataRole.DisplayRole)
        label, fg, bg, border = self._meta.get(
            str(key),
            (_FALLBACK[0], QColor(_FALLBACK[1]), QColor(_FALLBACK[2]),
             QColor(_FALLBACK[3])),
        )

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = option.rect.adjusted(8, 5, -8, -5)
        radius = max(4.0, rect.height() / 2.0)
        painter.setPen(QPen(border, 1))
        painter.setBrush(bg)
        painter.drawRoundedRect(rect, radius, radius)

        painter.setPen(fg)
        font = painter.font()
        font.setBold(True)
        font.setPointSize(max(8, font.pointSize() - 1))
        painter.setFont(font)
        elided = painter.fontMetrics().elidedText(
            str(label), Qt.TextElideMode.ElideRight, max(0, rect.width() - 16)
        )
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, elided)
        painter.restore()

    def sizeHint(self, option, index):  # noqa: N802 - Qt API
        size = super().sizeHint(option, index)
        size.setHeight(max(size.height(), 34))
        return size


class KpiChip(QPushButton):
    """Checkable status counter used as a quick filter.

    Text is ``"<count> <label>"``; the tone is conveyed by the left
    accent bar (no emoji, no colour-only meaning). ``tone`` is one of
    ``info`` / ``success`` / ``warning`` / ``danger`` / ``neutral``.
    """

    def __init__(
        self,
        label: str,
        count: int = 0,
        tone: str = "neutral",
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self._label = label
        self.setObjectName("kpiChip")
        self.setCheckable(True)
        self.setSizePolicy(
            QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed
        )
        self.set_tone(tone)
        self.set_count(count)

    def set_tone(self, tone: str) -> None:
        self.setProperty("tone", tone)
        self.style().unpolish(self)
        self.style().polish(self)

    def set_count(self, count: int) -> None:
        self._count = int(count)
        self.setText(f"{self._count}  {self._label}")


class SectionSwitcher(QFrame):
    """Two-option segmented control replacing nested tab widgets."""

    sectionChanged = Signal(int)

    def __init__(
        self,
        sections: Sequence[str],
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.setObjectName("segmentBar")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(4)

        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._buttons: list[QPushButton] = []
        for position, name in enumerate(sections):
            button = QPushButton(str(name))
            button.setObjectName("segmentButton")
            button.setCheckable(True)
            button.setSizePolicy(
                QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed
            )
            self._group.addButton(button, position)
            layout.addWidget(button)
            self._buttons.append(button)
        self._group.idClicked.connect(self.sectionChanged.emit)
        if self._buttons:
            self._buttons[0].setChecked(True)

    def set_counts(self, counts: dict[int, int]) -> None:
        """Append ``(n)`` counters to section labels, e.g. ``Tareas (14)``."""
        for position, button in enumerate(self._buttons):
            base = button.text().split(" (")[0]
            if position in counts:
                button.setText(f"{base} ({counts[position]})")
            else:
                button.setText(base)

    def set_section(self, position: int) -> None:
        if 0 <= position < len(self._buttons):
            self._buttons[position].setChecked(True)
            self.sectionChanged.emit(position)


class StatStrip(QFrame):
    """Single-row strip of ``value / caption`` statistics (no cards)."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("statStrip")
        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(14, 8, 14, 8)
        self._layout.setSpacing(14)

    def set_stats(self, stats: Sequence[tuple[str, str, str]]) -> None:
        """Replace content with ``(value, caption, tooltip)`` triples."""
        while self._layout.count():
            child = self._layout.takeAt(0)
            widget = child.widget()
            if widget is not None:
                widget.deleteLater()
        for position, (value, caption, tooltip) in enumerate(stats):
            if position:
                separator = QFrame()
                separator.setObjectName("statSeparator")
                separator.setFrameShape(QFrame.Shape.VLine)
                separator.setFrameShadow(QFrame.Shadow.Plain)
                separator.setFixedWidth(1)
                self._layout.addWidget(separator)
            cell = QVBoxLayout()
            cell.setContentsMargins(0, 0, 0, 0)
            cell.setSpacing(1)
            value_label = QLabel(str(value))
            value_label.setObjectName("statValue")
            value_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            caption_label = QLabel(str(caption))
            caption_label.setObjectName("statCaption")
            caption_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            if tooltip:
                value_label.setToolTip(tooltip)
                caption_label.setToolTip(tooltip)
            cell.addWidget(value_label)
            cell.addWidget(caption_label)
            self._layout.addLayout(cell, 1)


class UsageMeter(QFrame):
    """One subscription window: name, percentage, bar and reset line.

    ``hero=True`` gives the monthly window more prominence (name and
    value share one row, taller bar, larger value). Secondary meters use
    a compact vertical arrangement (name above value) so they always fit
    in narrow columns without clipping any text. ``level`` (ok/warn/crit)
    follows ``WARN_AT``/``CRIT_AT`` and is exposed to QSS as a dynamic
    property.
    """

    def __init__(
        self,
        name: str,
        hero: bool = False,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.setObjectName("usageMeter")
        self._hero = hero

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(5 if hero else 4)

        self.name_label = QLabel(name)
        self.name_label.setObjectName(
            "usageNameHero" if hero else "usageName"
        )
        self.value_label = QLabel("—")
        self.value_label.setObjectName(
            "usageValueHero" if hero else "usageValue"
        )
        if hero:
            top = QHBoxLayout()
            top.setContentsMargins(0, 0, 0, 0)
            top.setSpacing(8)
            top.addWidget(self.name_label)
            top.addStretch(1)
            top.addWidget(self.value_label)
            layout.addLayout(top)
        else:
            layout.addWidget(self.name_label)
            layout.addWidget(self.value_label)

        self.bar = QProgressBar()
        self.bar.setObjectName("usageMeter")
        self.bar.setRange(0, 100)
        self.bar.setValue(0)
        self.bar.setTextVisible(False)
        self.bar.setProperty("hero", hero)
        self.bar.setProperty("level", "ok")
        layout.addWidget(self.bar)

        self.reset_label = QLabel("—")
        self.reset_label.setObjectName("usageReset")
        layout.addWidget(self.reset_label)

    def set_values(
        self,
        used: int | None,
        remaining: int | None = None,
        reset_text: str = "",
        status: str = "ok",
    ) -> None:
        if used is None:
            self.bar.setValue(0)
            self.value_label.setText("No disponible")
            self.reset_label.setText(
                f"Reinicio: {reset_text or 'no disponible'}")
            self._set_level("ok")
            return
        used = max(0, min(100, int(used)))
        self.bar.setValue(used)
        if remaining is None:
            self.value_label.setText(f"{used}% usado")
        else:
            self.value_label.setText(
                f"{used}% usado · {int(remaining)}% restante")
        extra = "" if status in ("ok", "desconocido") else f" ({status})"
        self.reset_label.setText(
            f"Reinicio: {reset_text or '—'}{extra}")
        if used >= CRIT_AT:
            self._set_level("crit")
        elif used >= WARN_AT:
            self._set_level("warn")
        else:
            self._set_level("ok")

    def _set_level(self, level: str) -> None:
        self.bar.setProperty("level", level)
        self.bar.style().unpolish(self.bar)
        self.bar.style().polish(self.bar)
        self.bar.update()


class FilterPanel(QFrame):
    """Collapsible container for secondary filters (project, code…)."""

    clearRequested = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("filterPanel")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 10, 12, 10)
        outer.setSpacing(8)

        self.grid = QHBoxLayout()
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(12)
        outer.addLayout(self.grid)

        footer = QHBoxLayout()
        footer.setContentsMargins(0, 0, 0, 0)
        footer.addStretch(1)
        self.clear_button = QPushButton("Limpiar filtros")
        self.clear_button.setObjectName("ghostButton")
        self.clear_button.clicked.connect(self.clearRequested.emit)
        footer.addWidget(self.clear_button)
        outer.addLayout(footer)

    def add_filter(self, caption: str, widget: QWidget) -> None:
        """Append a ``caption + widget`` pair to the panel row."""
        cell = QVBoxLayout()
        cell.setContentsMargins(0, 0, 0, 0)
        cell.setSpacing(4)
        label = QLabel(caption)
        label.setObjectName("sectionCaption")
        cell.addWidget(label)
        cell.addWidget(widget)
        self.grid.addLayout(cell, 1)


class EmptyState(QWidget):
    """Centered empty/filtered-out placeholder with optional action."""

    actionRequested = Signal()

    def __init__(
        self,
        title: str,
        hint: str,
        action_text: str = "",
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 30, 24, 30)
        layout.setSpacing(8)
        layout.addStretch(1)

        self.title_label = QLabel(title)
        self.title_label.setObjectName("emptyTitle")
        self.title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.title_label.setWordWrap(True)
        layout.addWidget(self.title_label)

        self.hint_label = QLabel(hint)
        self.hint_label.setObjectName("emptyHint")
        self.hint_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hint_label.setWordWrap(True)
        layout.addWidget(self.hint_label)

        self.action_button = QPushButton(action_text)
        self.action_button.setVisible(bool(action_text))
        self.action_button.clicked.connect(self.actionRequested.emit)
        button_row = QHBoxLayout()
        button_row.addStretch(1)
        button_row.addWidget(self.action_button)
        button_row.addStretch(1)
        layout.addLayout(button_row)
        layout.addStretch(1)


def make_compact_table(columns: Sequence[str]) -> QTableWidget:
    """Build a table preconfigured with the Tasks visual contract.

    34 px rows, no grid, right-aligned numerics handled by callers,
    single-row selection. The ``alternate-background-color`` QSS scoped
    to ``#taskTable`` neutralises alternation without touching the
    global table style.
    """
    table = QTableWidget(0, len(columns))
    table.setObjectName("taskTable")
    table.setHorizontalHeaderLabels(list(columns))
    table.verticalHeader().setVisible(False)
    table.verticalHeader().setDefaultSectionSize(34)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setSelectionBehavior(
        QAbstractItemView.SelectionBehavior.SelectRows
    )
    table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    table.setAlternatingRowColors(True)
    table.setShowGrid(False)
    table.setWordWrap(False)
    table.setTextElideMode(Qt.TextElideMode.ElideRight)
    table.horizontalHeader().setHighlightSections(False)
    return table


def sample_combo(items: Sequence[str]) -> QComboBox:
    """Small helper for the isolated demo (not wired to any logic)."""
    combo = QComboBox()
    for item in items:
        combo.addItem(item)
    return combo


class OpencodeTopZone(QFrame):
    """Two-column top zone for the OpenCode section (Fase 2).

    Holds a pre-built ``left`` widget (subscription consumption) and a
    ``right`` widget (activity status/summary/cost) separated by a 1 px
    divider. Below ``breakpoint`` px the single box layout switches from
    horizontal to vertical via ``setDirection``: widgets are never
    recreated, moved or reset, so filters, selection and data survive
    every orientation change.
    """

    def __init__(
        self,
        left: QWidget,
        right: QWidget,
        breakpoint: int = 940,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.setObjectName("opencodeTop")
        self._breakpoint = int(breakpoint)
        self._narrow = False

        from PySide6.QtWidgets import QBoxLayout

        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(12, 10, 12, 10)
        self._layout.setSpacing(10)
        self._layout.addWidget(left, 11)
        self._divider = QFrame()
        self._divider.setObjectName("statSeparator")
        self._divider.setFrameShape(QFrame.Shape.VLine)
        self._divider.setFrameShadow(QFrame.Shadow.Plain)
        self._divider.setFixedWidth(1)
        self._layout.addWidget(self._divider)
        self._layout.addWidget(right, 10)
        self._box = self._layout

    def is_narrow(self) -> bool:
        return self._narrow

    def set_narrow(self, narrow: bool) -> None:
        narrow = bool(narrow)
        if narrow == self._narrow:
            return
        self._narrow = narrow
        from PySide6.QtWidgets import QBoxLayout

        self._box.setDirection(
            QBoxLayout.Direction.TopToBottom
            if narrow
            else QBoxLayout.Direction.LeftToRight
        )
        self._divider.setVisible(not narrow)
