"""Ventanas flotantes tipo PiP (miniatura al minimizar/ocultar la app).

Dos widgets top-level sin marco, siempre por encima y sin activarse al
mostrarse:

- :class:`PipVideoWindow`: lleva el ``QVideoWidget`` que pasa a ser el
  ``VideoOutput`` del único ``QMediaPlayer`` (mismo truco que la ventana
  fullscreen). Barra inferior de arrastre con título, play/pausa y
  «volver» (⤢). Rueda del ratón: cicla tamaños 16:9 crecientes.
- :class:`PipMusicWindow`: envuelve un ``MusicMiniPlayer`` (variante
  mini) con una barra superior de arrastre y botón de volver.

Ninguna toca el reproductor: solo emiten señales de intención
(``restore_requested``, ``play_pause_requested``, ``geometry_released``).
La geometría (posición/tamaño) la persiste el dueño vía ``QSettings``.
Nunca lanzan en el constructor más allá de lo que Qt exija.
"""

from __future__ import annotations

import logging
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

logger = logging.getLogger(__name__)


def load_saved_pip_geometry(
    key: str, min_width: int, min_height: int
) -> tuple[int, int, int, int] | None:
    """Lee una geometría PiP persistida (``x,y,w,h``) si sigue siendo válida.

    Descarta valores malformados, tamaños bajo el mínimo y geometrías
    cuyo centro ya no cae en ninguna pantalla (monitor desenchufado).
    Compartido por la miniatura de vídeo y la de música (cada una con
    su clave QSettings y su tamaño mínimo). Nunca lanza.
    """
    try:
        from PySide6.QtCore import QSettings
        from PySide6.QtGui import QGuiApplication

        raw = str(QSettings("DevHub", "DevHub").value(key, "") or "")
        parts = [int(p) for p in raw.split(",") if p.strip() != ""]
        if len(parts) != 4:
            return None
        x, y, w, h = parts
        if w < min_width or h < min_height:
            return None
        for scr in QGuiApplication.screens():
            if scr.availableGeometry().contains(x + w // 2, y + h // 2):
                return x, y, w, h
    except Exception as exc:  # noqa: BLE001 - nunca lanza
        logger.debug("ui/pip_window.py:load_saved_pip_geometry fallo ignorado: %r", exc)
    return None


def save_pip_geometry(win: Any, key: str) -> None:
    """Persiste la geometría actual de ``win`` bajo ``key``. Nunca lanza."""
    try:
        from PySide6.QtCore import QSettings

        geo = win.geometry()
        QSettings("DevHub", "DevHub").setValue(
            key,
            f"{geo.x()},{geo.y()},{geo.width()},{geo.height()}",
        )
    except Exception as exc:  # noqa: BLE001 - nunca lanza
        logger.debug("ui/pip_window.py:save_pip_geometry fallo ignorado: %r", exc)

try:  # Import opcional, igual que en player_overlay/player_widget.
    from PySide6.QtMultimediaWidgets import QVideoWidget

    HAS_VIDEO_WIDGET = True
except ImportError:  # pragma: no cover - depende del entorno
    QVideoWidget = None  # type: ignore[assignment,misc]
    HAS_VIDEO_WIDGET = False

_PIP_FLAGS = (
    Qt.WindowType.Tool
    | Qt.WindowType.FramelessWindowHint
    | Qt.WindowType.WindowStaysOnTopHint
)

_PIP_QSS = """
QWidget#pipWindow { background-color: #101216; border: 1px solid #2c313a; }
QWidget#pipHandle { background-color: #171b21; }
QLabel#pipTitle { color: #e8eaed; font-size: 12px; }
QPushButton#pipBtn {
    color: #e8eaed; background-color: transparent; border: none;
    font-size: 13px; padding: 2px 8px;
}
QPushButton#pipBtn:hover { background-color: #232833; }
"""

#: Anchos del ciclo de rueda (ventana 16:9 para vídeo).
PIP_VIDEO_WIDTHS = (320, 480, 640, 800)
PIP_DEFAULT_WIDTH = 320
PIP_DEFAULT_HEIGHT = 180


class _DragHandle(QWidget):
    """Barra de arrastre/restore común a las dos ventanas PiP."""

    def __init__(self, owner: QWidget, title: str = "") -> None:
        super().__init__(owner)
        self.setObjectName("pipHandle")
        self.setFixedHeight(26)
        self.setCursor(Qt.CursorShape.SizeAllCursor)
        self._owner = owner
        self._drag_offset = None
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 0, 4, 0)
        lay.setSpacing(4)
        self.title_label = QLabel(title, self)
        self.title_label.setObjectName("pipTitle")
        self.title_label.setCursor(Qt.CursorShape.SizeAllCursor)
        lay.addWidget(self.title_label, 1)
        self.btn_restore = QPushButton("⤢", self)
        self.btn_restore.setObjectName("pipBtn")
        self.btn_restore.setToolTip("Volver a DevHub")
        self.btn_restore.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_restore.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        lay.addWidget(self.btn_restore)
        # ✕: cerrar la miniatura PAUSANDO si está sonando y minimizando
        # del todo (decisión del usuario). No es «detener»: en la PiP
        # musical detener la canción sigue siendo el stop del mini-player.
        self.btn_close = QPushButton("✕", self)
        self.btn_close.setObjectName("pipBtn")
        self.btn_close.setToolTip("Cerrar miniatura y pausar")
        self.btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_close.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_close.clicked.connect(self._emit_close)
        lay.addWidget(self.btn_close)

    def _emit_close(self) -> None:
        try:
            close = getattr(self._owner, "close_requested", None)
            if close is not None:
                close.emit()
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/pip_window.py:_emit_close fallo ignorado: %r", exc)

    def set_title(self, text: str) -> None:
        try:
            self.title_label.setText(str(text or ""))
        except Exception as exc:  # noqa: BLE001 - cosmético: nunca lanza
            logger.debug("ui/pip_window.py:set_title fallo ignorado: %r", exc)

    # -- arrastre: se mueve la ventana dueña -----------------------------
    def mousePressEvent(self, event: Any) -> None:  # noqa: N802 - Qt API
        try:
            if event.button() == Qt.MouseButton.LeftButton:
                self._drag_offset = event.globalPosition().toPoint() - self._owner.pos()
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/pip_window.py:mousePressEvent fallo ignorado: %r", exc)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: Any) -> None:  # noqa: N802 - Qt API
        try:
            if self._drag_offset is not None:
                self._owner.move(event.globalPosition().toPoint() - self._drag_offset)
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/pip_window.py:mouseMoveEvent fallo ignorado: %r", exc)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: Any) -> None:  # noqa: N802 - Qt API
        try:
            if self._drag_offset is not None:
                self._drag_offset = None
                notify = getattr(self._owner, "_pip_geometry_released", None)
                if callable(notify):
                    notify()
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/pip_window.py:mouseReleaseEvent fallo ignorado: %r", exc)
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: Any) -> None:  # noqa: N802 - Qt API
        try:
            restore = getattr(self._owner, "restore_requested", None)
            if restore is not None:
                restore.emit()
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/pip_window.py:mouseDoubleClickEvent fallo ignorado: %r", exc)
        super().mouseDoubleClickEvent(event)


class PipVideoWindow(QWidget):
    """Miniatura de vídeo: recibe el ``VideoOutput`` del reproductor."""

    restore_requested = Signal()
    close_requested = Signal()  # ✕: ocultar sin detener (escape total)
    play_pause_requested = Signal()
    geometry_released = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent, _PIP_FLAGS)
        self.setObjectName("pipWindow")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setStyleSheet(_PIP_QSS)
        self.setFixedSize(PIP_DEFAULT_WIDTH, PIP_DEFAULT_HEIGHT + 26)

        if HAS_VIDEO_WIDGET and QVideoWidget is not None:
            self.video_widget: QWidget = QVideoWidget(self)
            self.video_widget.setStyleSheet("background-color: #000000;")
        else:  # Sin Multimedia: marcador (tests / paquetes Essentials).
            self.video_widget = QLabel("Sin vídeo", self)
            self.video_widget.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.video_widget.setStyleSheet(
                "color: #5b6b82; font-size: 14px; background-color: #000000;"
            )

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self.video_widget, 1)
        self.handle = _DragHandle(self)
        lay.addWidget(self.handle)
        # Botón de play/pausa en la barra, antes del de volver.
        self.btn_play = QPushButton("❚❚", self.handle)
        self.btn_play.setObjectName("pipBtn")
        self.btn_play.setToolTip("Reproducir/Pausar (Espacio)")
        self.btn_play.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_play.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_play.clicked.connect(lambda _=False: self.play_pause_requested.emit())
        self.handle.btn_restore.clicked.connect(
            lambda _=False: self.restore_requested.emit()
        )
        try:
            self.handle.layout().insertWidget(1, self.btn_play)
        except Exception as exc:  # noqa: BLE001 - cosmético: nunca lanza
            logger.debug("ui/pip_window.py:PipVideoWindow fallo ignorado: %r", exc)

    # -- API cosmética (la sincroniza el dueño) ---------------------------
    def set_title(self, text: str) -> None:
        self.handle.set_title(text)

    def set_playing(self, playing: bool) -> None:
        try:
            self.btn_play.setText("❚❚" if playing else "▶")
        except Exception as exc:  # noqa: BLE001 - cosmético: nunca lanza
            logger.debug("ui/pip_window.py:set_playing fallo ignorado: %r", exc)

    def _pip_geometry_released(self) -> None:
        try:
            self.geometry_released.emit()
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/pip_window.py:_pip_geometry_released fallo ignorado: %r", exc)

    def wheelEvent(self, event: Any) -> None:  # noqa: N802 - Qt API
        """Cicla el tamaño 16:9 (320 → 480 → 640 → 800 → 320…)."""
        try:
            delta = int(event.angleDelta().y())
            if delta:
                w = int(self.width())
                idx = min(
                    range(len(PIP_VIDEO_WIDTHS)),
                    key=lambda i: abs(PIP_VIDEO_WIDTHS[i] - w),
                )
                idx = (idx + (1 if delta > 0 else -1)) % len(PIP_VIDEO_WIDTHS)
                nw = PIP_VIDEO_WIDTHS[idx]
                nh = int(round(nw * 9 / 16)) + 26
                # Anclar la esquina inferior derecha al cambiar de tamaño.
                geo = self.geometry()
                self.setFixedSize(nw, nh)
                self.move(geo.x() + geo.width() - nw, geo.y() + geo.height() - nh)
                self.geometry_released.emit()
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/pip_window.py:wheelEvent fallo ignorado: %r", exc)
        super().wheelEvent(event)


class PipMusicWindow(QWidget):
    """Miniatura musical: envuelve un ``MusicMiniPlayer`` (mini)."""

    restore_requested = Signal()
    close_requested = Signal()  # ✕ de la barra: ocultar sin detener
    geometry_released = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent, _PIP_FLAGS)
        self.setObjectName("pipWindow")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setStyleSheet(_PIP_QSS)

        from ui.music_mini_player import MusicMiniPlayer

        self.mini = MusicMiniPlayer(self, variant="mini")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.handle = _DragHandle(self)
        self.handle.btn_restore.clicked.connect(
            lambda _=False: self.restore_requested.emit()
        )
        lay.addWidget(self.handle)
        lay.addWidget(self.mini)
        self.setFixedWidth(480)

    def _pip_geometry_released(self) -> None:
        try:
            self.geometry_released.emit()
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/pip_window.py:_pip_geometry_released fallo ignorado: %r", exc)

    def set_state(self, payload: dict[str, Any] | None) -> None:
        try:
            self.mini.set_state(payload)
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/pip_window.py:set_state fallo ignorado: %r", exc)
