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

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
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
# Valores espejo de los tokens de ui.theme (TEXT_MUTED, SURFACE_ALT,
# BORDER_LIGHT): este módulo sigue sin import en tiempo de ejecución
# por contrato, así que al cambiar los tokens hay que actualizar aquí.
_FALLBACK = ("—", "#A8A8B3", "#121214", "#2A2A2E")

#: Thresholds kept for backward compatibility. The segmented usage
#: bar no longer encodes them with colour (consumed is always orange,
#: available always green); only status text may still mention them.
WARN_AT = 70
CRIT_AT = 90

#: Fixed segment colours for the subscription meters. They mirror the
#: ``WARNING`` (orange, consumed) and ``SUCCESS`` (green, available)
#: tokens in :mod:`ui.theme` so both modules stay in sync without a
#: runtime import (this module stays dependency-free by contract).
#: El track espeja SURFACE_ALT y su borde espeja BORDER.
USAGE_USED_COLOR = "#ffb020"
USAGE_AVAILABLE_COLOR = "#34c759"
USAGE_TRACK_COLOR = "#121214"
USAGE_TRACK_BORDER = "#1C1C20"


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


class _SegmentedBar(QWidget):
    """Two-segment horizontal bar: orange consumed + green available.

    Private paint-based widget (no animations). Proportions are exact
    fractions of the 0-100 total. Outer corners are rounded; the inner
    joint has no gap. ``remaining=None`` means "unknown": only the
    consumed segment is drawn over the neutral track, never invented.
    """

    USED_COLOR = QColor(USAGE_USED_COLOR)
    AVAILABLE_COLOR = QColor(USAGE_AVAILABLE_COLOR)
    TRACK_COLOR = QColor(USAGE_TRACK_COLOR)
    BORDER_COLOR = QColor(USAGE_TRACK_BORDER)

    def __init__(self, hero: bool = False,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("usageSegmentBar")
        self._hero = bool(hero)
        self._used = 0
        self._remaining: int | None = 0
        self._has_data = False
        self._min = 0
        self._max = 100
        self.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(10 if hero else 6)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, False)

    # -- QProgressBar-compatible read API (tests rely on it) ---------
    def setRange(self, minimum: int, maximum: int) -> None:  # noqa: N802
        self._min = int(minimum)
        self._max = int(maximum)

    def minimum(self) -> int:
        return self._min

    def maximum(self) -> int:
        return self._max

    def setValue(self, value: int) -> None:  # noqa: N802
        self.set_segments(int(value), self._remaining
                          if self._has_data else None,
                          has_data=self._has_data)

    def value(self) -> int:
        return int(self._used)

    # -- Segment API -------------------------------------------------
    def set_segments(self, used: int, remaining: int | None,
                     has_data: bool = True) -> None:
        self._used = max(0, min(100, int(used)))
        if remaining is None or isinstance(remaining, bool):
            self._remaining = None
        else:
            try:
                self._remaining = max(0, min(100, int(remaining)))
            except (TypeError, ValueError):
                self._remaining = None
        self._has_data = bool(has_data)
        self.update()

    def used_fraction(self) -> float:
        return self._used / 100.0 if self._has_data else 0.0

    def available_fraction(self) -> float:
        if not self._has_data or self._remaining is None:
            return 0.0
        return self._remaining / 100.0

    def used_color(self) -> QColor:
        return QColor(self.USED_COLOR)

    def available_color(self) -> QColor:
        return QColor(self.AVAILABLE_COLOR)

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt API
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = self.rect()
        if rect.width() <= 0 or rect.height() <= 0:
            painter.end()
            return
        radius = rect.height() / 2.0
        outer = QPainterPath()
        outer.addRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5),
                             radius, radius)
        # Track (neutral background).
        painter.fillPath(outer, self.TRACK_COLOR)
        if self._has_data:
            painter.save()
            painter.setClipPath(outer)
            split = rect.width() * (self._used / 100.0)
            left = rect.adjusted(0, 0, 0, 0)
            left.setRight(rect.left() + split)
            right = rect.adjusted(0, 0, 0, 0)
            right.setLeft(rect.left() + split)
            if left.width() > 0:
                painter.fillRect(left, self.USED_COLOR)
            if self._remaining is not None and right.width() > 0:
                painter.fillRect(right, self.AVAILABLE_COLOR)
            painter.restore()
        # Border.
        painter.setPen(QPen(self.BORDER_COLOR, 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5),
                                radius, radius)
        painter.end()


class _RingGauge(QWidget):
    """Circular two-segment gauge for the monthly hero window.

    Mirrors :class:`_SegmentedBar`: orange consumed arc, green available
    arc over a neutral track. ``remaining=None`` draws only the consumed
    arc over the track, never inventing availability.
    """

    USED_COLOR = QColor(USAGE_USED_COLOR)
    AVAILABLE_COLOR = QColor(USAGE_AVAILABLE_COLOR)
    TRACK_COLOR = QColor(USAGE_TRACK_COLOR)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("usageRing")
        self.setFixedSize(116, 116)
        self._used = 0
        self._remaining: int | None = 0
        self._has_data = False
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents,
                         True)

    def set_segments(self, used: int, remaining: int | None,
                     has_data: bool = True) -> None:
        self._used = max(0, min(100, int(used)))
        if remaining is None or isinstance(remaining, bool):
            self._remaining = None
        else:
            try:
                self._remaining = max(0, min(100, int(remaining)))
            except (TypeError, ValueError):
                self._remaining = None
        self._has_data = bool(has_data)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt API
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        thickness = 10.0
        rect = QRectF(self.rect()).adjusted(
            thickness / 2.0 + 1, thickness / 2.0 + 1,
            -thickness / 2.0 - 1, -thickness / 2.0 - 1)

        track_pen = QPen(self.TRACK_COLOR, thickness,
                         Qt.PenStyle.SolidLine,
                         Qt.PenCapStyle.FlatCap)
        painter.setPen(track_pen)
        painter.drawEllipse(rect)

        if self._has_data:
            used_span = int(-360 * 16 * (self._used / 100.0))
            if self._used > 0:
                painter.setPen(QPen(self.USED_COLOR, thickness,
                                    Qt.PenStyle.SolidLine,
                                    Qt.PenCapStyle.FlatCap))
                painter.drawArc(rect, 90 * 16, used_span)
            if self._remaining is not None and self._remaining > 0:
                remaining_span = int(-360 * 16 * (self._remaining / 100.0))
                painter.setPen(QPen(self.AVAILABLE_COLOR, thickness,
                                    Qt.PenStyle.SolidLine,
                                    Qt.PenCapStyle.FlatCap))
                painter.drawArc(rect, 90 * 16 + used_span, remaining_span)
        painter.end()


class UsageMeter(QFrame):
    """One subscription window: name, percentages, segmented bar, reset.

    ``hero=True`` renders the monthly hero card: a circular gauge with a
    large consumed percentage, plus the detailed status and reset at its
    side. Secondary meters are compact cards with a slim bar so weekly
    and 5-hour windows stay clearly subordinate to the monthly contract.

    Colour contract: orange (``WARNING``) is always the consumed share,
    green (``SUCCESS``) always the available share. Thresholds are no
    longer encoded with colour; ``level`` is kept only as a harmless
    dynamic property for backward compatibility.
    """

    def __init__(
        self,
        name: str,
        hero: bool = False,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.setObjectName("usageMeter")
        self._hero = bool(hero)
        self.setProperty("variant", "hero" if hero else "secondary")

        self.name_label = QLabel(name)
        self.value_label = QLabel("—")
        self.bar = _SegmentedBar(hero=self._hero)
        self.bar.setRange(0, 100)
        self.bar.set_segments(0, None, has_data=False)
        self.bar.setProperty("hero", self._hero)
        self.bar.setProperty("level", "ok")
        self.reset_label = QLabel("—")
        self._ring: _RingGauge | None = None
        self._percent_caption: QLabel | None = None

        if self._hero:
            layout = QHBoxLayout(self)
            layout.setContentsMargins(18, 16, 18, 16)
            layout.setSpacing(18)
            self._ring = _RingGauge()
            ring_layout = QVBoxLayout(self._ring)
            ring_layout.setContentsMargins(0, 0, 0, 0)
            ring_layout.setSpacing(0)
            self.percent_label = QLabel("—")
            self.percent_label.setObjectName("usageHeroPercent")
            self.percent_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self._percent_caption = QLabel("consumido")
            self._percent_caption.setObjectName("usageRingCaption")
            self._percent_caption.setAlignment(Qt.AlignmentFlag.AlignCenter)
            ring_layout.addStretch(1)
            ring_layout.addWidget(self.percent_label)
            ring_layout.addWidget(self._percent_caption)
            ring_layout.addStretch(1)
            layout.addWidget(self._ring, 0, Qt.AlignmentFlag.AlignVCenter)

            info = QVBoxLayout()
            info.setContentsMargins(0, 0, 0, 0)
            info.setSpacing(6)
            self.name_label.setObjectName("usageNameHero")
            self.value_label.setObjectName("usageHeroDetail")
            self.reset_label.setObjectName("usageResetHero")
            info.addWidget(self.name_label)
            info.addWidget(self.value_label)
            info.addSpacing(2)
            info.addWidget(self.bar)
            info.addSpacing(2)
            info.addWidget(self.reset_label)
            info.addStretch(1)
            layout.addLayout(info, 1)
        else:
            layout = QVBoxLayout(self)
            layout.setContentsMargins(14, 12, 14, 12)
            layout.setSpacing(5)
            top = QHBoxLayout()
            top.setContentsMargins(0, 0, 0, 0)
            top.setSpacing(8)
            self.name_label.setObjectName("usageName")
            self.percent_label = QLabel("—")
            self.percent_label.setObjectName("usageValue")
            self.percent_label.setAlignment(
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            top.addWidget(self.name_label)
            top.addStretch(1)
            top.addWidget(self.percent_label)
            layout.addLayout(top)
            self.value_label.setObjectName("usageDetail")
            layout.addWidget(self.value_label)
            layout.addSpacing(2)
            layout.addWidget(self.bar)
            layout.addSpacing(2)
            self.reset_label.setObjectName("usageReset")
            layout.addWidget(self.reset_label)

    def _set_unavailable(self, reset_text: str) -> None:
        self.bar.set_segments(0, None, has_data=False)
        if self._ring is not None:
            self._ring.set_segments(0, None, has_data=False)
        self.percent_label.setText("—")
        if self._percent_caption is not None:
            self._percent_caption.setText("sin datos")
        self.value_label.setText("No disponible")
        self.reset_label.setText(
            f"Reinicio: {reset_text or 'no disponible'}")
        self._set_level("ok")
        self.bar.setToolTip("Consumo no disponible")

    def set_values(
        self,
        used: int | None,
        remaining: int | None = None,
        reset_text: str = "",
        status: str = "ok",
    ) -> None:
        if used is None or isinstance(used, bool):
            self._set_unavailable(reset_text)
            return
        try:
            used_int = int(used)
        except (TypeError, ValueError):
            self._set_unavailable(reset_text)
            return
        used_int = max(0, min(100, used_int))
        if remaining is None or isinstance(remaining, bool):
            remaining_int: int | None = None
        else:
            try:
                remaining_int = max(0, min(100, int(remaining)))
            except (TypeError, ValueError):
                remaining_int = None
        self.bar.set_segments(used_int, remaining_int, has_data=True)
        if self._ring is not None:
            self._ring.set_segments(used_int, remaining_int, has_data=True)
        self.percent_label.setText(f"{used_int}%")
        if self._percent_caption is not None:
            self._percent_caption.setText("consumido")
        if remaining_int is None:
            self.value_label.setText(f"{used_int}% consumido")
            self.bar.setToolTip(f"{used_int}% consumido")
        else:
            self.value_label.setText(
                f"{used_int}% consumido · {remaining_int}% disponible")
            self.bar.setToolTip(
                f"{used_int}% consumido · {remaining_int}% disponible")
        extra = "" if status in ("ok", "desconocido") else f" ({status})"
        self.reset_label.setText(
            f"Reinicio: {reset_text or '—'}{extra}")
        # Thresholds no longer drive colour; level stays neutral so old
        # QSS selectors keep matching without visual effect.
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
