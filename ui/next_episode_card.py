"""Tarjeta del siguiente capítulo + cuenta atrás (Fase 4).

UNA sola clase reutilizada en los dos contenedores:

- Embebido: franja inferior a ancho completo bajo el vídeo (panel real,
  nunca overlay por X11: el vídeo nativo taparía cualquier hija).
- Fullscreen: la misma clase como OSD top-level (``top_level=True``,
  mismas flags que ``ControlOverlay``), abajo a la derecha.

Diseño horizontal compacto estilo Netflix (~96-120 px de alto):
miniatura 16:9 con el póster recortado "cover" y ▶ superpuesto,
columna de texto (kicker, título a 2 líneas, serie) y X de cierre.
La cuenta atrás no añade más de ~30 px.

Estados: oculta / sugerencia (últimos 30 s) / terminado con ▶ manual /
cuenta atrás. Señales: ``play_requested``, ``cancel_requested``,
``dismissed``. Un único ``QTimer`` de 1 s para la cuenta atrás.

Sin emojis, sin colores fuera de ``ui/theme.py``, multiplataforma.
"""

from __future__ import annotations

import logging

from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ui.theme import (
    ACCENT,
    BORDER,
    BORDER_LIGHT,
    SURFACE,
    SURFACE_ALT,
    SURFACE_HOVER,
    TEXT,
    TEXT_MUTED,
    player_icon_button_qss,
    player_play_button_qss,
)

#: Segundos de la cuenta atrás de autoplay.
logger = logging.getLogger(__name__)

COUNTDOWN_SECONDS = 8

#: Ancho del póster en la tarjeta (compatibilidad; el diseño actual usa
#: miniatura 16:9 ``THUMB_W`` x ``THUMB_H``).
POSTER_WIDTH = 112

#: Miniatura 16:9 de la tarjeta horizontal.
THUMB_W = 160
THUMB_H = 90
THUMB_RADIUS = 8

#: Alto máximo de la tarjeta en cualquier estado (ver tests).
CARD_MAX_H = 130

#: Ancho máximo en embebido: solo lo necesario, alineada a la derecha
#: (ver PlayerWidget). En ventanas estrechas ocupa el ancho disponible.
CARD_MAX_W = 420


class NextEpisodeCard(QWidget):
    """Contenido, estados y señales de la tarjeta. Sin lógica de player."""

    play_requested = Signal()
    cancel_requested = Signal()
    dismissed = Signal()

    HIDDEN = "hidden"
    SUGGESTION = "suggestion"
    FINISHED = "finished"
    COUNTDOWN = "countdown"

    def __init__(self, parent: QWidget | None = None, top_level: bool = False):
        if top_level:
            from ui.player_overlay import OSD_WINDOW_FLAGS

            super().__init__(None, OSD_WINDOW_FLAGS)
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        else:
            super().__init__(parent)
        self._state = self.HIDDEN
        self._remaining = 0
        self._hover = False
        self._compact = False
        self._has_poster = False
        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        try:
            self._timer.timeout.connect(self._on_tick)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/next_episode_card.py:__init__ fallo ignorado: %r", exc)
        self._build_ui()
        try:
            self.thumb_frame.installEventFilter(self)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/next_episode_card.py:__init__ fallo ignorado: %r", exc)
        self.setVisible(False)

    # -- construcción -------------------------------------------------
    def _build_ui(self) -> None:
        self.setObjectName("nextEpisodeCard")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(
            "QWidget#nextEpisodeCard {"
            f" background-color: {SURFACE};"
            f" border: 1px solid {BORDER};"
            " border-radius: 12px; }"
        )
        # Sin ancho fijo: en embebido ocupa solo lo necesario (tope
        # CARD_MAX_W, alineada a la derecha por el padre); en fullscreen
        # la geometría la pone place_card(). Altura acotada.
        self.setSizePolicy(
            QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed
        )
        self.setMaximumWidth(CARD_MAX_W)
        self.setMaximumHeight(CARD_MAX_H)

        root = QHBoxLayout(self)
        root.setContentsMargins(10, 8, 10, 8)
        root.setSpacing(12)

        # Miniatura 16:9 con ▶ superpuesto (clic = reproducir).
        self.thumb_frame = QFrame()
        self.thumb_frame.setFixedSize(THUMB_W, THUMB_H)
        self.thumb_frame.setStyleSheet(
            "QFrame {"
            f" background-color: {SURFACE_ALT};"
            f" border: 1px solid {BORDER};"
            f" border-radius: {THUMB_RADIUS}px; }}"
        )
        thumb_grid = QGridLayout(self.thumb_frame)
        thumb_grid.setContentsMargins(0, 0, 0, 0)
        thumb_grid.setSpacing(0)
        self.poster_label = QLabel()
        self.poster_label.setFixedSize(THUMB_W, THUMB_H)
        self.poster_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.poster_label.setStyleSheet(
            f"color: {TEXT_MUTED}; font-size: 13px;"
            f" background: transparent; border: none;")
        thumb_grid.addWidget(self.poster_label, 0, 0)
        self.btn_play = QPushButton()
        self.btn_play.setToolTip("Reproducir el siguiente episodio")
        self.btn_play.setAccessibleName("Reproducir el siguiente episodio")
        self.btn_play.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_play.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_play.setFixedSize(44, 44)
        try:
            self.btn_play.setStyleSheet(player_play_button_qss(size_px=44))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/next_episode_card.py:_build_ui fallo ignorado: %r", exc)
        self._refresh_play_icon()
        try:
            self.btn_play.clicked.connect(self._on_play)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/next_episode_card.py:_build_ui fallo ignorado: %r", exc)
        # Misma celda: ▶ centrado sobre la miniatura.
        thumb_wrap = QWidget()
        thumb_wrap.setStyleSheet("background: transparent; border: none;")
        wrap_layout = QHBoxLayout(thumb_wrap)
        wrap_layout.setContentsMargins(0, 0, 0, 0)
        wrap_layout.addStretch(1)
        wrap_layout.addWidget(self.btn_play, 0, Qt.AlignmentFlag.AlignCenter)
        wrap_layout.addStretch(1)
        thumb_grid.addWidget(thumb_wrap, 0, 0)
        root.addWidget(self.thumb_frame, 0)

        # Columna de texto + cuenta atrás.
        text_col = QVBoxLayout()
        text_col.setSpacing(2)
        self.kicker = QLabel("Siguiente")
        self.kicker.setStyleSheet(
            f"color: {TEXT_MUTED}; font-size: 11px; font-weight: 700;"
        )
        text_col.addWidget(self.kicker)
        self.title_label = QLabel("—")
        self.title_label.setWordWrap(True)
        # Dos líneas como máximo (el exceso se recorta).
        self.title_label.setMaximumHeight(44)
        self.title_label.setStyleSheet(f"color: {TEXT}; font-size: 15px; font-weight: 700;")
        text_col.addWidget(self.title_label)
        self.episode_label = QLabel("")
        self.episode_label.setWordWrap(True)
        self.episode_label.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
        text_col.addWidget(self.episode_label)
        count_row = QHBoxLayout()
        count_row.setSpacing(8)
        # Play compacto: en ventanas <640 px la miniatura se oculta y este
        # es el único control visible para reproducir (36 px táctil).
        self.btn_play_compact = QPushButton()
        self.btn_play_compact.setToolTip("Reproducir el siguiente episodio")
        self.btn_play_compact.setAccessibleName("Reproducir el siguiente episodio")
        self.btn_play_compact.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_play_compact.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_play_compact.setFixedSize(36, 36)
        try:
            self.btn_play_compact.setStyleSheet(player_play_button_qss(size_px=36))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/next_episode_card.py:_build_ui fallo ignorado: %r", exc)
        self._refresh_compact_icon()
        try:
            self.btn_play_compact.clicked.connect(self._on_play)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/next_episode_card.py:_build_ui fallo ignorado: %r", exc)
        self.btn_play_compact.setVisible(False)
        count_row.addWidget(self.btn_play_compact, 0)
        self.countdown_label = QLabel("")
        self.countdown_label.setWordWrap(True)
        self.countdown_label.setStyleSheet(
            f"color: {ACCENT}; font-size: 13px; font-weight: 700;"
        )
        self.countdown_label.setVisible(False)
        count_row.addWidget(self.countdown_label, 1)
        self.btn_cancel = QPushButton("Cancelar")
        self.btn_cancel.setToolTip("Cancelar la reproducción automática")
        self.btn_cancel.setAccessibleName("Cancelar autoplay")
        self.btn_cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_cancel.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_cancel.setFixedHeight(26)
        self.btn_cancel.setStyleSheet(
            "QPushButton {"
            f" background-color: {SURFACE_HOVER}; color: {TEXT};"
            f" border: 1px solid {BORDER_LIGHT}; border-radius: 6px;"
            " padding: 2px 12px; font-size: 12px; font-weight: 600; }"
            "QPushButton:hover {"
            f" border-color: {ACCENT}; }}"
        )
        self.btn_cancel.setVisible(False)
        try:
            self.btn_cancel.clicked.connect(self._on_cancel)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/next_episode_card.py:_build_ui fallo ignorado: %r", exc)
        count_row.addWidget(self.btn_cancel, 0)
        text_col.addLayout(count_row)
        root.addLayout(text_col, 1)

        # X de cierre arriba a la derecha.
        self.btn_close = QPushButton("×")
        self.btn_close.setToolTip("Descartar")
        self.btn_close.setAccessibleName("Descartar tarjeta")
        self.btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_close.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_close.setFixedSize(28, 28)
        try:
            self.btn_close.setStyleSheet(player_icon_button_qss(size_px=28, radius_px=14))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/next_episode_card.py:_build_ui fallo ignorado: %r", exc)
        try:
            self.btn_close.clicked.connect(self._on_dismiss)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/next_episode_card.py:_build_ui fallo ignorado: %r", exc)
        close_col = QVBoxLayout()
        close_col.setSpacing(0)
        close_col.addWidget(self.btn_close, 0, Qt.AlignmentFlag.AlignTop)
        close_col.addStretch(1)
        root.addLayout(close_col)

    # -- contenido ----------------------------------------------------
    def set_next(
        self,
        show: str,
        season: Any,
        episode: Any,
        episode_title: str = "",
        poster: str | None = None,
    ) -> None:
        """Rellena la tarjeta. Sin póster válido: bloque con icono play."""
        try:
            label = ""
            try:
                s = int(season)
                e = int(episode)
                if s > 0 and e > 0:
                    label = f"Siguiente · S{s:02d}E{e:02d}"
            except (TypeError, ValueError):
                label = ""
            self.kicker.setText(label or "Siguiente")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/next_episode_card.py:<módulo> fallo ignorado: %r", exc)
        try:
            self.title_label.setText(str(episode_title or "—"))
            self.episode_label.setText(str(show or ""))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/next_episode_card.py:<módulo> fallo ignorado: %r", exc)
        try:
            pixmap = None
            if poster:
                path = Path(str(poster))
                if path.is_file():
                    pixmap = QPixmap(str(path))
            if pixmap is not None and not pixmap.isNull():
                self.poster_label.setPixmap(self._cover_thumb(pixmap))
                self._has_poster = True
            else:
                self._has_poster = False
                self.poster_label.setPixmap(QPixmap())
                self.poster_label.setText("")
            self.thumb_frame.setVisible(not bool(self._compact))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/next_episode_card.py:<módulo> fallo ignorado: %r", exc)
            try:
                self.thumb_frame.setVisible(not bool(self._compact))
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/next_episode_card.py:<módulo> fallo ignorado: %r", exc)

    @staticmethod
    def _cover_thumb(source: QPixmap) -> QPixmap:
        """Recorta ``source`` al formato 16:9 centrado, esquinas redondeadas."""
        try:
            scaled = source.scaled(
                THUMB_W, THUMB_H,
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
            x = max(0, (scaled.width() - THUMB_W) // 2)
            y = max(0, (scaled.height() - THUMB_H) // 2)
            cropped = scaled.copy(x, y, THUMB_W, THUMB_H)
            try:
                from PySide6.QtCore import QRectF
                from PySide6.QtGui import QPainter, QPainterPath

                rounded = QPixmap(THUMB_W, THUMB_H)
                rounded.fill(Qt.GlobalColor.transparent)
                painter = QPainter(rounded)
                try:
                    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                    clip = QPainterPath()
                    clip.addRoundedRect(
                        QRectF(0, 0, THUMB_W, THUMB_H),
                        THUMB_RADIUS, THUMB_RADIUS)
                    painter.setClipPath(clip)
                    painter.drawPixmap(0, 0, cropped)
                finally:
                    painter.end()
                return rounded
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/next_episode_card.py:_cover_thumb fallo ignorado: %r", exc)
                return cropped
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/next_episode_card.py:_cover_thumb fallo ignorado: %r", exc)
            return source

    # -- estados ------------------------------------------------------
    def state(self) -> str:
        return str(self._state)

    def set_compact(self, compact: bool) -> None:
        """Modo compacto (ventanas pequeñas): oculta la miniatura y muestra
        el play compacto. Nunca lanza."""
        try:
            self._compact = bool(compact)
            self.thumb_frame.setVisible(not bool(self._compact))
            self.btn_play_compact.setVisible(bool(self._compact))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/next_episode_card.py:set_compact fallo ignorado: %r", exc)

    def is_counting(self) -> bool:
        try:
            return bool(self._timer.isActive()) and self._state == self.COUNTDOWN
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/next_episode_card.py:is_counting fallo ignorado: %r", exc)
            return False

    def countdown_remaining(self) -> int:
        """Segundos restantes si hay cuenta atrás, 0 si no. Nunca lanza."""
        try:
            if self.is_counting():
                return max(0, int(self._remaining))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/next_episode_card.py:countdown_remaining fallo ignorado: %r", exc)
        return 0

    def show_suggestion(self) -> None:
        """Últimos 30 s: ▶ grande, sin cuenta atrás."""
        self._set_countdown_visible(False)
        self._state = self.SUGGESTION
        self.setVisible(True)

    def show_finished(self) -> None:
        """Al terminar, ▶ manual (sin cuenta)."""
        self._set_countdown_visible(False)
        try:
            self._timer.stop()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/next_episode_card.py:show_finished fallo ignorado: %r", exc)
        self._remaining = 0
        self._state = self.FINISHED
        self.setVisible(True)

    def start_countdown(self, seconds: int = COUNTDOWN_SECONDS) -> None:
        """Cuenta atrás visible; al llegar a 0 emite ``play_requested``."""
        try:
            total = max(1, int(seconds))
        except (TypeError, ValueError):
            total = COUNTDOWN_SECONDS
        self._remaining = total
        self._update_countdown_label()
        self._set_countdown_visible(True)
        self._state = self.COUNTDOWN
        self.setVisible(True)
        try:
            self._timer.stop()
            self._timer.start()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/next_episode_card.py:start_countdown fallo ignorado: %r", exc)

    def cancel_countdown(self) -> None:
        """Para la cuenta y vuelve a ▶ manual (la tarjeta sigue visible)."""
        try:
            self._timer.stop()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/next_episode_card.py:cancel_countdown fallo ignorado: %r", exc)
        self._remaining = 0
        if self._state == self.COUNTDOWN:
            self._state = self.FINISHED
        self._set_countdown_visible(False)

    def hide_card(self) -> None:
        """Oculta y para la cuenta. No emite ``dismissed``."""
        try:
            self._timer.stop()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/next_episode_card.py:hide_card fallo ignorado: %r", exc)
        self._remaining = 0
        self._state = self.HIDDEN
        self.setVisible(False)

    def is_interacting(self) -> bool:
        """True si el ratón está sobre la tarjeta o pulsa sus botones."""
        try:
            if not self.isVisible():
                return False
            if bool(self._hover):
                return True
            for button in (self.btn_play, self.btn_cancel, self.btn_close):
                try:
                    if button.isDown():
                        return True
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/next_episode_card.py:is_interacting fallo ignorado: %r", exc)
                    continue
                try:
                    if button.isVisible() and button.underMouse():
                        return True
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/next_episode_card.py:is_interacting fallo ignorado: %r", exc)
                    continue
            return False
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/next_episode_card.py:is_interacting fallo ignorado: %r", exc)
            return False

    # -- internos -----------------------------------------------------
    def _set_countdown_visible(self, visible: bool) -> None:
        try:
            self.countdown_label.setVisible(bool(visible))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/next_episode_card.py:_set_countdown_visible fallo ignorado: %r", exc)
        try:
            self.btn_cancel.setVisible(bool(visible))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/next_episode_card.py:_set_countdown_visible fallo ignorado: %r", exc)

    def _update_countdown_label(self) -> None:
        try:
            self.countdown_label.setText(f"Reproduciendo en {int(self._remaining)}…")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/next_episode_card.py:_update_countdown_label fallo ignorado: %r", exc)

    def _refresh_compact_icon(self) -> None:
        try:
            from ui.icons import set_button_icon

            if not set_button_icon(self.btn_play_compact, "play", size_px=20):
                self.btn_play_compact.setText("▶")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/next_episode_card.py:_refresh_compact_icon fallo ignorado: %r", exc)
            try:
                self.btn_play_compact.setText("▶")
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/next_episode_card.py:_refresh_compact_icon fallo ignorado: %r", exc)

    def _refresh_play_icon(self) -> None:
        try:
            from ui.icons import set_button_icon

            if not set_button_icon(self.btn_play, "play", size_px=28):
                self.btn_play.setText("▶")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/next_episode_card.py:_refresh_play_icon fallo ignorado: %r", exc)
            try:
                self.btn_play.setText("▶")
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/next_episode_card.py:_refresh_play_icon fallo ignorado: %r", exc)

    def _on_tick(self) -> None:
        try:
            if self._state != self.COUNTDOWN:
                return
            self._remaining = int(self._remaining) - 1
        except (TypeError, ValueError):
            self._remaining = 0
        if self._remaining <= 0:
            try:
                self._timer.stop()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/next_episode_card.py:_on_tick fallo ignorado: %r", exc)
            self._remaining = 0
            self._state = self.FINISHED
            self._set_countdown_visible(False)
            try:
                self.play_requested.emit()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/next_episode_card.py:_on_tick fallo ignorado: %r", exc)
            return
        self._update_countdown_label()

    def _on_play(self) -> None:
        try:
            self._timer.stop()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/next_episode_card.py:_on_play fallo ignorado: %r", exc)
        try:
            self.play_requested.emit()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/next_episode_card.py:_on_play fallo ignorado: %r", exc)

    def eventFilter(self, watched, event) -> bool:  # noqa: N802 (firma Qt)
        """Clic en la miniatura = reproducir. Nunca lanza."""
        try:
            from PySide6.QtCore import QEvent

            if (
                watched is getattr(self, "thumb_frame", None)
                and event.type() == QEvent.Type.MouseButtonPress
            ):
                self._on_play()
                return True
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/next_episode_card.py:eventFilter fallo ignorado: %r", exc)
        try:
            return super().eventFilter(watched, event)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/next_episode_card.py:eventFilter fallo ignorado: %r", exc)
            return False

    def _on_cancel(self) -> None:
        self.cancel_countdown()
        try:
            self.cancel_requested.emit()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/next_episode_card.py:_on_cancel fallo ignorado: %r", exc)

    def _on_dismiss(self) -> None:
        self.hide_card()
        try:
            self.dismissed.emit()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/next_episode_card.py:_on_dismiss fallo ignorado: %r", exc)

    def enterEvent(self, event) -> None:  # noqa: N802 (firma Qt)
        try:
            self._hover = True
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/next_episode_card.py:enterEvent fallo ignorado: %r", exc)
        try:
            super().enterEvent(event)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/next_episode_card.py:enterEvent fallo ignorado: %r", exc)

    def leaveEvent(self, event) -> None:  # noqa: N802 (firma Qt)
        try:
            self._hover = False
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/next_episode_card.py:leaveEvent fallo ignorado: %r", exc)
        try:
            super().leaveEvent(event)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/next_episode_card.py:leaveEvent fallo ignorado: %r", exc)
