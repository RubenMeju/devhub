"""Mini-reproductor musical global + panel compacto de la app.

Tres variantes sobre los mismos controles (una sola construcción):
- ``"mini"``: barra inferior de `MainWindow` (visible en todas las
  pestañas mientras suena música).
- ``"transport"``: barra Now Playing dentro de la página del
  reproductor de Ocio (también lleva «Minimizar»).
- ``"compact"``: panel vertical grande del modo compacto de la app.

El widget NO toca ningún `QMediaPlayer`: emite señales de intención
y refleja fotos de estado (`set_state`) que publica `OcioTab`. Todos
los métodos públicos son defensivos (nunca lanzan), en línea con el
resto de la UI musical.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from core.textutils import queue_count_text, songs_label
from ui.music_format import elide_text
from ui.player_time import format_time_ms
from ui.theme import (
    ACCENT,
    BORDER,
    SURFACE,
    TEXT,
    TEXT_MUTED,
    hex_to_rgb,
    player_play_button_qss,
    player_slider_qss,
    player_volume_slider_qss,
)

logger = logging.getLogger(__name__)


def _mini_btn_qss(*, labeled: bool = False) -> str:
    """Botón fantasma visible en cualquier tema (borde + texto del tema)."""
    radius = 8 if labeled else 20
    padding = "6px 10px" if labeled else "0px"
    _r, _g, _b = hex_to_rgb(ACCENT)
    return (
        "QPushButton { background: transparent; "
        f"border: 1px solid {BORDER}; border-radius: {radius}px; "
        f"color: {TEXT}; padding: {padding}; }}"
        f"QPushButton:hover {{ background-color: rgba({_r},{_g},{_b},28); }}"
        f"QPushButton:pressed {{ background-color: rgba({_r},{_g},{_b},64); }}"
        f"QPushButton:checked {{ background-color: rgba({_r},{_g},{_b},52);"
        f" border-color: {ACCENT}; }}"
        "QPushButton:disabled { color: " + TEXT_MUTED + "; }"
    )


def _icon_btn(
    name: str,
    tooltip: str,
    *,
    fallback: str = "",
    size_px: int = 40,
    icon_px: int = 20,
    checkable: bool = False,
) -> QPushButton:
    btn = QPushButton("")
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    btn.setToolTip(tooltip)
    btn.setAccessibleName(str(tooltip).split(" (")[0])
    btn.setFixedSize(size_px, size_px)
    btn.setCheckable(bool(checkable))
    btn.setStyleSheet(_mini_btn_qss())
    try:
        from ui.icons import set_button_icon

        if not set_button_icon(btn, name, size_px=icon_px):
            btn.setText(fallback or name)
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("ui/music_mini_player.py:_icon_btn fallo ignorado: %r", exc)
        btn.setText(fallback or name)
    return btn


def _text_btn(
    name: str,
    label: str,
    tooltip: str,
    *,
    checkable: bool = False,
) -> QPushButton:
    """Botón con icono + etiqueta (acciones clave reconocibles)."""
    btn = QPushButton(label)
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    btn.setToolTip(tooltip)
    btn.setAccessibleName(str(label))
    btn.setCheckable(bool(checkable))
    btn.setStyleSheet(_mini_btn_qss(labeled=True))
    try:
        from ui.icons import set_button_icon

        set_button_icon(btn, name, size_px=18)
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("ui/music_mini_player.py:_text_btn fallo ignorado: %r", exc)
    return btn


def _local_paths_from_mime(mime: Any) -> list[str]:
    """Rutas locales de un `QMimeData` con URLs (extracción única en
    ``ui.player_helpers``). Nunca lanza."""
    try:
        from ui.player_helpers import local_paths_from_mime

        return local_paths_from_mime(mime)
    except Exception as exc:  # noqa: BLE001 - nunca lanza: sin rutas si falla
        logger.debug("ui/music_mini_player.py:_local_paths_from_mime fallo ignorado: %r", exc)
        return []


def wire_music_intents(
    widget: Any,
    dispatch: Callable[..., Any],
    *,
    expand: Callable[[], None] | None = None,
) -> None:
    """Conecta las señales de intención de un ``MusicMiniPlayer``.

    ``dispatch(nombre, *args)`` es el destino único (métodos del
    host vía ``getattr`` o ``_ocio_call`` de MainWindow). Cableado
    ÚNICO para las superficies (mini/transporte/compacto): antes
    cada host conectaba su subconjunto a mano y divergían
    (transport/PiP sin salto de cola ni drop de ficheros).
    ``expand`` es destino propio del host (callable sin args); si
    es ``None``, esa señal no se conecta. Nunca lanza.
    """

    def _go(name: str, *args: Any) -> None:
        try:
            dispatch(name, *args)
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug(
                "ui/music_mini_player.py:wire_music_intents %s fallo ignorado: %r",
                name, exc)

    def _wire(signal: Any, slot: Any) -> None:
        try:
            signal.connect(slot)
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug(
                "ui/music_mini_player.py:wire_music_intents cableado fallo ignorado: %r",
                exc)

    try:
        _wire(widget.play_pause_requested, lambda: _go("music_toggle_play"))
        _wire(widget.next_requested, lambda: _go("music_next_track"))
        _wire(widget.prev_requested, lambda: _go("music_prev_track"))
        _wire(widget.seek_requested, lambda v: _go("music_seek", int(v)))
        _wire(
            widget.seek_released_requested,
            lambda v: _go("music_seek_final", int(v)))
        _wire(widget.volume_requested, lambda v: _go("music_set_volume", int(v)))
        _wire(widget.mute_requested, lambda: _go("music_toggle_mute"))
        _wire(
            widget.shuffle_toggled,
            lambda on=False: _go("music_set_shuffle", bool(on)))
        _wire(widget.repeat_requested, lambda: _go("music_cycle_repeat"))
        _wire(widget.queue_requested, lambda: _go("show_music_queue_panel"))
        _wire(widget.stop_requested, lambda: _go("music_stop"))
        _wire(widget.queue_jump_requested, lambda i: _go("music_queue_jump", int(i)))
        _wire(
            widget.queue_remove_requested,
            lambda i: _go("music_queue_remove", int(i)))
        _wire(
            widget.queue_reorder_requested,
            lambda order: _go("music_queue_reorder", list(order)))
        _wire(
            widget.enqueue_files_requested,
            lambda paths: _go("enqueue_media_paths", list(paths)))
        if expand is not None:
            _wire(widget.expand_requested, expand)
    except Exception as exc:  # noqa: BLE001 - nunca lanza
        logger.debug(
            "ui/music_mini_player.py:wire_music_intents fallo ignorado: %r", exc)


class MusicMiniPlayer(QWidget):
    """Barra/panel musical (ver docstring del módulo para variantes)."""

    play_pause_requested = Signal()
    next_requested = Signal()
    prev_requested = Signal()
    seek_requested = Signal(int)
    seek_released_requested = Signal(int)
    volume_requested = Signal(int)
    mute_requested = Signal()
    shuffle_toggled = Signal(bool)
    repeat_requested = Signal()
    queue_requested = Signal()
    expand_requested = Signal()
    stop_requested = Signal()
    # Solo variante compacta (lista Winamp + arrastre de ficheros).
    queue_jump_requested = Signal(int)
    queue_remove_requested = Signal(int)
    queue_reorder_requested = Signal(list)
    enqueue_files_requested = Signal(list)

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        variant: str = "mini",
    ) -> None:
        super().__init__(parent)
        self._variant = str(variant or "mini")
        self._state: dict[str, Any] = {}
        self._ambient_enabled = True
        self._eq_index = 0
        self._cover_path = ""
        self._full_title = ""
        self._full_artist = ""
        self._hide_when_inactive = self._variant in ("mini", "transport")
        self.setObjectName("musicMiniPlayer")
        # Sin esto Qt no pinta el background del stylesheet en un QWidget
        # pelado y la barra quedaría con el fondo por defecto del tema.
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.queue_list: Any = None
        self.queue_count_label: QLabel | None = None
        self.btn_queue: QPushButton | None = None
        if self._variant == "compact":
            self._cover_size = 56
            self.setMinimumSize(340, 420)
        else:
            self._cover_size = 52
            # Mínimo (no fijo): si la ventana estrecha el contenido, la
            # barra crece en vez de desbordar botones a otra línea.
            self.setMinimumHeight(104)
        # Fondo/bordes de la barra: MUSIC_QSS global (theme.py), para que
        # las capas high-contrast/compacta también alcancen el mini.
        self._build_ui()
        # Micro-ecualizador discreto: solo se anima en reproducción.
        # El timer NO arranca aquí: _sync_eq_timer lo enciende solo con
        # reproducción y widget visible (antes despertaba la UI cada
        # 500 ms para siempre, incluso sin música).
        self._eq_timer = QTimer(self)
        self._eq_timer.setInterval(500)
        self._eq_timer.timeout.connect(self._tick_eq)
        if self._variant == "compact":
            # Soltar ficheros/carpetas añade a la cola (estilo Winamp).
            try:
                self.setAcceptDrops(True)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/music_mini_player.py:__init__ fallo ignorado: %r", exc)
        if self._hide_when_inactive:
            self.setVisible(False)

    # ------------------------------------------------------------------
    # Construcción
    # ------------------------------------------------------------------
    def _make_seek(self) -> QSlider:
        slider: QSlider
        try:
            from ui.seek_slider import ClickSeekSlider

            slider = ClickSeekSlider(Qt.Orientation.Horizontal)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_mini_player.py:_make_seek fallo ignorado: %r", exc)
            slider = QSlider(Qt.Orientation.Horizontal)
        slider.setRange(0, 0)
        slider.setSingleStep(1000)
        slider.setPageStep(5000)
        slider.setToolTip("Saltar a esta posición")
        slider.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        slider.setStyleSheet(player_slider_qss())
        slider.sliderMoved.connect(lambda v: self.seek_requested.emit(int(v)))
        slider.sliderReleased.connect(
            lambda: self.seek_released_requested.emit(int(slider.value()))
        )
        return slider

    def _make_volume(self) -> QSlider:
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setRange(0, 200)
        slider.setValue(70)
        slider.setToolTip("Volumen")
        slider.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        slider.setStyleSheet(player_volume_slider_qss())
        slider.setMaximumWidth(120)
        slider.valueChanged.connect(lambda v: self.volume_requested.emit(int(v)))
        return slider

    def _build_transport(self, *, big: bool = False) -> QHBoxLayout:
        size = 52 if big else 40
        icon = 24 if big else 20
        row = QHBoxLayout()
        row.setSpacing(6)
        self.btn_prev = _icon_btn(
            "prev", "Canción anterior", fallback="|<<",
            size_px=size, icon_px=icon)
        self.btn_prev.clicked.connect(lambda _=False: self.prev_requested.emit())
        row.addWidget(self.btn_prev)

        self.btn_play = _icon_btn(
            "play", "Reproducir/Pausar (Espacio)", fallback=">",
            size_px=52 if big else 44, icon_px=24 if big else 22)
        self.btn_play.setStyleSheet(
            player_play_button_qss(size_px=52 if big else 44))
        self.btn_play.clicked.connect(lambda _=False: self.play_pause_requested.emit())
        row.addWidget(self.btn_play)

        self.btn_next = _icon_btn(
            "next", "Canción siguiente", fallback=">>|",
            size_px=size, icon_px=icon)
        self.btn_next.clicked.connect(lambda _=False: self.next_requested.emit())
        row.addWidget(self.btn_next)
        return row

    def _build_modes(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(6)
        self.btn_shuffle = _icon_btn(
            "shuffle", "Aleatorio", fallback="Aleat.", checkable=True)
        self.btn_shuffle.toggled.connect(
            lambda on=False: self.shuffle_toggled.emit(bool(on)))
        row.addWidget(self.btn_shuffle)

        self.btn_repeat = _icon_btn(
            "repeat", "Repetir: desactivado", fallback="Repetir", checkable=True)
        self.btn_repeat.setObjectName("musicRepeatBtn")
        self.btn_repeat.clicked.connect(lambda _=False: self.repeat_requested.emit())
        row.addWidget(self.btn_repeat)

        self.btn_queue = _text_btn(
            "queue", "Cola", "Cola de reproducción")
        self.btn_queue.clicked.connect(lambda _=False: self.queue_requested.emit())
        row.addWidget(self.btn_queue)
        # Sin badge separado: el contador va en el texto del botón
        # ("Cola (3)"), una sola fuente visual menos que alinear.
        self.queue_badge = None
        return row

    def _build_compact_ui(self) -> None:
        """Modo compacto estilo Winamp: reproducción arriba, lista debajo."""
        from ui.music_queue_panel import QueueListWidget

        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 8, 10, 8)
        outer.setSpacing(6)

        # Cabecera: carátula pequeña + título/artista + tiempos + restaurar.
        header = QHBoxLayout()
        header.setSpacing(8)
        self.cover_label = self._make_cover()
        header.addWidget(self.cover_label)
        self.eq_label = self._make_eq()
        header.addWidget(self.eq_label)
        titles = QVBoxLayout()
        titles.setSpacing(0)
        titles.setContentsMargins(0, 0, 0, 0)
        self.title_label = self._make_titles()
        titles.addWidget(self.title_label)
        self.artist_label = self._make_artist()
        titles.addWidget(self.artist_label)
        self.status_label = self._make_status()
        titles.addWidget(self.status_label)
        header.addLayout(titles, 1)
        times = QVBoxLayout()
        times.setSpacing(0)
        times.setContentsMargins(0, 0, 0, 0)
        self.time_current = QLabel("0:00")
        self.time_current.setStyleSheet("font-size: 13px; font-weight: 700;")
        self.time_current.setAlignment(Qt.AlignmentFlag.AlignRight)
        times.addWidget(self.time_current)
        self.time_total = QLabel("—")
        self.time_total.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
        self.time_total.setAlignment(Qt.AlignmentFlag.AlignRight)
        times.addWidget(self.time_total)
        header.addLayout(times)
        # Sin botón de salida propio: del modo compacto se sale con
        # el «❐» de la barra de título de la app, que restaura el
        # estado anterior. Un segundo botón duplicaba la salida.
        outer.addLayout(header)

        # Seek fino a ancho completo.
        self.seek_slider = self._make_seek()
        outer.addWidget(self.seek_slider)

        # Transporte estilo Winamp: anterior, play/pausa, stop, siguiente,
        # toggles de modo y volumen a la derecha.
        transport = QHBoxLayout()
        transport.setSpacing(6)
        self.btn_prev = _icon_btn(
            "prev", "Canción anterior", fallback="|<<")
        self.btn_prev.clicked.connect(
            lambda _=False: self.prev_requested.emit())
        transport.addWidget(self.btn_prev)
        self.btn_play = _icon_btn(
            "play", "Reproducir/Pausar", fallback=">",
            size_px=44, icon_px=22)
        self.btn_play.setStyleSheet(player_play_button_qss(size_px=44))
        self.btn_play.clicked.connect(
            lambda _=False: self.play_pause_requested.emit())
        transport.addWidget(self.btn_play)
        self.btn_stop = _icon_btn(
            "stop", "Detener", fallback="■")
        self.btn_stop.setObjectName("musicStopBtn")
        self.btn_stop.clicked.connect(
            lambda _=False: self.stop_requested.emit())
        transport.addWidget(self.btn_stop)
        self.btn_next = _icon_btn(
            "next", "Canción siguiente", fallback=">>|")
        self.btn_next.clicked.connect(
            lambda _=False: self.next_requested.emit())
        transport.addWidget(self.btn_next)
        transport.addStretch(1)
        self.btn_shuffle = _icon_btn(
            "shuffle", "Aleatorio", fallback="Aleat.", checkable=True)
        self.btn_shuffle.toggled.connect(
            lambda on=False: self.shuffle_toggled.emit(bool(on)))
        transport.addWidget(self.btn_shuffle)
        self.btn_repeat = _icon_btn(
            "repeat", "Repetir: desactivado", fallback="Repetir",
            checkable=True)
        self.btn_repeat.setObjectName("musicRepeatBtn")
        self.btn_repeat.clicked.connect(
            lambda _=False: self.repeat_requested.emit())
        transport.addWidget(self.btn_repeat)
        self.btn_mute = _icon_btn(
            "volume", "Silenciar/activar (M)", fallback="Sonido")
        self.btn_mute.clicked.connect(
            lambda _=False: self.mute_requested.emit())
        transport.addWidget(self.btn_mute)
        self.volume_slider = self._make_volume()
        self.volume_slider.setMaximumWidth(100)
        transport.addWidget(self.volume_slider)
        outer.addLayout(transport)

        # Lista de reproducción siempre visible (crece con la ventana).
        self.queue_list = QueueListWidget(self)
        self.queue_list.setToolTip(
            "Lista de reproducción: doble clic salta, Supr quita. "
            "Suelta ficheros o carpetas de audio para añadirlos.")
        self.queue_list.jump_requested.connect(
            lambda idx: self.queue_jump_requested.emit(int(idx)))
        self.queue_list.remove_requested.connect(
            lambda idx: self.queue_remove_requested.emit(int(idx)))
        try:
            self.queue_list.reorder_requested.connect(
                lambda order: self.queue_reorder_requested.emit(list(order)))
        except Exception as exc:  # noqa: BLE001 - sin reordenar si la lista no lo da
            logger.debug("ui/music_mini_player.py: fallo ignorado %r", exc)
        outer.addWidget(self.queue_list, 1)

        footer = QHBoxLayout()
        footer.setSpacing(8)
        self.queue_count_label = QLabel("Cola vacía")
        self.queue_count_label.setStyleSheet(
            f"color: {TEXT_MUTED}; font-size: 12px;")
        footer.addWidget(self.queue_count_label)
        footer.addStretch(1)
        hint = QLabel("Doble clic salta · Supr quita · Arrastra reordena")
        hint.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
        footer.addWidget(hint)
        outer.addLayout(footer)

    def set_queue(self, tracks: Any, pos: int, playing: Any = None) -> None:
        """Pinta la lista (solo variante compacta; no-op en el resto)."""
        try:
            qlist = getattr(self, "queue_list", None)
            if qlist is None:
                return
            items = list(tracks) if isinstance(tracks, (list, tuple)) else []
            if playing is None:
                playing = bool((self._state or {}).get("playing"))
            try:
                qlist.set_queue(items, int(pos), bool(playing))
            except TypeError:  # noqa: BLE001 - lista sin flag: firma clásica
                qlist.set_queue(items, int(pos))
            label = getattr(self, "queue_count_label", None)
            if label is not None:
                label.setText(queue_count_text(len(items)))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_mini_player.py:set_queue fallo ignorado: %r", exc)

    # -- Arrastrar ficheros a la ventana compacta (añadir a la cola) --
    def dragEnterEvent(self, event) -> None:  # noqa: N802 - Qt API
        try:
            if self._variant == "compact" and _local_paths_from_mime(
                    event.mimeData()):
                event.acceptProposedAction()
                return
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_mini_player.py:dragEnterEvent fallo ignorado: %r", exc)
        try:
            super().dragEnterEvent(event)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_mini_player.py:dragEnterEvent fallo ignorado: %r", exc)

    def dragMoveEvent(self, event) -> None:  # noqa: N802 - Qt API
        try:
            if self._variant == "compact" and _local_paths_from_mime(
                    event.mimeData()):
                event.acceptProposedAction()
                return
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_mini_player.py:dragMoveEvent fallo ignorado: %r", exc)
        try:
            super().dragMoveEvent(event)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_mini_player.py:dragMoveEvent fallo ignorado: %r", exc)

    def dropEvent(self, event) -> None:  # noqa: N802 - Qt API
        try:
            paths = _local_paths_from_mime(event.mimeData()) \
                if self._variant == "compact" else []
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_mini_player.py:dropEvent fallo ignorado: %r", exc)
            paths = []
        if not paths:
            try:
                event.ignore()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/music_mini_player.py:dropEvent fallo ignorado: %r", exc)
            return
        try:
            event.acceptProposedAction()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_mini_player.py:dropEvent fallo ignorado: %r", exc)
        try:
            self.enqueue_files_requested.emit(list(paths))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_mini_player.py:dropEvent fallo ignorado: %r", exc)

    def _build_ui(self) -> None:
        if self._variant == "compact":
            self._build_compact_ui()
            return

        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 6, 10, 8)
        outer.setSpacing(4)

        top = QHBoxLayout()
        top.setSpacing(8)
        self.cover_label = self._make_cover()
        # En "transport" (Now Playing) la portada grande ya ocupa la
        # pantalla: miniatura aquí = portada repetida. Solo la mini-barra
        # global y el panel compacto muestran su propia carátula.
        if self._variant == "transport":
            self.cover_label.setVisible(False)
        else:
            top.addWidget(self.cover_label)
        self.eq_label = self._make_eq()
        top.addWidget(self.eq_label)
        titles = QVBoxLayout()
        titles.setSpacing(0)
        titles.setContentsMargins(0, 0, 0, 0)
        self.title_label = self._make_titles()
        titles.addWidget(self.title_label)
        self.artist_label = self._make_artist()
        titles.addWidget(self.artist_label)
        self.status_label = self._make_status()
        titles.addWidget(self.status_label)
        top.addLayout(titles, 1)

        top.addLayout(self._build_transport())
        top.addLayout(self._build_modes())

        # Sin botones de modo: al reproductor compacto se entra solo
        # con «—» de la barra de título de la app (con música activa);
        # «Minimizar»/«Vista compacta» aquí duplicaban esa entrada.
        if self._variant == "transport":
            self.btn_expand = None
        else:
            self.btn_expand = _icon_btn(
                "fullscreen", "Abrir reproductor", fallback="Abrir")
            self.btn_expand.clicked.connect(
                lambda _=False: self.expand_requested.emit())
            top.addWidget(self.btn_expand)

        self.btn_stop = _icon_btn("stop", "Detener", fallback="✕")
        self.btn_stop.setObjectName("musicStopBtn")
        self.btn_stop.clicked.connect(
            lambda _=False: self.stop_requested.emit())
        top.addWidget(self.btn_stop)
        outer.addLayout(top)

        bottom = QHBoxLayout()
        bottom.setSpacing(8)
        self.time_current = QLabel("0:00")
        self.time_current.setMinimumWidth(44)
        bottom.addWidget(self.time_current)
        self.seek_slider = self._make_seek()
        bottom.addWidget(self.seek_slider, 1)
        self.time_total = QLabel("—")
        self.time_total.setMinimumWidth(44)
        bottom.addWidget(self.time_total)
        self.btn_mute = _icon_btn(
            "volume", "Silenciar/activar (M)", fallback="Sonido")
        self.btn_mute.clicked.connect(
            lambda _=False: self.mute_requested.emit())
        bottom.addWidget(self.btn_mute)
        self.volume_slider = self._make_volume()
        bottom.addWidget(self.volume_slider)
        outer.addLayout(bottom)

    def _make_cover(self) -> QLabel:
        label = QLabel("♪")
        label.setObjectName("miniCover")
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        label.setFixedSize(self._cover_size, self._cover_size)
        label.setStyleSheet(
            f"background-color: {SURFACE}; color: {TEXT_MUTED}; "
            "font-size: 22px; border: 1px solid " + BORDER + "; border-radius: 6px;"
        )
        label.setSizePolicy(
            QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        return label

    def _make_titles(self, *, centered: bool = False) -> QLabel:
        label = QLabel("")
        label.setObjectName("miniTitle")
        label.setWordWrap(False)
        if centered:
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        label.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        return label

    def _make_eq(self) -> QLabel:
        """Micro-ecualizador: espacio reservado fijo (sin saltos)."""
        label = QLabel("")
        label.setObjectName("musicEq")
        label.setFixedWidth(20)
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        label.setSizePolicy(
            QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)
        return label

    _EQ_FRAMES = ("▂▄▆", "▄▆▂", "▆▄▂", "▄▂▆")

    def _sync_eq_timer(self) -> None:
        """Enciende el micro-EQ solo si suena y el widget se ve."""
        try:
            timer = getattr(self, "_eq_timer", None)
            if timer is None:
                return
            playing = bool((self._state or {}).get("playing"))
            if playing and self.isVisible():
                if not timer.isActive():
                    timer.start()
            else:
                if timer.isActive():
                    timer.stop()
                lbl = getattr(self, "eq_label", None)
                if lbl is not None:
                    lbl.setText("")
        except Exception as exc:  # noqa: BLE001 - sin animación si falla
            logger.debug("ui/music_mini_player.py:_sync_eq_timer fallo ignorado: %r", exc)

    def showEvent(self, event: Any) -> None:  # noqa: N802 - Qt API
        super().showEvent(event)
        self._sync_eq_timer()

    def hideEvent(self, event: Any) -> None:  # noqa: N802 - Qt API
        super().hideEvent(event)
        self._sync_eq_timer()

    def _tick_eq(self) -> None:
        try:
            lbl = getattr(self, "eq_label", None)
            if lbl is None:
                return
            if bool((self._state or {}).get("playing")) and self.isVisible():
                idx = int(getattr(self, "_eq_index", 0))
                lbl.setText(self._EQ_FRAMES[idx % len(self._EQ_FRAMES)])
                self._eq_index = idx + 1
            else:
                lbl.setText("")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: sin animación si falla
            logger.debug("ui/music_mini_player.py:_tick_eq fallo ignorado: %r", exc)

    def _apply_ambient_tint(self) -> None:
        """Borde superior teñido con el color dominante (o global).

        ``set_state`` corre a 10 Hz en modo audio: reaplicar el QSS
        idéntico en cada tick re-parsaba la hoja; solo se toca si el
        string resultante cambia.
        """
        try:
            css = ""
            if bool(getattr(self, "_ambient_enabled", True)) and self._cover_path:
                from ui.music_covers import dominant_color

                color = dominant_color(self._cover_path)
                if color is not None:
                    css = (
                        "QWidget#musicMiniPlayer {"
                        f" background-color: {SURFACE};"
                        f" border-top: 1px solid {color.name()}; }}}}"
                    )
            if css != getattr(self, "_tint_css", None):
                self._tint_css = css
                self.setStyleSheet(css)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: sin tinte si falla
            logger.debug("ui/music_mini_player.py:_apply_ambient_tint fallo ignorado: %r", exc)

    def _make_status(self) -> QLabel:
        """Línea de estado (cargando/reanudando/fin); oculta sin texto."""
        label = QLabel("")
        label.setObjectName("musicStatus")
        label.setWordWrap(False)
        label.setVisible(False)
        label.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        return label

    def _make_artist(self, *, centered: bool = False) -> QLabel:
        label = QLabel("")
        label.setObjectName("miniArtist")
        label.setWordWrap(False)
        if centered:
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        label.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        return label

    # ------------------------------------------------------------------
    # Estado (foto que publica OcioTab vía _music_push_state)
    # ------------------------------------------------------------------
    def is_active(self) -> bool:
        try:
            return bool(self._state.get("active"))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_mini_player.py:is_active fallo ignorado: %r", exc)
            return False

    def state(self) -> dict[str, Any]:
        try:
            return dict(self._state)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_mini_player.py:state fallo ignorado: %r", exc)
            return {}

    def _elide(self, label: QLabel, full: str) -> None:
        # Implementación única en ui.music_format.
        try:
            label.setText(elide_text(label, full))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_mini_player.py:_elide fallo ignorado: %r", exc)
            try:
                label.setText(full)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/music_mini_player.py:_elide fallo ignorado: %r", exc)

    def _set_cover(self, path: str) -> None:
        path = str(path or "")
        if path == self._cover_path:
            return
        self._cover_path = path
        pix = None
        try:
            from ui.music_covers import (
                device_dpr,
                placeholder_pixmap,
                rounded_cover_pixmap,
            )

            dpr = device_dpr(self.cover_label)
            if path:
                pix = rounded_cover_pixmap(path, self._cover_size, 6, dpr)
            if pix is None:
                pix = placeholder_pixmap(
                    getattr(self, "_full_title", "") or "♪",
                    self._cover_size, dpr)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_mini_player.py:_set_cover fallo ignorado: %r", exc)
            pix = None
        try:
            if pix is not None and not pix.isNull():
                self.cover_label.setText("")
                self.cover_label.setPixmap(pix)
            else:
                self.cover_label.setPixmap(QPixmap())
                self.cover_label.setText("♪")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_mini_player.py:_set_cover fallo ignorado: %r", exc)

    def _set_play_icon(self, playing: bool) -> None:
        try:
            from ui.icons import set_play_pause_icon

            set_play_pause_icon(
                self.btn_play,
                bool(playing),
                size_px=22 if self._variant != "compact" else 24,
                text_playing="||",
                text_paused=">",
                tooltip_playing="Pausar",
                tooltip_paused="Reproducir",
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_mini_player.py:_set_play_icon fallo ignorado: %r", exc)

    def _set_mute_icon(self, muted: bool) -> None:
        try:
            from ui.icons import set_mute_icon

            set_mute_icon(
                self.btn_mute,
                bool(muted),
                size_px=20,
                tooltip_muted="Activar sonido (M)",
                tooltip_unmuted="Silenciar (M)",
                accessible_muted="Activar sonido",
                accessible_unmuted="Silenciar",
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_mini_player.py:_set_mute_icon fallo ignorado: %r", exc)

    def set_state(
        self, payload: dict[str, Any] | None, *, suppress_auto_show: bool = False
    ) -> None:
        """Refleja la foto musical; oculta la barra si no hay música.

        ``suppress_auto_show`` lo usa la capa propietaria (MainWindow)
        cuando el transporte Now Playing ya está en pantalla: la foto
        se aplica igual, pero la barra no se auto-muestra ni por un
        tick (evita el parpadeo/estela de show-then-hide).
        """
        try:
            data = dict(payload) if isinstance(payload, dict) else {}
            _prev_playing = bool((self._state or {}).get("playing"))
            self._state = data
            active = bool(data.get("active"))
            if not active and self._hide_when_inactive:
                self.setVisible(False)
                return
            # Solo mini/transporte se auto-muestran con música. El panel
            # compacto NO: su visibilidad la gobierna el toggle de modo
            # compacto (si se mostrara aquí, ocuparía media ventana en
            # cuanto sonara la primera canción).
            if active and self._hide_when_inactive:
                self.setVisible(not suppress_auto_show)
            self._full_title = str(data.get("title") or "Sin título")
            self._full_artist = str(data.get("artist") or "")
            self.title_label.setToolTip(self._full_title)
            self.artist_label.setToolTip(self._full_artist)
            self._elide(self.title_label, self._full_title)
            self._elide(self.artist_label, self._full_artist)
            _status = str(data.get("status") or "").strip()
            if not _status and data.get("seeking_resume"):
                _status = "Reanudando…"
            if not _status and data.get("ended"):
                _status = "Canción terminada"
            _status_lbl = getattr(self, "status_label", None)
            if _status_lbl is not None:
                _status_lbl.setText(_status)
                _status_lbl.setToolTip(_status)
                _status_lbl.setVisible(bool(_status))
            if "ambient" in data:
                self._ambient_enabled = bool(data.get("ambient"))
            self._set_cover(str(data.get("cover") or ""))
            self._apply_ambient_tint()
            self._set_play_icon(bool(data.get("playing")))
            self._sync_eq_timer()
            self._set_mute_icon(bool(data.get("muted")))

            # Seek/tiempos (sin realimentar señales al arrastrar).
            try:
                duration = int(data.get("duration_ms") or 0)
            except (TypeError, ValueError):
                duration = 0
            try:
                position = int(data.get("position_ms") or 0)
            except (TypeError, ValueError):
                position = 0
            blocked = self.seek_slider.blockSignals(True)
            try:
                if self.seek_slider.maximum() != duration:
                    self.seek_slider.setRange(0, max(0, duration))
                if not self.seek_slider.isSliderDown():
                    self.seek_slider.setValue(max(0, position))
            finally:
                self.seek_slider.blockSignals(blocked)
            self.seek_slider.setEnabled(duration > 0)
            self.time_current.setText(format_time_ms(position))
            _total_txt = format_time_ms(duration) if duration > 0 else "—"
            if self._variant == "compact" and duration > 0:
                _total_txt = f"/ {_total_txt}"
            self.time_total.setText(_total_txt)

            # Volumen.
            try:
                vol = int(data.get("volume", 70))
            except (TypeError, ValueError):
                vol = 70
            blocked_vol = self.volume_slider.blockSignals(True)
            try:
                self.volume_slider.setValue(max(0, min(200, vol)))
            finally:
                self.volume_slider.blockSignals(blocked_vol)

            # Modos shuffle/repeat + contador de cola.
            blocked_sh = self.btn_shuffle.blockSignals(True)
            try:
                self.btn_shuffle.setChecked(bool(data.get("shuffle")))
            finally:
                self.btn_shuffle.blockSignals(blocked_sh)
            self.btn_shuffle.setToolTip(
                "Aleatorio: activado (clic: desactivar)"
                if data.get("shuffle") else
                "Aleatorio: desactivado (clic: activar)")
            repeat = str(data.get("repeat") or "off")
            blocked_rp = self.btn_repeat.blockSignals(True)
            try:
                self.btn_repeat.setChecked(repeat != "off")
            finally:
                self.btn_repeat.blockSignals(blocked_rp)
            self.btn_repeat.setToolTip(
                "Repetir: desactivado (clic: toda la cola)"
                if repeat == "off" else
                "Repitiendo toda la cola (clic: esta canción)"
                if repeat == "all" else
                "Repitiendo esta canción (clic: desactivar)"
            )
            try:
                self.btn_repeat.setProperty(
                    "repeat_one", "true" if repeat == "one" else "false")
                _st = self.btn_repeat.style()
                if _st is not None:
                    _st.polish(self.btn_repeat)
                self.btn_repeat.update()
            except Exception as exc:  # noqa: BLE001 - sin distintivo si falla
                logger.debug("ui/music_mini_player.py:set_state repeat_one fallo ignorado: %r", exc)
            try:
                qlen = int(data.get("queue_len") or 0)
            except (TypeError, ValueError):
                qlen = 0
            # En compacto no hay botón Cola (la lista ya está visible).
            _btn_q = getattr(self, "btn_queue", None)
            if _btn_q is not None:
                try:
                    _btn_q.setText(f"Cola ({qlen})" if qlen > 0 else "Cola")
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/music_mini_player.py:set_state fallo ignorado: %r", exc)
                _btn_q.setToolTip(
                    f"Cola de reproducción ({songs_label(qlen)})")

            # Anterior/siguiente según cola (si la foto no lo trae, activos).
            has_prev = data.get("has_prev", True)
            has_next = data.get("has_next", True)
            self.btn_prev.setEnabled(bool(has_prev))
            self.btn_next.setEnabled(bool(has_next))
            self.btn_play.setEnabled(active)
            # Lista compacta: solo cambia el marcador ▶/❚❚ al togglear.
            try:
                _qlist = getattr(self, "queue_list", None)
                _set_p = getattr(_qlist, "set_playing", None)
                if (callable(_set_p) and _prev_playing != bool(data.get("playing"))):
                    _set_p(bool(data.get("playing")))
            except Exception as exc:  # noqa: BLE001 - sin marca si falla
                logger.debug("ui/music_mini_player.py:set_state marcador fallo ignorado: %r", exc)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_mini_player.py:set_state fallo ignorado: %r", exc)

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API
        try:
            super().resizeEvent(event)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_mini_player.py:resizeEvent fallo ignorado: %r", exc)
        try:
            self._elide(self.title_label, self._full_title)
            self._elide(self.artist_label, self._full_artist)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_mini_player.py:resizeEvent fallo ignorado: %r", exc)
