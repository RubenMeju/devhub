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

Sin dependencias externas; compatible PySide6 6.11.3.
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

# Intervalo del sondeo de respaldo de la posición del cursor (ms).
# Solo activo en fullscreen; solo MUESTRA controles, nunca los oculta.
POLL_INTERVAL_MS = 200

# Propiedad dinámica que marca widgets ya rastreados (tracking + filtro).
# Evita instalaciones duplicadas sin mantener listas con referencias.
TRACKED_PROP = "devhubFsTracked"

# Flags de la ventana OSD top-level: herramienta sin marco que nunca
# roba el foco (el teclado sigue en FullscreenWindow) y que el gestor
# de ventanas NO gestiona (override-redirect): así queda por encima
# también de la ventana fullscreen (Mutter/Muffin la eleva por encima
# de las _NET_WM_STATE_ABOVE normales). Visibilidad 100% manual.
OSD_WINDOW_FLAGS = (
    Qt.WindowType.Tool
    | Qt.WindowType.FramelessWindowHint
    | Qt.WindowType.WindowStaysOnTopHint
    | Qt.WindowType.WindowDoesNotAcceptFocus
    | Qt.WindowType.X11BypassWindowManagerHint
)


def _mk_button(text: str, tooltip: str = "") -> QPushButton:
    btn = QPushButton(text)
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    if tooltip:
        btn.setToolTip(tooltip)
    return btn


def _solid_style(base: str, hover: str, *, text: str = "#ffffff") -> str:
    """QSS para un botón de acción sólido (llamativo, con su color propio)."""
    return (
        "QPushButton {"
        f" background-color: {base}; color: {text};"
        " border: none; border-radius: 8px;"
        " padding: 6px 10px; font-size: 14px; font-weight: 700; }"
        "QPushButton:hover { background-color: " + hover + "; color: " + text + "; }"
        "QPushButton:pressed { background-color: rgba(0,0,0,45); }"
        "QPushButton:disabled {"
        " background-color: rgba(255,255,255,8); color: #6c6c75; }"
    )


# Paleta de acciones del reproductor (coherente con la vista embebida):
# reproducir = verde, pausar = ámbar, detener/salir = rojo,
# siguiente capítulo = violeta, pantalla completa = azul, carpeta = fantasma.
# Saltos ±20 s = cian (coherente con la vista embebida).
PLAY_BASE, PLAY_HOVER = "#16a34a", "#22c55e"
PAUSE_BASE, PAUSE_HOVER = "#d97706", "#f59e0b"
NEXT_BASE, NEXT_HOVER = "#7c3aed", "#8b5cf6"
EXIT_BASE, EXIT_HOVER = "#dc2626", "#ef4444"
SKIP_BASE, SKIP_HOVER = "#0e7490", "#0891b2"


class ControlOverlay(QWidget):
    """Barra inferior semitransparente con los controles de reproducción.

    Emite señales; es ``PlayerWidget`` quien las conecta a sus slots
    existentes (``toggle_play``, seek, volumen, mute, salida). Así no se
    duplica lógica de reproducción.
    """

    play_toggled = Signal()
    seek_requested = Signal(int)
    skip_requested = Signal(int)
    volume_changed = Signal(int)
    mute_toggled = Signal()
    exit_requested = Signal()
    next_requested = Signal()
    folder_requested = Signal()

    def __init__(self, parent: QWidget | None = None, top_level: bool = False):
        if top_level:
            super().__init__(None, OSD_WINDOW_FLAGS)
            # No activar al mostrar: el foco de teclado se queda en
            # FullscreenWindow (Esc/Espacio/flechas/M intactos).
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        else:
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
        self.btn_play.setStyleSheet(_solid_style(PLAY_BASE, PLAY_HOVER))
        self.btn_play.clicked.connect(self.play_toggled.emit)
        outer.addWidget(self.btn_play)

        self.btn_back20 = _mk_button("⏪ −20 s", "Retroceder 20 segundos")
        self.btn_back20.setStyleSheet(_solid_style(SKIP_BASE, SKIP_HOVER))
        self.btn_back20.clicked.connect(lambda: self.skip_requested.emit(-20000))
        outer.addWidget(self.btn_back20)

        self.btn_fwd20 = _mk_button("⏩ +20 s", "Adelantar 20 segundos")
        self.btn_fwd20.setStyleSheet(_solid_style(SKIP_BASE, SKIP_HOVER))
        self.btn_fwd20.clicked.connect(lambda: self.skip_requested.emit(20000))
        outer.addWidget(self.btn_fwd20)

        self.btn_next = _mk_button("⏭", "Reproducir el siguiente episodio")
        self.btn_next.setFixedWidth(48)
        self.btn_next.setStyleSheet(_solid_style(NEXT_BASE, NEXT_HOVER))
        self.btn_next.setVisible(False)
        self.btn_next.clicked.connect(self.next_requested.emit)
        outer.addWidget(self.btn_next)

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

        self.btn_folder = _mk_button("📁", "Abrir la carpeta del archivo en el explorador")
        self.btn_folder.setFixedWidth(44)
        self.btn_folder.clicked.connect(self.folder_requested.emit)
        outer.addWidget(self.btn_folder)

        self.btn_exit = _mk_button("✕ Salir", "Salir de pantalla completa (Esc)")
        self.btn_exit.setStyleSheet(_solid_style(EXIT_BASE, EXIT_HOVER))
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
        try:
            if playing:
                self.btn_play.setStyleSheet(_solid_style(PAUSE_BASE, PAUSE_HOVER))
            else:
                self.btn_play.setStyleSheet(_solid_style(PLAY_BASE, PLAY_HOVER))
        except Exception:
            pass

    def set_series_next_visible(self, visible: bool) -> None:
        """Muestra u oculta el botón de siguiente episodio."""
        try:
            self.btn_next.setVisible(bool(visible))
        except Exception:
            pass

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


class TitleOverlay(QWidget):
    """OSD superior con el título del contenido en pantalla completa.

    Ventana top-level con las mismas flags que ``ControlOverlay``
    (``OSD_WINDOW_FLAGS``): así queda por encima de la ventana nativa
    del vídeo en X11. Sin señales ni temporizadores propios: es
    ``PlayerWidget`` quien la muestra/oculta junto a la barra inferior
    (mismo ``_hide_timer``) y quien actualiza su texto.
    """

    def __init__(self, parent: QWidget | None = None, top_level: bool = True):
        if top_level:
            super().__init__(None, OSD_WINDOW_FLAGS)
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        else:
            super().__init__(parent)
        self._build_ui()
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

    def _build_ui(self) -> None:
        self.setStyleSheet(
            "TitleOverlay {"
            " background-color: rgba(8, 17, 28, 180);"
            " border: 1px solid rgba(255, 255, 255, 28);"
            " border-radius: 10px;"
            "}"
            "QLabel { color: #f3f6fb; font-size: 16px; font-weight: 700;"
            " background: transparent; border: none; }"
        )
        outer = QHBoxLayout(self)
        outer.setContentsMargins(14, 6, 14, 6)
        outer.setSpacing(8)
        self.title_label = QLabel("", self)
        self.title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.title_label.setWordWrap(False)
        try:
            self.title_label.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        except Exception:
            pass
        outer.addWidget(self.title_label, 1)

    def set_title(self, text: str) -> None:
        """Actualiza el texto (una línea, con elipsis si es largo)."""
        try:
            shown = str(text or "").strip() or "Sin título"
        except Exception:
            shown = "Sin título"
        self.title_label.setText(shown)
        try:
            self.title_label.setToolTip(shown)
        except Exception:
            pass

    def title_text(self) -> str:
        """Texto completo (tooltip) para tests sin depender del elidido."""
        try:
            return str(self.title_label.toolTip() or self.title_label.text() or "")
        except Exception:
            return ""

    def resizeEvent(self, event) -> None:  # noqa: N802 (firma Qt)
        super().resizeEvent(event)
        # Elipsis real en una sola línea según el ancho disponible.
        try:
            full = str(self.title_label.toolTip() or "")
            if not full:
                return
            avail = max(0, int(self.width()) - 28)
            if avail <= 0:
                return
            elided = self.title_label.fontMetrics().elidedText(
                full, Qt.TextElideMode.ElideRight, avail
            )
            if elided:
                # Evitar bucles: blockSignals no necesario en QLabel,
                # setText no emite señales que nos afecten.
                self.title_label.setText(elided)
        except Exception:
            pass


class FullscreenWindow(QWidget):
    """Ventana dedicada de pantalla completa: vídeo + overlays.

    - Fondo negro, el vídeo ocupa todo el espacio.
    - ``ControlOverlay`` flota abajo y ``TitleOverlay`` arriba
      (geometría adaptativa en resize); ambas son OSD top-level.
    - Emite ``mouse_moved`` con cualquier movimiento (la ventana, el
      vídeo y los overlays tienen mouse tracking) para que PlayerWidget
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
    TITLE_MARGIN_TOP = 16
    TITLE_HEIGHT = 44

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

        # Los overlays son ventanas OSD TOP-LEVEL (las crea PlayerWidget):
        # como hijos, la ventana nativa del vídeo siempre los tapa en el
        # servidor X por mucho raise_() que se haga (comprobado en real).
        self.overlay: ControlOverlay | None = None
        self.title_overlay: TitleOverlay | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        assert self.video_widget is not None
        layout.addWidget(self.video_widget, 1)

    # -- geometría adaptativa (la aplica PlayerWidget a la OSD) --------
    def place_overlay(self, overlay: ControlOverlay) -> None:
        """Posiciona la OSD top-level sobre la zona inferior del vídeo."""
        try:
            geo = self.geometry()
            w = max(320, geo.width())
            bar_w = max(280, w - 2 * self.OVERLAY_MARGIN)
            x = geo.x() + (w - bar_w) // 2
            y = geo.y() + max(0, geo.height() - self.OVERLAY_HEIGHT - self.OVERLAY_MARGIN)
            overlay.setGeometry(x, y, bar_w, self.OVERLAY_HEIGHT)
        except Exception:
            pass

    def place_title(self, title: TitleOverlay) -> None:
        """Posiciona la OSD del título sobre la zona superior del vídeo."""
        try:
            geo = self.geometry()
            w = max(320, geo.width())
            bar_w = max(280, w - 2 * self.OVERLAY_MARGIN)
            x = geo.x() + (w - bar_w) // 2
            y = geo.y() + self.TITLE_MARGIN_TOP
            title.setGeometry(x, y, bar_w, self.TITLE_HEIGHT)
        except Exception:
            pass

    def resizeEvent(self, event) -> None:  # noqa: N802 (firma Qt)
        super().resizeEvent(event)
        try:
            if self.overlay is not None and self.overlay.isVisible():
                self.place_overlay(self.overlay)
        except Exception:
            pass
        try:
            if self.title_overlay is not None and self.title_overlay.isVisible():
                self.place_title(self.title_overlay)
        except Exception:
            pass

    def showEvent(self, event) -> None:  # noqa: N802 (firma Qt)
        super().showEvent(event)
        try:
            if self.overlay is not None and self.overlay.isVisible():
                self.place_overlay(self.overlay)
        except Exception:
            pass
        try:
            if self.title_overlay is not None and self.title_overlay.isVisible():
                self.place_title(self.title_overlay)
        except Exception:
            pass

    def moveEvent(self, event) -> None:  # noqa: N802 (firma Qt)
        super().moveEvent(event)
        try:
            if self.overlay is not None and self.overlay.isVisible():
                self.place_overlay(self.overlay)
        except Exception:
            pass
        try:
            if self.title_overlay is not None and self.title_overlay.isVisible():
                self.place_title(self.title_overlay)
        except Exception:
            pass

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

    def closeEvent(self, event) -> None:  # noqa: N802 (firma Qt)
        # Cierre por el gestor de ventanas (p. ej. Alt+F4): salir por la
        # vía oficial para que PlayerWidget detenga timers y restaure vídeo.
        try:
            self.exit_requested.emit()
        except Exception:
            pass
        super().closeEvent(event)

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
