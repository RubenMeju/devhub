"""Navegación lateral del diálogo de Ajustes.

Opciones a la izquierda (icono + etiqueta) y contenido de la sección
seleccionada a la derecha. Conserva la API de ``QTabWidget`` usada por
``SettingsDialog`` y los tests (``tabText``, ``currentIndex``,
``setCurrentWidget``, ``currentChanged``...).
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ui.icons import settings_icon
from ui.theme import ACCENT, TEXT_FAINT, TEXT_MUTED

SIDEBAR_WIDTH = 204
_ICON_SIZE = 18
_DEFAULT_ICONS = (
    "library",
    "playback",
    "general",
    "appearance",
    "vault",
    "panel",
    "maintenance",
    "updates",
)


class SettingsNav(QWidget):
    """Barra lateral de secciones de Ajustes + pila de contenido."""

    currentChanged = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("settingsNav")
        self._labels: list[str] = []
        self._icon_names: list[str] = []
        self._buttons: list[QPushButton] = []
        self._tooltips: dict[int, str] = {}

        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(12)

        self.sidebar = QFrame()
        self.sidebar.setObjectName("settingsSidebar")
        self.sidebar.setFixedWidth(SIDEBAR_WIDTH)
        side_layout = QVBoxLayout(self.sidebar)
        side_layout.setContentsMargins(10, 14, 10, 12)
        side_layout.setSpacing(6)

        self.caption = QLabel("SECCIONES")
        self.caption.setObjectName("settingsNavCaption")
        side_layout.addWidget(self.caption)
        side_layout.addSpacing(4)

        self._nav_layout = QVBoxLayout()
        self._nav_layout.setContentsMargins(0, 0, 0, 0)
        self._nav_layout.setSpacing(3)
        side_layout.addLayout(self._nav_layout)
        side_layout.addStretch(1)

        outer.addWidget(self.sidebar)

        self.stack = QStackedWidget()
        self.stack.setObjectName("settingsContent")
        self.stack.currentChanged.connect(self._on_stack_changed)
        outer.addWidget(self.stack, 1)

    # ------------------------------------------------------------------
    # API compatible con QTabWidget (subconjunto usado por Ajustes)
    # ------------------------------------------------------------------
    def addTab(
        self,
        widget: QWidget,
        label: str,
        icon_name: str | None = None,
    ) -> int:
        index = self.stack.addWidget(widget)
        if icon_name is None:
            icon_name = (
                _DEFAULT_ICONS[len(self._buttons)]
                if len(self._buttons) < len(_DEFAULT_ICONS)
                else ""
            )
        self._labels.append(str(label))
        self._icon_names.append(str(icon_name))

        button = QPushButton(str(label))
        button.setObjectName("settingsNavButton")
        button.setProperty("active", "false")
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        button.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        button.setMinimumHeight(38)
        button.setAccessibleName(f"Sección {label}")
        button.clicked.connect(
            lambda _checked=False, i=index: self.setCurrentIndex(i)
        )
        self._nav_layout.addWidget(button)
        self._buttons.append(button)
        self._refresh_states()
        return index

    def count(self) -> int:
        return self.stack.count()

    def indexOf(self, widget: QWidget) -> int:
        try:
            return int(self.stack.indexOf(widget))
        except (RuntimeError, TypeError):
            return -1

    def widget(self, index: int) -> QWidget | None:
        try:
            return self.stack.widget(int(index))
        except (RuntimeError, TypeError, ValueError):
            return None

    def tabText(self, index: int) -> str:
        try:
            return self._labels[int(index)]
        except (IndexError, TypeError, ValueError):
            return ""

    def setTabText(self, index: int, text: str) -> None:
        try:
            index = int(index)
            text = str(text)
            self._labels[index] = text
            button = self._buttons[index]
        except (IndexError, RuntimeError, TypeError, ValueError):
            return
        try:
            button.setText(text)
            button.setAccessibleName(f"Sección {text}")
        except RuntimeError:
            pass

    def setTabToolTip(self, index: int, tip: str) -> None:
        try:
            index = int(index)
            self._tooltips[index] = str(tip)
            self._buttons[index].setToolTip(str(tip))
        except (IndexError, TypeError, ValueError):
            pass
        except RuntimeError:
            pass

    def tabToolTip(self, index: int) -> str:
        try:
            return self._tooltips.get(int(index), "")
        except (TypeError, ValueError):
            return ""

    def currentIndex(self) -> int:
        return int(self.stack.currentIndex())

    def setCurrentIndex(self, index: int) -> None:
        try:
            self.stack.setCurrentIndex(int(index))
        except (RuntimeError, TypeError, ValueError):
            pass

    def currentWidget(self) -> QWidget | None:
        return self.stack.currentWidget()

    def setCurrentWidget(self, widget: QWidget) -> None:
        index = self.indexOf(widget)
        if index >= 0:
            self.setCurrentIndex(index)

    # ------------------------------------------------------------------
    # Estado visual
    # ------------------------------------------------------------------
    def _on_stack_changed(self, index: int) -> None:
        self._refresh_states()
        self.currentChanged.emit(int(index))

    def _refresh_states(self) -> None:
        try:
            current = int(self.stack.currentIndex())
        except RuntimeError:
            current = -1
        for i, button in enumerate(self._buttons):
            active = i == current
            try:
                button.setProperty("active", "true" if active else "false")
                self._apply_icon(button, i, active)
                button.style().unpolish(button)
                button.style().polish(button)
            except RuntimeError:
                pass

    def _apply_icon(self, button: QPushButton, index: int, active: bool) -> None:
        name = self._icon_names[index] if index < len(self._icon_names) else ""
        if not name:
            return
        color = ACCENT if active else TEXT_MUTED
        icon: Any = settings_icon(
            name,
            color=color,
            disabled_color=TEXT_FAINT,
            size_px=_ICON_SIZE,
        )
        if icon is None or icon.isNull():
            return
        button.setIcon(icon)
        button.setIconSize(QSize(_ICON_SIZE, _ICON_SIZE))
