"""Estado vacío reutilizable de Ocio (Fase 1 fundación).

Un solo componente para los vacíos de Inicio/Películas/Series/Música/
Buscar/Historial/Estadísticas: icono + título + subtítulo + acciones.
Evita el patrón anterior de una línea muted de 12px sobre un hueco vacío.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QLabel, QPushButton, QVBoxLayout, QWidget

from ui.theme import TEXT, TEXT_MUTED


class OcioEmptyState(QWidget):
    """Panel centrado de estado vacío con CTA opcional."""

    primary_clicked = Signal()
    secondary_clicked = Signal()

    def __init__(
        self,
        title: str,
        subtitle: str = "",
        icon: str = "◌",
        primary_text: str = "",
        secondary_text: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("ocioEmptyState")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 32, 24, 32)
        layout.setSpacing(8)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.icon_label = QLabel(icon)
        self.icon_label.setObjectName("ocioEmptyIcon")
        self.icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.icon_label.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 32px;")
        layout.addWidget(self.icon_label)

        self.title_label = QLabel(title)
        self.title_label.setObjectName("ocioEmptyTitle")
        self.title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.title_label.setWordWrap(True)
        self.title_label.setStyleSheet(f"color: {TEXT}; font-size: 15px; font-weight: 700;")
        layout.addWidget(self.title_label)

        self.subtitle_label = QLabel(subtitle)
        self.subtitle_label.setObjectName("ocioEmptySubtitle")
        self.subtitle_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.subtitle_label.setWordWrap(True)
        self.subtitle_label.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
        self.subtitle_label.setVisible(bool(subtitle))
        layout.addWidget(self.subtitle_label)

        self.primary_button = QPushButton(primary_text)
        self.primary_button.setObjectName("primaryButton")
        self.primary_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.primary_button.setVisible(bool(primary_text))
        self.primary_button.clicked.connect(self.primary_clicked.emit)
        layout.addWidget(self.primary_button, 0, Qt.AlignmentFlag.AlignCenter)

        self.secondary_button = QPushButton(secondary_text)
        self.secondary_button.setObjectName("ghostButton")
        self.secondary_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.secondary_button.setVisible(bool(secondary_text))
        self.secondary_button.clicked.connect(self.secondary_clicked.emit)
        layout.addWidget(self.secondary_button, 0, Qt.AlignmentFlag.AlignCenter)

        # Accesibilidad: nombre único por estado.
        try:
            self.setAccessibleName(f"Estado vacío: {title}")
        except (RuntimeError, AttributeError):
            pass

    def set_texts(self, title: str, subtitle: str = "") -> None:
        try:
            self.title_label.setText(title)
            self.subtitle_label.setText(subtitle)
            self.subtitle_label.setVisible(bool(subtitle))
            self.setAccessibleName(f"Estado vacío: {title}")
        except RuntimeError:
            pass
