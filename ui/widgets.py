"""Reusable visual components (custom title bar and circular gauges)."""

from __future__ import annotations

import logging

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ui.theme import (
    ACCENT,
    BORDER,
    DANGER,
    SURFACE,
    SURFACE_ALT,
    SURFACE_HOVER,
    TEXT,
    WARNING,
)


logger = logging.getLogger(__name__)


class Sparkline(QWidget):
    """Minigráfica multiserie con escala común al pico de la ventana.

    ``push(value)`` alimenta la serie 0 (compatibilidad con el antiguo
    sparkline de red); ``push_values([down, up])`` alimenta varias a la
    vez con un único pico compartido, de modo que dos series son
    comparables entre sí. Sin ejes: el llamante etiqueta el pico.
    """

    def __init__(
        self,
        colors: list | None = None,
        parent: QWidget | None = None,
        *,
        max_samples: int = 40,
        minimum_height: int = 36,
        filled: bool = False,
    ) -> None:
        super().__init__(parent)
        raw = list(colors) if colors else [ACCENT]
        self._colors = [c if isinstance(c, QColor) else QColor(str(c)) for c in raw] or [
            QColor(ACCENT)
        ]
        self._series: list[list[float]] = [[] for _ in self._colors]
        self._max_samples = max(2, int(max_samples))
        self._filled = bool(filled)
        self.setMinimumHeight(max(8, int(minimum_height)))
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def push(self, value: float, series: int = 0) -> None:
        try:
            idx = int(series)
        except (TypeError, ValueError):
            return
        if not 0 <= idx < len(self._series):
            return
        try:
            sample = max(0.0, float(value))
        except (TypeError, ValueError):
            return
        bucket = self._series[idx]
        bucket.append(sample)
        del bucket[: -self._max_samples :]
        try:
            self.update()
        except RuntimeError:
            pass

    def push_values(self, values) -> None:
        """Alimenta una muestra por serie (las que falten se omiten)."""
        try:
            vals = list(values)
        except TypeError:
            return
        for i, value in enumerate(vals[: len(self._series)]):
            self.push(value, i)

    def clear(self) -> None:
        for bucket in self._series:
            bucket.clear()
        try:
            self.update()
        except RuntimeError:
            pass

    def peak(self) -> float:
        peak = 0.0
        for bucket in self._series:
            if bucket:
                peak = max(peak, max(bucket))
        return peak

    def series_count(self) -> int:
        return len(self._series)

    def sizeHint(self):
        from PySide6.QtCore import QSize

        return QSize(100, self.minimumHeight())

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().paintEvent(event)
        series = [list(b) for b in self._series]
        longest = max((len(b) for b in series), default=0)
        if longest < 2:
            # Sin tendencia aún: pista base + punto de la última muestra
            # para que el hueco no parezca un hueco roto.
            try:
                painter = QPainter(self)
                painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                width = max(1, self.width())
                height = max(1, self.height())
                painter.setPen(QPen(QColor(BORDER), 1.6))
                painter.drawLine(0, height - 2, width - 1, height - 2)
                for idx, bucket in enumerate(series):
                    if bucket:
                        painter.setPen(Qt.PenStyle.NoPen)
                        painter.setBrush(self._colors[idx])
                        painter.drawEllipse(width - 6, height - 6, 4, 4)
                        painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.end()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/widgets.py:paintEvent fallo ignorado: %r", exc)
            return
        try:
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            width = max(1, self.width())
            height = max(1, self.height())
            peak = self.peak() or 1.0
            step = width / max(1, longest - 1)
            for idx, bucket in enumerate(series):
                if len(bucket) < 2:
                    continue
                points = QPolygonF()
                # La muestra más reciente toca siempre el borde derecho.
                offset = (longest - len(bucket)) * step
                for i, sample in enumerate(bucket):
                    x = offset + i * step
                    y = height - 2 - (sample / peak) * (height - 6)
                    points.append(QPointF(x, y))
                color = self._colors[idx]
                if self._filled and idx == 0:
                    fill = QPolygonF(points)
                    last_pt = points.at(points.size() - 1)
                    first_pt = points.at(0)
                    fill.append(QPointF(float(last_pt.x()), float(height)))
                    fill.append(QPointF(float(first_pt.x()), float(height)))
                    fill_color = QColor(color)
                    fill_color.setAlpha(36)
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(fill_color)
                    painter.drawPolygon(fill)
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(QPen(color, 1.6))
                painter.drawPolyline(points)
            painter.end()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/widgets.py:paintEvent fallo ignorado: %r", exc)


class CoreBars(QWidget):
    """Mini-barras de uso por núcleo lógico (tarjeta CPU del Dashboard)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._values: list[float] = []
        self.setFixedHeight(12)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAccessibleName("Uso por núcleo de CPU")
        self.setToolTip("Uso por núcleo de CPU")

    def set_values(self, values: object) -> None:
        """Actualiza los porcentajes (0-100 por núcleo). Nunca lanza."""
        parsed: list[float] = []
        if isinstance(values, (list, tuple)):
            raw = list(values)
        else:
            raw = []
        for item in raw:
            try:
                parsed.append(max(0.0, min(100.0, float(item))))
            except (TypeError, ValueError):
                parsed.append(0.0)
        self._values = parsed
        try:
            if parsed:
                shown = ", ".join(f"{int(round(v))}%" for v in parsed[:16])
                desc = f"Uso por núcleo: {shown}"
                if len(parsed) > 16:
                    desc += f" (+{len(parsed) - 16} núcleos)"
                self.setAccessibleDescription(desc)
                self.setToolTip(desc)
            else:
                self.setAccessibleDescription("Uso por núcleo: sin datos")
                self.setToolTip("Uso por núcleo de CPU")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/widgets.py:set_values fallo ignorado: %r", exc)
        try:
            self.update()
        except RuntimeError:
            pass

    def values(self) -> list[float]:
        return list(self._values)

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().paintEvent(event)
        values = self._values
        if not values:
            return
        painter = None
        try:
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            width = float(max(1, self.width()))
            height = float(max(1, self.height()))
            count = len(values)
            gap = 2.0 if count <= 32 else 1.0
            if gap * (count - 1) >= width:
                gap = 0.0
            bar_w = max(1.0, (width - gap * (count - 1)) / count)
            track = QColor(SURFACE_ALT)
            painter.setPen(Qt.PenStyle.NoPen)
            for index, value in enumerate(values):
                x = index * (bar_w + gap)
                if value >= 90.0:
                    color = QColor(DANGER)
                elif value >= 75.0:
                    color = QColor(WARNING)
                else:
                    color = QColor(ACCENT)
                painter.setBrush(track)
                painter.drawRoundedRect(QRectF(x, 0.0, bar_w, height), 2.0, 2.0)
                fill_h = height * (value / 100.0)
                if fill_h > 0.0:
                    painter.setBrush(color)
                    painter.drawRoundedRect(QRectF(x, height - fill_h, bar_w, fill_h), 2.0, 2.0)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/widgets.py:paintEvent fallo ignorado: %r", exc)
        finally:
            if painter is not None:
                try:
                    painter.end()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/widgets.py:paintEvent fallo ignorado: %r", exc)


class KpiCard(QFrame):
    """Tarjeta KPI del Dashboard: título, % grande, tendencia y detalle.

    Una sola línea de detalle (``detail · subdetail``), minigráfica de ~60 s o barra
    lineal (disco) y nivel semántico ``ok``/``warn``/``crit`` como
    propiedad dinámica ``level`` consumida por ``ui/theme.py``
    (``#dashKpiCard``). ``set_metrics`` conserva la firma del gauge.

    ``detail_label`` y ``subdetail_label`` apuntan a la misma etiqueta:
    el detalle combinado vive en una sola línea para ahorrar alto.
    """

    def __init__(
        self,
        title: str,
        accent: str | QColor | None = None,
        parent: QWidget | None = None,
        *,
        bar: bool = False,
        warn_at: float = 75.0,
        crit_at: float = 90.0,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("dashKpiCard")
        self._title = str(title)
        self._warn_at = float(warn_at)
        self._crit_at = float(crit_at)
        self._value: float | None = None
        self.setMinimumHeight(108)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(2)

        title_row = QHBoxLayout()
        title_row.setContentsMargins(0, 0, 0, 0)
        title_row.setSpacing(6)
        self.title_label = QLabel(self._title.upper())
        self.title_label.setObjectName("dashKpiTitle")
        title_row.addWidget(self.title_label)
        title_row.addStretch(1)
        self.state_label = QLabel("")
        self.state_label.setObjectName("dashKpiState")
        self.state_label.setVisible(False)
        title_row.addWidget(self.state_label)
        layout.addLayout(title_row)

        self.value_label = QLabel("—")
        self.value_label.setObjectName("dashKpiValue")
        layout.addWidget(self.value_label)

        self.bar: QProgressBar | None
        self.spark: Sparkline | None
        self.circle: QWidget
        if bar:
            self.spark = None
            self.bar = QProgressBar()
            self.bar.setObjectName("dashKpiBar")
            self.bar.setRange(0, 100)
            self.bar.setValue(0)
            self.bar.setTextVisible(False)
            self.bar.setMinimumHeight(12)
            self.bar.setMaximumHeight(12)
            self.bar.setProperty("level", "ok")
            layout.addWidget(self.bar)
            # Alias histórico: el centro del antiguo gauge era el anillo.
            self.circle = self.bar
        else:
            color = accent if accent is not None else ACCENT
            self.spark = Sparkline([color], minimum_height=24, filled=True)
            self.spark.setAccessibleName(f"{self._title}: tendencia reciente")
            self.bar = None
            layout.addWidget(self.spark)
            self.circle = self.spark

        self.detail_label = QLabel("--")
        self.detail_label.setObjectName("dashKpiDetail")
        self.detail_label.setWordWrap(False)
        layout.addWidget(self.detail_label)
        # Una sola línea de detalle: ambos nombres apuntan a ella.
        self.subdetail_label = self.detail_label

        self.setProperty("level", "ok")
        self.setAccessibleName(self._title)
        self.setAccessibleDescription(f"{self._title}: sin datos")

    def _level_for(self, value: float) -> str:
        if value >= self._crit_at:
            return "crit"
        if value >= self._warn_at:
            return "warn"
        return "ok"

    def _repolish(self, widget: QWidget) -> None:
        try:
            style = widget.style()
            style.unpolish(widget)
            style.polish(widget)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/widgets.py:_repolish fallo ignorado: %r", exc)

    def set_metrics(self, value: float | None, detail: str, subdetail: str = "") -> None:
        try:
            parsed = max(0.0, min(100.0, float(value)))  # type: ignore[arg-type]
        except (TypeError, ValueError):
            parsed = None
        self._value = parsed
        if parsed is None:
            self.value_label.setText("—")
            level = "ok"
        else:
            self.value_label.setText(f"{int(round(parsed))}%")
            level = self._level_for(parsed)
            if self.spark is not None:
                self.spark.push(parsed)
        if self.bar is not None:
            self.bar.setValue(int(round(parsed)) if parsed is not None else 0)
            if self.bar.property("level") != level:
                self.bar.setProperty("level", level)
                self._repolish(self.bar)
        if level != self.property("level"):
            self.setProperty("level", level)
            self._repolish(self)
        if level == "crit":
            self.state_label.setText("Crítico")
            self.state_label.setVisible(True)
        elif level == "warn":
            self.state_label.setText("Aviso")
            self.state_label.setVisible(True)
        else:
            self.state_label.setText("")
            self.state_label.setVisible(False)
        parts = [str(detail)] if detail else []
        if subdetail:
            parts.append(str(subdetail))
        detail_text = " · ".join(parts) if parts else "--"
        self.detail_label.setText(detail_text)
        # En estrecho la línea se recorta: el texto completo queda
        # en el tooltip y en la descripción accesible (abajo).
        try:
            self.detail_label.setToolTip(detail_text)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/widgets.py:<módulo> fallo ignorado: %r", exc)
        state_text = {"ok": "", "warn": "aviso", "crit": "crítico"}[level]
        bits = [self._title]
        bits.append(f"{int(round(parsed))}%" if parsed is not None else "sin datos")
        if parts:
            bits.append(" · ".join(parts))
        if state_text:
            bits.append(state_text)
        try:
            self.setAccessibleDescription(", ".join(bits))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/widgets.py:<módulo> fallo ignorado: %r", exc)


# (GaugeCircle/CircularGauge eliminados en Fase 2: sustituidos por
# KpiCard; sin instanciaciones en producción ni tests.)


class TitleBar(QWidget):
    """Custom frameless title bar with drag and window controls."""

    settings_requested = Signal()
    minimize_requested = Signal()
    maximize_requested = Signal()

    def __init__(self, window: QWidget, parent: QWidget | None = None):
        super().__init__(parent)
        self._window = window
        self._drag_pos: QPoint | None = None
        self.setObjectName("titleBar")
        self.setFixedHeight(42)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 0, 0, 0)
        layout.setSpacing(0)

        title = QLabel("devhub")
        title.setObjectName("appTitle")
        layout.addWidget(title)

        subtitle = QLabel("  ·  Developer Hub")
        subtitle.setObjectName("muted")
        layout.addWidget(subtitle)
        layout.addStretch(1)

        self.btn_settings = self._make_button("\u2699", "settings")
        self.btn_settings.setToolTip("Ajustes globales (Ctrl+,)")
        self.btn_settings.setAccessibleName("Abrir Ajustes globales")
        self.btn_settings.setAccessibleDescription(
            "Abre la configuración global de DevHub desde cualquier sección"
        )
        self.btn_settings.clicked.connect(self.settings_requested.emit)

        self.btn_min = self._make_button("\u2013", "min")
        self.btn_max = self._make_button("\u25a1", "max")
        self.btn_close = self._make_button("\u2715", "close")

        self.btn_min.setToolTip("Minimizar")
        self.btn_max.setToolTip("Maximizar / restaurar")
        self.btn_close.setToolTip("Cerrar")
        self.btn_min.setAccessibleName("Minimizar ventana")
        self.btn_max.setAccessibleName("Maximizar o restaurar ventana")
        self.btn_close.setAccessibleName("Cerrar ventana")

        # La ventana decide (MainWindow): con música activa el «—»
        # entra al reproductor compacto; el «❐» sale de él restaurando
        # el estado anterior (fuera de compacto, maximiza clásico).
        self.btn_min.clicked.connect(self.minimize_requested.emit)
        self.btn_max.clicked.connect(self.maximize_requested.emit)
        self.btn_close.clicked.connect(self._window.close)

        layout.addWidget(self.btn_settings)
        layout.addWidget(self.btn_min)
        layout.addWidget(self.btn_max)
        layout.addWidget(self.btn_close)

    def _make_button(self, symbol: str, kind: str) -> QPushButton:
        button = QPushButton(symbol)
        button.setFixedSize(46, 42)
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        if kind == "close":
            hover = "background-color: #e81123; color: #ffffff;"
        elif kind == "settings":
            hover = f"background-color: {SURFACE_HOVER}; color: {ACCENT};"
        else:
            hover = f"background-color: {SURFACE_HOVER}; color: #ffffff;"
        button.setStyleSheet(
            f"QPushButton {{ background: transparent; color: {TEXT};"
            " border: none; border-radius: 0; font-size: 13px; }"
            f"QPushButton:hover {{ {hover} }}"
            f"QPushButton:pressed {{ background-color: {SURFACE}; }}"
        )
        return button

    def sync_maximize_button(self) -> None:
        """Refleja el estado maximizado actual en el icono del botón."""
        self.btn_max.setText("\u2750" if self._window.isMaximized() else "\u25a1")

    def _toggle_maximize(self) -> None:
        if self._window.isMaximized():
            self._window.showNormal()
        else:
            self._window.showMaximized()
        self.sync_maximize_button()

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt API
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_pos = (
                event.globalPosition().toPoint() - self._window.frameGeometry().topLeft()
            )
            event.accept()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 - Qt API
        if self._drag_pos is not None and event.buttons() & Qt.MouseButton.LeftButton:
            if self._window.isMaximized():
                self._window.showNormal()
                self.sync_maximize_button()
                self._drag_pos = QPoint(self._window.width() // 2, 21)
            self._window.move(event.globalPosition().toPoint() - self._drag_pos)
            event.accept()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 - Qt API
        self._drag_pos = None
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802 - Qt API
        if event.button() == Qt.MouseButton.LeftButton:
            # Mismo gesto que «❐»: en compacto sale de él; fuera,
            # alterna maximizado (MainWindow decide vía la señal).
            self.maximize_requested.emit()
            event.accept()
