"""Horizontal history cards for the "Últimos vistos" section (Fase 8).

Replaces the previous flat :class:`QTableWidget` with compact audiovisual
cards (poster ~84x126, total height ~132-140px):

- Left: poster from the existing on-disk caches, or a generated
  placeholder when no image is available.
- Center: highlighted title, kind chip (movie/series), watch-state chip,
  season/episode info for series, and a progress bar only when real
  ``progress_ms``/``duration_ms`` data exists.
- Right: record date plus the ``Reproducir`` action and, for series with
  an identified next episode, a highlighted ``Siguiente episodio`` button.

No network access happens here: posters arrive as already-resolved local
paths inside each display dict. Pixmaps are cached per path so repeated
titles/series load their image only once.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ui.theme import (
    ACCENT,
    ACCENT_HOVER,
    BG,
    BORDER,
    SUCCESS,
    SURFACE,
    SURFACE_ALT,
    TEXT,
    TEXT_MUTED,
    WARNING,
    placeholder_font,
    placeholder_gradient,
)

POSTER_WIDTH = 84
POSTER_HEIGHT = 126
CARD_MIN_HEIGHT = 132

PLACEHOLDER = "—"

_PIXMAP_CACHE: dict[str, QPixmap] = {}


def format_history_date(value: str | None) -> str:
    """Format an ISO ``watched_at`` stamp as ``dd/mm/YYYY HH:MM``."""
    if not value:
        return PLACEHOLDER
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return dt.strftime("%d/%m/%Y %H:%M")
    except Exception:
        return PLACEHOLDER


def _poster_pixmap(poster_path: str | None) -> QPixmap | None:
    """Return a cached, scaled pixmap for a local poster path.

    ``None`` when the path is missing, unreadable or corrupt — the card
    then shows the generated placeholder.
    """
    if not poster_path:
        return None
    cached = _PIXMAP_CACHE.get(poster_path)
    if cached is not None:
        return cached
    try:
        pixmap = QPixmap(poster_path)
    except Exception:
        return None
    if pixmap.isNull():
        return None
    scaled = pixmap.scaled(
        POSTER_WIDTH,
        POSTER_HEIGHT,
        Qt.AspectRatioMode.KeepAspectRatioByExpanding,
        Qt.TransformationMode.SmoothTransformation,
    )
    _PIXMAP_CACHE[poster_path] = scaled
    return scaled


def _placeholder_pixmap(title: str, kind: str) -> QPixmap:
    """Attractive fallback when no poster image is available."""
    pixmap = QPixmap(POSTER_WIDTH, POSTER_HEIGHT)
    pixmap.fill(QColor(SURFACE_ALT))

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    # Un solo fillRect con degradado cacheado: cientos de drawLine por
    # tarjeta abortan el wheel PySide6 cp310 (none_dealloc).
    painter.fillRect(
        QRectF(0, 0, POSTER_WIDTH, POSTER_HEIGHT),
        placeholder_gradient(POSTER_HEIGHT, 46),
    )

    painter.setFont(placeholder_font(8, True))
    painter.setPen(QColor(TEXT))
    painter.drawText(
        pixmap.rect().adjusted(6, 6, -6, -30),
        Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
        title or "Sin título",
    )
    painter.setFont(placeholder_font(20))
    painter.drawText(
        pixmap.rect().adjusted(0, 0, 0, -8),
        Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignHCenter,
        "🎬" if kind == "movie" else ("🎵" if kind == "music" else "📺"),
    )
    painter.end()
    return pixmap


def _pill(text: str, background: str, foreground: str) -> QLabel:
    label = QLabel(text)
    label.setStyleSheet(
        f"background-color: {background}; color: {foreground};"
        " border-radius: 8px; padding: 2px 8px; font-size: 11px; font-weight: 600;"
    )
    return label


_STATE_COLORS: dict[str, tuple[str, str]] = {
    "vista": (SUCCESS, "#08111c"),
    "en_progreso": (ACCENT, "#08111c"),
    "abierta": (WARNING, "#08111c"),
    "al_dia": (SUCCESS, "#08111c"),
    "en_curso": (ACCENT, "#08111c"),
}


def _state_pill(label: str, state: str) -> QLabel:
    background, foreground = _STATE_COLORS.get(state, (SURFACE_ALT, TEXT_MUTED))
    return _pill(label, background, foreground)


def action_text_for(display: dict[str, Any]) -> str:
    """Texto de acción según el estado real de progreso (fuente única).

    Reutiliza ``core.history_progress.movie_progress``: solo el estado
    ``en_progreso`` (progreso guardado y no completado, <95 %) muestra
    «Continuar viendo». El resto (pendiente, abierta, vista >=95 %,
    neutral) conserva «Reproducir», incluido el contenido completado.
    """
    progress = display.get("progress") if isinstance(display, dict) else None
    state = progress.get("state") if isinstance(progress, dict) else None
    if state is None:
        try:
            from core.history_progress import movie_progress

            item = display.get("item") if isinstance(display, dict) else None
            if not isinstance(item, dict):
                item = {}
            state = movie_progress(
                item.get("progress_ms"),
                item.get("duration_ms"),
                item.get("watched_at"),
            ).get("state")
        except Exception:
            state = None
    return "▶ Continuar viendo" if state == "en_progreso" else "▶ Reproducir"


class HistoryCard(QFrame):
    """A single compact horizontal history entry.

    ``display`` keys: ``item`` (original record), ``title``, ``kind``,
    ``year``, ``date_text``, ``poster``, ``progress`` (``{state, label,
    percent}``), ``series`` (optional, ``{line, episode_title, next_text,
    tracking}``), ``next_item`` (optional next-episode dict).
    """

    play_requested = Signal(dict)
    next_requested = Signal(dict)
    # Fase 3: gestión explícita del progreso (Ocio confirma y persiste).
    restart_requested = Signal(dict)
    mark_seen_requested = Signal(dict)

    def __init__(self, display: dict[str, Any], parent: QWidget | None = None):
        super().__init__(parent)
        self._display = display
        self.setMinimumHeight(CARD_MIN_HEIGHT)
        self.setObjectName("historyCard")
        self.setStyleSheet(f"""
            QFrame#historyCard {{
                background-color: {SURFACE};
                border: 1px solid {BORDER};
                border-radius: 10px;
            }}
            QFrame#historyCard:hover {{
                border-color: {ACCENT};
            }}
        """)
        self._build_ui()

    def _build_ui(self) -> None:
        display = self._display
        item = display.get("item") or {}
        kind = str(display.get("kind") or item.get("kind") or "movie")
        title = str(display.get("title") or "Sin título")

        outer = QHBoxLayout(self)
        outer.setContentsMargins(10, 8, 10, 8)
        outer.setSpacing(12)

        # Poster ------------------------------------------------------
        poster_label = QLabel()
        poster_label.setFixedSize(POSTER_WIDTH, POSTER_HEIGHT)
        poster_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        poster_label.setStyleSheet(f"background-color: {SURFACE_ALT}; border-radius: 8px;")
        pixmap = _poster_pixmap(display.get("poster"))
        if pixmap is None:
            pixmap = _placeholder_pixmap(title, kind)
        poster_label.setPixmap(pixmap)
        poster_label.setScaledContents(False)
        outer.addWidget(poster_label, 0)

        # Center ------------------------------------------------------
        center = QVBoxLayout()
        center.setContentsMargins(0, 0, 0, 0)
        center.setSpacing(4)

        title_label = QLabel(title)
        title_label.setWordWrap(True)
        title_label.setStyleSheet(f"color: {TEXT}; font-size: 14px; font-weight: 700;")
        title_label.setToolTip(title)
        center.addWidget(title_label)

        chips = QHBoxLayout()
        chips.setContentsMargins(0, 0, 0, 0)
        chips.setSpacing(6)
        kind_text = (
            "🎬 Película" if kind == "movie" else ("🎵 Música" if kind == "music" else "📺 Serie")
        )
        chips.addWidget(_pill(kind_text, SURFACE_ALT, TEXT))
        progress = display.get("progress") or {}
        if progress.get("label"):
            chips.addWidget(_state_pill(str(progress["label"]), str(progress.get("state", ""))))
        series = display.get("series") if kind == "series" else None
        if series and series.get("tracking"):
            tracking = series["tracking"]
            chips.addWidget(_state_pill(str(tracking.get("label", "")), str(tracking.get("state", ""))))
        chips.addStretch(1)
        center.addLayout(chips)

        info_text = self._info_text(display, kind)
        if info_text:
            info_label = QLabel(info_text)
            info_label.setWordWrap(True)
            info_label.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
            center.addWidget(info_label)

        if series and series.get("next_text"):
            next_label = QLabel(str(series["next_text"]))
            next_label.setWordWrap(True)
            next_label.setStyleSheet(f"color: {ACCENT}; font-size: 12px; font-weight: 600;")
            center.addWidget(next_label)

        percent = progress.get("percent")
        if isinstance(percent, (int, float)) and percent is not None:
            bar_row = QHBoxLayout()
            bar_row.setContentsMargins(0, 0, 0, 0)
            bar_row.setSpacing(8)
            bar = QProgressBar()
            bar.setMinimum(0)
            bar.setMaximum(100)
            bar.setValue(max(0, min(100, int(percent))))
            bar.setTextVisible(False)
            bar.setFixedHeight(6)
            bar.setMaximumWidth(220)
            bar.setStyleSheet(f"""
                QProgressBar {{
                    background-color: {SURFACE_ALT};
                    border: none;
                    border-radius: 3px;
                }}
                QProgressBar::chunk {{
                    background-color: {ACCENT};
                    border-radius: 3px;
                }}
            """)
            bar_row.addWidget(bar, 0)
            pct_label = QLabel(f"{max(0, min(100, int(percent)))}%")
            pct_label.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 11px;")
            bar_row.addWidget(pct_label, 0)
            bar_row.addStretch(1)
            center.addLayout(bar_row)

        center.addStretch(1)
        outer.addLayout(center, 1)

        # Right: date + actions ---------------------------------------
        right = QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(8)

        date_label = QLabel(str(display.get("date_text") or PLACEHOLDER))
        date_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        date_label.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 11px;")
        right.addWidget(date_label)
        right.addStretch(1)

        btn_play = QPushButton(action_text_for(display))
        btn_play.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_play.setStyleSheet(f"""
            QPushButton {{
                background-color: {ACCENT};
                color: #08111c;
                border: none;
                border-radius: 6px;
                padding: 7px 12px;
                font-weight: 700;
                font-size: 12px;
            }}
            QPushButton:hover {{
                background-color: {ACCENT_HOVER};
            }}
        """)
        btn_play.clicked.connect(lambda _checked=False, it=item: self.play_requested.emit(dict(it)))
        right.addWidget(btn_play)

        # Fase 3: gestión explícita del progreso. «Reiniciar» borra el
        # registro (con confirmación en Ocio); «Visto» solo aparece
        # cuando el estado real no es ya «vista».
        manage_row = QHBoxLayout()
        manage_row.setContentsMargins(0, 0, 0, 0)
        manage_row.setSpacing(6)
        ghost_style = f"""
            QPushButton {{
                background-color: transparent;
                color: {TEXT_MUTED};
                border: 1px solid {BORDER};
                border-radius: 6px;
                padding: 6px 10px;
                font-size: 11px;
            }}
            QPushButton:hover {{
                color: {TEXT};
                border-color: {ACCENT};
                background-color: {SURFACE_ALT};
            }}
        """
        btn_restart = QPushButton("↺ Reiniciar")
        btn_restart.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_restart.setToolTip(
            "Borra el progreso guardado (confirmación). "
            "La próxima vez empezará desde el principio."
        )
        btn_restart.setStyleSheet(ghost_style)
        btn_restart.clicked.connect(
            lambda _checked=False, it=item: self.restart_requested.emit(dict(it))
        )
        manage_row.addWidget(btn_restart, 1)
        try:
            _state = str((display.get("progress") or {}).get("state") or "")
        except Exception:
            _state = ""
        if _state != "vista":
            btn_seen = QPushButton("✓ Visto")
            btn_seen.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_seen.setToolTip(
                "Marca como visto usando la duración conocida. "
                "Sin duración conocida no se aplica."
            )
            btn_seen.setStyleSheet(ghost_style)
            btn_seen.clicked.connect(
                lambda _checked=False, it=item: self.mark_seen_requested.emit(
                    dict(it)
                )
            )
            manage_row.addWidget(btn_seen, 1)
        manage_wrap = QWidget()
        manage_wrap.setLayout(manage_row)
        right.addWidget(manage_wrap)

        next_item = display.get("next_item")
        if next_item is not None:
            btn_next = QPushButton("▶ Siguiente episodio")
            btn_next.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_next.setToolTip(str((display.get("series") or {}).get("next_text") or "Abrir el siguiente episodio"))
            btn_next.setStyleSheet(f"""
                QPushButton {{
                    background-color: transparent;
                    color: {ACCENT};
                    border: 1px solid {ACCENT};
                    border-radius: 6px;
                    padding: 7px 12px;
                    font-weight: 700;
                    font-size: 12px;
                }}
                QPushButton:hover {{
                    background-color: {ACCENT};
                    color: #08111c;
                }}
            """)
            btn_next.clicked.connect(lambda _checked=False, it=next_item: self.next_requested.emit(dict(it)))
            right.addWidget(btn_next)

        outer.addLayout(right, 0)

    @staticmethod
    def _info_text(display: dict[str, Any], kind: str) -> str:
        if kind == "series":
            series = display.get("series") or {}
            if series.get("line"):
                line = str(series["line"])
                ep_title = str(series.get("episode_title") or "").strip()
                if ep_title:
                    return f"{line} · {ep_title}"
                return line
            # No episode info: the tracking chip already shows the neutral
            # state, so no redundant info line is needed.
            return ""
        parts: list[str] = []
        year = display.get("year")
        if year:
            parts.append(str(year))
        return " · ".join(parts)


class HistoryListWidget(QScrollArea):
    """Scrollable vertical list of :class:`HistoryCard` items."""

    play_requested = Signal(dict)
    next_requested = Signal(dict)
    # Fase 3: re-emisión de las acciones de gestión del progreso.
    restart_requested = Signal(dict)
    mark_seen_requested = Signal(dict)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._cards: list[HistoryCard] = []
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        self.container = QWidget()
        self.container.setStyleSheet(f"background-color: {BG};")
        self.layout = QVBoxLayout(self.container)
        self.layout.setContentsMargins(0, 0, 0, 0)
        self.layout.setSpacing(8)
        self.layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.setWidget(self.container)

    def set_items(self, displays: list[dict[str, Any]]) -> None:
        self._clear()
        if not displays:
            empty = QLabel("Sin visionados todavía")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 14px; padding: 40px;")
            self._cards.append(empty)  # type: ignore[arg-type]
            self.layout.addWidget(empty)
            return
        for display in displays:
            card = HistoryCard(display, parent=self.container)
            card.play_requested.connect(self.play_requested.emit)
            card.next_requested.connect(self.next_requested.emit)
            card.restart_requested.connect(self.restart_requested.emit)
            card.mark_seen_requested.connect(self.mark_seen_requested.emit)
            self._cards.append(card)
            self.layout.addWidget(card)
        self.layout.addStretch(1)

    def _clear(self) -> None:
        for widget in self._cards:
            self.layout.removeWidget(widget)
            widget.deleteLater()
        self._cards.clear()
        while self.layout.count():
            child = self.layout.takeAt(0)
            if child is not None and child.widget() is not None:
                child.widget().deleteLater()
