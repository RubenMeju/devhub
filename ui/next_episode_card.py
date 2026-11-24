"""Tarjeta del siguiente capítulo + cuenta atrás (Fase 4).

UNA sola clase reutilizada en los dos contenedores:

- Embebido: panel lateral real (padre = layout del reproductor).
- Fullscreen: la misma clase como OSD top-level (``top_level=True``,
  mismas flags que ``ControlOverlay``).

Estados: oculta / sugerencia (últimos 30 s) / terminado con ▶ manual /
cuenta atrás. Señales: ``play_requested``, ``cancel_requested``,
``dismissed``. Un único ``QTimer`` de 1 s para la cuenta atrás.

Sin emojis, sin colores fuera de ``ui/theme.py``, multiplataforma.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ui.theme import (
    ACCENT,
    BORDER,
    SURFACE,
    TEXT,
    TEXT_MUTED,
    player_icon_button_qss,
    player_play_button_qss,
    player_solid_button_qss,
)

#: Segundos de la cuenta atrás de autoplay.
COUNTDOWN_SECONDS = 8

#: Ancho del póster en la tarjeta.
POSTER_WIDTH = 112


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
        except Exception:
            pass
        self._build_ui()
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
        self.setFixedWidth(300)

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(8)

        head = QHBoxLayout()
        head.setSpacing(8)
        self.kicker = QLabel("Siguiente")
        self.kicker.setStyleSheet(
            f"color: {TEXT_MUTED}; font-size: 11px; font-weight: 700;"
        )
        head.addWidget(self.kicker, 1)
        self.btn_close = QPushButton("×")
        self.btn_close.setToolTip("Descartar")
        self.btn_close.setAccessibleName("Descartar tarjeta")
        self.btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_close.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_close.setFixedSize(28, 28)
        try:
            self.btn_close.setStyleSheet(player_icon_button_qss(size_px=28, radius_px=14))
        except Exception:
            pass
        try:
            self.btn_close.clicked.connect(self._on_dismiss)
        except Exception:
            pass
        head.addWidget(self.btn_close, 0)
        root.addLayout(head)

        body = QHBoxLayout()
        body.setSpacing(10)
        self.poster_label = QLabel()
        self.poster_label.setFixedWidth(POSTER_WIDTH)
        self.poster_label.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.poster_label.setVisible(False)
        body.addWidget(self.poster_label, 0)

        text_col = QVBoxLayout()
        text_col.setSpacing(4)
        self.title_label = QLabel("—")
        self.title_label.setWordWrap(True)
        self.title_label.setStyleSheet(f"color: {TEXT}; font-size: 15px; font-weight: 700;")
        text_col.addWidget(self.title_label)
        self.episode_label = QLabel("")
        self.episode_label.setWordWrap(True)
        self.episode_label.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 13px;")
        text_col.addWidget(self.episode_label)
        text_col.addStretch(1)
        body.addLayout(text_col, 1)
        root.addLayout(body)

        action_row = QHBoxLayout()
        action_row.setSpacing(10)
        self.btn_play = QPushButton()
        self.btn_play.setToolTip("Reproducir el siguiente episodio")
        self.btn_play.setAccessibleName("Reproducir el siguiente episodio")
        self.btn_play.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_play.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_play.setFixedSize(64, 64)
        try:
            self.btn_play.setStyleSheet(player_play_button_qss(size_px=64))
        except Exception:
            pass
        self._refresh_play_icon()
        try:
            self.btn_play.clicked.connect(self._on_play)
        except Exception:
            pass
        action_row.addWidget(self.btn_play, 0)

        count_col = QVBoxLayout()
        count_col.setSpacing(4)
        self.countdown_label = QLabel("")
        self.countdown_label.setWordWrap(True)
        self.countdown_label.setStyleSheet(
            f"color: {ACCENT}; font-size: 13px; font-weight: 700;"
        )
        self.countdown_label.setVisible(False)
        count_col.addWidget(self.countdown_label)
        self.btn_cancel = QPushButton("Cancelar")
        self.btn_cancel.setToolTip("Cancelar la reproducción automática")
        self.btn_cancel.setAccessibleName("Cancelar autoplay")
        self.btn_cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_cancel.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        try:
            self.btn_cancel.setStyleSheet(player_solid_button_qss())
        except Exception:
            pass
        self.btn_cancel.setVisible(False)
        try:
            self.btn_cancel.clicked.connect(self._on_cancel)
        except Exception:
            pass
        count_col.addWidget(self.btn_cancel)
        count_col.addStretch(1)
        action_row.addLayout(count_col, 1)
        root.addLayout(action_row)

    # -- contenido ----------------------------------------------------
    def set_next(
        self,
        show: str,
        season: Any,
        episode: Any,
        episode_title: str = "",
        poster: str | None = None,
    ) -> None:
        """Rellena la tarjeta. Sin póster válido: layout sin imagen."""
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
        except Exception:
            pass
        try:
            self.title_label.setText(str(show or "—"))
            self.episode_label.setText(str(episode_title or ""))
        except Exception:
            pass
        try:
            pixmap = None
            if poster:
                path = Path(str(poster))
                if path.is_file():
                    pixmap = QPixmap(str(path))
            if pixmap is not None and not pixmap.isNull():
                scaled = pixmap.scaledToWidth(
                    POSTER_WIDTH, Qt.TransformationMode.SmoothTransformation
                )
                self.poster_label.setPixmap(scaled)
                self._has_poster = True
                self.poster_label.setVisible(not bool(self._compact))
            else:
                self._has_poster = False
                self.poster_label.setVisible(False)
        except Exception:
            try:
                self.poster_label.setVisible(False)
            except Exception:
                pass

    # -- estados ------------------------------------------------------
    def state(self) -> str:
        return str(self._state)

    def set_compact(self, compact: bool) -> None:
        """Modo compacto (ventanas pequeñas): oculta el póster. Nunca lanza."""
        try:
            self._compact = bool(compact)
            if self._compact:
                self.poster_label.setVisible(False)
            elif bool(getattr(self, "_has_poster", False)):
                self.poster_label.setVisible(True)
        except Exception:
            pass

    def is_counting(self) -> bool:
        try:
            return bool(self._timer.isActive()) and self._state == self.COUNTDOWN
        except Exception:
            return False

    def countdown_remaining(self) -> int:
        """Segundos restantes si hay cuenta atrás, 0 si no. Nunca lanza."""
        try:
            if self.is_counting():
                return max(0, int(self._remaining))
        except Exception:
            pass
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
        except Exception:
            pass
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
        except Exception:
            pass

    def cancel_countdown(self) -> None:
        """Para la cuenta y vuelve a ▶ manual (la tarjeta sigue visible)."""
        try:
            self._timer.stop()
        except Exception:
            pass
        self._remaining = 0
        if self._state == self.COUNTDOWN:
            self._state = self.FINISHED
        self._set_countdown_visible(False)

    def hide_card(self) -> None:
        """Oculta y para la cuenta. No emite ``dismissed``."""
        try:
            self._timer.stop()
        except Exception:
            pass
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
                except Exception:
                    continue
                try:
                    if button.isVisible() and button.underMouse():
                        return True
                except Exception:
                    continue
            return False
        except Exception:
            return False

    # -- internos -----------------------------------------------------
    def _set_countdown_visible(self, visible: bool) -> None:
        try:
            self.countdown_label.setVisible(bool(visible))
        except Exception:
            pass
        try:
            self.btn_cancel.setVisible(bool(visible))
        except Exception:
            pass

    def _update_countdown_label(self) -> None:
        try:
            self.countdown_label.setText(f"Reproduciendo en {int(self._remaining)}…")
        except Exception:
            pass

    def _refresh_play_icon(self) -> None:
        try:
            from ui.icons import set_button_icon

            if not set_button_icon(self.btn_play, "play", size_px=28):
                self.btn_play.setText("▶")
        except Exception:
            try:
                self.btn_play.setText("▶")
            except Exception:
                pass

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
            except Exception:
                pass
            self._remaining = 0
            self._state = self.FINISHED
            self._set_countdown_visible(False)
            try:
                self.play_requested.emit()
            except Exception:
                pass
            return
        self._update_countdown_label()

    def _on_play(self) -> None:
        try:
            self._timer.stop()
        except Exception:
            pass
        try:
            self.play_requested.emit()
        except Exception:
            pass

    def _on_cancel(self) -> None:
        self.cancel_countdown()
        try:
            self.cancel_requested.emit()
        except Exception:
            pass

    def _on_dismiss(self) -> None:
        self.hide_card()
        try:
            self.dismissed.emit()
        except Exception:
            pass

    def enterEvent(self, event) -> None:  # noqa: N802 (firma Qt)
        try:
            self._hover = True
        except Exception:
            pass
        try:
            super().enterEvent(event)
        except Exception:
            pass

    def leaveEvent(self, event) -> None:  # noqa: N802 (firma Qt)
        try:
            self._hover = False
        except Exception:
            pass
        try:
            super().leaveEvent(event)
        except Exception:
            pass
