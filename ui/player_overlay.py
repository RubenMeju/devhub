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

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, Qt, QTimer, Signal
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


def _is_offscreen() -> bool:
    """True en tests offscreen: animaciones desactivadas (estado síncrono)."""
    try:
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance()
        if app is not None:
            try:
                return str(app.platformName()).lower() == "offscreen"
            except Exception:
                pass
    except Exception:
        pass
    try:
        import os as _os

        return str(_os.environ.get("QT_QPA_PLATFORM", "")).lower() == "offscreen"
    except Exception:
        return False


def _stop_prop_anim(widget: QWidget, name: str) -> None:
    """Detiene y olvida una animación guardada en propiedad dinámica."""
    try:
        old = widget.property(name)
    except Exception:
        return
    if old is None:
        return
    try:
        try:
            old.stop()
        except Exception:
            pass
        widget.setProperty(name, None)
    except Exception:
        pass


def _fade_widget(
    widget: QWidget, *, show: bool, duration_ms: int = 200, slide_px: int = 0
) -> None:
    """Fade sin parpadeo ante llamadas repetidas (movimiento del ratón).

    - Mostrar: si ya está visible y opaco (o solo se está mostrando),
      no hace nada: re-llamar en cada MouseMove NO reinicia la
      animación. Si estaba oculto, ``setVisible(True)`` inmediato
      (los tests ven ``isVisible()==True`` al instante) y anima
      opacidad actual→1. Si estaba ocultándose, cancela el fade-out
      y vuelve a opaco sin pasar por 0 (evita el parpadeo).
    - Ocultar: no-op si ya oculto o si el fade-out ya corre. En
      offscreen se oculta de inmediato (tests).
    - Sin slide por defecto: mover una top-level con
      ``X11BypassWindowManagerHint`` en cada mousemove era la otra
      fuente del parpadeo. Se conserva el parámetro por compatibilidad
      pero se ignora.
    """
    try:
        if show:
            _stop_prop_anim(widget, "_fs_hide_anim")
            try:
                hiding = bool(widget.property("_fs_hiding"))
            except Exception:
                hiding = False
            try:
                visible = bool(widget.isVisible())
            except Exception:
                visible = False
            try:
                opacity = float(widget.windowOpacity())
            except Exception:
                opacity = 1.0
            if _is_offscreen():
                try:
                    widget.setProperty("_fs_hiding", False)
                except Exception:
                    pass
                try:
                    widget.setWindowOpacity(1.0)
                except Exception:
                    pass
                if not visible:
                    widget.setVisible(True)
                return
            if visible and not hiding and opacity >= 0.98:
                # Ya mostrado y opaco: no reiniciar nada.
                return
            if visible and hiding:
                # Interrumpe el fade-out: vuelve a opaco desde el nivel
                # actual, sin parpadeo por 0.
                start = max(0.0, min(1.0, opacity))
            else:
                widget.setVisible(True)
                start = 0.0
                try:
                    widget.setWindowOpacity(0.0)
                except Exception:
                    pass
            try:
                widget.setProperty("_fs_hiding", False)
            except Exception:
                pass
            try:
                _stop_prop_anim(widget, "_fs_anim")
                anim = QPropertyAnimation(widget, b"windowOpacity", widget)
                # Transición corta si solo se interrumpe un fade-out.
                dur = 120 if start > 0.01 else max(0, int(duration_ms))
                anim.setDuration(dur)
                anim.setStartValue(start)
                anim.setEndValue(1.0)
                anim.setEasingCurve(QEasingCurve.Type.OutCubic)
                anim.finished.connect(lambda: widget.setProperty("_fs_anim", None))
                widget.setProperty("_fs_anim", anim)
                anim.start()
            except Exception:
                try:
                    widget.setWindowOpacity(1.0)
                except Exception:
                    pass
            return
        # Ocultar.
        if _is_offscreen():
            _stop_prop_anim(widget, "_fs_anim")
            _stop_prop_anim(widget, "_fs_hide_anim")
            try:
                widget.setProperty("_fs_hiding", False)
            except Exception:
                pass
            try:
                widget.setWindowOpacity(1.0)
            except Exception:
                pass
            widget.setVisible(False)
            return
        try:
            visible = bool(widget.isVisible())
        except Exception:
            visible = False
        if not visible:
            return
        try:
            if bool(widget.property("_fs_hiding")):
                return  # fade-out ya en curso
        except Exception:
            pass
        _stop_prop_anim(widget, "_fs_anim")
        _stop_prop_anim(widget, "_fs_hide_anim")
        try:
            widget.setProperty("_fs_hiding", True)
        except Exception:
            pass
        try:
            anim = QPropertyAnimation(widget, b"windowOpacity", widget)
            anim.setDuration(180)
            try:
                anim.setStartValue(max(0.0, min(1.0, float(widget.windowOpacity() or 1.0))))
            except Exception:
                anim.setStartValue(1.0)
            anim.setEndValue(0.0)
            anim.setEasingCurve(QEasingCurve.Type.InCubic)

            def _done() -> None:
                try:
                    widget.setVisible(False)
                except Exception:
                    pass
                try:
                    widget.setWindowOpacity(1.0)
                except Exception:
                    pass
                try:
                    widget.setProperty("_fs_hiding", False)
                except Exception:
                    pass
                try:
                    widget.setProperty("_fs_hide_anim", None)
                except Exception:
                    pass
                try:
                    widget.setProperty("_fs_anim", None)
                except Exception:
                    pass

            try:
                anim.finished.connect(_done)
            except Exception:
                pass
            widget.setProperty("_fs_hide_anim", anim)
            anim.start()
        except Exception:
            try:
                widget.setProperty("_fs_hiding", False)
            except Exception:
                pass
            try:
                widget.setVisible(False)
            except Exception:
                pass
    except Exception:
        try:
            widget.setVisible(bool(show))
        except Exception:
            pass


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

# Acento de progreso estilo streaming (rojo Netflix) para el seek.
SEEK_ACCENT = "#e50914"
SEEK_ACCENT_HOVER = "#f6121d"


def _ghost_style_fs() -> str:
    """Botón fantasma claro para la OSD fullscreen (jerarquía secundaria)."""
    return (
        "QPushButton {"
        " color: #f3f6fb; background: rgba(255,255,255,10);"
        " border: 1px solid rgba(255,255,255,22); border-radius: 9px;"
        " padding: 7px 10px; font-size: 14px; font-weight: 600; }"
        "QPushButton:hover { background: rgba(255,255,255,22);"
        " border-color: rgba(255,255,255,45); }"
        "QPushButton:pressed { background: rgba(255,255,255,32); }"
        "QPushButton:disabled { color: #8a93a5; background: transparent;"
        " border-color: rgba(255,255,255,12); }"
    )


def _play_circle_style(playing: bool, size: int = 52) -> str:
    """Play principal: píldora con icono + texto de estado.

    Verde (``#16a34a``) en pausa → acción "Reproducir"; ámbar
    (``#d97706``) en reproducción → acción "Pausar". Misma convención
    que la vista embebida para que el estado se lea por color y texto.
    """
    bg = "#16a34a" if not playing else "#d97706"
    hover = "#22c55e" if not playing else "#f59e0b"
    radius = max(16, int(size) // 2)
    return (
        "QPushButton {"
        f" background-color: {bg}; color: #ffffff;"
        f" border: none; border-radius: {radius}px;"
        " padding: 0px 18px; font-size: 15px; font-weight: 800; }"
        f"QPushButton:hover {{ background-color: {hover}; }}"
        "QPushButton:pressed { background-color: rgba(0,0,0,45); }"
    )


def _ghost_style_fs_big() -> str:
    """Variante grande de la fantasma: solo para skip ±20s y siguiente."""
    return (
        "QPushButton {"
        " color: #f3f6fb; background: rgba(255,255,255,10);"
        " border: 1px solid rgba(255,255,255,22); border-radius: 10px;"
        " padding: 9px 14px; font-size: 15px; font-weight: 600; }"
        "QPushButton:hover { background: rgba(255,255,255,22);"
        " border-color: rgba(255,255,255,45); }"
        "QPushButton:pressed { background: rgba(255,255,255,32); }"
        "QPushButton:disabled { color: #8a93a5; background: transparent;"
        " border-color: rgba(255,255,255,12); }"
    )


def _exit_ghost_danger_style() -> str:
    """Salir: fantasma con hover rojo (menos agresivo que sólido)."""
    return (
        "QPushButton {"
        " color: #f3f6fb; background: rgba(255,255,255,10);"
        " border: 1px solid rgba(255,255,255,22); border-radius: 9px;"
        " padding: 7px 10px; font-size: 13px; font-weight: 700; }"
        "QPushButton:hover { background: rgba(220,38,38,85);"
        " border-color: rgba(248,113,113,80); color: #ffffff; }"
        "QPushButton:pressed { background: rgba(220,38,38,120); }"
    )


def _seek_slider_style() -> str:
    """Seek fino estilo YouTube/Netflix: pista 5px + handle redondo."""
    return (
        "QSlider { background: transparent; min-height: 22px; }"
        "QSlider::groove:horizontal {"
        " height: 5px; border-radius: 3px;"
        " background: rgba(255,255,255,30); margin: 0px 0px; }"
        "QSlider::sub-page:horizontal {"
        f" background: {SEEK_ACCENT}; border-radius: 3px; }}"
        "QSlider::handle:horizontal {"
        " background: #ffffff; border: none; border-radius: 7px;"
        " width: 14px; height: 14px; margin: -5px 0px; }"
        "QSlider::handle:horizontal:hover {"
        f" background: {SEEK_ACCENT_HOVER}; width: 16px; height: 16px;"
        " margin: -6px 0px; }"
        "QSlider::add-page:horizontal { background: transparent; }"
    )


def _volume_slider_style() -> str:
    """Volumen compacto: pista fina blanca con handle pequeño."""
    return (
        "QSlider { background: transparent; min-height: 20px; }"
        "QSlider::groove:horizontal {"
        " height: 4px; border-radius: 2px;"
        " background: rgba(255,255,255,28); }"
        "QSlider::sub-page:horizontal {"
        " background: rgba(255,255,255,85); border-radius: 2px; }"
        "QSlider::handle:horizontal {"
        " background: #ffffff; border: none; border-radius: 6px;"
        " width: 12px; height: 12px; margin: -4px 0px; }"
        "QSlider::handle:horizontal:hover { background: #ffffff; }"
    )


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
        # Opción B (Netflix/YouTube): degradado inferior a ancho completo,
        # seek fino arriba + fila de botones abajo. Sin pastilla flotante.
        self.setStyleSheet(
            "ControlOverlay {"
            " background: qlineargradient(x1:0, y1:0, x2:0, y2:1,"
            " stop:0 rgba(0, 0, 0, 0),"
            " stop:0.45 rgba(0, 0, 0, 110),"
            " stop:1 rgba(0, 0, 0, 190));"
            " border: none; border-radius: 0px;"
            "}"
            "QLabel { color: #dbe2ef; font-size: 12px; font-weight: 600;"
            " background: transparent; border: none; }"
            "QLabel#timeRemaining { color: #9aa5b8; }"
            f"{_seek_slider_style()}"
            f"{_volume_slider_style()}"
        )
        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 6, 24, 10)
        outer.setSpacing(2)

        # Fila superior: seek a ancho completo + tiempos.
        seek_row = QHBoxLayout()
        seek_row.setSpacing(10)
        seek_row.setContentsMargins(0, 0, 0, 0)
        self.time_current = QLabel("0:00")
        self.time_current.setMinimumWidth(44)
        seek_row.addWidget(self.time_current, 0)

        self.seek_slider = QSlider(Qt.Orientation.Horizontal)
        self.seek_slider.setRange(0, 0)
        self.seek_slider.setSingleStep(1000)
        self.seek_slider.setPageStep(10000)
        self.seek_slider.setToolTip("Arrastrar para avanzar o retroceder")
        self.seek_slider.setStyleSheet(_seek_slider_style())
        self.seek_slider.sliderMoved.connect(self.seek_requested.emit)
        self.seek_slider.sliderPressed.connect(self._on_slider_pressed)
        self.seek_slider.sliderReleased.connect(self._on_slider_released)
        seek_row.addWidget(self.seek_slider, 1)

        self.time_total = QLabel("—")
        seek_row.addWidget(self.time_total, 0)
        self.time_remaining = QLabel("—")
        self.time_remaining.setObjectName("timeRemaining")
        self.time_remaining.setToolTip("Tiempo restante")
        seek_row.addWidget(self.time_remaining, 0)
        outer.addLayout(seek_row)

        # Fila inferior: acciones a la izquierda, salida a la derecha.
        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        btn_row.setContentsMargins(0, 2, 0, 0)

        self.btn_play = _mk_button("▶ Reproducir", "Reproducir (Espacio o clic en el vídeo)")
        self.btn_play.setFixedHeight(52)
        self.btn_play.setMinimumWidth(170)
        self.btn_play.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_play.setStyleSheet(_play_circle_style(False))
        self.btn_play.clicked.connect(self.play_toggled.emit)
        btn_row.addWidget(self.btn_play)

        self.btn_back20 = _mk_button("⏪ 20", "Retroceder 20 segundos (←)")
        self.btn_back20.setStyleSheet(_ghost_style_fs_big())
        self.btn_back20.setFixedHeight(44)
        self.btn_back20.setMinimumWidth(100)
        self.btn_back20.clicked.connect(lambda: self.skip_requested.emit(-20000))
        btn_row.addWidget(self.btn_back20)

        self.btn_fwd20 = _mk_button("20 ⏩", "Adelantar 20 segundos (→)")
        self.btn_fwd20.setStyleSheet(_ghost_style_fs_big())
        self.btn_fwd20.setFixedHeight(44)
        self.btn_fwd20.setMinimumWidth(100)
        self.btn_fwd20.clicked.connect(lambda: self.skip_requested.emit(20000))
        btn_row.addWidget(self.btn_fwd20)

        self.btn_next = _mk_button("⏭ Sig.", "Reproducir el siguiente episodio")
        self.btn_next.setStyleSheet(_ghost_style_fs_big())
        self.btn_next.setFixedHeight(44)
        self.btn_next.setMinimumWidth(104)
        self.btn_next.setVisible(False)
        self.btn_next.clicked.connect(self.next_requested.emit)
        btn_row.addWidget(self.btn_next)

        # Volumen colapsable: icono siempre visible, slider solo en hover.
        self.btn_mute = _mk_button("🔊", "Silenciar / activar sonido (M)")
        self.btn_mute.setStyleSheet(_ghost_style_fs())
        self.btn_mute.setFixedSize(42, 36)
        self.btn_mute.clicked.connect(self.mute_toggled.emit)
        btn_row.addWidget(self.btn_mute)

        self.volume_slider = QSlider(Qt.Orientation.Horizontal)
        self.volume_slider.setRange(0, 100)
        self.volume_slider.setValue(70)
        self.volume_slider.setFixedWidth(90)
        self.volume_slider.setToolTip("Volumen (↑/↓)")
        self.volume_slider.setStyleSheet(_volume_slider_style())
        self.volume_slider.valueChanged.connect(self.volume_changed.emit)
        self.volume_slider.sliderPressed.connect(self._on_slider_pressed)
        self.volume_slider.sliderReleased.connect(self._on_slider_released)
        self.volume_slider.setVisible(False)
        btn_row.addWidget(self.volume_slider)

        btn_row.addStretch(1)

        self.btn_folder = _mk_button("📁", "Abrir la carpeta del archivo en el explorador")
        self.btn_folder.setStyleSheet(_ghost_style_fs())
        self.btn_folder.setFixedSize(44, 36)
        self.btn_folder.clicked.connect(self.folder_requested.emit)
        btn_row.addWidget(self.btn_folder)

        self.btn_exit = _mk_button("✕ Salir", "Salir de pantalla completa (Esc)")
        self.btn_exit.setStyleSheet(_exit_ghost_danger_style())
        self.btn_exit.setFixedHeight(36)
        self.btn_exit.clicked.connect(self.exit_requested.emit)
        btn_row.addWidget(self.btn_exit)
        outer.addLayout(btn_row)

        for w in (self.seek_slider, self.volume_slider):
            w.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        # Volumen: expandir en hover sobre icono/slider, colapsar al salir.
        self._vol_collapse = QTimer(self)
        self._vol_collapse.setSingleShot(True)
        self._vol_collapse.setInterval(600)
        try:
            self._vol_collapse.timeout.connect(self._collapse_volume)
        except Exception:
            pass
        for watched in (self.btn_mute, self.volume_slider):
            try:
                watched.installEventFilter(self)
            except Exception:
                pass

    # -- volumen colapsable -------------------------------------------
    def _expand_volume(self) -> None:
        try:
            self._vol_collapse.stop()
        except Exception:
            pass
        try:
            if not self.volume_slider.isVisible():
                self.volume_slider.setVisible(True)
        except Exception:
            pass

    def _collapse_volume(self) -> None:
        try:
            if self.is_interacting():
                return
            self.volume_slider.setVisible(False)
        except Exception:
            pass

    def _schedule_vol_collapse(self) -> None:
        try:
            self._vol_collapse.stop()
            self._vol_collapse.start(600)
        except Exception:
            pass

    def eventFilter(self, watched, event) -> bool:  # noqa: N802 (firma Qt)
        try:
            from PySide6.QtCore import QEvent

            etype = event.type() if event is not None else None
            if watched in (self.btn_mute, self.volume_slider):
                if etype == QEvent.Type.Enter:
                    self._expand_volume()
                    return False
                if etype == QEvent.Type.Leave:
                    self._schedule_vol_collapse()
                    return False
        except Exception:
            pass
        try:
            return super().eventFilter(watched, event)
        except Exception:
            return False

    # -- animaciones (fade + slide, con fast-path offscreen) -----------
    def fade_in(self) -> None:
        """Muestra con fade/slide; ``isVisible`` queda True de inmediato."""
        _fade_widget(self, show=True, duration_ms=220, slide_px=12)

    def fade_out(self) -> None:
        """Oculta con fade; en offscreen es inmediato (tests)."""
        _fade_widget(self, show=False)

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
        if playing:
            self.btn_play.setText("⏸ Pausa")
            self.btn_play.setToolTip("Pausar (Espacio o clic en el vídeo)")
        else:
            self.btn_play.setText("▶ Reproducir")
            self.btn_play.setToolTip("Reproducir (Espacio o clic en el vídeo)")
        try:
            self.btn_play.setStyleSheet(_play_circle_style(bool(playing)))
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

    def _update_remaining(self, position_ms: int, duration_ms: int) -> None:
        try:
            label = getattr(self, "time_remaining", None)
            if label is None:
                return
            if duration_ms > 0 and position_ms >= 0:
                from ui.player_widget import format_time_ms

                rest = max(0, int(duration_ms) - int(position_ms))
                label.setText(f"−{format_time_ms(rest)}")
            else:
                label.setText("—")
        except Exception:
            pass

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
        self._update_remaining(int(position_ms or 0), int(duration_ms or 0))

    def set_duration(self, duration_ms: int) -> None:
        from ui.player_widget import format_time_ms

        blocked = self.seek_slider.blockSignals(True)
        try:
            if duration_ms > 0:
                self.seek_slider.setRange(0, duration_ms)
                self.time_total.setText(format_time_ms(duration_ms))
                try:
                    self._update_remaining(
                        int(self.seek_slider.value()), int(duration_ms)
                    )
                except Exception:
                    pass
            else:
                self.seek_slider.setRange(0, 0)
                self.time_total.setText("—")
                try:
                    self.time_remaining.setText("—")
                except Exception:
                    pass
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
        # Degradado superior cinematográfico (transparente abajo). Se
        # conserva la firma de color para el test de legibilidad.
        self.setStyleSheet(
            "TitleOverlay {"
            " background: qlineargradient(x1:0, y1:0, x2:0, y2:1,"
            " stop:0 rgba(8, 17, 28, 210),"
            " stop:0.7 rgba(8, 17, 28, 140),"
            " stop:1 rgba(8, 17, 28, 0));"
            " border: none; border-radius: 0px;"
            "}"
            "QLabel { color: #f3f6fb; font-size: 16px; font-weight: 700;"
            " background: transparent; border: none; }"
            "QLabel#titleSub { color: #b9c2d4; font-size: 12px; font-weight: 600; }"
        )
        outer = QHBoxLayout(self)
        outer.setContentsMargins(24, 8, 24, 8)
        outer.setSpacing(8)
        self.title_label = QLabel("", self)
        self.title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.title_label.setWordWrap(False)
        try:
            self.title_label.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        except Exception:
            pass
        outer.addWidget(self.title_label, 1)

    def fade_in(self) -> None:
        _fade_widget(self, show=True, duration_ms=200, slide_px=-8)

    def fade_out(self) -> None:
        _fade_widget(self, show=False)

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


class CenterFlashOverlay(QWidget):
    """Icono gigante central (▶/⏸) que parpadea al alternar reproducción.

    OSD top-level con las mismas flags (queda sobre el vídeo nativo).
    Sin interacción: solo muestra + fade-out automático.
    """

    FLASH_SIZE = 132

    def __init__(self, parent: QWidget | None = None):
        super().__init__(None, OSD_WINDOW_FLAGS)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(
            "CenterFlashOverlay { background: transparent; border: none; }"
        )
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.icon_label = QLabel("▶", self)
        self.icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.icon_label.setStyleSheet(
            "QLabel {"
            " color: #ffffff; font-size: 52px; font-weight: 900;"
            " background: rgba(0, 0, 0, 110);"
            " border: 2px solid rgba(255, 255, 255, 70);"
            " border-radius: 66px; }"
        )
        self.icon_label.setFixedSize(self.FLASH_SIZE, self.FLASH_SIZE)
        outer.addWidget(self.icon_label, 0, Qt.AlignmentFlag.AlignCenter)
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.setInterval(550)
        try:
            self._hide_timer.timeout.connect(self._on_hide_tick)
        except Exception:
            pass

    def flash(self, playing: bool) -> None:
        """Muestra ▶ si ahora reproduce, ⏸ si pausó, y se auto-oculta."""
        try:
            self.icon_label.setText("▶" if playing else "⏸")
        except Exception:
            pass
        try:
            if _is_offscreen():
                # En tests no molestar: visible breve y síncrono.
                self.setVisible(True)
                self.setVisible(False)
                return
            self.setVisible(True)
            try:
                self.setWindowOpacity(0.92)
            except Exception:
                pass
            self._hide_timer.stop()
            self._hide_timer.start(550)
        except Exception:
            pass

    def _on_hide_tick(self) -> None:
        try:
            _fade_widget(self, show=False)
        except Exception:
            try:
                self.setVisible(False)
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

    OVERLAY_MARGIN = 0
    OVERLAY_HEIGHT = 96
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
        self.flash_overlay: CenterFlashOverlay | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        assert self.video_widget is not None
        layout.addWidget(self.video_widget, 1)

    # -- geometría adaptativa (la aplica PlayerWidget a la OSD) --------
    def place_overlay(self, overlay: ControlOverlay) -> None:
        """Barra inferior a ancho completo (degradado Netflix)."""
        try:
            geo = self.geometry()
            w = max(320, geo.width())
            overlay.setGeometry(
                geo.x(),
                geo.y() + max(0, geo.height() - self.OVERLAY_HEIGHT),
                w,
                self.OVERLAY_HEIGHT,
            )
        except Exception:
            pass

    def place_title(self, title: TitleOverlay) -> None:
        """Título superior a ancho completo (degradado)."""
        try:
            geo = self.geometry()
            w = max(320, geo.width())
            title.setGeometry(
                geo.x(), geo.y() + self.TITLE_MARGIN_TOP, w, self.TITLE_HEIGHT
            )
        except Exception:
            pass

    def place_flash(self, flash: CenterFlashOverlay) -> None:
        """Centra el flash gigante en la ventana fullscreen."""
        try:
            geo = self.geometry()
            size = int(CenterFlashOverlay.FLASH_SIZE)
            x = geo.x() + (max(320, geo.width()) - size) // 2
            y = geo.y() + (max(200, geo.height()) - size) // 2
            flash.setGeometry(x, y, size, size)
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
        try:
            if self.flash_overlay is not None and self.flash_overlay.isVisible():
                self.place_flash(self.flash_overlay)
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
        try:
            if self.flash_overlay is not None and self.flash_overlay.isVisible():
                self.place_flash(self.flash_overlay)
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
        try:
            if self.flash_overlay is not None and self.flash_overlay.isVisible():
                self.place_flash(self.flash_overlay)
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
