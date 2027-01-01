"""Vista de Estadísticas dentro de Ocio.

``StatsView``: selector de periodo (7d / 30d / 12m), tarjetas KPI con
comparativas, gráfica QPainter, reparto películas/series, top de
contenido, métricas extra y series más vistas.

``StatsLoader`` (QThread): lee ``watch_sessions.jsonl`` + historial y
calcula ``core.stats.compute_stats`` fuera del hilo de UI.
"""

from __future__ import annotations

import logging

import math
from pathlib import Path
from typing import Any

from PySide6.QtCore import QRectF, Qt, QThread, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ui.theme import (
    ACCENT,
    ACCENT_HOVER,
    BORDER,
    BORDER_LIGHT,
    OCIO_STATS_QSS,
    SURFACE_ALT,
    TEXT,
    TEXT_MUTED,
    WARNING,
)

logger = logging.getLogger(__name__)
_PERIOD_KEYS = ("7d", "30d", "12m")
_PERIOD_TITLES = {
    "7d": "Últimos 7 días",
    "30d": "Últimos 30 días",
    "12m": "Últimos 12 meses",
}
_SERIES_COLOR = WARNING


def _fmt_hours(hours: float) -> str:
    try:
        return f"{float(hours):.1f} h".replace(".", ",")
    except (TypeError, ValueError):
        return "0,0 h"


def _fmt_duration(seconds: float) -> str:
    try:
        total = max(0.0, float(seconds))
    except (TypeError, ValueError):
        total = 0.0
    if total >= 3600:
        hours = int(total // 3600)
        minutes = int(round((total % 3600) / 60.0))
        if minutes >= 60:
            hours += 1
            minutes = 0
        return f"{hours} h {minutes:02d} min"
    return f"{int(round(total / 60.0))} min"


def _fmt_axis(seconds: float) -> str:
    try:
        total = float(seconds)
    except (TypeError, ValueError):
        total = 0.0
    if total <= 0:
        return "0"
    if total >= 3600:
        return f"{total / 3600.0:.1f} h".replace(".", ",")
    return f"{int(round(total / 60.0))} min"


def _fmt_pct(value: float) -> str:
    try:
        return f"{float(value):.0f} %"
    except (TypeError, ValueError):
        return "0 %"


def _elide(text: str, limit: int = 44) -> str:
    text = str(text or "").strip()
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def _nice_peak(peak: float) -> float:
    try:
        value = float(peak)
    except (TypeError, ValueError):
        value = 0.0
    if value <= 0:
        return 3600.0
    if value <= 1800:
        step = 300.0
    elif value <= 6 * 3600:
        step = 1800.0
    else:
        step = 3600.0
    return math.ceil(value / step) * step


class PeriodChart(QWidget):
    """Barras redondeadas con rejilla, eje Y, hover y etiquetas."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._buckets: list[dict[str, Any]] = []
        self._period = "7d"
        self._hover = -1
        self.setAccessibleName("Gráfico de barras por periodo")
        self.setAccessibleDescription(
            "Barras de actividad del periodo seleccionado; los valores "
            "numéricos están en las tarjetas junto al gráfico"
        )
        self.setMinimumHeight(190)
        self.setMouseTracking(True)
        self.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )

    def set_data(
        self, buckets: list[dict[str, Any]] | None, period: str = "7d"
    ) -> None:
        self._buckets = [dict(bucket) for bucket in (buckets or [])]
        self._period = period if period in _PERIOD_KEYS else "7d"
        self._hover = -1
        self.update()

    def set_buckets(self, buckets: list[dict[str, Any]] | None) -> None:
        self.set_data(buckets, self._period)

    def _geometry_for_paint(self) -> tuple[float, float, float, float]:
        width = max(1.0, float(self.width()))
        height = max(1.0, float(self.height()))
        left = 46.0
        right = 10.0
        top = 20.0
        bottom = 24.0
        return (
            left,
            top,
            max(10.0, width - left - right),
            max(10.0, height - top - bottom),
        )

    def _index_at(self, x: float) -> int:
        if not self._buckets:
            return -1
        left, _top, plot_w, _plot_h = self._geometry_for_paint()
        if x < left or x > left + plot_w:
            return -1
        slot = plot_w / max(1, len(self._buckets))
        index = int((x - left) / slot)
        return min(len(self._buckets) - 1, max(0, index))

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 - Qt API
        index = self._index_at(float(event.position().x()))
        if index != self._hover:
            self._hover = index
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802 - Qt API
        if self._hover != -1:
            self._hover = -1
            self.update()
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().paintEvent(event)
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            font = painter.font()
            font.setPointSize(8)
            painter.setFont(font)
            left, top, plot_w, plot_h = self._geometry_for_paint()
            bottom = 24.0  # margen inferior de _geometry_for_paint
            if not self._buckets:
                painter.setPen(QColor(TEXT_MUTED))
                painter.drawText(
                    QRectF(left, top, plot_w, plot_h),
                    Qt.AlignmentFlag.AlignCenter,
                    "Sin datos en este periodo",
                )
                return
            peak = 0.0
            for bucket in self._buckets:
                try:
                    peak = max(peak, float(bucket.get("seconds") or 0))
                except (TypeError, ValueError):
                    continue
            nice = _nice_peak(peak)
            for step in range(4):
                frac = step / 3.0
                y = top + plot_h * (1.0 - frac)
                painter.setPen(QPen(QColor(BORDER), 1))
                painter.drawLine(
                    int(left), int(y), int(left + plot_w), int(y)
                )
                painter.setPen(QColor(TEXT_MUTED))
                value = nice * frac
                painter.drawText(
                    QRectF(0, y - 8, left - 6, 16),
                    Qt.AlignmentFlag.AlignRight
                    | Qt.AlignmentFlag.AlignVCenter,
                    _fmt_axis(value),
                )
            count = len(self._buckets)
            slot = plot_w / max(1, count)
            bar_w = max(3.0, min(44.0, slot * 0.6))
            for index, bucket in enumerate(self._buckets):
                try:
                    seconds = float(bucket.get("seconds") or 0)
                except (TypeError, ValueError):
                    seconds = 0.0
                frac = min(1.0, seconds / nice) if nice > 0 else 0.0
                bar_h = max(2.0 if seconds > 0 else 0.0, frac * plot_h)
                x = left + slot * index + (slot - bar_w) / 2.0
                y = top + plot_h - bar_h
                painter.setPen(Qt.PenStyle.NoPen)
                if index == self._hover:
                    painter.setBrush(QColor(ACCENT_HOVER))
                elif seconds > 0:
                    painter.setBrush(QColor(ACCENT))
                else:
                    painter.setBrush(QColor(BORDER_LIGHT))
                if bar_h <= 0:
                    painter.drawRoundedRect(
                        QRectF(x, top + plot_h - 2.0, bar_w, 2.0), 1.0, 1.0
                    )
                else:
                    painter.drawRoundedRect(
                        QRectF(x, y, bar_w, bar_h),
                        min(5.0, bar_w / 2.0),
                        min(5.0, bar_w / 2.0),
                    )
            max_labels = max(2, int(plot_w // 44))
            label_step = max(1, math.ceil(count / max_labels))
            painter.setPen(QColor(TEXT_MUTED))
            for index in range(0, count, label_step):
                bucket = self._buckets[index]
                label = str(bucket.get("label") or "") or str(
                    bucket.get("date") or ""
                )[-2:]
                painter.drawText(
                    QRectF(
                        left + slot * index,
                        top + plot_h + 4,
                        slot,
                        bottom - 4,
                    ),
                    Qt.AlignmentFlag.AlignCenter,
                    label,
                )
            if 0 <= self._hover < count:
                bucket = self._buckets[self._hover]
                try:
                    seconds = float(bucket.get("seconds") or 0)
                except (TypeError, ValueError):
                    seconds = 0.0
                text = _fmt_duration(seconds)
                text_w = max(70.0, painter.fontMetrics().horizontalAdvance(text) + 18.0)
                try:
                    frac = min(1.0, seconds / nice) if nice > 0 else 0.0
                except (TypeError, ValueError):
                    frac = 0.0
                bar_h = max(2.0, frac * plot_h)
                x = left + slot * self._hover + slot / 2.0 - text_w / 2.0
                x = max(left, min(x, left + plot_w - text_w))
                y = max(0.0, top + plot_h - bar_h - 28.0)
                painter.setPen(QPen(QColor(BORDER_LIGHT), 1))
                painter.setBrush(QColor(SURFACE_ALT))
                painter.drawRoundedRect(QRectF(x, y, text_w, 22.0), 6.0, 6.0)
                painter.setPen(QColor(TEXT))
                painter.drawText(
                    QRectF(x, y, text_w, 22.0),
                    Qt.AlignmentFlag.AlignCenter,
                    text,
                )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/stats_view.py:paintEvent fallo ignorado: %r", exc)
        finally:
            painter.end()


WeekChart = PeriodChart


class StackedSplitBar(QWidget):
    """Barra apilada películas (azul) + series (naranja)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._movie_pct = 0.0
        self._has_data = False
        self.setAccessibleName("Reparto entre películas y series")
        self.setAccessibleDescription("Sin datos")
        self.setMinimumHeight(18)
        self.setMaximumHeight(18)

    def set_data(self, movie_pct: float, has_data: bool) -> None:
        try:
            self._movie_pct = max(0.0, min(100.0, float(movie_pct)))
        except (TypeError, ValueError):
            self._movie_pct = 0.0
        self._has_data = bool(has_data)
        pct = self._movie_pct
        self.setAccessibleDescription(
            f"Películas {pct:.0f} %, series {100.0 - pct:.0f} %"
            if self._has_data
            else "Sin datos"
        )
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().paintEvent(event)
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            rect = QRectF(0.5, 0.5, max(1.0, self.width() - 1.0), max(1.0, self.height() - 1.0))
            radius = rect.height() / 2.0
            painter.setPen(QPen(QColor(BORDER), 1))
            painter.setBrush(QColor(SURFACE_ALT))
            painter.drawRoundedRect(rect, radius, radius)
            if not self._has_data:
                return
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(_SERIES_COLOR))
            painter.drawRoundedRect(rect, radius, radius)
            movie_rect = QRectF(
                rect.left(),
                rect.top(),
                rect.width() * self._movie_pct / 100.0,
                rect.height(),
            )
            if movie_rect.width() > 1.0:
                painter.setBrush(QColor(ACCENT))
                painter.drawRoundedRect(movie_rect, radius, radius)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/stats_view.py:paintEvent fallo ignorado: %r", exc)
        finally:
            painter.end()


class _MiniBar(QWidget):
    """Barra fina de progreso para las listas rankeadas."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._fraction = 0.0
        self._color = ACCENT
        self.setAccessibleName("Barra de progreso")
        self.setFixedHeight(6)

    def set_value(self, fraction: float, color: str) -> None:
        try:
            self._fraction = max(0.0, min(1.0, float(fraction)))
        except (TypeError, ValueError):
            self._fraction = 0.0
        self._color = color or ACCENT
        self.setAccessibleDescription(f"{self._fraction * 100:.0f} %")
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().paintEvent(event)
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            radius = max(1.0, self.height() / 2.0)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(BORDER))
            painter.drawRoundedRect(
                QRectF(0, 0, max(1.0, self.width()), self.height()),
                radius,
                radius,
            )
            fill_w = max(0.0, self.width() * self._fraction)
            if fill_w > 0:
                painter.setBrush(QColor(self._color))
                painter.drawRoundedRect(
                    QRectF(0, 0, fill_w, self.height()), radius, radius
                )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/stats_view.py:paintEvent fallo ignorado: %r", exc)
        finally:
            painter.end()


class RankedList(QWidget):
    """Filas con título, meta y barra proporcional."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(9)

    def _clear(self) -> None:
        while self._layout.count():
            item = self._layout.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.deleteLater()

    def set_rows(
        self, rows: list[dict[str, Any]] | None, empty_text: str = "—"
    ) -> None:
        self._clear()
        try:
            items = list(rows or [])
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/stats_view.py:<módulo> fallo ignorado: %r", exc)
            items = []
        if not items:
            label = QLabel(empty_text)
            label.setObjectName("ocioStatsRowMeta")
            label.setWordWrap(True)
            self._layout.addWidget(label)
            return
        peak = 0.0
        for row in items:
            try:
                peak = max(peak, float(row.get("value") or 0))
            except (TypeError, ValueError):
                continue
        for row in items:
            try:
                value = float(row.get("value") or 0)
            except (TypeError, ValueError):
                value = 0.0
            fraction = value / peak if peak > 0 else 0.0
            self._layout.addWidget(
                self._make_row(
                    str(row.get("title") or ""),
                    str(row.get("meta") or ""),
                    fraction,
                    str(row.get("color") or ACCENT),
                )
            )

    def _make_row(
        self, title: str, meta: str, fraction: float, color: str
    ) -> QWidget:
        row = QWidget()
        column = QVBoxLayout(row)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(3)
        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(8)
        title_label = QLabel(_elide(title))
        title_label.setObjectName("ocioStatsRowTitle")
        title_label.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        title_label.setToolTip(str(title or ""))
        meta_label = QLabel(meta)
        meta_label.setObjectName("ocioStatsRowMeta")
        meta_label.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        head.addWidget(title_label, 1)
        head.addWidget(meta_label, 0)
        bar = _MiniBar()
        bar.set_value(fraction, color)
        column.addLayout(head)
        column.addWidget(bar)
        return row


class StatsLoader(QThread):
    """Carga sesiones + historial y calcula estadísticas en 2º plano."""

    stats_ready = Signal(dict)
    stats_failed = Signal(str)

    def __init__(
        self,
        media_manager: Any,
        parent: Any = None,
        sessions_path: Path | str | None = None,
    ) -> None:
        super().__init__(parent)
        self._media_manager = media_manager
        self._sessions_path = sessions_path
        self._token = 0

    def claim(self) -> int:
        """Marca una carga como vigente; resultados viejos se ignoran."""
        self._token += 1
        return self._token

    def run(self) -> None:  # noqa: N802 - Qt API
        token = self._token
        try:
            from core import stats as _stats
            from core import watch_sessions as _ws

            if self.isInterruptionRequested():
                return
            sessions = _ws.read_sessions(self._sessions_path)
            history: list[dict[str, Any]] = []
            manager = self._media_manager
            if manager is not None:
                try:
                    history = list(manager.get_history(limit=100000) or [])
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/stats_view.py:run fallo ignorado: %r", exc)
                    history = []
            if self.isInterruptionRequested():
                return
            result = _stats.compute_stats(sessions, history)
            if token != self._token or self.isInterruptionRequested():
                return
            self.stats_ready.emit(dict(result))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/stats_view.py:run fallo ignorado: %r", exc)
            try:
                if token == self._token:
                    self.stats_failed.emit(str(exc))
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/stats_view.py:run fallo ignorado: %r", exc)


class StatsView(QWidget):
    """Contenido de la sección Estadísticas (dentro de OcioStack)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ocioStatsView")
        self.setStyleSheet(OCIO_STATS_QSS)
        self._cards: dict[str, QLabel] = {}
        self._sub_cards: dict[str, QLabel] = {}
        self._metric_values: dict[str, QLabel] = {}
        self._periods: dict[str, dict[str, Any]] = {}
        self._current_period = "7d"
        self._card_widgets: list[QFrame] = []

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self._scroll.setStyleSheet(
            "QScrollArea { background: transparent; border: none; }"
        )
        outer.addWidget(self._scroll, 1)

        self._container = QWidget()
        self._container.setObjectName("ocioStatsContainer")
        self._scroll.setWidget(self._container)
        root = QVBoxLayout(self._container)
        root.setContentsMargins(16, 12, 16, 16)
        root.setSpacing(14)

        root.addLayout(self._build_header())

        self._content = QWidget()
        content = QVBoxLayout(self._content)
        content.setContentsMargins(0, 0, 0, 0)
        content.setSpacing(14)
        content.addLayout(self._build_cards())
        content.addWidget(self._build_chart_panel())
        content.addWidget(self._build_split_panel())
        # Top 5 y Series más vistas en dos columnas: así sus barras ocupan
        # ~medio panel en vez de todo el ancho de la pantalla. AlignTop para
        # que cada panel mida lo suyo si una lista es mucho más larga.
        ranked_row = QHBoxLayout()
        ranked_row.setContentsMargins(0, 0, 0, 0)
        ranked_row.setSpacing(14)
        ranked_row.addWidget(
            self._build_top_panel(), 1, Qt.AlignmentFlag.AlignTop
        )
        ranked_row.addWidget(
            self._build_episodes_panel(), 1, Qt.AlignmentFlag.AlignTop
        )
        content.addLayout(ranked_row)
        content.addWidget(self._build_metrics_panel())
        content.addStretch(1)
        root.addWidget(self._content)

        self._empty = QLabel(
            "Empieza a ver algo y aquí verás tus estadísticas."
        )
        self._empty.setObjectName("ocioStatsEmpty")
        self._empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty.setWordWrap(True)
        self._empty.setVisible(False)
        root.addWidget(self._empty)
        self._error = QLabel(
            "No se pudieron cargar las estadísticas.\n"
            "Vuelve a abrir la sección para reintentar."
        )
        self._error.setObjectName("ocioStatsEmpty")
        self._error.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._error.setWordWrap(True)
        self._error.setVisible(False)
        root.addWidget(self._error)

    def _build_header(self) -> QHBoxLayout:
        from ui.tasks_components import SectionSwitcher

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(12)
        texts = QVBoxLayout()
        texts.setContentsMargins(0, 0, 0, 0)
        texts.setSpacing(2)
        title = QLabel("Estadísticas")
        title.setObjectName("ocioStatsTitle")
        subtitle = QLabel("Tus horas de visionado, locales y privadas.")
        subtitle.setObjectName("ocioStatsSubtitle")
        subtitle.setWordWrap(True)
        texts.addWidget(title)
        texts.addWidget(subtitle)
        header.addLayout(texts, 1)
        self._period_switcher = SectionSwitcher(
            ["7 días", "30 días", "12 meses"]
        )
        self._period_switcher.sectionChanged.connect(self._on_period_changed)
        header.addWidget(
            self._period_switcher, 0, Qt.AlignmentFlag.AlignTop
        )
        return header

    def _build_cards(self) -> QHBoxLayout:
        cards = QHBoxLayout()
        cards.setContentsMargins(0, 0, 0, 0)
        cards.setSpacing(10)
        for key, label in (
            ("total", "Horas totales"),
            ("week", "Periodo"),
            ("streak", "Racha actual"),
            ("top", "Más visto"),
        ):
            card, value, sub = self._make_card(label, key)
            self._cards[key] = value
            self._sub_cards[key] = sub
            self._card_widgets.append(card)
            cards.addWidget(card, 1)
        return cards

    def _make_card(
        self, label: str, key: str
    ) -> tuple[QFrame, QLabel, QLabel]:
        card = QFrame()
        card.setObjectName("ocioStatsCard")
        card.setMinimumWidth(150)
        column = QVBoxLayout(card)
        column.setContentsMargins(12, 10, 12, 10)
        column.setSpacing(3)
        caption = QLabel(label)
        caption.setObjectName("ocioStatsCaption")
        value = QLabel("—")
        value.setObjectName("ocioStatsValue")
        sub = QLabel("")
        sub.setObjectName(
            "ocioStatsComparison" if key == "week" else "ocioStatsSub"
        )
        sub.setWordWrap(True)
        column.addWidget(caption)
        column.addWidget(value)
        column.addWidget(sub)
        return card, value, sub

    def _panel(self, title: str) -> tuple[QFrame, QVBoxLayout, QLabel]:
        panel = QFrame()
        panel.setObjectName("ocioStatsPanel")
        column = QVBoxLayout(panel)
        column.setContentsMargins(14, 12, 14, 12)
        column.setSpacing(10)
        head = QLabel(title)
        head.setObjectName("ocioStatsPanelTitle")
        column.addWidget(head)
        return panel, column, head

    def _build_chart_panel(self) -> QFrame:
        panel = QFrame()
        panel.setObjectName("ocioStatsPanel")
        column = QVBoxLayout(panel)
        column.setContentsMargins(14, 12, 14, 12)
        column.setSpacing(8)
        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        self._chart_title = QLabel(_PERIOD_TITLES["7d"])
        self._chart_title.setObjectName("ocioStatsPanelTitle")
        self._chart_comp = QLabel("")
        self._chart_comp.setObjectName("ocioStatsComparison")
        self._chart_comp.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        head.addWidget(self._chart_title, 1)
        head.addWidget(self._chart_comp, 0)
        column.addLayout(head)
        self._chart = PeriodChart()
        column.addWidget(self._chart, 1)
        return panel

    def _build_split_panel(self) -> QFrame:
        panel, column, _head = self._panel("Películas vs Series")
        self._split_bar = StackedSplitBar()
        column.addWidget(self._split_bar)
        legend = QHBoxLayout()
        legend.setContentsMargins(0, 0, 0, 0)
        legend.setSpacing(16)
        self._split_movie = QLabel("Películas · —")
        self._split_movie.setObjectName("ocioStatsRowMeta")
        self._split_series = QLabel("Series · —")
        self._split_series.setObjectName("ocioStatsRowMeta")
        legend.addWidget(self._split_movie, 1)
        legend.addWidget(self._split_series, 1)
        column.addLayout(legend)
        return panel

    def _build_top_panel(self) -> QFrame:
        panel, column, _head = self._panel("Top 5")
        self._top_list = RankedList()
        column.addWidget(self._top_list)
        return panel

    def _build_metrics_panel(self) -> QFrame:
        panel, column, _head = self._panel("En detalle")
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(12)
        for key, label in (
            ("avg_day", "Media por día activo"),
            ("longest", "Sesión más larga"),
            ("sessions", "Sesiones"),
            ("busiest", "Día más activo"),
        ):
            cell = QVBoxLayout()
            cell.setContentsMargins(0, 0, 0, 0)
            cell.setSpacing(1)
            value = QLabel("—")
            value.setObjectName("ocioStatsMetricValue")
            caption = QLabel(label)
            caption.setObjectName("ocioStatsMetricKey")
            caption.setWordWrap(True)
            cell.addWidget(value)
            cell.addWidget(caption)
            self._metric_values[key] = value
            row.addLayout(cell, 1)
        column.addLayout(row)
        return panel

    def _build_episodes_panel(self) -> QFrame:
        panel, column, _head = self._panel("Series más vistas")
        note = QLabel(
            "Datos retroactivos de tu historial: no incluyen horas "
            "anteriores. Las horas se registran desde que se instaló "
            "esta versión."
        )
        note.setObjectName("ocioStatsNote")
        note.setWordWrap(True)
        column.addWidget(note)
        self._episodes_list = RankedList()
        column.addWidget(self._episodes_list)
        return panel

    def _on_period_changed(self, index: int) -> None:
        try:
            period = _PERIOD_KEYS[int(index)]
        except (IndexError, ValueError, TypeError):
            period = "7d"
        self._current_period = period
        self._apply_period(period)

    def _apply_period(self, period: str) -> None:
        data = self._periods.get(period) or {}
        buckets = data.get("buckets") or []
        self._chart.set_data(buckets, period)
        try:
            seconds = float(data.get("total_seconds") or 0)
        except (TypeError, ValueError):
            seconds = 0.0
        try:
            self._cards["week"].setText(_fmt_hours(seconds / 3600.0))
        except (KeyError, RuntimeError):
            pass
        comparison = data.get("comparison") or {}
        label = str(data.get("comparison_label") or "")
        text = self._comparison_text(comparison, label)
        if not text:
            text = _fmt_duration(seconds)
        try:
            self._sub_cards["week"].setText(text)
            self._sub_cards["week"].setToolTip(text)
        except (KeyError, RuntimeError):
            pass
        direction = str(comparison.get("direction") or "flat")
        try:
            self._chart_title.setText(
                str(data.get("title") or _PERIOD_TITLES.get(period, "Actividad"))
            )
            self._chart_comp.setText(text)
            self._set_trend(self._chart_comp, direction)
            self._set_trend(self._sub_cards["week"], direction)
        except (KeyError, RuntimeError):
            pass

    def _comparison_text(
        self, comparison: dict[str, Any], label: str
    ) -> str:
        if not isinstance(comparison, dict):
            return ""
        try:
            current = float(comparison.get("current_seconds") or 0)
            previous = float(comparison.get("previous_seconds") or 0)
        except (TypeError, ValueError):
            return ""
        if previous <= 0:
            if current <= 0:
                return ""
            return f"Nuevo · {label}".strip(" ·")
        pct = comparison.get("delta_pct")
        direction = str(comparison.get("direction") or "flat")
        if direction == "flat" or pct is None:
            return f"Sin cambios · {label}".strip(" ·")
        try:
            abs_pct = abs(float(pct))
        except (TypeError, ValueError):
            return ""
        arrow = "▲" if direction == "up" else "▼"
        return f"{arrow} {abs_pct:.0f} % {label}".strip()

    def _set_trend(self, label: QLabel, direction: str) -> None:
        trend = direction if direction in ("up", "down", "flat") else "flat"
        try:
            label.setProperty("trend", trend)
            style = label.style()
            style.unpolish(label)
            style.polish(label)
        except RuntimeError:
            pass

    def _set_visible(self, widget: QWidget, visible: bool) -> None:
        try:
            widget.setVisible(visible)
        except RuntimeError:
            pass

    def _reset_values(self) -> None:
        for value in self._cards.values():
            try:
                value.setText("—")
            except RuntimeError:
                pass
        for sub in self._sub_cards.values():
            try:
                sub.setText("")
            except RuntimeError:
                pass
        for value in self._metric_values.values():
            try:
                value.setText("—")
            except RuntimeError:
                pass
        try:
            self._chart.set_data([], self._current_period)
        except RuntimeError:
            pass
        try:
            self._chart_title.setText(
                _PERIOD_TITLES.get(self._current_period, "Actividad")
            )
            self._chart_comp.setText("")
            self._split_bar.set_data(0.0, False)
            self._split_movie.setText("Películas · —")
            self._split_series.setText("Series · —")
            self._top_list.set_rows([], "Aún no hay datos.")
            self._episodes_list.set_rows([], "Aún no hay series registradas.")
        except RuntimeError:
            pass

    def set_loading(self) -> None:
        self._periods = {}
        self._set_visible(self._empty, False)
        self._set_visible(self._error, False)
        self._set_visible(self._content, True)
        for value in self._cards.values():
            try:
                value.setText("…")
            except RuntimeError:
                pass
        for sub in self._sub_cards.values():
            try:
                sub.setText("")
            except RuntimeError:
                pass
        for value in self._metric_values.values():
            try:
                value.setText("…")
            except RuntimeError:
                pass
        try:
            self._chart.set_data([], self._current_period)
            self._chart_comp.setText("")
            self._top_list.set_rows([], "Cargando…")
            self._episodes_list.set_rows([], "Cargando…")
            self._split_bar.set_data(0.0, False)
            self._split_movie.setText("Películas · …")
            self._split_series.setText("Series · …")
        except RuntimeError:
            pass

    def set_failed(self, message: str = "") -> None:
        self._reset_values()
        self._set_visible(self._content, False)
        self._set_visible(self._empty, False)
        text = (
            "No se pudieron cargar las estadísticas.\n"
            "Vuelve a abrir la sección para reintentar."
        )
        if message:
            text = f"{text}\n\n{message}"
        try:
            self._error.setText(text)
        except RuntimeError:
            pass
        self._set_visible(self._error, True)

    def set_stats(self, data: dict[str, Any]) -> None:
        try:
            data = dict(data or {})
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/stats_view.py:set_stats fallo ignorado: %r", exc)
            data = {}
        empty = not bool(data.get("has_sessions"))
        self._set_visible(self._empty, empty)
        self._set_visible(self._content, not empty)
        self._set_visible(self._error, False)
        self._periods = self._normalise_periods(data)
        if empty:
            self._reset_values()
            return
        try:
            self._cards["total"].setText(_fmt_hours(data.get("total_hours", 0)))
            self._sub_cards["total"].setText(
                f"Semana {_fmt_hours(data.get('week_hours', 0))} · "
                f"Mes {_fmt_hours(data.get('month_hours', 0))} · "
                f"Año {_fmt_hours(data.get('year_hours', 0))}"
            )
            streak = int(data.get("streak_current") or 0)
            best = int(data.get("streak_best") or 0)
            self._cards["streak"].setText(
                f"{streak} {'día' if streak == 1 else 'días'}"
            )
            self._sub_cards["streak"].setText(f"Mejor racha: {best}")
            top = data.get("most_watched") or {}
            title = str(top.get("title") or "—")
            kind = str(top.get("kind") or "")
            kind_txt = (
                "Serie"
                if kind == "series"
                else ("Película" if kind == "movie" else "")
            )
            self._cards["top"].setText(_elide(title, 24))
            hours = _fmt_hours(top.get("hours", 0))
            self._sub_cards["top"].setText(
                f"{kind_txt} · {hours}".strip(" ·") if kind_txt else hours
            )
        except (RuntimeError, TypeError, ValueError, AttributeError, KeyError):
            pass
        self._apply_period(self._current_period)
        self._fill_split(data.get("split") or {})
        self._fill_top(data)
        self._fill_metrics(data.get("metrics") or {})
        self._fill_episodes(data.get("episodes_by_show") or [])

    def _normalise_periods(
        self, data: dict[str, Any]
    ) -> dict[str, dict[str, Any]]:
        periods = data.get("periods")
        if isinstance(periods, dict) and periods:
            return {
                key: dict(value)
                for key, value in periods.items()
                if isinstance(value, dict)
            }
        buckets = list(data.get("buckets_7d") or [])
        return {
            "7d": {
                "key": "7d",
                "title": _PERIOD_TITLES["7d"],
                "comparison_label": "vs 7 días anteriores",
                "buckets": buckets,
                "total_seconds": data.get("week_seconds", 0),
                "comparison": {},
            }
        }

    def _fill_split(self, split: dict[str, Any]) -> None:
        try:
            movie_pct = float(split.get("movie_pct") or 0)
            series_pct = float(split.get("series_pct") or 0)
            has_data = bool(split.get("has_data"))
            self._split_bar.set_data(movie_pct, has_data)
            self._split_movie.setText(
                f"Películas · {_fmt_hours(split.get('movie_hours', 0))} "
                f"({_fmt_pct(movie_pct)})"
            )
            self._split_series.setText(
                f"Series · {_fmt_hours(split.get('series_hours', 0))} "
                f"({_fmt_pct(series_pct)})"
            )
        except (RuntimeError, TypeError, ValueError, AttributeError):
            pass

    def _fill_top(self, data: dict[str, Any]) -> None:
        rows: list[dict[str, Any]] = []
        items = data.get("top_content") or []
        try:
            for item in items:
                kind = str(item.get("kind") or "")
                kind_txt = (
                    "Serie"
                    if kind == "series"
                    else ("Película" if kind == "movie" else "")
                )
                hours = _fmt_hours(item.get("hours", 0))
                meta = f"{kind_txt} · {hours}".strip(" ·") if kind_txt else hours
                rows.append(
                    {
                        "title": str(item.get("title") or ""),
                        "meta": meta,
                        "value": float(item.get("seconds") or 0),
                        "color": _SERIES_COLOR if kind == "series" else ACCENT,
                    }
                )
        except (TypeError, ValueError, AttributeError):
            rows = []
        if not rows:
            top = data.get("most_watched") or {}
            if top.get("title"):
                kind = str(top.get("kind") or "")
                kind_txt = "Serie" if kind == "series" else "Película"
                rows.append(
                    {
                        "title": str(top.get("title") or ""),
                        "meta": f"{kind_txt} · {_fmt_hours(top.get('hours', 0))}",
                        "value": float(top.get("seconds") or 0),
                        "color": _SERIES_COLOR if kind == "series" else ACCENT,
                    }
                )
        try:
            self._top_list.set_rows(rows, "Aún no hay datos.")
        except RuntimeError:
            pass

    def _fill_metrics(self, metrics: dict[str, Any]) -> None:
        try:
            self._metric_values["avg_day"].setText(
                _fmt_hours(metrics.get("avg_per_active_day_hours", 0))
            )
            self._metric_values["longest"].setText(
                _fmt_duration(metrics.get("longest_session_seconds", 0))
            )
            self._metric_values["sessions"].setText(
                str(int(metrics.get("sessions_count") or 0))
            )
            busiest = metrics.get("busiest_weekday") or {}
            name = str(busiest.get("name") or "") if isinstance(busiest, dict) else ""
            self._metric_values["busiest"].setText(
                name.capitalize() if name else "—"
            )
        except (RuntimeError, TypeError, ValueError, AttributeError):
            pass

    def _fill_episodes(self, episodes: list[dict[str, Any]]) -> None:
        rows: list[dict[str, Any]] = []
        try:
            for item in episodes:
                rows.append(
                    {
                        "title": str(item.get("show") or ""),
                        "meta": f"{int(item.get('episodes') or 0)} epis.",
                        "value": float(item.get("episodes") or 0),
                        "color": ACCENT,
                    }
                )
        except (TypeError, ValueError, AttributeError):
            rows = []
        try:
            self._episodes_list.set_rows(
                rows, "Aún no hay series registradas."
            )
        except RuntimeError:
            pass
