"""Barra de navegación interna de Ocio (Fase 1 fundación).

Navegación integrada en la parte superior de Ocio, sin sustituir la
navegación global de DevHub. Secciones: Inicio | Películas | Series |
Música | Historial | Estadísticas + buscador global siempre visible.

La búsqueda es global (filtra/presenta resultados sin ser una isla):
escribir muestra la página de resultados; limpiar o Esc devuelve a la
sección anterior con su scroll intacto.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLineEdit, QPushButton, QWidget

from ui.theme import OCIO_HOME_QSS, TOPBAR_HEIGHT


class OcioTopBar(QFrame):
    """Botones de sección + buscador global. Emite una señal por destino."""

    home_requested = Signal()
    movies_requested = Signal()
    series_requested = Signal()
    music_requested = Signal()
    history_requested = Signal()
    search_changed = Signal(str)
    search_escaped = Signal()
    stats_requested = Signal()

    # "search" se conserva como sección interna (modo búsqueda, sin botón
    # activo) por compatibilidad con llamantes que hacen
    # set_section("search") / current_section() == "search".
    SECTIONS = ("home", "movies", "series", "music", "history", "search", "stats")
    PRIMARY_SECTIONS = ("home", "movies", "series", "music")
    SECONDARY_SECTIONS = ("history", "stats")
    BUTTON_SECTIONS = PRIMARY_SECTIONS + SECONDARY_SECTIONS

    _LABELS = {
        "home": "Inicio",
        "movies": "Películas",
        "series": "Series",
        "music": "Música",
        "history": "Historial",
        "stats": "Estadísticas",
    }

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

        for group_name, sections in (
            ("media", self.PRIMARY_SECTIONS),
            ("library", self.SECONDARY_SECTIONS),
        ):
            if group_name == "library":
                separator = QFrame()
                separator.setObjectName("topBarSeparator")
                separator.setFixedSize(1, 22)
                layout.addSpacing(4)
                layout.addWidget(separator)
                layout.addSpacing(4)
            for section in sections:
                label = self._LABELS[section]
                button = QPushButton(label)
                button.setObjectName("topBarButton")
                button.setProperty("navGroup", group_name)
                button.setProperty("active", "true" if section == "home" else "false")
                button.setCursor(Qt.CursorShape.PointingHandCursor)
                button.setToolTip(label)
                try:
                    button.setAccessibleName(f"Sección {label}")
                except (RuntimeError, AttributeError):
                    pass
                button.clicked.connect(lambda _=False, s=section: self._on_section(s))
                layout.addWidget(button)
                self._buttons[section] = button

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Buscar en Ocio…")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setToolTip("Buscar en películas, series, música y descargas (Esc para volver)")
        try:
            self.search_edit.setAccessibleName("Buscar en Ocio")
        except (RuntimeError, AttributeError):
            pass
        # Buscador global: siempre visible, no solo en una subpestaña.
        self.search_edit.setVisible(True)
        self.search_edit.textChanged.connect(self._on_search_text)
        layout.addSpacing(8)
        layout.addWidget(self.search_edit, 10)

        self._refresh()

    def _on_section(self, section: str) -> None:
        self.set_section(section)
        if section == "home":
            self.home_requested.emit()
        elif section == "movies":
            self.movies_requested.emit()
        elif section == "series":
            self.series_requested.emit()
        elif section == "music":
            self.music_requested.emit()
        elif section == "history":
            self.history_requested.emit()
        elif section == "stats":
            self.stats_requested.emit()

    def _on_search_text(self, text: str) -> None:
        self.search_changed.emit(text)

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt API
        try:
            from PySide6.QtCore import Qt as _Qt

            if event.key() in (_Qt.Key.Key_Escape,):
                if self.search_edit.hasFocus() and self.search_edit.text():
                    self.search_edit.clear()
                    self.search_escaped.emit()
                    event.accept()
                    return
        except (RuntimeError, AttributeError):
            pass
        super().keyPressEvent(event)

    def set_section(self, section: str) -> None:
        if section not in self.SECTIONS:
            return
        self._current = section
        self._refresh()

    def current_section(self) -> str:
        return self._current

    def search_text(self) -> str:
        return self.search_edit.text()

    def focus_search(self) -> None:
        try:
            self.search_edit.setFocus()
        except RuntimeError:
            pass

    def _refresh(self) -> None:
        for section, button in self._buttons.items():
            active = "true" if section == self._current else "false"
            button.setProperty("active", active)
            # Refrescar el estilo del selector de propiedad dinámica.
            button.style().unpolish(button)
            button.style().polish(button)
