"""Reusable media card widget for the Ocio tab."""

from __future__ import annotations

import html
import logging

from typing import Any

from PySide6.QtCore import Qt, QRectF, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import QApplication, QFrame, QLabel, QVBoxLayout, QWidget

from ui.theme import ACCENT, SURFACE, SURFACE_ALT, SURFACE_HOVER, TEXT, TEXT_MUTED, BORDER
from ui.theme import placeholder_font, placeholder_gradient


logger = logging.getLogger(__name__)
def _kind_fallback_text(kind: str) -> str:
    if kind == "movie":
        return "🎬 Película"
    if kind == "music":
        return "🎵 Música"
    if kind == "musicartist":
        return "🎤 Cantante"
    if kind == "musicdir":
        return "📁 Carpeta"
    if kind == "musiccollection":
        return "📁 Colección"
    if kind == "musicplaylist":
        return "🎵 Lista"
    return "📺 Serie"


def _kind_glyph(kind: str) -> str:
    if kind == "movie":
        return "🎬"
    if kind == "music":
        return "🎵"
    if kind == "musicartist":
        return "🎤"
    if kind == "musicdir":
        return "📁"
    if kind == "musiccollection":
        return "📁"
    if kind == "musicplaylist":
        return "🎵"
    return "📺"


class MediaCard(QFrame):
    """A poster card with title and kind badge. Emits ``clicked(id)`` on single click
    and ``double_clicked(id)`` on double click."""

    clicked = Signal(str)
    double_clicked = Signal(str)

    POSTER_WIDTH = 200
    POSTER_HEIGHT = 300
    CARD_RADIUS = 12

    def __init__(
        self,
        item_id: str,
        title: str,
        kind: str,
        poster_path: str | None,
        parent: QWidget | None = None,
        subtitle: str | None = None,
        card_width: int = 200,
        image_service=None,
        transparent: bool = False,
        square: bool = False,
    ):
        super().__init__(parent)
        self._item_id = item_id
        self._title = title
        self._kind = kind
        self._poster_path = poster_path
        self._subtitle = subtitle
        self._poster_pixmap: QPixmap | None = None
        # Modo transparente (Inicio sobre fondo estrella): sin fondo gris,
        # solo póster + textos flotando sobre el backdrop. Por defecto
        # opaco (parrillas de Películas/Series/Buscar y resto de vistas).
        self._transparent = bool(transparent)
        # Vinculación asíncrona (Fase 1, opcional y compatible):
        # si hay servicio, la tarjeta pide el póster al pipeline y valida
        # cada resultado por (token, item_id, generación).
        self._card_width = max(120, int(card_width))
        # Música: portadas cuadradas 1:1 (un póster 2:3 las recortaba).
        self._square = bool(square)
        self._card_height = self._card_width if self._square else (self._card_width * 3) // 2
        self._image_service = image_service
        self._bound_item_id: str | None = None
        self._bind_generation = 0
        self._image_token: str | None = None
        # Id capturado en el mouseRelease: el timer de distinción
        # clic/doble-clic dispara ~330 ms después; si la tarjeta se
        # recicló por scroll entremedias, emitir ``_item_id`` en ese
        # momento abriría la ficha de OTRA película. Se emite el id
        # vigente al pulsar (y el reenvío de rail/parrilla descarta el
        # clic si la tarjeta ya muestra otro elemento).
        self._pending_click_id = item_id

        self.setFixedWidth(self._card_width)
        self.setMinimumHeight(self._card_height + 62)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setObjectName("mediaCard")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        try:
            self.setAccessibleName(f"{title}")
            self.setToolTip(html.escape(str(title)))
        except (RuntimeError, AttributeError):
            pass

        # Retrasar el "clicked" para no dispararlo también en un doble-clic
        # (Qt envía release + doubleClick + release). Si llega el doble-clic
        # se cancela el clic sencillo pendiente.
        self._click_timer = QTimer(self)
        self._click_timer.setSingleShot(True)
        try:
            app = QApplication.instance()
            interval = app.doubleClickInterval() if isinstance(app, QApplication) else 300
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/media_card.py:<módulo> fallo ignorado: %r", exc)
            interval = 300
        self._click_timer.setInterval(int(interval) + 30 if interval else 300)
        self._click_timer.timeout.connect(
            lambda: self.clicked.emit(self._pending_click_id)
        )

        self._build_ui()
        if self._image_service is not None and self._poster_path:
            # Con pipeline disponible la decodificación va al pool en
            # vez de síncrona en el hilo GUI (antes _load_poster siempre
            # decodificaba inline aunque hubiera servicio).
            self.bind(self._item_id, self._poster_path)
        else:
            self._load_poster()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.poster_label = QLabel()
        self.poster_label.setFixedSize(self._card_width, self._card_height)
        self.poster_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.poster_label)

        footer = QWidget()
        footer.setObjectName("mediaCardFooter")
        footer.setFixedHeight(62)
        self.footer = footer
        footer_layout = QVBoxLayout(footer)
        footer_layout.setContentsMargins(10, 6, 10, 8)
        footer_layout.setSpacing(2)

        self.title_label = QLabel(self._title)
        # El título viene de TMDB/carpeta: texto plano siempre, sin
        # interpretar markup como rich-text de Qt.
        self.title_label.setTextFormat(Qt.TextFormat.PlainText)
        self.title_label.setWordWrap(True)
        self.title_label.setStyleSheet(
            f"color: {TEXT}; font-size: 12px; font-weight: 600; background: transparent;"
        )
        try:
            # Máximo 2 líneas: el footer es fijo y los títulos largos
            # empujaban/desbordaban el resto.
            self.title_label.setMaximumHeight(
                int(self.title_label.fontMetrics().lineSpacing() * 2.4)
            )
            # Tooltip = rich-text en Qt: escapar el título no confiable.
            self.title_label.setToolTip(html.escape(self._title))
        except (RuntimeError, AttributeError):
            pass
        footer_layout.addWidget(self.title_label)

        if self._subtitle:
            kind_text = self._subtitle
        else:
            kind_text = _kind_fallback_text(self._kind)
        self.kind_label = QLabel(kind_text)
        self.kind_label.setWordWrap(False)
        self.kind_label.setStyleSheet(
            f"color: {TEXT_MUTED}; font-size: 11px; background: transparent;"
        )
        try:
            self.kind_label.setToolTip(kind_text)
        except (RuntimeError, AttributeError):
            pass
        footer_layout.addWidget(self.kind_label)
        self._refresh_subtitle_elide()

        from PySide6.QtWidgets import QHBoxLayout as _QHBoxLayout
        from PySide6.QtWidgets import QProgressBar

        self._progress_row = QWidget()
        self._progress_row.setStyleSheet("background: transparent;")
        _progress_layout = _QHBoxLayout(self._progress_row)
        _progress_layout.setContentsMargins(0, 0, 0, 0)
        _progress_layout.setSpacing(6)
        self._progress_bar = QProgressBar()
        self._progress_bar.setFixedHeight(4)
        self._progress_bar.setTextVisible(False)
        self._progress_bar.setMinimum(0)
        self._progress_bar.setMaximum(100)
        self._progress_bar.setSizePolicy(
            self._progress_bar.sizePolicy().Policy.Expanding,
            self._progress_bar.sizePolicy().Policy.Fixed,
        )
        self._progress_bar.setStyleSheet(
            "QProgressBar { background-color: transparent; border: none; }"
            f"QProgressBar::chunk {{ background-color: {ACCENT}; border-radius: 2px; }}"
        )
        _progress_layout.addWidget(self._progress_bar, 1)
        self._progress_pct = QLabel("")
        self._progress_pct.setStyleSheet(
            f"color: {TEXT_MUTED}; font-size: 11px; background: transparent;"
        )
        _progress_layout.addWidget(self._progress_pct)
        self._progress_row.setVisible(False)
        footer_layout.addWidget(self._progress_row)

        layout.addWidget(footer)

        # Overlay de reproducción (Fase 2): "▶" centrado sobre el póster,
        # solo en hover/foco. No intercepta clics (los recibe la tarjeta).
        self.play_overlay = QLabel("▶", self.poster_label)
        self.play_overlay.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.play_overlay.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.play_overlay.setStyleSheet(
            "color: white; font-size: 40px; font-weight: 800;"
            "background-color: rgba(0, 0, 0, 110); border-radius: 28px;"
        )
        self.play_overlay.setFixedSize(56, 56)
        self.play_overlay.move(
            (self._card_width - 56) // 2, (self._card_height - 56) // 2
        )
        self.play_overlay.setVisible(False)

        self._apply_frame_style()

    def set_transparent(self, on: bool = True) -> None:
        """Activa/desactiva el modo sin fondo (rails del Inicio)."""
        try:
            self._transparent = bool(on)
            self._apply_frame_style()
        except RuntimeError:
            pass

    def _apply_frame_style(self) -> None:
        """Aplica el fondo de la tarjeta según el modo transparente."""
        try:
            if self._transparent:
                # Inicio sobre fondo estrella: sin marco exterior para no
                # tapar el póster; solo la franja de texto lleva fondo.
                self.setStyleSheet(f"""
                    QFrame#mediaCard {{
                        background-color: transparent;
                        border: none;
                        border-radius: {self.CARD_RADIUS}px;
                    }}
                    QFrame#mediaCard:hover {{
                        background-color: transparent;
                        border: none;
                    }}
                    QFrame#mediaCard:hover QWidget#mediaCardFooter {{
                        background-color: rgba(0, 0, 0, 210);
                    }}
                    QFrame#mediaCard:focus {{
                        border: none;
                    }}
                    QFrame#mediaCard:focus QWidget#mediaCardFooter {{
                        background-color: rgba(0, 0, 0, 210);
                    }}
                    QWidget#mediaCardFooter {{
                        background-color: rgba(0, 0, 0, 170);
                        border-bottom-left-radius: {self.CARD_RADIUS - 1}px;
                        border-bottom-right-radius: {self.CARD_RADIUS - 1}px;
                    }}
                    QFrame#mediaCard QLabel {{
                        background-color: transparent;
                    }}
                """)
            else:
                self.setStyleSheet(f"""
                    QFrame#mediaCard {{
                        background-color: {SURFACE};
                        border: 1px solid {BORDER};
                        border-radius: {self.CARD_RADIUS}px;
                    }}
                    QFrame#mediaCard:hover {{
                        background-color: {SURFACE_HOVER};
                        border-color: {ACCENT};
                    }}
                    QFrame#mediaCard:focus {{
                        background-color: {SURFACE_HOVER};
                        border: 2px solid {ACCENT};
                    }}
                    QWidget#mediaCardFooter {{
                        background-color: transparent;
                    }}
                    QFrame#mediaCard QLabel {{
                        background-color: transparent;
                    }}
                """)
        except RuntimeError:
            pass

    # --------------------------------------------------------------
    # Vinculación asíncrona (Fase 1). Compatible: sin servicio se usa
    # la ruta síncrona original. Las señales, temporizadores y tamaños
    # por defecto no cambian.
    # --------------------------------------------------------------
    def bind(self, item_id: str, poster_path: str | None = None) -> None:
        """Vincula la tarjeta a un elemento e inicia su imagen.

        Invalida solicitudes anteriores (por token) e incrementa la
        generación: resultados antiguos nunca pintan sobre el nuevo.

        La ruta anterior nunca se conserva: si el nuevo elemento no
        trae póster, ``_poster_path`` queda en ``None`` y se pinta un
        placeholder (antes se reutilizaba por error la imagen del
        elemento anterior). Si la ruta cambia, el pixmap obsoleto se
        limpia de inmediato para no mostrar la carátula equivocada
        mientras llega la nueva imagen asíncrona.
        """
        new_path = poster_path if poster_path else None
        # Mismo elemento + mismo póster: no revincular. Evita cancelar
        # una carga en vuelo (o re-encolar otra) cuando la parrilla
        # re-evalúa la ventana sin que haya cambiado (scroll por píxel).
        # Si el token anterior murió sin callback (petición descartada
        # en un scroll rápido), hay que re-solicitar: si no, la tarjeta
        # se quedaría con el placeholder para siempre.
        if (
            item_id == self._bound_item_id
            and new_path == self._poster_path
        ):
            self._item_id = item_id
            token = self._image_token
            if token is None:
                return
            alive = False
            try:
                service = self._image_service
                has = getattr(service, "has_token", None)
                alive = bool(callable(has) and has(token))
            except (RuntimeError, AttributeError, TypeError, ValueError):
                alive = False
            if alive:
                return
            self._image_token = None
            self._image_box: dict[str, Any] | None = None
        old_path = self._poster_path
        # Asignación incondicional: None limpia, no conserva.
        self._poster_path = new_path
        self._cancel_image_request()
        self._bind_generation += 1
        self._bound_item_id = item_id
        self._item_id = item_id
        box: dict[str, Any] = {"token": None}
        self._image_box = box
        service = self._image_service
        if service is None or not self._poster_path:
            # Sin imagen que cargar: placeholder acorde al contenido
            # nuevo (self._title ya se actualizó vía set_content).
            self._image_box = None
            try:
                self._generate_placeholder()
            except (RuntimeError, AttributeError):
                pass
            return
        if self._poster_path != old_path or self._poster_pixmap is None:
            # La imagen anterior es de otro elemento: limpiarla ya.
            # Evita que al hacer scroll se vea la carátula vieja hasta
            # que el pipeline entregue la nueva.
            try:
                self._poster_pixmap = None
                self._generate_placeholder()
            except (RuntimeError, AttributeError):
                pass
        try:
            from functools import partial

            generation = self._bind_generation
            token = service.request(
                self._poster_path,
                self._card_width,
                self._card_height,
                dpr=self._device_pixel_ratio(),
                item_id=item_id,
                generation=generation,
                receiver=self,
                callback=partial(self._on_pipeline_image, box, item_id, generation),
            )
        except (RuntimeError, TypeError, ValueError, OSError):
            token = None
        box["token"] = token
        self._image_token = token
        if token is None:
            # Petición rechazada (fichero ausente/ilegible): el callback
            # nunca llegará; no se conserva la imagen del elemento
            # anterior: placeholder acorde al contenido nuevo.
            self._image_box = None
            try:
                self._generate_placeholder()
            except (RuntimeError, AttributeError):
                pass

    def unbind(self) -> None:
        """Libera la vinculación y cancela su solicitud de imagen."""
        self._cancel_image_request()
        self._bind_generation += 1
        self._bound_item_id = None
        self._image_token = None
        self._image_box = None

    def _cancel_image_request(self) -> None:
        service = self._image_service
        token = self._image_token
        self._image_token = None
        if service is not None and token:
            try:
                service.cancel(token)
            except (RuntimeError, TypeError, ValueError):
                pass

    def _device_pixel_ratio(self) -> float:
        try:
            return float(self.devicePixelRatioF())
        except (RuntimeError, AttributeError):
            return 1.0

    def _on_pipeline_image(
        self, box: dict[str, Any], item_id: str, generation: int,
        pixmap, key: str,
    ) -> None:
        """Slot del pipeline: valida destino antes de pintar."""
        try:
            if box is not self._image_box:
                return
            if box.get("token") != self._image_token:
                return
            if item_id != self._bound_item_id:
                return
            if generation != self._bind_generation:
                return
            # Guarda de tipo: solo QPixmap con isNull() vale. Sin esto,
            # una entrega con forma inesperada (p. ej. la entrada dict
            # de la LRU) lanzaba AttributeError, el servicio la contaba
            # como dropped_stale y la tarjeta quedaba en placeholder
            # para siempre sin dejar rastro.
            is_null = getattr(pixmap, "isNull", None)
            if pixmap is None or not callable(is_null) or pixmap.isNull():
                return
            self._poster_pixmap = pixmap
            self._update_poster_label()
        except RuntimeError:
            pass

    def set_external_pixmap(self, pixmap) -> bool:
        """Fija un pixmap ya validado (p. ej. héroe). Devuelve si aplicó."""
        try:
            if pixmap is None or pixmap.isNull():
                return False
            self._poster_pixmap = pixmap
            self._update_poster_label()
            return True
        except RuntimeError:
            return False

    def set_content(self, title: str, kind: str, subtitle: str | None = None) -> None:
        """Actualiza textos al reciclar la tarjeta (no toca la imagen)."""
        try:
            self._title = str(title)
            self._kind = str(kind)
            self._subtitle = subtitle
            self.title_label.setText(self._title)
            try:
                # Tooltip = rich-text en Qt: escapar el título no confiable.
                self.title_label.setToolTip(html.escape(self._title))
                self.setToolTip(html.escape(self._title))
                self.setAccessibleName(
                    f"{self._title}, {subtitle or _kind_fallback_text(kind)}"
                )
            except (RuntimeError, AttributeError):
                pass
            self._refresh_subtitle_elide()
        except RuntimeError:
            pass

    def _refresh_subtitle_elide(self) -> None:
        """Recorta el subtítulo al ancho real con '…' (sin wrap vertical)."""
        try:
            text = self._subtitle or _kind_fallback_text(self._kind)
            self.kind_label.setToolTip(text)
            metrics = self.kind_label.fontMetrics()
            available = max(40, self._card_width - 20)
            self.kind_label.setText(metrics.elidedText(
                text, Qt.TextElideMode.ElideRight, available
            ))
        except (RuntimeError, AttributeError):
            pass

    def set_progress(self, percent: int | None) -> None:
        """Muestra u oculta barra + % de progreso (None = ocultar)."""
        try:
            row = getattr(self, "_progress_row", None)
            bar = getattr(self, "_progress_bar", None)
            pct = getattr(self, "_progress_pct", None)
            if row is None or bar is None or pct is None:
                return
            if percent is None:
                row.setVisible(False)
                return
            value = max(0, min(100, int(percent)))
            bar.setValue(value)
            pct.setText(f"{value}%")
            row.setVisible(True)
        except RuntimeError:
            pass

    def _load_poster(self) -> None:
        if self._poster_path:
            pixmap = QPixmap(self._poster_path)
            if not pixmap.isNull():
                self._poster_pixmap = pixmap.scaled(
                    self._card_width,
                    self._card_height,
                    Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                    Qt.TransformationMode.SmoothTransformation,
                )
                self._update_poster_label()
                return

        self._generate_placeholder()

    def _generate_placeholder(self) -> None:
        pixmap = QPixmap(self._card_width, self._card_height)
        pixmap.fill(QColor(SURFACE_ALT))

        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        rect = QRectF(0, 0, self._card_width, self._card_height)
        # Variación sutil y determinista por título (evita una parrilla
        # de placeholders idénticos sin salir de la paleta del tema).
        try:
            import zlib

            peak = 26 + (zlib.crc32(str(self._title).encode("utf-8", "ignore")) % 26)
        except Exception:  # noqa: BLE001 - el placeholder nunca rompe la tarjeta
            peak = 38
        # Un solo fillRect con degradado cacheado: cientos de drawLine por
        # tarjeta abortan el wheel PySide6 cp310 (none_dealloc).
        painter.fillRect(rect, placeholder_gradient(self._card_height, peak))

        text_rect = QRectF(20, 20, self._card_width - 40, self._card_height - 40)
        painter.setPen(QColor(TEXT))

        is_music = str(self._kind or "").startswith("music") or self._square
        if is_music:
            words = []
            for w in str(self._title or "").replace("&", " ").split():
                letters = [c for c in w if c.isalpha()]
                if letters:
                    words.append(letters[0])
            initials = "".join(words[:2]).upper() or "♪"
            font_size = max(28, int(self._card_width * 0.34))
            painter.setFont(placeholder_font(font_size, True))
            painter.drawText(text_rect, Qt.AlignmentFlag.AlignCenter, initials)
        else:
            painter.setFont(placeholder_font(14, True))
            painter.drawText(text_rect, Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self._title)

        painter.setFont(placeholder_font(24))
        kind_text = _kind_glyph(self._kind) if str(self._kind or "") in (
            "movie", "music", "musicartist", "musicdir", "musiccollection", "musicplaylist",
        ) else _kind_glyph(self._kind)
        painter.drawText(text_rect, Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignHCenter, kind_text)

        painter.end()
        self._poster_pixmap = pixmap
        self._update_poster_label()

    def _update_poster_label(self) -> None:
        if self._poster_pixmap:
            rounded = self._rounded_pixmap(self._poster_pixmap, self.CARD_RADIUS, top_only=True)
            self.poster_label.setPixmap(rounded)

    @staticmethod
    def _rounded_pixmap(source: QPixmap, radius: int, top_only: bool = False) -> QPixmap:
        size = source.size()
        result = QPixmap(size)
        result.fill(Qt.GlobalColor.transparent)

        painter = QPainter(result)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        path = QPainterPath()
        if top_only:
            w = float(size.width())
            h = float(size.height())
            r = max(0.0, min(float(radius), w / 2.0, h / 2.0))
            path.moveTo(0.0, h)
            path.lineTo(0.0, r)
            path.quadTo(0.0, 0.0, r, 0.0)
            path.lineTo(w - r, 0.0)
            path.quadTo(w, 0.0, w, r)
            path.lineTo(w, h)
            path.closeSubpath()
        else:
            path.addRoundedRect(QRectF(0, 0, size.width(), size.height()), radius, radius)
        painter.setClipPath(path)
        painter.drawPixmap(0, 0, source)
        painter.end()

        return result

    def enterEvent(self, event) -> None:  # noqa: N802 - Qt API
        try:
            overlay = getattr(self, "play_overlay", None)
            if overlay is not None:
                overlay.setVisible(True)
        except RuntimeError:
            pass
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802 - Qt API
        try:
            overlay = getattr(self, "play_overlay", None)
            if overlay is not None and not self.hasFocus():
                overlay.setVisible(False)
        except RuntimeError:
            pass
        super().leaveEvent(event)

    def focusInEvent(self, event) -> None:  # noqa: N802 - Qt API
        try:
            overlay = getattr(self, "play_overlay", None)
            if overlay is not None:
                overlay.setVisible(True)
        except RuntimeError:
            pass
        super().focusInEvent(event)
        try:
            self.update()
        except RuntimeError:
            pass

    def focusOutEvent(self, event) -> None:  # noqa: N802 - Qt API
        try:

            overlay = getattr(self, "play_overlay", None)
            if overlay is not None:
                try:
                    hovered = self.underMouse()
                except (RuntimeError, AttributeError):
                    hovered = False
                if not hovered:
                    overlay.setVisible(False)
        except RuntimeError:
            pass
        super().focusOutEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt API
        try:
            key = event.key()
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
                # Enter/Espacio = abrir ficha (equivale a clic); con Ctrl,
                # reproducción directa (equivale a doble clic).
                if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
                    self.double_clicked.emit(self._item_id)
                else:
                    self.clicked.emit(self._item_id)
                event.accept()
                return
        except (RuntimeError, AttributeError):
            pass
        super().keyPressEvent(event)

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)
        try:
            self._refresh_subtitle_elide()
        except (RuntimeError, AttributeError):
            pass

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802 - Qt API
        if event.button() == Qt.MouseButton.LeftButton:
            if self._click_timer.isActive():
                self._click_timer.stop()
            self.double_clicked.emit(self._item_id)
            event.accept()
        else:
            super().mouseDoubleClickEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 - Qt API
        if event.button() == Qt.MouseButton.LeftButton:
            if not self._click_timer.isActive():
                self._pending_click_id = self._item_id
                self._click_timer.start()
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    @property
    def item_id(self) -> str:
        return self._item_id


