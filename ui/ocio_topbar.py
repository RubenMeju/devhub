"""Barra de navegación interna de Ocio (Fase 1).

Navegación integrada en la parte superior de Ocio, sin sustituir la
navegación global de DevHub. Secciones: Inicio | Películas | Series |
Buscar | Estadísticas.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLineEdit, QPushButton, QWidget

from ui.theme import OCIO_HOME_QSS, TOPBAR_HEIGHT


class OcioTopBar(QFrame):
    """Botones de sección + buscador. Emite una señal por destino."""

    home_requested = Signal()
    movies_requested = Signal()
    series_requested = Signal()
    search_changed = Signal(str)
    stats_requested = Signal()

    SECTIONS = ("home", "movies", "series", "search", "stats")

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ocioTopBar")
        self.setStyleSheet(OCIO_HOME_QSS)
        self.setFixedHeight(TOPBAR_HEIGHT)
        self._current = "home"
        self._buttons: dict[str, QPushButton] = {}

        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 6, 8, 6)
        layout.setSpacing(4)
        # Stretch inicial: centra el grupo Inicio/Películas/Series/Buscar
        # entre este y el stretch final.
        layout.addStretch(1)

        for section, label in (
            ("home", "Inicio"),
            ("movies", "Películas"),
            ("series", "Series"),
            ("search", "Buscar"),
            ("stats", "Estadísticas"),
        ):
            button = QPushButton(label)
            button.setObjectName("topBarButton")
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setProperty("active", "true" if section == "home" else "false")
            button.clicked.connect(lambda _=False, s=section: self._on_section(s))
            layout.addWidget(button)
            self._buttons[section] = button

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Buscar por título…")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setVisible(False)
        self.search_edit.textChanged.connect(self._on_search_text)
        layout.addWidget(self.search_edit, 10)
        # Separador expansivo: con el buscador oculto empuja los widgets
        # finales (estado TMDB, ajustes) a la derecha; con el buscador
        # visible su factor 1 frente al 10 del buscador apenas le resta ancho.
        layout.addStretch(1)

        self._refresh()

    def _on_section(self, section: str) -> None:
        self.set_section(section)
        if section == "home":
            self.home_requested.emit()
        elif section == "movies":
            self.movies_requested.emit()
        elif section == "series":
            self.series_requested.emit()
        elif section == "stats":
            self.stats_requested.emit()
        elif section == "search":
            self.search_edit.setFocus()

    def _on_search_text(self, text: str) -> None:
        self.search_changed.emit(text)

    def set_section(self, section: str) -> None:
        if section not in self.SECTIONS:
            return
        self._current = section
        self.search_edit.setVisible(section == "search")
        self._refresh()

    def current_section(self) -> str:
        return self._current

    def search_text(self) -> str:
        return self.search_edit.text()

    def _refresh(self) -> None:
        for section, button in self._buttons.items():
            active = "true" if section == self._current else "false"
            button.setProperty("active", active)
            # Refrescar el estilo del selector de propiedad dinámica.
            button.style().unpolish(button)
            button.style().polish(button)
