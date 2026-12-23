"""Filas horizontales y parrillas con virtualización real (Fase 1 + 1.1).

El modelo conserva todos los elementos; solo existen QWidget para la
ventana visible más un margen de anticipación (prefetch). Al desplazar,
las tarjetas se reciclan con ``bind()`` (el token anterior se cancela y
la generación invalida resultados antiguos).

Límite de widgets (Fase 1.1, P5): ``MAX_POOL = 48`` es un máximo **por
instancia** de rail o parrilla (cada ``RailWidget`` y cada
``VirtualCardGrid`` tiene su propio pool), **no** un máximo global de la
aplicación. El total de widgets vivos es la suma de todos los rails y
parrillas montados (filas del Home + páginas de Películas/Series/Buscar)
y por tanto puede superar 48 con muchas filas. Ninguna afirmación de
esta fase debe leerse como un techo global de 48 widgets.
"""

from __future__ import annotations

import html
import logging

from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ui.media_card import MediaCard
from ui.theme import OCIO_HOME_QSS, TEXT_MUTED

logger = logging.getLogger(__name__)
SPACING = 28
DEFAULT_PREFETCH = 3
# Fase 1.1 (P5): techo por instancia de pool (rail o parrilla). No es un
# techo global: cada RailWidget/VirtualCardGrid posee su propio _CardPool
# con este máximo. Ver docstring del módulo.
MAX_POOL = 48


def _item_id(item: dict[str, Any]) -> str:
    try:
        return str(item.get("id") or item.get("path") or "")
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("ui/rail_widget.py:_item_id fallo ignorado: %r", exc)
        return ""


def _external_subtitle(item: dict[str, Any]) -> str | None:
    """Subtítulo informativo para estrenos TMDB externos (año + nota)."""
    try:
        parts: list[str] = []
        release = str(item.get("release_date") or "")
        year = item.get("year")
        if isinstance(year, int) and not isinstance(year, bool):
            parts.append(str(year))
        elif len(release) >= 4 and release[:4].isdigit():
            parts.append(release[:4])
        rating = item.get("rating")
        if isinstance(rating, (int, float)) and not isinstance(rating, bool):
            parts.append(f"★ {float(rating):.1f}")
        if parts:
            return "🎬 " + " · ".join(parts)
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("ui/rail_widget.py:_external_subtitle fallo ignorado: %r", exc)
    return None


def _bind_card(
    card: MediaCard,
    item: dict[str, Any],
    progress_of: Any = None,
) -> None:
    """Recicla una tarjeta para un elemento (textos + imagen + progreso)."""
    title = str(item.get("title") or "Sin título")
    kind = str(item.get("kind") or "movie")
    subtitle = item.get("subtitle")
    if subtitle is None:
        if item.get("external"):
            # Estreno TMDB: no hay progreso ni biblioteca; año + nota.
            subtitle = _external_subtitle(item) or "🎬 Estreno · TMDB"
        elif kind == "music":
            subtitle = "🎵 Música"
        elif kind == "musicartist":
            n_alb = item.get("album_count")
            try:
                n_alb = int(n_alb) if n_alb is not None else len(item.get("albums") or [])
            except (TypeError, ValueError):
                n_alb = 0
            n_tr = item.get("track_count")
            try:
                n_tr = int(n_tr) if n_tr is not None else 0
            except (TypeError, ValueError):
                n_tr = 0
            if n_alb and n_tr:
                subtitle = (
                    f"🎤 {n_alb} {'álbum' if n_alb == 1 else 'álbumes'} · "
                    f"🎵 {n_tr} {'canción' if n_tr == 1 else 'canciones'}"
                )
            elif n_alb:
                subtitle = f"🎤 {n_alb} {'álbum' if n_alb == 1 else 'álbumes'}"
            else:
                subtitle = "🎤 Cantante"
        elif kind == "musicdir":
            count = item.get("track_count")
            try:
                n = int(count) if count is not None else len(item.get("tracks") or [])
            except (TypeError, ValueError):
                n = 0
            subtitle = f"📁 {n} {'canción' if n == 1 else 'canciones'}" if n else "📁 Carpeta"
        elif kind in ("musiccollection", "musicplaylist"):
            n_tr = item.get("track_count") or 0
            try:
                n_tr = int(n_tr)
            except (TypeError, ValueError):
                n_tr = 0
            icon = "🎵" if kind == "musicplaylist" else "📁"
            label = "Lista" if kind == "musicplaylist" else "Colección"
            subtitle = (
                f"{icon} {label} · 🎵 {n_tr} {'canción' if n_tr == 1 else 'canciones'}"
                if n_tr else f"{icon} {label}"
            )
        else:
            subtitle = "🎬 Película" if kind == "movie" else "📺 Serie"
    card.set_content(title, kind, str(subtitle))
    percent = None
    if progress_of is not None and not item.get("external"):
        try:
            percent = progress_of(item)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/rail_widget.py:<módulo> fallo ignorado: %r", exc)
            percent = None
    card.set_progress(percent)
    poster = item.get("poster")
    card.bind(_item_id(item), str(poster) if poster else None)
    if not poster:
        # Sin póster: placeholder acorde al nuevo contenido.
        try:
            card._title = title
            card._generate_placeholder()
        except (RuntimeError, AttributeError):
            pass


class _CardPool:
    """Pool reutilizable de MediaCard con límite explícito por instancia.

    El máximo (``MAX_POOL``) se aplica a este pool concreto, no a toda la
    aplicación: N rails/parrillas pueden sumar N×MAX_POOL widgets vivos.
    """

    def __init__(
        self,
        parent: QWidget,
        layout: Any,
        card_width: int,
        image_service: Any | None,
        on_click,
        on_double_click,
        max_size: int = MAX_POOL,
        transparent_cards: bool = False,
        square_cards: bool = False,
    ) -> None:
        self._cards: list[MediaCard] = []
        self._parent = parent
        self._layout = layout
        self._card_width = card_width
        self._image_service = image_service
        self._on_click = on_click
        self._on_double_click = on_double_click
        self._max_size = max(1, int(max_size))
        self._transparent_cards = bool(transparent_cards)
        self._square_cards = bool(square_cards)

    def __len__(self) -> int:
        return len(self._cards)

    def ensure(self, count: int) -> list[MediaCard]:
        count = min(max(0, count), self._max_size)
        while len(self._cards) < count:
            card = MediaCard(
                item_id="",
                title="",
                kind="movie",
                poster_path=None,
                parent=self._parent,
                card_width=self._card_width,
                image_service=self._image_service,
                transparent=self._transparent_cards,
                square=self._square_cards,
            )
            card.clicked.connect(self._on_click)
            card.double_clicked.connect(self._on_double_click)
            self._cards.append(card)
            # Insertar antes del último elemento (espaciador final).
            try:
                position = max(0, self._layout.count() - 1)
                self._layout.insertWidget(position, card)
            except (RuntimeError, TypeError):
                self._layout.addWidget(card)
        return self._cards

    def release_extra(self, keep: int) -> None:
        while len(self._cards) > max(0, keep):
            card = self._cards.pop()
            try:
                card.unbind()
                self._layout.removeWidget(card)
                card.deleteLater()
            except RuntimeError:
                pass


class RailWidget(QFrame):
    """Fila horizontal virtualizada: título + tarjetas visibles + flechas.

    Pool propio con techo ``MAX_POOL`` por rail (no global). La ventana
    efectiva siempre se recorta a lo representable por el pool.
    """

    clicked = Signal(dict)
    card_double_clicked = Signal(dict)
    more_requested = Signal(str)

    def __init__(
        self,
        title: str = "",
        card_width: int = 200,
        prefetch: int = DEFAULT_PREFETCH,
        image_service: Any | None = None,
        progress_of: Any | None = None,
        parent: QWidget | None = None,
        square_cards: bool = False,
    ) -> None:
        super().__init__(parent)
        self._square_cards = bool(square_cards)
        self.setObjectName("railWidget")
        self.setStyleSheet(OCIO_HOME_QSS)
        self._card_width = max(120, int(card_width))
        self._prefetch = max(0, int(prefetch))
        self._image_service = image_service
        self._progress_of = progress_of
        self._model: list[dict[str, Any]] = []
        self._bound_items: list[dict[str, Any]] = []
        self._win_start = -1
        self._win_end = -1
        self._win_capacity = -1
        self._win_n = -1
        self._row_id = ""

        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 12, 14, 14)
        outer.setSpacing(10)

        head = QHBoxLayout()
        head.setSpacing(8)
        self.title_label = QLabel(title)
        self.title_label.setObjectName("railTitle")
        self.title_label.setTextFormat(Qt.TextFormat.PlainText)
        try:
            self.title_label.setToolTip(html.escape(str(title)))
        except (RuntimeError, AttributeError):
            pass
        head.addWidget(self.title_label)
        self.badge_label = QLabel("")
        self.badge_label.setObjectName("railBadge")
        self.badge_label.setVisible(False)
        head.addWidget(self.badge_label)
        self.count_label = QLabel("")
        self.count_label.setObjectName("railCount")
        self.count_label.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
        self.count_label.setVisible(False)
        head.addWidget(self.count_label)
        head.addStretch(1)
        self.btn_more = QPushButton("Ver todo ›")
        self.btn_more.setObjectName("ghostButton")
        self.btn_more.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_more.setToolTip("Abrir la vista completa de esta fila")
        try:
            self.btn_more.setAccessibleName("Ver todo de esta fila")
        except (RuntimeError, AttributeError):
            pass
        self.btn_more.setVisible(False)
        self.btn_more.clicked.connect(lambda: self.more_requested.emit(self._row_id))
        head.addWidget(self.btn_more)
        self.btn_left = QPushButton("◀ Anterior")
        self.btn_left.setObjectName("railArrow")
        self.btn_left.setProperty("navDir", "left")
        self.btn_left.setMinimumWidth(100)
        self.btn_left.setFixedHeight(32)
        self.btn_left.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_left.setToolTip("Ver las películas anteriores de esta fila")
        try:
            self.btn_left.setAccessibleName("Ver elementos anteriores de esta fila")
        except (RuntimeError, AttributeError):
            pass
        self.btn_left.clicked.connect(self._scroll_left)
        head.addWidget(self.btn_left)
        self.btn_right = QPushButton("Siguiente ▶")
        self.btn_right.setObjectName("railArrow")
        self.btn_right.setProperty("navDir", "right")
        self.btn_right.setMinimumWidth(100)
        self.btn_right.setFixedHeight(32)
        self.btn_right.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_right.setToolTip("Ver las siguientes películas de esta fila")
        try:
            self.btn_right.setAccessibleName("Ver elementos siguientes de esta fila")
        except (RuntimeError, AttributeError):
            pass
        self.btn_right.clicked.connect(self._scroll_right)
        head.addWidget(self.btn_right)
        outer.addLayout(head)

        self.scroll = QScrollArea()
        self.scroll.setObjectName("railScroll")
        self.scroll.setWidgetResizable(False)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        # Transparente: el fondo estrella del Inicio se ve entre tarjetas.
        # Solo autoFillBackground no basta: el viewport pinta el color
        # Base de la paleta; se fuerza transparente por paleta + hoja.
        try:
            from PySide6.QtGui import QColor as _QColor
            from PySide6.QtGui import QPalette as _QPalette

            viewport = self.scroll.viewport()
            viewport.setAutoFillBackground(False)
            palette = viewport.palette()
            palette.setColor(_QPalette.ColorRole.Base, _QColor(0, 0, 0, 0))
            palette.setColor(_QPalette.ColorRole.Window, _QColor(0, 0, 0, 0))
            viewport.setPalette(palette)
        except RuntimeError:
            pass

        self.container = QWidget()
        self.row_layout = QHBoxLayout(self.container)
        self.row_layout.setContentsMargins(0, 0, 0, 0)
        self.row_layout.setSpacing(SPACING)
        self.row_layout.setAlignment(Qt.AlignmentFlag.AlignLeft)

        self._lead_spacer = QWidget()
        self._lead_spacer.setFixedWidth(0)
        self._trail_spacer = QWidget()
        self._trail_spacer.setFixedWidth(0)
        self.row_layout.addWidget(self._lead_spacer)

        self._pool = _CardPool(
            self.container,
            self.row_layout,
            self._card_width,
            self._image_service,
            self._forward_click,
            self._forward_double_click,
            transparent_cards=False,
            square_cards=self._square_cards,
        )
        self.row_layout.addWidget(self._trail_spacer)

        self.scroll.setWidget(self.container)
        outer.addWidget(self.scroll)

        self.scroll.horizontalScrollBar().valueChanged.connect(lambda _v: self._layout_window())
        # La altura del área debe abrazar la tarjeta: con
        # setWidgetResizable(False) el QScrollArea colapsa a su sizeHint
        # (~40px) y recorta las tarjetas. Se reajusta al contenido y a la
        # visibilidad de la barra horizontal.
        try:
            self.scroll.horizontalScrollBar().rangeChanged.connect(
                lambda lo, hi: self._fit_height(need_bar=hi > lo)
            )
        except (RuntimeError, TypeError):
            pass
        self._fit_height()
        self._pending_layout = False
        # Layout diferido mientras la fila está oculta (pestaña/página
        # no visible): al mostrarse se aplica con el ancho real.
        self._deferred_layout = False

    # ------------------------------------------------------------------
    # API pública
    # ------------------------------------------------------------------
    def set_title(self, title: str) -> None:
        self.title_label.setText(title)
        try:
            self.title_label.setToolTip(html.escape(str(title)))
        except (RuntimeError, AttributeError):
            pass

    def set_row_id(self, row_id: str) -> None:
        self._row_id = str(row_id or "")

    def set_count(self, count: int | None) -> None:
        """Contador discreto junto al título (None/0 lo oculta)."""
        try:
            if count:
                self.count_label.setText(f"{int(count)}")
                self.count_label.setVisible(True)
            else:
                self.count_label.setVisible(False)
        except (RuntimeError, TypeError, ValueError):
            pass

    def set_see_all(self, visible: bool, text: str = "Ver todo ›") -> None:
        try:
            if text:
                self.btn_more.setText(str(text))
            self.btn_more.setVisible(bool(visible))
        except RuntimeError:
            pass

    def set_badge(self, text: str = "") -> None:
        """Etiqueta pequeña junto al título (p. ej. "TMDB" en Novedades)."""
        try:
            self.badge_label.setText(text)
            self.badge_label.setVisible(bool(text))
        except RuntimeError:
            pass

    def set_model(self, items: list[dict[str, Any]]) -> None:
        new_model = [it for it in (items or []) if isinstance(it, dict)]
        try:
            old_ids = [_item_id(it) for it in self._model]
        except (RuntimeError, AttributeError, TypeError):
            old_ids = None
        try:
            new_ids = [_item_id(it) for it in new_model]
        except (RuntimeError, AttributeError, TypeError):
            new_ids = None
        same_order = (
            old_ids is not None
            and new_ids is not None
            and old_ids == new_ids
            and len(new_model) > 0
        )
        saved_value = 0
        if same_order:
            # Refresco en segundo plano (música/novedades/historial) con
            # el mismo contenido: conserva la posición de scroll en vez
            # de devolver al usuario al principio de la fila.
            try:
                saved_value = int(self.scroll.horizontalScrollBar().value())
            except (RuntimeError, TypeError, ValueError):
                saved_value = 0
        self._model = new_model
        self._win_start = -1
        self._win_end = -1
        self._win_capacity = -1
        self._win_n = -1
        try:
            self.scroll.horizontalScrollBar().setValue(saved_value if same_order else 0)
        except RuntimeError:
            pass
        self._layout_window()

    def visible_count(self) -> int:
        return len(self._bound_items)

    def alive_widgets(self) -> int:
        return len(self._pool)

    def model_size(self) -> int:
        return len(self._model)

    # ------------------------------------------------------------------
    # Ventana virtual
    # ------------------------------------------------------------------
    def _item_stride(self) -> int:
        return self._card_width + SPACING

    def _window_capacity(self) -> int:
        try:
            viewport = max(1, self.scroll.viewport().width())
        except RuntimeError:
            viewport = 800
        visible = max(1, viewport // self._item_stride() + 1)
        return visible + 2 * self._prefetch + 1

    def _layout_window(self) -> None:
        if self._pending_layout:
            return
        if not self.isVisible():
            # Oculta (p. ej. escaneo terminado en Dashboard): no vincular
            # tarjetas ni pedir pósters con un ancho no fiable; showEvent
            # reaplica la ventana ya visible. Mismo criterio que
            # LibraryGridWidget en ui/ocio_widgets.py.
            self._deferred_layout = True
            return
        self._deferred_layout = False
        self._pending_layout = True
        try:
            self._apply_window()
        finally:
            self._pending_layout = False

    def _apply_window(self) -> None:
        n = len(self._model)
        if n == 0:
            for card in self._pool._cards:
                try:
                    card.unbind()
                    card.setVisible(False)
                except RuntimeError:
                    pass
            self._bound_items = []
            self._win_start = -1
            self._win_end = -1
            self._win_capacity = -1
            self._win_n = 0
            self._lead_spacer.setFixedWidth(0)
            self._trail_spacer.setFixedWidth(0)
            self._update_arrows()
            return
        try:
            value = self.scroll.horizontalScrollBar().value()
        except RuntimeError:
            value = 0
        stride = self._item_stride()
        capacity = min(self._window_capacity(), MAX_POOL)
        start = max(0, (value // stride) - self._prefetch)
        start = min(start, max(0, n - 1))
        end = min(n, start + capacity)
        # Anclar al final si la ventana recorta la cola.
        if end == n:
            start = max(0, end - capacity)
        # Sin cambios de ventana: no revincular. Cada valueChanged por
        # píxel rebotaba aquí y cancelaba las cargas del pipeline antes
        # de completarse (carátulas que "desaparecen" al hacer scroll).
        if (
            start == self._win_start
            and end == self._win_end
            and capacity == self._win_capacity
            and n == self._win_n
        ):
            return
        window = self._model[start:end]

        self._pool.ensure(len(window))
        self._bound_items = []
        for index, card in enumerate(self._pool._cards):
            if index < len(window):
                _bind_card(card, window[index], self._progress_of)
                card.setVisible(True)
                self._bound_items.append(window[index])
            else:
                try:
                    card.unbind()
                    card.setVisible(False)
                except RuntimeError:
                    pass
        self._win_start = start
        self._win_end = end
        self._win_capacity = capacity
        self._win_n = n
        self._lead_spacer.setFixedWidth(start * stride)
        self._trail_spacer.setFixedWidth(max(0, (n - end) * stride))
        self._update_container_width(n)
        self._update_arrows()

    def _card_content_height(self) -> int:
        """Altura real de una tarjeta (sonda viva o fórmula de MediaCard)."""
        try:
            if self._pool._cards:
                return int(self._pool._cards[0].sizeHint().height())
        except RuntimeError:
            pass
        if getattr(self, "_square_cards", False):
            return self._card_width + 62 + 2
        return (self._card_width * 3) // 2 + 62 + 2

    def _fit_height(self, need_bar: bool | None = None) -> None:
        """Abraza el contenido: tarjeta + barra horizontal si hace falta.

        ``rangeChanged`` avisa antes de que ``isVisible()`` se actualice,
        así que se usa el rango nuevo (``hi > lo``) cuando se conoce.
        """
        base = self._card_content_height()
        extra = 0
        try:
            bar = self.scroll.horizontalScrollBar()
            if need_bar is None:
                try:
                    need_bar = int(bar.maximum()) > int(bar.minimum())
                except RuntimeError:
                    need_bar = False
            if need_bar:
                extra = max(0, int(bar.sizeHint().height()))
        except RuntimeError:
            pass
        try:
            self.scroll.setFixedHeight(max(1, base + extra))
        except RuntimeError:
            pass

    def _update_container_width(self, n: int) -> None:
        stride = self._item_stride()
        total = n * stride
        card_h = self._card_content_height()
        self.container.setFixedWidth(max(self.scroll.viewport().width(), total))
        self.container.setMinimumHeight(card_h)
        self._fit_height()

    def _scroll_left(self) -> None:
        try:
            bar = self.scroll.horizontalScrollBar()
            bar.setValue(bar.value() - max(1, self.scroll.viewport().width() - 100))
        except RuntimeError:
            pass

    def _scroll_right(self) -> None:
        try:
            bar = self.scroll.horizontalScrollBar()
            bar.setValue(bar.value() + max(1, self.scroll.viewport().width() - 100))
        except RuntimeError:
            pass

    def _update_arrows(self) -> None:
        """Deshabilita flechas en los extremos o si no hay desbordamiento."""
        try:
            bar = self.scroll.horizontalScrollBar()
            lo = int(bar.minimum())
            hi = int(bar.maximum())
            value = int(bar.value())
        except (RuntimeError, TypeError, ValueError):
            return
        try:
            if hi <= lo:
                self.btn_left.setEnabled(False)
                self.btn_right.setEnabled(False)
                self.btn_left.setToolTip("No hay más elementos en esta fila")
                self.btn_right.setToolTip("No hay más elementos en esta fila")
            else:
                self.btn_left.setEnabled(value > lo)
                self.btn_right.setEnabled(value < hi)
                self.btn_left.setToolTip("Ver los elementos anteriores de esta fila")
                self.btn_right.setToolTip("Ver los siguientes elementos de esta fila")
        except RuntimeError:
            pass

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)
        self._layout_window()

    def showEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().showEvent(event)
        # Aplicar la ventana diferida (oculta al llegar el modelo) ya
        # con el ancho real del viewport.
        if getattr(self, "_deferred_layout", False):
            self._layout_window()

    # ------------------------------------------------------------------
    # Reenvío de señales con el dict vigente (no el id obsoleto)
    # ------------------------------------------------------------------
    def _forward_click(self, item_id: str) -> None:
        try:
            sender = self.sender()
        except RuntimeError:
            return
        for card, item in zip(self._pool._cards, self._bound_items):
            if card is sender and _item_id(item) == str(item_id):
                self.clicked.emit(dict(item))
                return

    def _forward_double_click(self, item_id: str) -> None:
        try:
            sender = self.sender()
        except RuntimeError:
            return
        for card, item in zip(self._pool._cards, self._bound_items):
            if card is sender and _item_id(item) == str(item_id):
                self.card_double_clicked.emit(dict(item))
                return


class VirtualCardGrid(QWidget):
    """Parrilla vertical virtualizada para Películas / Series / Buscar.

    Mismo contrato de reciclaje que ``RailWidget`` transpuesto a flujo
    vertical con columnas calculadas del ancho disponible. Pool propio
    con techo ``MAX_POOL`` por parrilla (no global).

    Ventanas extremas (Fase 1.1, P5): si la ventana visible + prefetch
    supera lo representable por el pool, se recorta primero el prefetch
    (cola y luego cabecera) hasta encajar; solo si lo estrictamente
    visible ya supera el techo se sirve el tramo visible inicial
    anclado al scroll, sin crear widgets ilimitados y sin dejar la
    ventana calculada a medias (nunca se trunca ``model[start:end]``
    contra un pool insuficiente).
    """

    clicked = Signal(dict)
    card_double_clicked = Signal(dict)

    ROW_SPACING = 16

    def __init__(
        self,
        card_width: int = 200,
        prefetch_rows: int = 2,
        image_service: Any | None = None,
        progress_of: Any | None = None,
        parent: QWidget | None = None,
        square_cards: bool = False,
    ) -> None:
        super().__init__(parent)
        self._square_cards = bool(square_cards)
        self._card_width = max(120, int(card_width))
        self._prefetch_rows = max(0, int(prefetch_rows))
        self._image_service = image_service
        self._progress_of = progress_of
        self._model: list[dict[str, Any]] = []
        self._bound_items: list[dict[str, Any]] = []
        self._pending = False
        # Ventana diferida mientras la página está oculta en el stack:
        # showEvent reaplica con columnas ya reales (isVisible verdadero).
        self._deferred_layout = False
        self._last_start = -1
        self._last_end = -1
        self._last_n = -1

        from PySide6.QtWidgets import QGridLayout, QScrollArea

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(False)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        outer.addWidget(self.scroll, 1)

        self.container = QWidget()
        self.grid = QGridLayout(self.container)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(SPACING)
        self.grid.setVerticalSpacing(self.ROW_SPACING)
        self.grid.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.scroll.setWidget(self.container)

        self._pool = _CardPool(
            self.container,
            _GridEndAnchor(self.grid),
            self._card_width,
            self._image_service,
            self._forward_click,
            self._forward_double_click,
            square_cards=self._square_cards,
        )
        # Espaciador superior persistente: la ventana virtual debe pintarse
        # a su altura real (first_row * row_h). Sin esto las tarjetas de la
        # ventana se colocaban siempre en las filas 0..k y al hacer scroll
        # el viewport mostraba zona vacía (imágenes "perdidas").
        self._top_spacer = QWidget(self.container)
        self._top_spacer.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed
        )
        self._top_spacer.setVisible(False)

        self.scroll.verticalScrollBar().valueChanged.connect(lambda _v: self._schedule())
        self.scroll.horizontalScrollBar().valueChanged.connect(lambda _v: self._schedule())
        # El ancho del viewport solo es fiable cuando la página está
        # visible (en QStackedWidget oculto mide ~640px -> 2 columnas).
        # Reaccionar al resize real del viewport y al mostrarse corrige
        # las columnas sin esperar al primer scroll del usuario.
        try:
            self.scroll.viewport().installEventFilter(self)
        except (RuntimeError, AttributeError):
            pass
        self._last_columns = 0

    # ------------------------------------------------------------------
    # API pública
    # ------------------------------------------------------------------
    def set_model(self, items: list[dict[str, Any]]) -> None:
        new_model = [it for it in (items or []) if isinstance(it, dict)]
        try:
            old_ids = [_item_id(it) for it in self._model]
        except (RuntimeError, AttributeError, TypeError):
            old_ids = None
        try:
            new_ids = [_item_id(it) for it in new_model]
        except (RuntimeError, AttributeError, TypeError):
            new_ids = None
        same_order = (
            old_ids is not None
            and new_ids is not None
            and old_ids == new_ids
            and len(new_model) > 0
        )
        saved_value = 0
        if same_order:
            # Refresco en segundo plano (fin de escaneo de música,
            # novedades TMDB, overlay de historial) con idéntico
            # contenido: conserva el scroll vertical. Sin esto, cada
            # finalización en segundo plano devolvía al usuario arriba
            # del todo y cancelaba las cargas de la ventana visible
            # (carátulas que "desaparecen" solas, sin tocar nada).
            try:
                saved_value = int(self.scroll.verticalScrollBar().value())
            except (RuntimeError, TypeError, ValueError):
                saved_value = 0
        self._model = new_model
        self._last_start = -1
        self._last_end = -1
        self._last_n = -1
        self._last_columns = 0
        try:
            self.scroll.verticalScrollBar().setValue(saved_value if same_order else 0)
        except RuntimeError:
            pass
        self._layout_window()

    def model_size(self) -> int:
        return len(self._model)

    def alive_widgets(self) -> int:
        return len(self._pool)

    def visible_count(self) -> int:
        return len(self._bound_items)

    # ------------------------------------------------------------------
    # Ventana virtual
    # ------------------------------------------------------------------
    def _columns(self) -> int:
        try:
            viewport = max(1, self.scroll.viewport().width())
        except RuntimeError:
            viewport = 800
        return max(1, viewport // (self._card_width + SPACING))

    def _card_height(self) -> int:
        if getattr(self, "_square_cards", False):
            return self._card_width + 62
        return (self._card_width * 3) // 2 + 62

    def eventFilter(self, watched, event) -> bool:  # noqa: N802 - Qt API
        try:
            from PySide6.QtCore import QEvent

            if watched is self.scroll.viewport() and event.type() == QEvent.Type.Resize:
                self._schedule()
        except (RuntimeError, AttributeError):
            pass
        return super().eventFilter(watched, event)

    def showEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().showEvent(event)
        # Al volverse visible el viewport ya tiene su ancho real:
        # recalcular columnas (corrige el layout de 2 columnas creado
        # en oculto) de forma diferida para que el layout esté resuelto.
        try:
            from PySide6.QtCore import QTimer

            QTimer.singleShot(0, self._schedule)
        except (RuntimeError, AttributeError):
            pass
        self._schedule()

    def refresh(self) -> None:
        """Recalcula la ventana con el ancho vigente (llamar al mostrar)."""
        self._schedule()

    def _schedule(self) -> None:
        if self._pending:
            return
        self._pending = True
        try:
            self._layout_window()
        finally:
            self._pending = False

    def _layout_window(self) -> None:
        if not self.isVisible():
            # Página oculta del stack: guardar el modelo sin vincular
            # tarjetas ni pedir pósters; showEvent/refresh al abrir la
            # página reaplica la ventana con el ancho real (el viewport
            # oculto mide ~640px y daba columnas falsas).
            self._deferred_layout = True
            return
        self._deferred_layout = False
        n = len(self._model)
        if n == 0:
            for card in self._pool._cards:
                try:
                    card.setVisible(False)
                except RuntimeError:
                    pass
            try:
                self._top_spacer.setVisible(False)
            except RuntimeError:
                pass
            self._bound_items = []
            self._last_start = -1
            self._last_end = -1
            self._last_n = 0
            self._last_columns = 0
            return
        columns = self._columns()
        row_h = self._card_height() + self.ROW_SPACING
        try:
            value = self.scroll.verticalScrollBar().value()
            viewport_h = max(1, self.scroll.viewport().height())
        except RuntimeError:
            value, viewport_h = 0, 600
        # Ventana visible estricta (sin prefetch) y ventana con prefetch.
        # Fase 1.1 (P5): la ventana efectiva nunca supera lo representable
        # por el pool. Se recorta prefetch (cola primero, luego cabecera)
        # hasta encajar en MAX_POOL; si lo visible ya lo supera, se sirve
        # el tramo visible inicial anclado al scroll.
        first_visible = max(0, value // row_h)
        last_visible_excl = (value + viewport_h) // row_h + 1
        first_row = max(0, first_visible - self._prefetch_rows)
        last_row_excl = last_visible_excl + self._prefetch_rows
        while (last_row_excl - first_row) * columns > MAX_POOL:
            if last_row_excl > last_visible_excl:
                last_row_excl -= 1
            elif first_row < first_visible:
                first_row += 1
            else:
                break
        if (last_visible_excl - first_visible) * columns > MAX_POOL:
            # Ni lo visible cabe: tramo inicial anclado al scroll.
            first_row = first_visible
            last_row_excl = first_row + max(1, MAX_POOL // columns)
        total_rows = max(1, (n + columns - 1) // columns)
        # Sujeta first_row al total (antes se sujetaba ``start`` y se
        # rompía el alineamiento a fila: la ventana empezaba a mitad de
        # fila y títulos e imágenes se desajustaban).
        first_row = max(0, min(first_row, total_rows - 1))
        last_row_excl = max(first_row + 1, min(last_row_excl, total_rows))
        start = first_row * columns
        end = min(n, last_row_excl * columns)
        # Sin cambios de ventana: no revincular. Cada tick de scroll
        # (por píxel) entraba aquí, ocultaba todo y cancelaba las cargas
        # del pipeline antes de completarse: al bajar desaparecían las
        # carátulas y al subir tampoco volvían las ya vistas.
        if (
            start == self._last_start
            and end == self._last_end
            and columns == self._last_columns
            and n == self._last_n
        ):
            return
        for card in self._pool._cards:
            try:
                card.setVisible(False)
            except RuntimeError:
                pass
        try:
            self._top_spacer.setVisible(False)
        except RuntimeError:
            pass
        self._bound_items = []
        window_items = self._model[start:end]
        # Rejilla completa bajo la ventana para no dejar huecos visuales.
        self._pool.ensure(len(window_items))
        cards = self._pool._cards
        # Limpiar la rejilla y recolocar solo la ventana.
        while self.grid.count():
            try:
                taken = self.grid.takeAt(0)
                del taken
            except RuntimeError:
                break
        # Desplazamiento vertical de la ventana: las tarjetas deben ocupar
        # sus filas absolutas (first_row + ...), no las filas 0..k. El
        # espaciador superior reserva first_row * row_h (menos el spacing
        # que el propio layout añade entre su fila y la primera tarjeta).
        base_row = 0
        if first_row > 0:
            top_h = first_row * row_h - self.ROW_SPACING
            if top_h > 0:
                try:
                    self._top_spacer.setFixedHeight(top_h)
                    self._top_spacer.setVisible(True)
                    self.grid.addWidget(self._top_spacer, 0, 0, 1, columns)
                    base_row = 1
                except RuntimeError:
                    base_row = 0
        for pos, item in enumerate(window_items):
            if pos >= len(cards):
                break
            card = cards[pos]
            _bind_card(card, item, self._progress_of)
            self.grid.addWidget(card, base_row + pos // columns, pos % columns)
            card.setVisible(True)
            self._bound_items.append(item)
        # Las tarjetas del pool que no entraron en la ventana conservaban
        # su vinculación anterior (petición de imagen viva pintando una
        # tarjeta oculta). Se liberan como ya hace RailWidget.
        for card in cards[len(self._bound_items):]:
            try:
                card.unbind()
                card.setVisible(False)
            except RuntimeError:
                pass
        self.container.setFixedWidth(max(1, columns * (self._card_width + SPACING)))
        # Altura fija (no mínima): con widgetResizable=False el scroll
        # dimensiona por sizeHint y el mínimo no genera rango de scroll.
        self.container.setFixedHeight(max(viewport_h, total_rows * row_h))
        self._last_columns = columns
        self._last_start = start
        self._last_end = end
        self._last_n = n

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)
        self._schedule()

    def _forward_click(self, item_id: str) -> None:
        try:
            sender = self.sender()
        except RuntimeError:
            return
        for card, item in zip(self._pool._cards, self._bound_items):
            if card is sender and _item_id(item) == str(item_id):
                self.clicked.emit(dict(item))
                return

    def _forward_double_click(self, item_id: str) -> None:
        try:
            sender = self.sender()
        except RuntimeError:
            return
        for card, item in zip(self._pool._cards, self._bound_items):
            if card is sender and _item_id(item) == str(item_id):
                self.card_double_clicked.emit(dict(item))
                return


class _GridEndAnchor:
    """Adaptador: _CardPool espera un layout con addWidget/insertWidget.

    Para la rejilla, las tarjetas se recolocan en cada ventana, así que
    aquí solo se añade al contenedor como hijo (la rejilla las posiciona).
    """

    def __init__(self, grid) -> None:
        self._grid = grid

    def addWidget(self, card) -> None:  # noqa: N802 - duck-typing
        try:
            self._grid.addWidget(card, 0, 0)
        except RuntimeError:
            pass

    def insertWidget(self, _position: int, card) -> None:  # noqa: N802 - duck-typing
        self.addWidget(card)

    def count(self) -> int:
        try:
            return self._grid.count()
        except RuntimeError:
            return 0

    def removeWidget(self, card) -> None:  # noqa: N802 - duck-typing
        try:
            self._grid.removeWidget(card)
        except RuntimeError:
            pass
