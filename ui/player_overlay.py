"""Controles superpuestos de pantalla completa (Ocio / reproductor).

Arquitectura (opción A del diagnóstico):
- Un único ``QMediaPlayer`` vive en :class:`ui.player_widget.PlayerWidget`.
- Este módulo NO crea reproductores: solo aporta la ventana dedicada
  (``FullscreenWindow``) y la barra inferior (``ControlOverlay``).
- Al entrar en pantalla completa, ``PlayerWidget`` conmuta el sumidero con
  ``QMediaPlayer.setVideoOutput(fs_video)``; al salir lo restaura a su
  ``QVideoWidget`` embebido. No se detiene ni se recrea nada: la
  reproducción continúa (puede haber un parpadeo de 1 frame por el cambio
  de sink, sin corte de audio ni pérdida de posición).
- Importación de Multimedia opcional: sin ella la ventana muestra fondo
  negro + overlay (útil para tests offscreen y paquetes sin Addons).

Sin dependencias externas; compatible PySide6 6.12.0.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

try:  # Opcional: paquetes sin QtMultimedia deben seguir importando.
    from PySide6.QtMultimediaWidgets import QVideoWidget

    HAS_VIDEO_WIDGET = True
except ImportError:  # pragma: no cover - depende del entorno
    QVideoWidget = None  # type: ignore[assignment,misc]
    HAS_VIDEO_WIDGET = False


# Inactividad antes de auto-ocultar controles + cursor (ms).
HIDE_DELAY_MS = 3000


def _mk_button(text: str, tooltip: str = "") -> QPushButton:
    btn = QPushButton(text)
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    if tooltip:
        btn.setToolTip(tooltip)
    return btn


class ControlOverlay(QWidget):
    """Barra inferior semitransparente con los controles de reproducción.

    Emite señales; es ``PlayerWidget`` quien las conecta a sus slots
    existentes (``toggle_play``, seek, volumen, mute, salida). Así no se
    duplica lógica de reproducción.
    """

    play_toggled = Signal()
    seek_requested = Signal(int)
    volume_changed = Signal(int)
    mute_toggled = Signal()
    exit_requested = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._interacting = False
        self._build_ui()
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

    # -- construcción -------------------------------------------------
    def _build_ui(self) -> None:
        self.setStyleSheet(
            "ControlOverlay {"
            " background-color: rgba(8, 17, 28, 205);"
            " border: 1px solid rgba(255, 255, 255, 28);"
            " border-radius: 12px;"
            "}"
            "QLabel { color: #c9d4e3; font-size: 12px; background: transparent; border: none; }"
            "QPushButton { color: #e8eef7; background: rgba(255,255,255,12);"
            " border: 1px solid rgba(255,255,255,30); border-radius: 8px;"
            " padding: 6px 10px; font-size: 14px; }"
            "QPushButton:hover { background: rgba(255,255,255,28); }"
            "QSlider { background: transparent; }"
        )
        outer = QHBoxLayout(self)
        outer.setContentsMargins(12, 8, 12, 8)
        outer.setSpacing(8)

        self.btn_play = _mk_button("▶", "Reproducir / pausar (Espacio)")
        self.btn_play.setFixedWidth(56)
        self.btn_play.clicked.connect(self.play_toggled.emit)
        outer.addWidget(self.btn_play)

        self.time_current = QLabel("0:00")
        outer.addWidget(self.time_current)

        self.seek_slider = QSlider(Qt.Orientation.Horizontal)
        self.seek_slider.setRange(0, 0)
        self.seek_slider.setSingleStep(1000)
        self.seek_slider.setPageStep(10000)
        self.seek_slider.setToolTip("Arrastrar para avanzar o retroceder")
        self.seek_slider.sliderMoved.connect(self.seek_requested.emit)
        self.seek_slider.sliderPressed.connect(self._on_slider_pressed)
        self.seek_slider.sliderReleased.connect(self._on_slider_released)
        outer.addWidget(self.seek_slider, 1)

        self.time_total = QLabel("—")
        outer.addWidget(self.time_total)

        self.btn_mute = _mk_button("🔊", "Silenciar / activar sonido (M)")
        self.btn_mute.clicked.connect(self.mute_toggled.emit)
        outer.addWidget(self.btn_mute)

        self.volume_slider = QSlider(Qt.Orientation.Horizontal)
        self.volume_slider.setRange(0, 100)
        self.volume_slider.setValue(70)
        self.volume_slider.setMaximumWidth(120)
        self.volume_slider.setToolTip("Volumen (↑/↓)")
        self.volume_slider.valueChanged.connect(self.volume_changed.emit)
        self.volume_slider.sliderPressed.connect(self._on_slider_pressed)
        self.volume_slider.sliderReleased.connect(self._on_slider_released)
        outer.addWidget(self.volume_slider)

        self.btn_exit = _mk_button("✕ Salir", "Salir de pantalla completa (Esc)")
        self.btn_exit.clicked.connect(self.exit_requested.emit)
        outer.addWidget(self.btn_exit)

        for w in (self.seek_slider, self.volume_slider):
            w.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    # -- interacción (evita auto-ocultar durante drag) -----------------
    def _on_slider_pressed(self) -> None:
        self._interacting = True

    def _on_slider_released(self) -> None:
        self._interacting = False
        # El seek por click/drag emite sliderMoved en la mayoría de
        # estilos, pero por teclado/ruedecilla llega valueChanged sin
        # sliderMoved: sincronizar posición al soltar cubre ambos casos.
        try:
            self.seek_requested.emit(int(self.seek_slider.value()))
        except Exception:
            pass

    def is_interacting(self) -> bool:
        """True mientras el usuario arrastra seek o volumen."""
        try:
            if self.seek_slider.isSliderDown() or self.volume_slider.isSliderDown():
                return True
        except Exception:
            pass
        return bool(self._interacting)

    # -- sincronización (llamadas desde PlayerWidget, sin señales) -----
    def set_playing(self, playing: bool) -> None:
        self.btn_play.setText("⏸" if playing else "▶")

    def set_muted(self, muted: bool) -> None:
        self.btn_mute.setText("🔇" if muted else "🔊")

    def set_position(self, position_ms: int, duration_ms: int = 0) -> None:
        """Refleja posición/tiempos; bloquea señales para no realimentar."""
        from ui.player_widget import format_time_ms

        blocked_seek = self.seek_slider.blockSignals(True)
        blocked_vol = self.volume_slider.blockSignals(False)  # no tocar volumen
        try:
            if duration_ms > 0 and self.seek_slider.maximum() != duration_ms:
                self.seek_slider.setRange(0, duration_ms)
            if not self.is_interacting():
                self.seek_slider.setValue(max(0, int(position_ms)))
        finally:
            self.seek_slider.blockSignals(blocked_seek)
            self.volume_slider.blockSignals(blocked_vol)
        self.time_current.setText(format_time_ms(position_ms))

    def set_duration(self, duration_ms: int) -> None:
        from ui.player_widget import format_time_ms

        blocked = self.seek_slider.blockSignals(True)
        try:
            if duration_ms > 0:
                self.seek_slider.setRange(0, duration_ms)
                self.time_total.setText(format_time_ms(duration_ms))
            else:
                self.seek_slider.setRange(0, 0)
                self.time_total.setText("—")
        finally:
            self.seek_slider.blockSignals(blocked)

    def set_volume(self, percent: int, muted: bool = False) -> None:
        blocked = self.volume_slider.blockSignals(True)
        try:
            self.volume_slider.setValue(max(0, min(100, int(percent))))
        finally:
            self.volume_slider.blockSignals(blocked)
        self.set_muted(muted)


class FullscreenWindow(QWidget):
    """Ventana dedicada de pantalla completa: vídeo + overlay.

    - Fondo negro, el vídeo ocupa todo el espacio.
    - ``ControlOverlay`` flota abajo (geometría adaptativa en resize).
    - Emite ``mouse_moved`` con cualquier movimiento (la ventana, el
      vídeo y el overlay tienen mouse tracking) para que PlayerWidget
      muestre controles y reinicie el temporizador de ocultación.
    - Teclado propio (cuando tiene foco): Esc/F salir, Espacio play/pausa,
      ←/→ ±10s, M mute, ↑/↓ volumen. Emite ``key_action(str, int|None)``.
    """

    mouse_moved = Signal()
    exit_requested = Signal()
    key_action = Signal(str)  # play_toggle|seek_delta|mute|vol_delta|exit
    key_value = Signal(int)  # magnitud asociada (ms o %); -1 si N/A

    OVERLAY_MARGIN = 16
    OVERLAY_HEIGHT = 64

    def __init__(self, parent: QWidget | None = None):
        super().__init__(
            parent, Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet("FullscreenWindow { background-color: #000000; }")
        self.setMouseTracking(True)

        self.video_widget: QWidget | None = None
        if HAS_VIDEO_WIDGET and QVideoWidget is not None:
            self.video_widget = QVideoWidget(self)
            self.video_widget.setStyleSheet("background-color: #000000;")
            self.video_widget.setMouseTracking(True)
        else:  # Sin Multimedia: marcador negro (tests / paquetes Essentials).
            placeholder = QLabel("Sin vídeo", self)
            placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
            placeholder.setStyleSheet("color: #5b6b82; font-size: 18px;")
            self.video_widget = placeholder

        self.overlay = ControlOverlay(self)
        self.overlay.setMouseTracking(True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        assert self.video_widget is not None
        layout.addWidget(self.video_widget, 1)

        self._layout_overlay()
        self.overlay.raise_()

    # -- geometría adaptativa ------------------------------------------
    def _layout_overlay(self) -> None:
        w = max(320, self.width())
        h = self.OVERLAY_HEIGHT
        m = self.OVERLAY_MARGIN
        bar_w = max(280, w - 2 * m)
        x = (w - bar_w) // 2
        y = max(0, self.height() - h - m)
        self.overlay.setGeometry(x, y, bar_w, h)

    def resizeEvent(self, event) -> None:  # noqa: N802 (firma Qt)
        super().resizeEvent(event)
        self._layout_overlay()

    def showEvent(self, event) -> None:  # noqa: N802 (firma Qt)
        super().showEvent(event)
        self._layout_overlay()
        self.overlay.raise_()

    # -- ratón ----------------------------------------------------------
    def mouseMoveEvent(self, event) -> None:  # noqa: N802 (firma Qt)
        super().mouseMoveEvent(event)
        try:
            self.mouse_moved.emit()
        except Exception:
            pass

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        super().mouseDoubleClickEvent(event)
        try:
            self.exit_requested.emit()
        except Exception:
            pass

    # -- teclado ----------------------------------------------------------
    def keyPressEvent(self, event) -> None:  # noqa: N802 (firma Qt)
        try:
            key = event.key()
            if key in (Qt.Key.Key_Escape,):
                self.exit_requested.emit()
                event.accept()
                return
            if key in (Qt.Key.Key_F,):
                self.exit_requested.emit()
                event.accept()
                return
            if key in (Qt.Key.Key_Space, Qt.Key.Key_Return):
                self.key_value.emit(-1)
                self.key_action.emit("play_toggle")
                event.accept()
                return
            if key == Qt.Key.Key_M:
                self.key_value.emit(-1)
                self.key_action.emit("mute")
                event.accept()
                return
            if key == Qt.Key.Key_Left:
                self.key_value.emit(-10000)
                self.key_action.emit("seek_delta")
                event.accept()
                return
            if key == Qt.Key.Key_Right:
                self.key_value.emit(10000)
                self.key_action.emit("seek_delta")
                event.accept()
                return
            if key == Qt.Key.Key_Up:
                self.key_value.emit(5)
                self.key_action.emit("vol_delta")
                event.accept()
                return
            if key == Qt.Key.Key_Down:
                self.key_value.emit(-5)
                self.key_action.emit("vol_delta")
                event.accept()
                return
        except Exception:
            pass
        super().keyPressEvent(event)
