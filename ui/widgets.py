"""Reusable visual components (custom title bar and circular gauges)."""

from __future__ import annotations

from PySide6.QtCore import QPoint, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ui.theme import ACCENT, BORDER, SURFACE, SURFACE_HOVER, TEXT


class GaugeCircle(QWidget):
    """Paints the circular progress ring with the percentage in the centre."""

    def __init__(self, accent: QColor, parent: QWidget | None = None):
        super().__init__(parent)
        self._accent = QColor(accent)
        self._value = 0.0
        self.setMinimumSize(116, 116)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def set_value(self, value: float | None) -> None:
        try:
            self._value = max(0.0, min(100.0, float(value)))
        except (TypeError, ValueError):
            self._value = 0.0
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt API
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        side = min(self.width(), self.height())
        if side <= 12:
            return

        pen_width = max(7.0, side * 0.075)
        margin = pen_width / 2.0 + 3.0
        rect = QRectF(
            (self.width() - side) / 2.0 + margin,
            (self.height() - side) / 2.0 + margin,
            side - 2.0 * margin,
            side - 2.0 * margin,
        )

        painter.setPen(QPen(QColor(BORDER), pen_width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawArc(rect, 0, 360 * 16)

        if self._value > 0.0:
            color = QColor(255, 79, 69) if self._value >= 85.0 else self._accent
            painter.setPen(QPen(color, pen_width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            span = -int(360 * 16 * self._value / 100.0)
            painter.drawArc(rect, 90 * 16, span)

        font = QFont(self.font())
        font.setPixelSize(max(13, int(rect.width() * 0.24)))
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QColor(255, 255, 255))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, f"{int(round(self._value))}%")


class CircularGauge(QFrame):
    """Card with a title, a circular gauge and two detail lines."""

    def __init__(self, title: str, accent: QColor, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("gaugeCard")
        self.setMinimumHeight(222)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 13, 14, 12)
        layout.setSpacing(6)

        self.title_label = QLabel(title.upper())
        self.title_label.setObjectName("gaugeTitle")
        self.title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.title_label)

        self.circle = GaugeCircle(accent)
        layout.addWidget(self.circle, stretch=1)

        self.detail_label = QLabel("--")
        self.detail_label.setObjectName("gaugeDetail")
        self.detail_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.detail_label)

        self.subdetail_label = QLabel(" ")
        self.subdetail_label.setObjectName("gaugeSubDetail")
        self.subdetail_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.subdetail_label)

    def set_metrics(self, value: float | None, detail: str, subdetail: str = "") -> None:
        self.circle.set_value(value)
        self.detail_label.setText(detail)
        self.subdetail_label.setText(subdetail or " ")


class TitleBar(QWidget):
    """Custom frameless title bar with drag and window controls."""

    settings_requested = Signal()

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

        self.btn_min.clicked.connect(self._window.showMinimized)
        self.btn_max.clicked.connect(self._toggle_maximize)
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
                event.globalPosition().toPoint()
                - self._window.frameGeometry().topLeft()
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
            self._toggle_maximize()
            event.accept()
