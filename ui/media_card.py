"""Reusable media card widget for the Ocio tab."""

from __future__ import annotations

from PySide6.QtCore import Qt, QRectF, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPixmap, QBrush
from PySide6.QtWidgets import QApplication, QFrame, QLabel, QVBoxLayout, QWidget

from ui.theme import ACCENT, BG, SURFACE, SURFACE_ALT, SURFACE_HOVER, TEXT, TEXT_MUTED, BORDER


def _hex_to_rgb(value: str) -> tuple[int, int, int]:
    """#rrggbb a tupla, en Python puro (sin QColor)."""
    text = value.strip().lstrip("#")
    return (int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16))


_ACCENT_RGB = _hex_to_rgb(ACCENT)


class MediaCard(QFrame):
    """A poster card with title and kind badge. Emits ``clicked(id)`` on single click
    and ``double_clicked(id)`` on double click."""

    clicked = Signal(str)
    double_clicked = Signal(str)

    POSTER_WIDTH = 200
    POSTER_HEIGHT = 300
    CARD_RADIUS = 12

    def __init__(
        self,
        item_id: str,
        title: str,
        kind: str,
        poster_path: str | None,
        parent: QWidget | None = None,
        subtitle: str | None = None,
    ):
        super().__init__(parent)
        self._item_id = item_id
        self._title = title
        self._kind = kind
        self._poster_path = poster_path
        self._subtitle = subtitle
        self._poster_pixmap: QPixmap | None = None

        self.setFixedWidth(self.POSTER_WIDTH)
        self.setMinimumHeight(self.POSTER_HEIGHT + 56)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setObjectName("mediaCard")

        # Retrasar el "clicked" para no dispararlo también en un doble-clic
        # (Qt envía release + doubleClick + release). Si llega el doble-clic
        # se cancela el clic sencillo pendiente.
        self._click_timer = QTimer(self)
        self._click_timer.setSingleShot(True)
        try:
            interval = QApplication.instance().doubleClickInterval() if QApplication.instance() else 300
        except Exception:
            interval = 300
        self._click_timer.setInterval(int(interval) + 30 if interval else 300)
        self._click_timer.timeout.connect(lambda: self.clicked.emit(self._item_id))

        self._build_ui()
        self._load_poster()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.poster_label = QLabel()
        self.poster_label.setFixedSize(self.POSTER_WIDTH, self.POSTER_HEIGHT)
        self.poster_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.poster_label)

        footer = QWidget()
        footer.setFixedHeight(56)
        footer_layout = QVBoxLayout(footer)
        footer_layout.setContentsMargins(10, 6, 10, 8)
        footer_layout.setSpacing(2)

        self.title_label = QLabel(self._title)
        self.title_label.setWordWrap(True)
        self.title_label.setStyleSheet(f"color: {TEXT}; font-size: 12px; font-weight: 600;")
        footer_layout.addWidget(self.title_label)

        if self._subtitle:
            kind_text = self._subtitle
        else:
            kind_text = "🎬 Película" if self._kind == "movie" else "📺 Serie"
        self.kind_label = QLabel(kind_text)
        self.kind_label.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 11px;")
        footer_layout.addWidget(self.kind_label)

        layout.addWidget(footer)

        self.setStyleSheet(f"""
            QFrame#mediaCard {{
                background-color: {SURFACE};
                border: 1px solid {BORDER};
                border-radius: {self.CARD_RADIUS}px;
            }}
            QFrame#mediaCard:hover {{
                background-color: {SURFACE_HOVER};
                border-color: {ACCENT};
            }}
        """)

    def _load_poster(self) -> None:
        if self._poster_path:
            pixmap = QPixmap(self._poster_path)
            if not pixmap.isNull():
                self._poster_pixmap = pixmap.scaled(
                    self.POSTER_WIDTH,
                    self.POSTER_HEIGHT,
                    Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                    Qt.TransformationMode.SmoothTransformation,
                )
                self._update_poster_label()
                return

        self._generate_placeholder()

    def _generate_placeholder(self) -> None:
        pixmap = QPixmap(self.POSTER_WIDTH, self.POSTER_HEIGHT)
        pixmap.fill(QColor(SURFACE_ALT))

        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        rect = QRectF(0, 0, self.POSTER_WIDTH, self.POSTER_HEIGHT)

        for i in range(self.POSTER_HEIGHT):
            alpha = int(0.15 * (1.0 - i / self.POSTER_HEIGHT) * 255)
            # NOTA: no usar QColor.setAlpha()/setAlphaF(): el wheel
            # PySide6 cp310 (bundle AppImage, Python 3.10) corrompe el
            # refcount de None al combinarlo con setPen (cuelgue
            # none_dealloc). El constructor QColor(r,g,b,a) es seguro.
            painter.setPen(QColor(*_ACCENT_RGB, alpha))
            painter.drawLine(0, i, self.POSTER_WIDTH, i)

        font = QFont()
        font.setPointSize(14)
        font.setBold(True)
        painter.setFont(font)

        text_rect = QRectF(20, 20, self.POSTER_WIDTH - 40, self.POSTER_HEIGHT - 40)
        painter.setPen(QColor(TEXT))
        painter.drawText(text_rect, Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self._title)

        kind_font = QFont()
        kind_font.setPointSize(24)
        painter.setFont(kind_font)
        kind_text = "🎬" if self._kind == "movie" else "📺"
        painter.drawText(text_rect, Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignHCenter, kind_text)

        painter.end()
        self._poster_pixmap = pixmap
        self._update_poster_label()

    def _update_poster_label(self) -> None:
        if self._poster_pixmap:
            rounded = self._rounded_pixmap(self._poster_pixmap, self.CARD_RADIUS, top_only=True)
            self.poster_label.setPixmap(rounded)

    @staticmethod
    def _rounded_pixmap(source: QPixmap, radius: int, top_only: bool = False) -> QPixmap:
        size = source.size()
        result = QPixmap(size)
        result.fill(Qt.GlobalColor.transparent)

        painter = QPainter(result)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        path = QPainterPath()
        if top_only:
            path.moveTo(0, radius)
            path.lineTo(0, size.height())
            path.lineTo(size.width(), size.height())
            path.lineTo(size.width(), radius)
            path.arcTo(QRectF(size.width() - 2 * radius, 0, 2 * radius, 2 * radius), 0, -90)
            path.arcTo(QRectF(0, 0, 2 * radius, 2 * radius), -90, -90)
        else:
            path.addRoundedRect(QRectF(0, 0, size.width(), size.height()), radius, radius)
        painter.setClipPath(path)
        painter.drawPixmap(0, 0, source)
        painter.end()

        return result

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802 - Qt API
        if event.button() == Qt.MouseButton.LeftButton:
            if self._click_timer.isActive():
                self._click_timer.stop()
            self.double_clicked.emit(self._item_id)
            event.accept()
        else:
            super().mouseDoubleClickEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 - Qt API
        if event.button() == Qt.MouseButton.LeftButton:
            if not self._click_timer.isActive():
                self._click_timer.start()
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    @property
    def item_id(self) -> str:
        return self._item_id


class MediaCardDelegate(QWidget):
    """Internal helper - not used directly, kept for potential grid layout optimisation."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
