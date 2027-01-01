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

import logging

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from ui.player_time import format_time_ms
from ui.theme import (
    PLAYER_NEXT,
    PLAYER_VOL_MAX_W,
    PLAYER_VOL_MIN_W,
    player_icon_button_qss,
    player_next_button_qss,
    player_play_button_qss,
    player_slider_qss,
    player_volume_slider_qss,
)

logger = logging.getLogger("ui.player_widget")  # namespace histórico (Fase C)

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

# Tiempo que el indicador «NN %» del volumen permanece visible tras el
# último cambio del usuario (arrastrar, tecla o rueda).
VOLUME_VALUE_HIDE_MS = 1200

# Ancho del tirador del slider de volumen (player_volume_slider_qss):
# solo para centrar el indicador sobre el tirador.
_VOLUME_HANDLE_PX = 12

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


def osd_window_flags(platform_name: str = ""):
    """Flags OSD según la plataforma de Qt.

    En Wayland no existe el bypass del gestor de ventanas de X11: se
    omite ``X11BypassWindowManagerHint`` (la ventana sigue siendo Tool,
    sin marco, stays-on-top y sin robar el foco; algunos compositores
    la gestionan, con fallback = visibilidad manual). En el resto
    (xcb/offscreen) se conservan los flags históricos completos.
    """
    try:
        name = str(platform_name or "")
    except Exception:  # noqa: BLE001 - nombre ilegible = flags históricos
        name = ""
    if name.lower().startswith("wayland"):
        return OSD_WINDOW_FLAGS & ~Qt.WindowType.X11BypassWindowManagerHint
    return OSD_WINDOW_FLAGS


def _detected_osd_flags():
    """Flags OSD para la plataforma actual (históricos si no se sabe)."""
    try:
        from PySide6.QtGui import QGuiApplication

        return osd_window_flags(str(QGuiApplication.platformName() or ""))
    except Exception:  # noqa: BLE001 - sin GUI = flags históricos
        return OSD_WINDOW_FLAGS


def _is_offscreen() -> bool:
    """True en tests offscreen: animaciones desactivadas (estado síncrono)."""
    try:
        from PySide6.QtGui import QGuiApplication
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance()
        if app is not None:
            try:
                return str(QGuiApplication.platformName() or "").lower() == "offscreen"
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_overlay.py:_is_offscreen fallo ignorado: %r", exc)
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("ui/player_overlay.py:_is_offscreen fallo ignorado: %r", exc)
    try:
        import os as _os

        return str(_os.environ.get("QT_QPA_PLATFORM", "")).lower() == "offscreen"
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("ui/player_overlay.py:_is_offscreen fallo ignorado: %r", exc)
        return False


def _stop_prop_anim(widget: QWidget, name: str) -> None:
    """Detiene y olvida una animación guardada en propiedad dinámica."""
    try:
        old = widget.property(name)
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("ui/player_overlay.py:_stop_prop_anim fallo ignorado: %r", exc)
        return
    if old is None:
        return
    try:
        try:
            old.stop()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:_stop_prop_anim fallo ignorado: %r", exc)
        widget.setProperty(name, None)
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("ui/player_overlay.py:_stop_prop_anim fallo ignorado: %r", exc)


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
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_overlay.py:<módulo> fallo ignorado: %r", exc)
                hiding = False
            try:
                visible = bool(widget.isVisible())
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_overlay.py:<módulo> fallo ignorado: %r", exc)
                visible = False
            try:
                opacity = float(widget.windowOpacity())
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_overlay.py:<módulo> fallo ignorado: %r", exc)
                opacity = 1.0
            # Guarda anti-«fade quedado a medias»: visible, sin fade-out
            # en curso, translúcido y SIN ninguna animación corriendo
            # no se recupera solo (la animación murió fuera — p. ej.
            # un cambio de modo la paró sin terminar). Estado estable
            # imposible a propósito: opaco ya, sin reiniciar nada.
            if visible and not hiding and opacity < 0.98:
                _anim_alive = False
                for _prop in ("_fs_anim", "_fs_hide_anim"):
                    try:
                        _a = widget.property(_prop)
                        if _a is not None and _a.state() == QPropertyAnimation.State.Running:
                            _anim_alive = True
                            break
                    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                        logger.debug("ui/player_overlay.py:<módulo> fallo ignorado: %r", exc)
                if not _anim_alive:
                    try:
                        widget.setWindowOpacity(1.0)
                    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                        logger.debug("ui/player_overlay.py:<módulo> fallo ignorado: %r", exc)
                    return
            if _is_offscreen():
                try:
                    widget.setProperty("_fs_hiding", False)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_overlay.py:<módulo> fallo ignorado: %r", exc)
                try:
                    widget.setWindowOpacity(1.0)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_overlay.py:<módulo> fallo ignorado: %r", exc)
                if not visible:
                    widget.setVisible(True)
                return
            if visible and not hiding:
                if opacity >= 0.98:
                    # Ya mostrado y opaco: no reiniciar nada. Limpia
                    # una referencia a una animación ya terminada.
                    try:
                        _existing_done = widget.property("_fs_anim")
                    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                        logger.debug("ui/player_overlay.py:<módulo> fallo ignorado: %r", exc)
                        _existing_done = None
                    if _existing_done is not None:
                        try:
                            if _existing_done.state() != QPropertyAnimation.State.Running:
                                widget.setProperty("_fs_anim", None)
                            else:
                                return
                        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                            logger.debug("ui/player_overlay.py:<módulo> fallo ignorado: %r", exc)
                    return
                # Visible pero aún translúcido (fade-in en curso): NO
                # reiniciar desde 0. Cada MouseMove llegaba aquí y
                # reseteaba opacity a 0.0, por eso parpadeaba hasta que
                # el ratón se quedaba quieto. Si ya hay animación de
                # mostrar corriendo, dejarla terminar.
                try:
                    _existing_show = widget.property("_fs_anim")
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_overlay.py:<módulo> fallo ignorado: %r", exc)
                    _existing_show = None
                if _existing_show is not None:
                    try:
                        if _existing_show.state() == QPropertyAnimation.State.Running:
                            return
                    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                        logger.debug("ui/player_overlay.py:<módulo> fallo ignorado: %r", exc)
                        # Si no se puede saber el estado, no reiniciar:
                        # es más seguro dejar terminar que parpadear.
                        return
                # Sin animación corriendo pero aún translúcido (p. ej. el
                # primer frame no se ha aplicado): retomar desde la
                # opacidad actual en vez de resetear a 0.
                start = max(0.0, min(1.0, opacity))
                try:
                    widget.setProperty("_fs_hiding", False)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_overlay.py:<módulo> fallo ignorado: %r", exc)
                try:
                    _stop_prop_anim(widget, "_fs_anim")
                    anim = QPropertyAnimation(widget, b"windowOpacity", widget)
                    anim.setDuration(max(0, int(duration_ms)))
                    anim.setStartValue(start)
                    anim.setEndValue(1.0)
                    anim.setEasingCurve(QEasingCurve.Type.OutCubic)
                    anim.finished.connect(lambda: widget.setProperty("_fs_anim", None))
                    widget.setProperty("_fs_anim", anim)
                    anim.start()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_overlay.py:<módulo> fallo ignorado: %r", exc)
                    try:
                        widget.setWindowOpacity(1.0)
                    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                        logger.debug("ui/player_overlay.py:<módulo> fallo ignorado: %r", exc)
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
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_overlay.py:<módulo> fallo ignorado: %r", exc)
            try:
                widget.setProperty("_fs_hiding", False)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_overlay.py:<módulo> fallo ignorado: %r", exc)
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
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_overlay.py:<módulo> fallo ignorado: %r", exc)
                try:
                    widget.setWindowOpacity(1.0)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_overlay.py:<módulo> fallo ignorado: %r", exc)
            return
        # Ocultar.
        if _is_offscreen():
            _stop_prop_anim(widget, "_fs_anim")
            _stop_prop_anim(widget, "_fs_hide_anim")
            try:
                widget.setProperty("_fs_hiding", False)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_overlay.py:<módulo> fallo ignorado: %r", exc)
            try:
                widget.setWindowOpacity(1.0)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_overlay.py:<módulo> fallo ignorado: %r", exc)
            widget.setVisible(False)
            return
        try:
            visible = bool(widget.isVisible())
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:<módulo> fallo ignorado: %r", exc)
            visible = False
        if not visible:
            return
        try:
            if bool(widget.property("_fs_hiding")):
                return  # fade-out ya en curso
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:<módulo> fallo ignorado: %r", exc)
        _stop_prop_anim(widget, "_fs_anim")
        _stop_prop_anim(widget, "_fs_hide_anim")
        try:
            widget.setProperty("_fs_hiding", True)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:<módulo> fallo ignorado: %r", exc)
        try:
            anim = QPropertyAnimation(widget, b"windowOpacity", widget)
            anim.setDuration(180)
            try:
                anim.setStartValue(max(0.0, min(1.0, float(widget.windowOpacity() or 1.0))))
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_overlay.py:<módulo> fallo ignorado: %r", exc)
                anim.setStartValue(1.0)
            anim.setEndValue(0.0)
            anim.setEasingCurve(QEasingCurve.Type.InCubic)

            def _done() -> None:
                try:
                    widget.setVisible(False)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_overlay.py:_done fallo ignorado: %r", exc)
                try:
                    widget.setWindowOpacity(1.0)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_overlay.py:_done fallo ignorado: %r", exc)
                try:
                    widget.setProperty("_fs_hiding", False)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_overlay.py:_done fallo ignorado: %r", exc)
                try:
                    widget.setProperty("_fs_hide_anim", None)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_overlay.py:_done fallo ignorado: %r", exc)
                try:
                    widget.setProperty("_fs_anim", None)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_overlay.py:_done fallo ignorado: %r", exc)

            try:
                anim.finished.connect(_done)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_overlay.py:<módulo> fallo ignorado: %r", exc)
            widget.setProperty("_fs_hide_anim", anim)
            anim.start()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:<módulo> fallo ignorado: %r", exc)
            try:
                widget.setProperty("_fs_hiding", False)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_overlay.py:<módulo> fallo ignorado: %r", exc)
            try:
                widget.setVisible(False)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_overlay.py:<módulo> fallo ignorado: %r", exc)
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("ui/player_overlay.py:<módulo> fallo ignorado: %r", exc)
        try:
            widget.setVisible(bool(show))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:<módulo> fallo ignorado: %r", exc)


def _mk_button(text: str, tooltip: str = "") -> QPushButton:
    btn = QPushButton(text)
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    if tooltip:
        btn.setToolTip(tooltip)
        btn.setAccessibleName(tooltip)
    elif text:
        btn.setAccessibleName(text)
    return btn


# Estilos OSD: un único acento (theme.py). Las firmas antiguas se
# conservan como envoltorios por compatibilidad.
def _solid_style(base: str = "", hover: str = "", *, text: str = "#ffffff") -> str:
    """QSS sólido OSD (compat: ignora base/hover, usa acento)."""
    from ui.theme import player_solid_button_qss as _solid

    return _solid()



def _ghost_style_fs() -> str:
    """Botón fantasma claro para la OSD fullscreen (jerarquía secundaria)."""
    return player_icon_button_qss(size_px=52, radius_px=26)


def _play_circle_style(playing: bool = False, size: int = 52) -> str:
    """Play principal OSD: círculo con acento (el estado lo da el icono)."""
    return player_play_button_qss(size_px=int(size), playing=bool(playing))


def _ghost_style_fs_big() -> str:
    """Variante grande de la fantasma: solo para skip ±20s y siguiente."""
    return player_icon_button_qss(size_px=44, radius_px=10)


def _exit_ghost_danger_style() -> str:
    """Salir: fantasma monocroma (sin hover rojo)."""
    return player_icon_button_qss(size_px=42, radius_px=9)


def _seek_slider_style() -> str:
    """Seek OSD: parte recorrida en acento (tokens de theme.py)."""
    return player_slider_qss()


def _volume_slider_style() -> str:
    """Volumen OSD compacto (tokens de theme.py)."""
    return player_volume_slider_qss()


class ControlOverlay(QWidget):
    """Barra de controles ÚNICA (fullscreen y ventana normal embebida).

    Emite señales; es ``PlayerWidget`` quien las conecta a sus slots
    existentes (``toggle_play``, seek, volumen, mute, salida). Así no se
    duplica lógica de reproducción ni de layout: el modo embebido
    (``embedded=True``, hija de la OSD de la ventana normal) y la OSD
    top-level de fullscreen comparten esta misma construcción; solo
    cambian el botón de la esquina (fullscreen ↔ salir), la etiqueta
    de estado (solo embebida) y el fondo (degradado propio en FS,
    transparente sobre el degradado del contenedor embebido).
    """

    play_toggled = Signal()
    seek_requested = Signal(int)
    skip_requested = Signal(int)
    volume_changed = Signal(int)
    mute_toggled = Signal()
    output_requested = Signal()
    tracks_requested = Signal()
    fullscreen_requested = Signal()
    exit_requested = Signal()
    next_requested = Signal()
    stop_requested = Signal()
    rate_cycle_requested = Signal()
    folder_requested = Signal()
    move_library_requested = Signal()
    resume_restart_requested = Signal()

    def __init__(
        self,
        parent: QWidget | None = None,
        top_level: bool = False,
        *,
        embedded: bool = False,
    ):
        # top_level (OSD de fullscreen) nunca es embebida.
        self._embedded = bool(embedded) and not bool(top_level)
        if top_level:
            super().__init__(None, _detected_osd_flags())
            # No activar al mostrar: el foco de teclado se queda en
            # FullscreenWindow (Esc/Espacio/flechas/M intactos).
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        else:
            super().__init__(parent)
        self._interacting = False
        # Salto rápido ± (media.skip_interval_seconds): 20 s histórico.
        # PlayerWidget lo sincroniza al abrir y al cambiar en Ajustes.
        self._skip_ms = 20000
        self._build_ui()
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

    @property
    def is_embedded(self) -> bool:
        """True si la barra vive en la ventana normal (no en fullscreen)."""
        return bool(getattr(self, "_embedded", False))

    def set_skip_interval_ms(self, ms: int) -> None:
        """Fija el salto ± de los botones (y sus tooltips). Nunca lanza."""
        try:
            value = int(ms)
        except (TypeError, ValueError, OverflowError):
            return
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback + log
            logger.debug(
                "ui/player_overlay.py:set_skip_interval_ms fallo ignorado: %r", exc)
            return
        if value <= 0:
            return
        self._skip_ms = value
        secs = value // 1000
        for btn, text in (
            (getattr(self, "btn_back20", None), f"Retroceder {secs} segundos (←)"),
            (getattr(self, "btn_fwd20", None), f"Adelantar {secs} segundos (→)"),
        ):
            if btn is not None:
                try:
                    btn.setToolTip(text)
                except Exception as exc:  # noqa: BLE001 - nunca lanza
                    logger.debug(
                        "ui/player_overlay.py:set_skip_interval_ms fallo "
                        "ignorado: %r", exc)

    def _icon_btn(
        self,
        icon_name: str,
        tooltip: str,
        *,
        size_px: int = 52,
        icon_px: int = 26,
        accent: bool = False,
        next_accent: bool = False,
        icon_color: str | None = None,
        fallback_text: str = "",
    ) -> QPushButton:
        """Botón solo-icono OSD con fallback a texto simple (sin emojis).

        ``next_accent``: variante esmeralda (PLAYER_NEXT) reservada al
        botón de siguiente episodio; el glifo se tiñe con
        ``icon_color`` porque el QSS no colorea el pixmap SVG.
        """
        from ui.icons import set_button_icon

        btn = _mk_button("", tooltip)
        if not btn.accessibleName() and fallback_text:
            btn.setAccessibleName(fallback_text)
        btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        if accent:
            btn.setStyleSheet(_play_circle_style(False, size_px))
        elif next_accent:
            btn.setStyleSheet(
                player_next_button_qss(
                    size_px=size_px, radius_px=max(9, size_px // 2)
                )
            )
        else:
            btn.setStyleSheet(_ghost_style_fs())
        btn.setFixedSize(size_px, size_px)
        try:
            tinted = set_button_icon(
                btn,
                icon_name,
                color=icon_color or "#ffffff",
                size_px=icon_px,
            )
            if not tinted:
                btn.setText(fallback_text or icon_name)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:<módulo> fallo ignorado: %r", exc)
            btn.setText(fallback_text or icon_name)
        return btn

    # -- construcción -------------------------------------------------
    def _build_ui(self) -> None:
        # Opción B (Netflix/YouTube): degradado inferior a ancho completo,
        # seek fino arriba + fila de botones abajo. Sin pastilla flotante.
        # En embebido el degradado lo pinta el contenedor OSD y esta barra
        # va transparente encima (mismo aspecto, sin doble fondo).
        _bg = (
            "background: transparent;"
            if self._embedded
            else " background: qlineargradient(x1:0, y1:0, x2:0, y2:1,"
            " stop:0 rgba(0, 0, 0, 0),"
            " stop:0.45 rgba(0, 0, 0, 110),"
            " stop:1 rgba(0, 0, 0, 190));"
        )
        self.setStyleSheet(
            "ControlOverlay {"
            f" {_bg}"
            " border: none; border-radius: 0px;"
            "}"
            "QLabel { color: #dbe2ef; font-size: 12px; font-weight: 600;"
            " background: transparent; border: none; }"
            "QLabel#timeRemaining { color: #9aa5b8; }"
            f"{_seek_slider_style()}"
            f"{_volume_slider_style()}"
        )
        outer = QVBoxLayout(self)
        if self._embedded:
            outer.setContentsMargins(0, 2, 0, 2)
        else:
            outer.setContentsMargins(24, 6, 24, 10)
        outer.setSpacing(2)

        # Fila superior: seek a ancho completo + tiempos.
        from ui.seek_slider import ClickSeekSlider

        seek_row = QHBoxLayout()
        seek_row.setSpacing(10)
        seek_row.setContentsMargins(0, 0, 0, 0)
        self.time_current = QLabel("0:00")
        self.time_current.setMinimumWidth(44)
        seek_row.addWidget(self.time_current, 0)

        self.seek_slider = ClickSeekSlider(Qt.Orientation.Horizontal)
        self.seek_slider.setRange(0, 0)
        self.seek_slider.setSingleStep(1000)
        self.seek_slider.setPageStep(10000)
        self.seek_slider.setToolTip("Clic para saltar a esa posición")
        self.seek_slider.setAccessibleName("Posición de reproducción: 0:00 de 0:00")
        self.seek_slider.valueChanged.connect(self._sync_seek_accessible_text)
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

        # Fila inferior: grupo central (play/±20s/siguiente/sonido)
        # centrado, carpeta + salir a la derecha.
        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        btn_row.setContentsMargins(0, 2, 0, 0)

        btn_row.addStretch(1)

        self.btn_play = self._icon_btn(
            "play", "Reproducir (Espacio o clic en el vídeo)",
            size_px=64, icon_px=28, accent=True, fallback_text="Reproducir",
        )
        self.btn_play.clicked.connect(self.play_toggled.emit)
        btn_row.addWidget(self.btn_play)

        self.btn_back20 = self._icon_btn(
            "skip_back_20", "Retroceder 20 segundos (←)", fallback_text="-20 s"
        )
        self.btn_back20.clicked.connect(
            lambda: self.skip_requested.emit(-int(getattr(self, "_skip_ms", 20000))))
        btn_row.addWidget(self.btn_back20)

        self.btn_fwd20 = self._icon_btn(
            "skip_fwd_20", "Adelantar 20 segundos (→)", fallback_text="+20 s"
        )
        self.btn_fwd20.clicked.connect(
            lambda: self.skip_requested.emit(int(getattr(self, "_skip_ms", 20000))))
        btn_row.addWidget(self.btn_fwd20)

        self.btn_next = self._icon_btn(
            "next",
            "Reproducir el siguiente episodio",
            next_accent=True,
            icon_color=PLAYER_NEXT,
            fallback_text="Siguiente",
        )
        self.btn_next.setVisible(False)
        self.btn_next.clicked.connect(self.next_requested.emit)
        btn_row.addWidget(self.btn_next)

        # Detener expreso: para y marca reinicio (la siguiente
        # reproducción de este contenido empezará desde cero).
        self.btn_stop = self._icon_btn(
            "stop",
            "Detener: la próxima reproducción empezará desde el principio",
            fallback_text="Detener",
        )
        self.btn_stop.clicked.connect(self.stop_requested.emit)
        btn_row.addWidget(self.btn_stop)

        # Velocidad de reproducción: botón de texto (1×, 1.5×…); el
        # ciclo y la persistencia los lleva PlayerWidget.
        self.btn_rate = _mk_button(
            "1×",
            "Velocidad de reproducción: clic para cambiar ([ / ])",
        )
        self.btn_rate.setStyleSheet(_ghost_style_fs())
        self.btn_rate.setFixedSize(52, 52)
        self.btn_rate.setAccessibleName("Velocidad de reproducción")
        self.btn_rate.clicked.connect(self.rate_cycle_requested.emit)
        btn_row.addWidget(self.btn_rate)

        # Volumen siempre visible: el slider colapsable en hover
        # desplazaba los botones vecinos al aparecer. Fijo no hay saltos.
        self.btn_mute = self._icon_btn(
            "volume", "Silenciar / activar sonido (M)", fallback_text="Sonido"
        )
        self.btn_mute.clicked.connect(self.mute_toggled.emit)
        btn_row.addWidget(self.btn_mute)

        self.volume_slider = QSlider(Qt.Orientation.Horizontal)
        self.volume_slider.setRange(0, 200)
        self.volume_slider.setValue(70)
        # Ancho mínimo garantizado (90px, el de fullscreen) aunque la
        # ventana normal sea estrecha; crece hasta 140px si hay hueco.
        self.volume_slider.setMinimumWidth(PLAYER_VOL_MIN_W)
        self.volume_slider.setMaximumWidth(PLAYER_VOL_MAX_W)
        self.volume_slider.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed
        )
        self.volume_slider.setToolTip("Volumen (↑/↓)")
        self.volume_slider.setAccessibleName("Volumen: 70 %")
        self.volume_slider.setStyleSheet(_volume_slider_style())
        # valueChanged pasa por el handler: muestra el indicador «NN %»
        # y reenvía. Los setValue programáticos (set_volume, con las
        # señales bloqueadas) no disparan el indicador.
        self.volume_slider.valueChanged.connect(self._on_volume_slider_changed)
        self.volume_slider.sliderPressed.connect(self._on_slider_pressed)
        # OJO: soltar el VOLUMEN no debe emitir seek (antes compartía
        # _on_slider_released y cada ajuste de volumen provocaba un
        # setPosition espurio al reproductor).
        self.volume_slider.sliderReleased.connect(self._on_volume_released)
        self.volume_slider.setVisible(True)
        btn_row.addWidget(self.volume_slider)

        # Botón de audio (ecualizador, no auriculares): abre el menú con
        # la pista de audio (si hay varias) y el dispositivo de salida.
        self.btn_output = self._icon_btn(
            "audio_settings",
            "Audio: pista y dispositivo de salida",
            fallback_text="Audio",
        )
        self.btn_output.clicked.connect(self.output_requested.emit)
        btn_row.addWidget(self.btn_output)

        btn_row.addStretch(1)

        self.btn_tracks = self._icon_btn(
            "subtitles", "Pistas de audio y subtítulos", fallback_text="Pistas"
        )
        self.btn_tracks.clicked.connect(self.tracks_requested.emit)
        btn_row.addWidget(self.btn_tracks)

        self.btn_folder = self._icon_btn(
            "folder",
            "Abrir la carpeta del archivo en el explorador",
            fallback_text="Carpeta",
        )
        self.btn_folder.clicked.connect(self.folder_requested.emit)
        btn_row.addWidget(self.btn_folder)

        # Mover a la biblioteca: solo visible si el archivo en curso
        # está fuera de las carpetas de biblioteca (lo decide el player).
        self.btn_move_library = self._icon_btn(
            "move_to_library",
            "Mover a la biblioteca de películas",
            fallback_text="Mover",
        )
        self.btn_move_library.setVisible(False)
        self.btn_move_library.clicked.connect(self.move_library_requested.emit)
        btn_row.addWidget(self.btn_move_library)

        # Botón de esquina según modo. En FS conserva la semántica y el
        # nombre históricos (btn_exit → exit_requested); en embebido
        # entra en fullscreen (btn_fullscreen → fullscreen_requested).
        # Ambos atributos apuntan al mismo botón por compatibilidad.
        if self._embedded:
            _toggle = self._icon_btn(
                "fullscreen",
                "Pantalla completa (Esc para salir)",
                fallback_text="Completa",
            )
            _toggle.clicked.connect(self.fullscreen_requested.emit)
        else:
            _toggle = self._icon_btn(
                "fullscreen_exit",
                "Salir de pantalla completa (Esc)",
                fallback_text="Salir",
            )
            _toggle.clicked.connect(self.exit_requested.emit)
        self.btn_exit = _toggle
        self.btn_fullscreen = _toggle
        btn_row.addWidget(_toggle)

        # Aviso de reanudación (Fase 3): visible solo tras confirmar un
        # resume; ofrece empezar desde el principio. Oculto por defecto.
        self.btn_resume_restart = _mk_button(
            "Empezar desde el principio",
            "Descarta la reanudación y empieza desde el principio",
        )
        self.btn_resume_restart.setStyleSheet(_ghost_style_fs())
        self.btn_resume_restart.setMinimumHeight(40)
        self.btn_resume_restart.setVisible(False)
        self.btn_resume_restart.clicked.connect(
            self.resume_restart_requested.emit)

        # Estado textual: solo embebido (en FS los mensajes van en la
        # OSD de título); el atributo existe siempre por compatibilidad.
        self.status_label = QLabel("")
        self.status_label.setStyleSheet(
            "color: #9aa5b8; font-size: 12px; background: transparent;"
            " border: none;"
        )
        if self._embedded:
            btn_row.addWidget(self.status_label)
        else:
            # Fase 1: en FS la etiqueta también forma parte del layout,
            # pero solo se muestra cuando hay texto (buffering/error).
            btn_row.addWidget(self.status_label)
            self.status_label.setVisible(False)
        btn_row.addWidget(self.btn_resume_restart)
        outer.addLayout(btn_row)

        for w in (self.seek_slider, self.volume_slider):
            w.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        # Indicador flotante «NN %» del volumen: hija de la barra (sin
        # layout, no desplaza botones), sobre el tirador del slider.
        # Solo aparece ante cambios del usuario; se oculta sola.
        self.volume_value_label = QLabel("", self)
        self.volume_value_label.setObjectName("volumeValue")
        self.volume_value_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.volume_value_label.setFixedSize(64, 26)
        self.volume_value_label.setStyleSheet(
            "QLabel#volumeValue {"
            " background-color: rgba(0, 0, 0, 175); color: #ffffff;"
            " border-radius: 10px; font-size: 12px; font-weight: 700; }"
        )
        self.volume_value_label.setVisible(False)
        self._volume_value_timer = QTimer(self)
        self._volume_value_timer.setSingleShot(True)
        self._volume_value_timer.setInterval(VOLUME_VALUE_HIDE_MS)
        self._volume_value_timer.timeout.connect(self._hide_volume_value)

        # (El volumen es fijo y siempre visible: sin colapso en hover
        # ni eventFilter; el timer/métodos históricos se eliminaron
        # en la limpieza de código muerto.)

    # -- animaciones (fade + slide, con fast-path offscreen) -----------
    def fade_in(self) -> None:
        """Muestra con fade/slide; ``isVisible`` queda True de inmediato."""
        _fade_widget(self, show=True, duration_ms=220, slide_px=12)

    def fade_out(self) -> None:
        """Oculta con fade; en offscreen es inmediato (tests)."""
        self._hide_volume_value()
        _fade_widget(self, show=False)

    def resizeEvent(self, event) -> None:  # noqa: N802 (firma Qt)
        """Reubica el indicador de volumen si está visible."""
        super().resizeEvent(event)
        try:
            label = getattr(self, "volume_value_label", None)
            if label is not None and label.isVisible():
                self._position_volume_value(int(self.volume_slider.value()))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:resizeEvent fallo ignorado: %r", exc)

    # -- interacción (evita auto-ocultar durante drag) -----------------
    def _on_slider_pressed(self) -> None:
        self._interacting = True

    def _on_slider_released(self) -> None:
        """Soltado del slider de SEEK: flush final del arrastre."""
        self._interacting = False
        # El seek por click/drag emite sliderMoved en la mayoría de
        # estilos, pero por teclado/ruedecilla llega valueChanged sin
        # sliderMoved: sincronizar posición al soltar cubre ambos casos.
        # PlayerWidget deduplica si el valor ya se envió (release sin
        # pending), así un clic no hace dos setPosition.
        try:
            self.seek_requested.emit(int(self.seek_slider.value()))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:_on_slider_released fallo ignorado: %r", exc)

    def _on_volume_released(self) -> None:
        """Soltado del slider de VOLUMEN: solo fin de interacción."""
        self._interacting = False

    # -- indicador «NN %» del volumen ----------------------------------
    # Solo ante cambios del usuario (arrastrar/tecla/rueda): el handler
    # de valueChanged lo muestra y reenvía volume_changed. Los cambios
    # programáticos llegan con las señales bloqueadas (set_volume) y
    # no lo disparan, salvo que PlayerWidget pida mostrarlo en la otra
    # barra (show_value=True: atajo de teclado en fullscreen).
    def _on_volume_slider_changed(self, value: int) -> None:
        self._show_volume_value(int(value))
        self.volume_changed.emit(int(value))

    def _show_volume_value(self, value: int) -> None:
        """Muestra «NN %» sobre el tirador y (re)arma la ocultación."""
        try:
            percent = max(0, min(200, int(value)))
        except (TypeError, ValueError, OverflowError):
            return
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:_show_volume_value fallo ignorado: %r", exc)
            return
        try:
            label = getattr(self, "volume_value_label", None)
            if label is None:
                return
            label.setText(f"{percent} %")
            self._position_volume_value(percent)
            label.show()
            label.raise_()
            self._sync_volume_tooltip(percent)
            timer = getattr(self, "_volume_value_timer", None)
            if timer is not None:
                timer.start()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:_show_volume_value fallo ignorado: %r", exc)

    def _position_volume_value(self, percent: int) -> None:
        """Centra el indicador sobre el tirador, sin salirse de la barra."""
        try:
            label = self.volume_value_label
            slider = self.volume_slider
            lo, hi = int(slider.minimum()), int(slider.maximum())
            ratio = 0.0
            if hi > lo:
                ratio = (max(lo, min(hi, int(percent))) - lo) / (hi - lo)
            travel = max(0, slider.width() - _VOLUME_HANDLE_PX)
            x = slider.x() + int(ratio * travel) + _VOLUME_HANDLE_PX // 2
            x -= label.width() // 2
            x = max(0, min(x, max(0, self.width() - label.width())))
            y = max(0, slider.y() - label.height() - 8)
            label.move(int(x), int(y))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:_position_volume_value fallo ignorado: %r", exc)

    def _hide_volume_value(self) -> None:
        """Oculta el indicador y detiene su temporizador. Nunca lanza."""
        try:
            timer = getattr(self, "_volume_value_timer", None)
            if timer is not None:
                timer.stop()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:_hide_volume_value fallo ignorado: %r", exc)
        try:
            label = getattr(self, "volume_value_label", None)
            if label is not None:
                label.hide()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:_hide_volume_value fallo ignorado: %r", exc)

    def _sync_volume_tooltip(self, percent: int) -> None:
        """Tooltip y valor accesible del volumen con el porcentaje vigente."""
        try:
            self.volume_slider.setToolTip(f"Volumen: {int(percent)} % (↑/↓)")
            # QWidget no expone setAccessibleValueText: el valor va en el
            # nombre accesible, que es lo que anuncia el lector.
            self.volume_slider.setAccessibleName(f"Volumen: {int(percent)} %")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:_sync_volume_tooltip fallo ignorado: %r", exc)

    def _sync_seek_accessible_text(self, value_ms: int | None = None) -> None:
        """Valor accesible del seek: «m:ss de m:ss» para lectores de pantalla.

        Se llama desde valueChanged (usuario) y desde set_position/
        set_duration (programático, con las señales bloqueadas).
        """
        try:
            value = int(self.seek_slider.value() if value_ms is None else value_ms)
            total = int(self.seek_slider.maximum())
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:_sync_seek_accessible_text fallo ignorado: %r", exc)
            return
        try:
            if total > 0:
                text = f"{format_time_ms(value)} de {format_time_ms(total)}"
            else:
                text = format_time_ms(value)
            self.seek_slider.setAccessibleName(f"Posición de reproducción: {text}")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:_sync_seek_accessible_text fallo ignorado: %r", exc)

    def is_interacting(self) -> bool:
        """True mientras el usuario arrastra seek o volumen."""
        try:
            if self.seek_slider.isSliderDown() or self.volume_slider.isSliderDown():
                return True
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:is_interacting fallo ignorado: %r", exc)
        return bool(self._interacting)

    # -- sincronización (llamadas desde PlayerWidget, sin señales) -----
    def set_playing(self, playing: bool) -> None:
        """Alterna solo el icono play/pausa (acento único, sin texto)."""
        try:
            from ui.icons import set_play_pause_icon

            set_play_pause_icon(
                self.btn_play,
                bool(playing),
                size_px=28,
                tooltip_playing="Pausar (Espacio o clic en el vídeo)",
                tooltip_paused="Reproducir (Espacio o clic en el vídeo)",
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:set_playing fallo ignorado: %r", exc)
        try:
            self.btn_play.setStyleSheet(_play_circle_style(bool(playing), 64))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:set_playing fallo ignorado: %r", exc)

    def set_resume_notice(self, text: str | None) -> None:
        """Muestra/oculta el aviso de reanudación y su botón. Nunca lanza."""
        try:
            btn = getattr(self, "btn_resume_restart", None)
            if btn is None:
                return
            message = str(text or "")
            btn.setVisible(bool(message))
            self.set_status(message)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: cosmético
            logger.debug("ui/player_overlay.py:set_resume_notice fallo ignorado: %r", exc)

    def set_status(self, text: str) -> None:
        """Etiqueta de estado (embebido siempre; FS solo con texto)."""
        try:
            message = str(text or "")
            self.status_label.setText(message)
            if not self._embedded:
                self.status_label.setVisible(bool(message))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:set_status fallo ignorado: %r", exc)

    def set_playback_rate(self, rate: float) -> None:
        """Refleja la velocidad vigente en el botón (1×, 1.25×… )."""
        try:
            btn = getattr(self, "btn_rate", None)
            if btn is not None:
                try:
                    value = float(rate)
                except (TypeError, ValueError):
                    value = 1.0
                btn.setText(f"{value:g}×")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:set_playback_rate fallo ignorado: %r", exc)

    def set_audio_mode(self, enabled: bool) -> None:
        """Modo audio: oculta pistas, ±20 s y el botón de pantalla completa.

        La barra embebida queda oculta en audio (manda el transporte
        musical de Ocio), pero el estado se restaura al volver a vídeo.
        """
        try:
            on = bool(enabled)
            for btn in (self.btn_tracks, self.btn_back20, self.btn_fwd20):
                try:
                    btn.setVisible(not on)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_overlay.py:set_audio_mode fallo ignorado: %r", exc)
            try:
                self.btn_fullscreen.setVisible(not on)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_overlay.py:set_audio_mode fallo ignorado: %r", exc)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:set_audio_mode fallo ignorado: %r", exc)

    def set_series_next_visible(self, visible: bool) -> None:
        """Muestra u oculta el botón de siguiente episodio."""
        try:
            self.btn_next.setVisible(bool(visible))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:set_series_next_visible fallo ignorado: %r", exc)

    def set_muted(self, muted: bool) -> None:
        try:
            from ui.icons import set_mute_icon

            set_mute_icon(
                self.btn_mute,
                bool(muted),
                size_px=26,
                text_muted="Silenciar",
                tooltip_muted="Activar sonido (M)",
                tooltip_unmuted="Silenciar / activar sonido (M)",
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:set_muted fallo ignorado: %r", exc)

    def _update_remaining(self, position_ms: int, duration_ms: int) -> None:
        try:
            label = getattr(self, "time_remaining", None)
            if label is None:
                return
            if duration_ms > 0 and position_ms >= 0:
                rest = max(0, int(duration_ms) - int(position_ms))
                label.setText(f"−{format_time_ms(rest)}")
            else:
                label.setText("—")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:_update_remaining fallo ignorado: %r", exc)

    def set_position(self, position_ms: int, duration_ms: int = 0) -> None:
        """Refleja posición/tiempos; bloquea señales para no realimentar."""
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
        self._sync_seek_accessible_text(int(self.seek_slider.value()))
        self._update_remaining(int(position_ms or 0), int(duration_ms or 0))

    def set_duration(self, duration_ms: int) -> None:
        blocked = self.seek_slider.blockSignals(True)
        try:
            if duration_ms > 0:
                self.seek_slider.setRange(0, duration_ms)
                self.time_total.setText(format_time_ms(duration_ms))
                try:
                    self._update_remaining(
                        int(self.seek_slider.value()), int(duration_ms)
                    )
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_overlay.py:set_duration fallo ignorado: %r", exc)
            else:
                self.seek_slider.setRange(0, 0)
                self.time_total.setText("—")
                try:
                    self.time_remaining.setText("—")
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_overlay.py:set_duration fallo ignorado: %r", exc)
        finally:
            self.seek_slider.blockSignals(blocked)
        self._sync_seek_accessible_text(int(self.seek_slider.value()))

    def set_chapters(self, chapters) -> None:
        """Marcas de capítulo en el seek (lista ``(inicio_ms, título)``)."""
        try:
            setter = getattr(self.seek_slider, "set_chapters", None)
            if callable(setter):
                setter(chapters)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: sin marcas
            logger.debug("ui/player_overlay.py:set_chapters fallo ignorado: %r", exc)

    def set_volume(
        self, percent: int, muted: bool = False, *, show_value: bool = False
    ) -> None:
        """Sincroniza slider/mute sin emitir. ``show_value=True`` muestra
        además el indicador «NN %» (espejo en FS de un cambio del
        usuario hecho con atajo sobre la barra embebida)."""
        clamped = max(0, min(200, int(percent)))
        blocked = self.volume_slider.blockSignals(True)
        try:
            self.volume_slider.setValue(clamped)
        finally:
            self.volume_slider.blockSignals(blocked)
        self._sync_volume_tooltip(clamped)
        if show_value:
            self._show_volume_value(clamped)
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
            super().__init__(None, _detected_osd_flags())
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
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:_build_ui fallo ignorado: %r", exc)
        outer.addWidget(self.title_label, 1)

    def fade_in(self) -> None:
        _fade_widget(self, show=True, duration_ms=200, slide_px=-8)

    def fade_out(self) -> None:
        _fade_widget(self, show=False)

    def set_title(self, text: str) -> None:
        """Actualiza el texto (una línea, con elipsis si es largo)."""
        try:
            shown = str(text or "").strip() or "Sin título"
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:set_title fallo ignorado: %r", exc)
            shown = "Sin título"
        self.title_label.setText(shown)
        try:
            self.title_label.setToolTip(shown)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:set_title fallo ignorado: %r", exc)

    def title_text(self) -> str:
        """Texto completo (tooltip) para tests sin depender del elidido."""
        try:
            return str(self.title_label.toolTip() or self.title_label.text() or "")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:title_text fallo ignorado: %r", exc)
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
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:resizeEvent fallo ignorado: %r", exc)


class CenterFlashOverlay(QWidget):
    """Icono central play/pausa con animación pop + fade.

    OSD top-level con las mismas flags (queda sobre el vídeo nativo).
    Sin interacción: solo muestra + auto-oculta.

    Estilo YouTube: play = círculo en acento, pausa = círculo oscuro
    con borde. Animación: pop-in con rebote (escala 0.7→1.0, 180ms),
    pausa breve y fundido de salida con ligero crecimiento.
    """

    FLASH_SIZE = 104
    ICON_PX = 48
    POP_MS = 180
    HOLD_MS = 220
    FADE_MS = 200

    def __init__(self, parent: QWidget | None = None):
        super().__init__(None, _detected_osd_flags())
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(
            "CenterFlashOverlay { background: transparent; border: none; }"
        )
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.icon_label = QLabel("", self)
        self.icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.icon_label.setFixedSize(self.FLASH_SIZE, self.FLASH_SIZE)
        outer.addWidget(self.icon_label, 0, Qt.AlignmentFlag.AlignCenter)
        self._hold_timer = QTimer(self)
        self._hold_timer.setSingleShot(True)
        try:
            self._hold_timer.timeout.connect(self._on_hold_tick)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:__init__ fallo ignorado: %r", exc)
        self._pop_anim: QPropertyAnimation | None = None
        self._fade_anim: QPropertyAnimation | None = None
        self._grow_anim: QPropertyAnimation | None = None

    def _apply_style(self, playing: bool) -> None:
        try:
            from ui.theme import center_flash_qss
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:_apply_style fallo ignorado: %r", exc)
            center_flash_qss = None  # type: ignore[assignment]
        try:
            if center_flash_qss is not None:
                self.icon_label.setStyleSheet(
                    center_flash_qss(playing=bool(playing), size_px=self.FLASH_SIZE)
                )
            else:  # Fallback sin theme (tests mínimos).
                bg = "#3b9dff" if playing else "rgba(0, 0, 0, 140)"
                bd = "none" if playing else "1px solid rgba(255, 255, 255, 80)"
                self.icon_label.setStyleSheet(
                    "QLabel { color: #ffffff;"
                    f" background-color: {bg}; border: {bd};"
                    f" border-radius: {self.FLASH_SIZE // 2}px; }}"
                )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:_apply_style fallo ignorado: %r", exc)

    def _set_icon(self, playing: bool) -> None:
        try:
            from ui.icons import player_icon

            icon = player_icon(
                "play" if playing else "pause", size_px=self.ICON_PX
            )
            if icon is not None and not icon.isNull():
                self.icon_label.setPixmap(icon.pixmap(self.ICON_PX, self.ICON_PX))
                try:
                    self.icon_label.setText("")
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_overlay.py:_set_icon fallo ignorado: %r", exc)
                return
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:_set_icon fallo ignorado: %r", exc)
        try:
            self.icon_label.setText(">" if playing else "||")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:_set_icon fallo ignorado: %r", exc)

    def _stop_anims(self) -> None:
        for name in ("_pop_anim", "_fade_anim", "_grow_anim"):
            try:
                anim = getattr(self, name, None)
                if anim is not None:
                    try:
                        anim.stop()
                    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                        logger.debug("ui/player_overlay.py:_stop_anims fallo ignorado: %r", exc)
                    setattr(self, name, None)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_overlay.py:_stop_anims fallo ignorado: %r", exc)
        try:
            self._hold_timer.stop()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:_stop_anims fallo ignorado: %r", exc)

    def cancel(self) -> None:
        """Detiene la animación y oculta (llamadas rápidas / limpieza)."""
        try:
            self._stop_anims()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:cancel fallo ignorado: %r", exc)
        try:
            self.setVisible(False)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:cancel fallo ignorado: %r", exc)
        try:
            self.setWindowOpacity(1.0)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:cancel fallo ignorado: %r", exc)

    def flash(self, playing: bool) -> None:
        """Muestra el icono con pop + fade y se auto-oculta."""
        playing = bool(playing)
        self._apply_style(playing)
        self._set_icon(playing)
        try:
            if _is_offscreen():
                # En tests no molestar: visible breve y síncrono.
                self.setVisible(True)
                self.setVisible(False)
                return
            self._stop_anims()
            base = self.geometry()
            cx, cy = base.center().x(), base.center().y()
            size = max(32, int(base.width() or self.FLASH_SIZE))
            if size <= 0:
                size = int(self.FLASH_SIZE)
            small = max(24, int(size * 0.7))
            big = int(size * 1.08)

            def _rect(side: int):
                from PySide6.QtCore import QRect

                half = max(1, int(side) // 2)
                return QRect(int(cx - half), int(cy - half), int(side), int(side))

            self.setVisible(True)
            try:
                self.setWindowOpacity(0.0)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_overlay.py:flash fallo ignorado: %r", exc)
            try:
                self.setGeometry(_rect(small))
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_overlay.py:flash fallo ignorado: %r", exc)
            try:
                pop = QPropertyAnimation(self, b"geometry", self)
                pop.setDuration(int(self.POP_MS))
                pop.setStartValue(_rect(small))
                pop.setEndValue(_rect(size))
                pop.setEasingCurve(QEasingCurve.Type.OutBack)
                fade_in = QPropertyAnimation(self, b"windowOpacity", self)
                fade_in.setDuration(int(self.POP_MS))
                fade_in.setStartValue(0.0)
                fade_in.setEndValue(0.95)
                fade_in.setEasingCurve(QEasingCurve.Type.OutCubic)
                pop.start()
                fade_in.start()
                self._pop_anim = pop
                self._fade_anim = fade_in
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_overlay.py:flash fallo ignorado: %r", exc)
                try:
                    self.setWindowOpacity(0.95)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_overlay.py:flash fallo ignorado: %r", exc)
            try:
                self._hold_timer.stop()
                self._hold_timer.start(int(self.POP_MS + self.HOLD_MS))
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_overlay.py:flash fallo ignorado: %r", exc)
            self._flash_big = big
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:flash fallo ignorado: %r", exc)

    def _on_hold_tick(self) -> None:
        try:
            if _is_offscreen():
                try:
                    self.setVisible(False)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_overlay.py:_on_hold_tick fallo ignorado: %r", exc)
                return
            base = self.geometry()
            cx, cy = base.center().x(), base.center().y()
            try:
                big = int(getattr(self, "_flash_big", base.width() or self.FLASH_SIZE))
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_overlay.py:_on_hold_tick fallo ignorado: %r", exc)
                big = int(self.FLASH_SIZE)
            try:
                from PySide6.QtCore import QRect

                half = max(1, int(big) // 2)
                end = QRect(int(cx - half), int(cy - half), int(big), int(big))
                grow = QPropertyAnimation(self, b"geometry", self)
                grow.setDuration(int(self.FADE_MS))
                grow.setStartValue(base)
                grow.setEndValue(end)
                grow.setEasingCurve(QEasingCurve.Type.InCubic)
                fade = QPropertyAnimation(self, b"windowOpacity", self)
                fade.setDuration(int(self.FADE_MS))
                try:
                    fade.setStartValue(float(self.windowOpacity() or 0.95))
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_overlay.py:_on_hold_tick fallo ignorado: %r", exc)
                    fade.setStartValue(0.95)
                fade.setEndValue(0.0)
                fade.setEasingCurve(QEasingCurve.Type.InCubic)

                def _done() -> None:
                    try:
                        self.setVisible(False)
                    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                        logger.debug("ui/player_overlay.py:_done fallo ignorado: %r", exc)
                    try:
                        self.setWindowOpacity(1.0)
                    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                        logger.debug("ui/player_overlay.py:_done fallo ignorado: %r", exc)
                    # Restaura el tamaño base para el próximo flash.
                    try:
                        from PySide6.QtCore import QRect as _R

                        s = int(self.FLASH_SIZE)
                        self.setGeometry(
                            _R(int(cx - s // 2), int(cy - s // 2), s, s)
                        )
                    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                        logger.debug("ui/player_overlay.py:_done fallo ignorado: %r", exc)
                    try:
                        self._fade_anim = None
                        self._grow_anim = None
                    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                        logger.debug("ui/player_overlay.py:_done fallo ignorado: %r", exc)

                try:
                    fade.finished.connect(_done)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_overlay.py:_on_hold_tick fallo ignorado: %r", exc)
                grow.start()
                fade.start()
                self._grow_anim = grow
                self._fade_anim = fade
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_overlay.py:_on_hold_tick fallo ignorado: %r", exc)
                _fade_widget(self, show=False)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:_on_hold_tick fallo ignorado: %r", exc)
            try:
                self.setVisible(False)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_overlay.py:_on_hold_tick fallo ignorado: %r", exc)


class FullscreenWindow(QWidget):
    """Ventana dedicada de pantalla completa: vídeo + overlays.

    - Fondo negro, el vídeo ocupa todo el espacio.
    - ``ControlOverlay`` flota abajo y ``TitleOverlay`` arriba
      (geometría adaptativa en resize); ambas son OSD top-level.
    - ``card_overlay`` (tarjeta del siguiente, Fase 4) flota a la
      derecha sobre la barra inferior, también top-level.
    - Emite ``mouse_moved`` con cualquier movimiento (la ventana, el
      vídeo y los overlays tienen mouse tracking) para que PlayerWidget
      muestre controles y reinicie el temporizador de ocultación.
    - Teclado propio (cuando tiene foco): Esc/F salir, Espacio play/pausa,
      ←/→ ±20s (igual que los botones), M mute, ↑/↓ volumen.
      Emite ``key_action(str, int|None)``.
    """

    mouse_moved = Signal()
    exit_requested = Signal()
    key_action = Signal(str)  # play_toggle|seek_delta|mute|vol_delta|exit
    key_value = Signal(int)  # magnitud asociada (ms o %); -1 si N/A

    OVERLAY_MARGIN = 0
    OVERLAY_HEIGHT = 96
    TITLE_MARGIN_TOP = 16
    TITLE_HEIGHT = 44
    CARD_MARGIN = 16
    CARD_WIDTH = 400
    CARD_MIN_H = 96
    CARD_MAX_H = 140

    def __init__(self, parent: QWidget | None = None):
        super().__init__(
            parent, Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet("FullscreenWindow { background-color: #000000; }")
        self.setMouseTracking(True)
        # Fase 1: sin esto la ventana nunca recibía el teclado tras
        # showFullScreen() y Espacio/←/→/M quedaban muertos en FS.
        try:
            self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:__init__ fallo ignorado: %r", exc)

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
        # Salto rápido ± con ←/→ (media.skip_interval_seconds): 20 s histórico.
        self._skip_ms = 20000
        self.title_overlay: TitleOverlay | None = None
        self.flash_overlay: CenterFlashOverlay | None = None
        self.card_overlay: QWidget | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        _video_widget = self.video_widget
        if _video_widget is None:
            _video_widget = QWidget(self)
            self.video_widget = _video_widget
        layout.addWidget(_video_widget, 1)
    def set_skip_interval_ms(self, ms: int) -> None:
        """Fija el salto ± de ←/→ en fullscreen. Nunca lanza."""
        try:
            value = int(ms)
        except (TypeError, ValueError, OverflowError):
            return
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback + log
            logger.debug(
                "ui/player_overlay.py:FullscreenWindow.set_skip_interval_ms "
                "fallo ignorado: %r", exc)
            return
        if value > 0:
            self._skip_ms = value

    # -- geometría adaptativa (la aplica PlayerWidget a la OSD) --------

    def place_overlay(self, overlay: ControlOverlay) -> None:
        """Barra inferior a ancho completo (degradado Netflix)."""
        try:
            from ui.player_osd_geometry import bottom_bar_rect

            geo = self.geometry()
            overlay.setGeometry(
                *bottom_bar_rect(
                    (geo.x(), geo.y(), geo.width(), geo.height()),
                    self.OVERLAY_HEIGHT,
                )
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:place_overlay fallo ignorado: %r", exc)

    def place_title(self, title: TitleOverlay) -> None:
        """Título superior a ancho completo (degradado)."""
        try:
            from ui.player_osd_geometry import top_bar_rect

            geo = self.geometry()
            title.setGeometry(
                *top_bar_rect(
                    (geo.x(), geo.y(), geo.width(), geo.height()),
                    self.TITLE_HEIGHT,
                    self.TITLE_MARGIN_TOP,
                )
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:place_title fallo ignorado: %r", exc)

    def place_flash(self, flash: CenterFlashOverlay) -> None:
        """Centra el flash gigante en la ventana fullscreen."""
        try:
            from ui.player_osd_geometry import centered_rect

            geo = self.geometry()
            size = int(CenterFlashOverlay.FLASH_SIZE)
            flash.setGeometry(
                *centered_rect(
                    (geo.x(), geo.y(), geo.width(), geo.height()), size))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:place_flash fallo ignorado: %r", exc)

    def place_card(self, card: QWidget) -> None:
        """Tarjeta horizontal abajo a la derecha, sobre la barra inferior."""
        try:
            geo = self.geometry()
            w = max(320, geo.width())
            cw = min(int(self.CARD_WIDTH), max(280, w - 2 * self.CARD_MARGIN))
            try:
                ch = int(card.sizeHint().height())
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_overlay.py:place_card fallo ignorado: %r", exc)
                ch = 120
            ch = max(int(self.CARD_MIN_H), min(int(self.CARD_MAX_H), ch))
            from ui.player_osd_geometry import card_rect

            # cw ya está acotado por el ancho; card_rect lo recompone
            # con la misma fórmula para mantener una sola fuente.
            card.setGeometry(
                *card_rect(
                    (geo.x(), geo.y(), geo.width(), geo.height()),
                    cw,
                    ch,
                    overlay_height=int(self.OVERLAY_HEIGHT),
                    margin=int(self.CARD_MARGIN),
                )
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:place_card fallo ignorado: %r", exc)

    def resizeEvent(self, event) -> None:  # noqa: N802 (firma Qt)
        super().resizeEvent(event)
        try:
            if self.overlay is not None and self.overlay.isVisible():
                self.place_overlay(self.overlay)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:resizeEvent fallo ignorado: %r", exc)
        try:
            if self.title_overlay is not None and self.title_overlay.isVisible():
                self.place_title(self.title_overlay)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:resizeEvent fallo ignorado: %r", exc)
        try:
            if self.flash_overlay is not None and self.flash_overlay.isVisible():
                self.place_flash(self.flash_overlay)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:resizeEvent fallo ignorado: %r", exc)
        try:
            card = getattr(self, "card_overlay", None)
            if card is not None and card.isVisible():
                self.place_card(card)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:resizeEvent fallo ignorado: %r", exc)

    def showEvent(self, event) -> None:  # noqa: N802 (firma Qt)
        super().showEvent(event)
        try:
            if self.overlay is not None and self.overlay.isVisible():
                self.place_overlay(self.overlay)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:showEvent fallo ignorado: %r", exc)
        try:
            if self.title_overlay is not None and self.title_overlay.isVisible():
                self.place_title(self.title_overlay)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:showEvent fallo ignorado: %r", exc)
        try:
            if self.flash_overlay is not None and self.flash_overlay.isVisible():
                self.place_flash(self.flash_overlay)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:showEvent fallo ignorado: %r", exc)
        try:
            card = getattr(self, "card_overlay", None)
            if card is not None and card.isVisible():
                self.place_card(card)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:showEvent fallo ignorado: %r", exc)

    def moveEvent(self, event) -> None:  # noqa: N802 (firma Qt)
        super().moveEvent(event)
        try:
            if self.overlay is not None and self.overlay.isVisible():
                self.place_overlay(self.overlay)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:moveEvent fallo ignorado: %r", exc)
        try:
            if self.title_overlay is not None and self.title_overlay.isVisible():
                self.place_title(self.title_overlay)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:moveEvent fallo ignorado: %r", exc)
        try:
            if self.flash_overlay is not None and self.flash_overlay.isVisible():
                self.place_flash(self.flash_overlay)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:moveEvent fallo ignorado: %r", exc)
        try:
            card = getattr(self, "card_overlay", None)
            if card is not None and card.isVisible():
                self.place_card(card)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:moveEvent fallo ignorado: %r", exc)

    # -- ratón ----------------------------------------------------------
    def mouseMoveEvent(self, event) -> None:  # noqa: N802 (firma Qt)
        super().mouseMoveEvent(event)
        try:
            self.mouse_moved.emit()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:mouseMoveEvent fallo ignorado: %r", exc)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        super().mouseDoubleClickEvent(event)
        try:
            self.exit_requested.emit()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:mouseDoubleClickEvent fallo ignorado: %r", exc)

    def closeEvent(self, event) -> None:  # noqa: N802 (firma Qt)
        # Cierre por el gestor de ventanas (p. ej. Alt+F4): salir por la
        # vía oficial para que PlayerWidget detenga timers y restaure vídeo.
        try:
            self.exit_requested.emit()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:closeEvent fallo ignorado: %r", exc)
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
                self.key_value.emit(-int(getattr(self, "_skip_ms", 20000)))
                self.key_action.emit("seek_delta")
                event.accept()
                return
            if key == Qt.Key.Key_Right:
                self.key_value.emit(int(getattr(self, "_skip_ms", 20000)))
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
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_overlay.py:keyPressEvent fallo ignorado: %r", exc)
        super().keyPressEvent(event)
