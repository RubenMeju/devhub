"""Tarjetas y lista del Historial de Ocio (rediseño).

- :class:`HistoryCard`: tarjeta horizontal por *entrada* (película,
  pista o serie agrupada). ``display`` puede ser una entrada de
  ``core.history_progress.build_history_entries`` o un display suelto
  legado de ``OcioTab._history_display`` (se envuelve como entrada de
  un solo episodio). Póster asíncrono vía ``ImagePipelineService``
  cuando hay servicio (mismo patrón bind/generación que
  ``MediaCard``); sin servicio, caché síncrona acotada.
- Acciones: botón primario único (Continuar / Siguiente / Ver de
  nuevo / Reproducir) + menú «⋯» (Marcar como visto, Reiniciar,
  Quitar del historial) con emisión de señales hacia ``OcioTab``,
  que confirma/deshace. Series: expansor con subfilas por episodio.
- :class:`HistoryListWidget`: lista vertical desplazable de tarjetas
  (página actual; la paginación vive en ``ui.history_view``).

Sin acceso a red: los pósters llegan como rutas locales ya resueltas.
Los placeholders usan un solo ``fillRect`` con degradado cacheado
(cientos de ``drawLine`` abortan el wheel PySide6 cp310).
"""

from __future__ import annotations

import html
import logging

from collections import OrderedDict
from datetime import datetime
from functools import partial
from typing import Any

from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from core.history_progress import (
    format_duration_ms,
    format_relative_date,
    remaining_text,
)
from ui.theme import (
    ACCENT,
    ACCENT_HOVER,
    BG,
    BORDER,
    SURFACE,
    SURFACE_ALT,
    SUCCESS,
    TEXT,
    TEXT_MUTED,
    WARNING,
    placeholder_font,
    placeholder_gradient,
)

logger = logging.getLogger(__name__)
POSTER_WIDTH = 84
POSTER_HEIGHT = 126
CARD_MIN_HEIGHT = 132

PLACEHOLDER = "—"

_PIXMAP_CACHE: OrderedDict[str, QPixmap] = OrderedDict()
_PIXMAP_CACHE_MAX = 256


def format_history_date(value: str | None) -> str:
    """Format an ISO ``watched_at`` stamp as ``dd/mm/YYYY HH:MM``."""
    if not value:
        return PLACEHOLDER
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return dt.strftime("%d/%m/%Y %H:%M")
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("ui/history_card.py:format_history_date fallo ignorado: %r", exc)
        return PLACEHOLDER


def _poster_pixmap(poster_path: str | None) -> QPixmap | None:
    """Pixmap cacheado y acotado (LRU simple) o ``None`` si no hay imagen."""
    if not poster_path:
        return None
    cached = _PIXMAP_CACHE.get(poster_path)
    if cached is not None:
        _PIXMAP_CACHE.move_to_end(poster_path)
        return cached
    try:
        pixmap = QPixmap(poster_path)
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("ui/history_card.py:_poster_pixmap fallo ignorado: %r", exc)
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
    while len(_PIXMAP_CACHE) > _PIXMAP_CACHE_MAX:
        _PIXMAP_CACHE.popitem(last=False)
    return scaled


def _placeholder_pixmap(title: str, kind: str) -> QPixmap:
    """Attractive fallback when no poster image is available."""
    pixmap = QPixmap(POSTER_WIDTH, POSTER_HEIGHT)
    pixmap.fill(QColor(SURFACE_ALT))

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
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
    label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
    return label


_STATE_COLORS: dict[str, tuple[str, str]] = {
    "vista": (SUCCESS, "#08111c"),
    "en_progreso": (ACCENT, "#08111c"),
    "en_curso": (ACCENT, "#08111c"),
    "al_día": (SUCCESS, "#08111c"),
    "al_dia": (SUCCESS, "#08111c"),
    "abierta": (WARNING, "#08111c"),
}

# Estados que merecen pill visible; el resto (pendiente/neutral/
# desconocido) se omite a propósito: no aporta información accionable.
_PILL_STATES = {"vista", "al_dia", "en_progreso", "en_curso", "abierta"}


def _as_entry(display: dict[str, Any]) -> dict[str, Any]:
    """Normaliza un display suelto a formato entrada (1 episodio)."""
    if isinstance(display, dict) and "entry_id" in display and "episodes" in display:
        return display
    try:
        from core.history_progress import build_history_entries

        built = build_history_entries([display])
        if built:
            return built[0]
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("ui/history_card.py:_as_entry fallo ignorado: %r", exc)
    item = display.get("item") or {} if isinstance(display, dict) else {}
    return {
        "entry_id": str(item.get("path") or ""),
        "kind": str(display.get("kind") or item.get("kind") or "movie"),
        "title": str(display.get("title") or "Sin título"),
        "year": display.get("year") or item.get("year"),
        "poster": display.get("poster"),
        "date_text": display.get("date_text") or "",
        "watched_at": item.get("watched_at") or display.get("watched_at"),
        "progress": display.get("progress") or {},
        "state_key": str((display.get("progress") or {}).get("state") or ""),
        "state_label": str((display.get("progress") or {}).get("label") or ""),
        "series": display.get("series"),
        "next_item": display.get("next_item"),
        "item": item,
        "display": display,
        "episodes": [display],
        "episode_count": 1,
        "primary_action": "play",
        "primary_text": "",
        "primary_item": item,
        "file_exists": display.get("file_exists", True),
    }


def action_text_for(display: dict[str, Any]) -> str:
    """Texto de acción según el estado real de progreso (fuente única).

    Las entradas del rediseño traen ``primary_text`` ya calculado por el
    modelo puro; los displays legados reutilizan
    ``core.history_progress.movie_progress``: solo «Continuar viendo»
    con progreso guardado no completado (<95 %).
    """
    if isinstance(display, dict) and display.get("primary_text"):
        return str(display["primary_text"])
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
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/history_card.py:action_text_for fallo ignorado: %r", exc)
            state = None
    return "▶ Continuar viendo" if state == "en_progreso" else "▶ Reproducir"


def _primary_button_qss() -> str:
    return f"""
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
        QPushButton:disabled {{
            background-color: {SURFACE_ALT};
            color: {TEXT_MUTED};
        }}
    """


def _ghost_qss() -> str:
    return f"""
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
            QPushButton:disabled {{
                color: {TEXT_MUTED};
                border-color: {BORDER};
            }}
        """


class HistoryCard(QFrame):
    """Tarjeta de entrada del Historial (película, pista o serie).

    ``display`` es una entrada de ``build_history_entries`` o un
    display legado. Señales: ``play_requested`` (ítem del botón
    primario, salvo «Siguiente» que emite ``next_requested``),
    ``restart_requested`` y ``mark_seen_requested`` con el registro,
    y ``delete_requested`` con la lista de registros a quitar.
    """

    play_requested = Signal(dict)
    next_requested = Signal(dict)
    restart_requested = Signal(dict)
    mark_seen_requested = Signal(dict)
    delete_requested = Signal(list)
    expanded_toggled = Signal(str, bool)

    def __init__(
        self,
        display: dict[str, Any],
        parent: QWidget | None = None,
        image_service: Any | None = None,
    ):
        super().__init__(parent)
        self._entry = _as_entry(display)
        self._display = self._entry.get("display") or display
        self._image_service = image_service
        self._image_token: str | None = None
        self._image_box: dict[str, Any] | None = None
        self._poster_generation = 0
        self._expanded = False
        self.setMinimumHeight(CARD_MIN_HEIGHT)
        self.setObjectName("historyCard")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setStyleSheet(f"""
            QFrame#historyCard {{
                background-color: {SURFACE};
                border: 1px solid {BORDER};
                border-radius: 10px;
            }}
            QFrame#historyCard:hover {{
                border-color: {ACCENT};
            }}
            QFrame#historyCard:focus {{
                border: 2px solid {ACCENT};
            }}
        """)
        self._build_ui()
        self._bind_poster()

    # -- imagen -------------------------------------------------------
    def set_image_service(self, service: Any | None) -> None:
        self._image_service = service
        self._bind_poster()

    def unbind(self) -> None:
        """Cancela la carga de póster vigente (reciclado/limpieza)."""
        self._poster_generation += 1
        self._cancel_image_request()
        self._image_box = None
        self._image_token = None

    def _cancel_image_request(self) -> None:
        service = self._image_service
        token = self._image_token
        self._image_token = None
        if service is not None and token:
            try:
                service.cancel(token)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/history_card.py:_cancel_image_request fallo ignorado: %r", exc)

    def _bind_poster(self) -> None:
        label = getattr(self, "_poster_label", None)
        if label is None:
            return
        entry = self._entry
        poster_path = entry.get("poster")
        title = str(entry.get("title") or "Sin título")
        kind = str(entry.get("kind") or "movie")
        self._cancel_image_request()
        self._poster_generation += 1
        generation = self._poster_generation
        item_id = str(entry.get("entry_id") or "")
        if self._image_service is None or not poster_path:
            self._image_box = None
            pixmap = _poster_pixmap(str(poster_path)) if poster_path else None
            label.setPixmap(pixmap or _placeholder_pixmap(title, kind))
            return
        # Placeholder inmediato mientras llega la imagen real.
        label.setPixmap(_placeholder_pixmap(title, kind))
        box: dict[str, Any] = {"token": None}
        self._image_box = box
        try:
            dpr = float(self.devicePixelRatioF())
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/history_card.py:_bind_poster fallo ignorado: %r", exc)
            dpr = 1.0
        try:
            token = self._image_service.request(
                str(poster_path),
                POSTER_WIDTH,
                POSTER_HEIGHT,
                dpr=dpr,
                item_id=item_id,
                generation=generation,
                receiver=self,
                callback=partial(self._on_pipeline_image, box, item_id, generation),
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/history_card.py:_bind_poster fallo ignorado: %r", exc)
            token = None
        box["token"] = token
        self._image_token = token
        if token is None:
            self._image_box = None
            pixmap = _poster_pixmap(str(poster_path))
            if pixmap is not None:
                label.setPixmap(pixmap)

    def _on_pipeline_image(self, box: dict[str, Any] | None, item_id: Any,
                           generation: int, pixmap: Any, _key: Any) -> None:
        try:
            if box is not self._image_box or not isinstance(box, dict):
                return
            if box.get("token") != self._image_token:
                return
            if generation != self._poster_generation:
                return
            if pixmap is None or pixmap.isNull():
                return
            label = getattr(self, "_poster_label", None)
            if label is not None:
                label.setPixmap(pixmap)
        except RuntimeError:
            pass

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt API
        self.unbind()
        super().closeEvent(event)

    # -- construcción -------------------------------------------------
    def _build_ui(self) -> None:
        entry = self._entry
        item = entry.get("item") or {}
        kind = str(entry.get("kind") or item.get("kind") or "movie")
        title = str(entry.get("title") or "Sin título")
        episodes = entry.get("episodes") or []
        is_group = len(episodes) > 1

        try:
            self.setAccessibleName(
                f"{title}, {entry.get('state_label') or kind}"
            )
            self.setToolTip(f"{html.escape(str(title))}\nDoble clic para reproducir")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/history_card.py:_build_ui fallo ignorado: %r", exc)

        outer = QHBoxLayout(self)
        outer.setContentsMargins(10, 8, 10, 8)
        outer.setSpacing(12)

        # Póster ------------------------------------------------------
        poster_wrap = QWidget()
        poster_wrap.setFixedSize(POSTER_WIDTH, POSTER_HEIGHT)
        poster_wrap.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
        )
        poster_layout = QVBoxLayout(poster_wrap)
        poster_layout.setContentsMargins(0, 0, 0, 0)
        poster_layout.setSpacing(0)
        self._poster_label = QLabel()
        self._poster_label.setFixedSize(POSTER_WIDTH, POSTER_HEIGHT)
        self._poster_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._poster_label.setStyleSheet(
            f"background-color: {SURFACE_ALT}; border-radius: 8px;"
        )
        self._poster_label.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
        )
        poster_layout.addWidget(self._poster_label)
        outer.addWidget(poster_wrap, 0)

        # Centro ------------------------------------------------------
        center = QVBoxLayout()
        center.setContentsMargins(0, 0, 0, 0)
        center.setSpacing(4)

        title_label = QLabel(title)
        # Título de medio (TMDB/historial): texto plano, nunca rich-text.
        title_label.setTextFormat(Qt.TextFormat.PlainText)
        title_label.setWordWrap(True)
        title_label.setMaximumHeight(
            int(title_label.fontMetrics().lineSpacing() * 2.3)
        )
        title_label.setStyleSheet(
            f"color: {TEXT}; font-size: 14px; font-weight: 700;"
        )
        title_label.setToolTip(html.escape(str(title)))
        title_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        center.addWidget(title_label)

        progress = entry.get("progress") or {}
        state_key = str(entry.get("state_key") or progress.get("state") or "")
        meta_row = QHBoxLayout()
        meta_row.setContentsMargins(0, 0, 0, 0)
        meta_row.setSpacing(6)
        kind_text = (
            "Película" if kind == "movie" else ("Música" if kind == "music" else "Serie")
        )
        kind_label = QLabel(kind_text)
        kind_label.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 11px;")
        kind_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        meta_row.addWidget(kind_label)
        state_label_text = str(entry.get("state_label") or progress.get("label") or "")
        if state_key in _PILL_STATES and state_label_text:
            background, foreground = _STATE_COLORS.get(
                state_key, (SURFACE_ALT, TEXT_MUTED)
            )
            meta_row.addWidget(_pill(state_label_text, background, foreground))
        if entry.get("file_exists") is False:
            meta_row.addWidget(_pill("No disponible", "#3a2425", "#ff9d97"))
        meta_row.addStretch(1)
        center.addLayout(meta_row)

        info_text = self._info_text(entry, kind)
        if info_text:
            info_label = QLabel(info_text)
            info_label.setWordWrap(True)
            info_label.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
            info_label.setAttribute(
                Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
            )
            center.addWidget(info_label)

        if entry.get("next_item") is not None and str(
            entry.get("primary_action") or ""
        ) == "next":
            next_label = QLabel(self._next_text(entry))
            next_label.setWordWrap(True)
            next_label.setStyleSheet(
                f"color: {ACCENT}; font-size: 12px; font-weight: 600;"
            )
            next_label.setAttribute(
                Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
            )
            center.addWidget(next_label)

        percent = progress.get("percent")
        if isinstance(percent, (int, float)):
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
            pct_label.setAttribute(
                Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
            )
            bar_row.addWidget(pct_label, 0)
            bar_row.addStretch(1)
            center.addLayout(bar_row)

        # Expansor de episodios (series agrupadas) -------------------
        self._expand_wrap = QWidget()
        expand_layout = QVBoxLayout(self._expand_wrap)
        expand_layout.setContentsMargins(0, 4, 0, 0)
        expand_layout.setSpacing(4)
        for ep_display in episodes:
            expand_layout.addWidget(self._episode_row(ep_display))
        self._expand_wrap.setVisible(False)
        center.addWidget(self._expand_wrap)
        center.addStretch(1)
        outer.addLayout(center, 1)

        # Derecha: fecha + acción primaria + menú --------------------
        right = QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(8)

        watched_at = item.get("watched_at") or entry.get("watched_at")
        date_label = QLabel(format_relative_date(watched_at))
        date_label.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        date_label.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 11px;")
        date_label.setToolTip(
            format_history_date(str(watched_at)) if watched_at else PLACEHOLDER
        )
        date_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        right.addWidget(date_label)
        right.addStretch(1)

        primary_text = str(entry.get("primary_text") or "") or action_text_for(
            entry
        )
        if entry.get("file_exists") is False and str(
            entry.get("primary_action") or ""
        ) != "next":
            primary_text = "No disponible"
        self._btn_primary = QPushButton(primary_text)
        self._btn_primary.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_primary.setStyleSheet(_primary_button_qss())
        self._btn_primary.setEnabled(entry.get("file_exists") is not False)
        self._btn_primary.setToolTip(html.escape(str(title)))
        self._btn_primary.clicked.connect(lambda _c=False: self._activate_primary())
        right.addWidget(self._btn_primary)

        actions_row = QHBoxLayout()
        actions_row.setContentsMargins(0, 0, 0, 0)
        actions_row.setSpacing(6)
        self._btn_expand = QPushButton("▸ Episodios")
        self._btn_expand.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_expand.setStyleSheet(_ghost_qss())
        self._btn_expand.setVisible(is_group)
        self._btn_expand.setToolTip("Mostrar/ocultar los episodios vistos")
        self._btn_expand.clicked.connect(self._toggle_expanded)
        actions_row.addWidget(self._btn_expand, 1)

        self._btn_menu = QPushButton("⋯")
        self._btn_menu.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_menu.setStyleSheet(_ghost_qss())
        self._btn_menu.setFixedWidth(38)
        self._btn_menu.setToolTip("Más acciones")
        try:
            self._btn_menu.setAccessibleName(f"Más acciones para {title}")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/history_card.py:_build_ui fallo ignorado: %r", exc)
        self._btn_menu.clicked.connect(
            lambda _c=False: self._show_menu(self._btn_menu, self._entry)
        )
        actions_row.addWidget(self._btn_menu, 0)
        right.addLayout(actions_row)

        outer.addLayout(right, 0)

    def _next_text(self, entry: dict[str, Any]) -> str:
        _series = entry.get("series")
        series: dict[str, Any] = _series if isinstance(_series, dict) else {}
        if series.get("next_text"):
            return str(series["next_text"])
        _rep = entry.get("display")
        rep: dict[str, Any] = _rep if isinstance(_rep, dict) else {}
        _rep_series = rep.get("series")
        rep_series: dict[str, Any] = _rep_series if isinstance(_rep_series, dict) else {}
        return str(rep_series.get("next_text") or "")

    def _info_text(self, entry: dict[str, Any], kind: str) -> str:
        parts: list[str] = []
        if kind == "series":
            _series = entry.get("series")
            series: dict[str, Any] = _series if isinstance(_series, dict) else {}
            _rep = entry.get("display")
            rep: dict[str, Any] = _rep if isinstance(_rep, dict) else {}
            if not series.get("line") and isinstance(rep.get("series"), dict):
                series = rep["series"]
            line = str(series.get("line") or "").strip()
            ep_title = str(series.get("episode_title") or "").strip()
            watched_count = int(entry.get("watched_episode_count") or 0)
            total_count = int(entry.get("episode_count") or 0)
            count_text = ""
            if total_count > 1:
                count_text = (
                    f"{watched_count} de {total_count} episodios en el historial"
                )
            if line:
                parts.append(f"{line} · {ep_title}" if ep_title else line)
            if count_text:
                parts.append(count_text)
            return " · ".join(parts)
        year = entry.get("year")
        if year:
            parts.append(str(year))
        meta_item = self._meta_item(entry)
        duration_text = format_duration_ms(meta_item.get("duration_ms"))
        if duration_text:
            parts.append(duration_text)
        remaining = remaining_text(
            meta_item.get("progress_ms"), meta_item.get("duration_ms")
        )
        if remaining:
            parts.append(remaining)
        return " · ".join(parts)

    def _meta_item(self, entry: dict[str, Any]) -> dict[str, Any]:
        primary_display = entry.get("primary_display")
        if isinstance(primary_display, dict) and isinstance(
            primary_display.get("item"), dict
        ):
            return dict(primary_display["item"])
        return dict(entry.get("item") or {})

    # -- episodios ----------------------------------------------------
    def _episode_row(self, ep_display: dict[str, Any]) -> QWidget:
        row = QWidget()
        row.setObjectName("historyEpisodeRow")
        layout = QHBoxLayout(row)
        layout.setContentsMargins(6, 3, 6, 3)
        layout.setSpacing(8)

        ep_entry = _as_entry(ep_display)
        _item = ep_entry.get("item")
        item: dict[str, Any] = _item if isinstance(_item, dict) else {}
        _series = ep_entry.get("series")
        series = _series if isinstance(_series, dict) else {}
        line = str(series.get("line") or "").strip()
        ep_title = str(series.get("episode_title") or "").strip()
        label_text = f"{line} · {ep_title}" if ep_title else (line or str(ep_entry.get("title") or ""))
        _progress = ep_entry.get("progress")
        progress: dict[str, Any] = _progress if isinstance(_progress, dict) else {}
        percent = progress.get("percent")
        if isinstance(percent, (int, float)):
            label_text = f"{label_text} · {int(percent)}%"
        label = QLabel(label_text)
        label.setWordWrap(True)
        label.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
        label.setToolTip(
            format_history_date(str(item.get("watched_at") or ""))
        )
        layout.addWidget(label, 1)

        date_label = QLabel(
            format_relative_date(item.get("watched_at"))
        )
        date_label.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 11px;")
        layout.addWidget(date_label, 0)

        btn_play = QPushButton("▶")
        btn_play.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_play.setStyleSheet(_ghost_qss())
        btn_play.setFixedWidth(34)
        btn_play.setToolTip("Reproducir este episodio")
        btn_play.setEnabled(ep_entry.get("file_exists") is not False)
        btn_play.clicked.connect(
            lambda _c=False, it=dict(item): self.play_requested.emit(dict(it))
        )
        layout.addWidget(btn_play, 0)

        btn_menu = QPushButton("⋯")
        btn_menu.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_menu.setStyleSheet(_ghost_qss())
        btn_menu.setFixedWidth(34)
        btn_menu.setToolTip("Acciones del episodio")
        btn_menu.clicked.connect(
            lambda _c=False, e=ep_entry, b=btn_menu: self._show_menu(b, e)
        )
        layout.addWidget(btn_menu, 0)
        return row

    def _toggle_expanded(self) -> None:
        self._expanded = not self._expanded
        wrap = getattr(self, "_expand_wrap", None)
        if wrap is not None:
            wrap.setVisible(self._expanded)
        btn = getattr(self, "_btn_expand", None)
        if btn is not None:
            btn.setText("▾ Episodios" if self._expanded else "▸ Episodios")
        try:
            self.expanded_toggled.emit(
                str(self._entry.get("entry_id") or ""), bool(self._expanded)
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/history_card.py:_toggle_expanded fallo ignorado: %r", exc)

    def set_expanded(self, expanded: bool) -> None:
        if bool(expanded) != self._expanded:
            self._toggle_expanded()

    def is_expanded(self) -> bool:
        return bool(self._expanded)

    # -- acciones -----------------------------------------------------
    def _activate_primary(self) -> None:
        entry = self._entry
        if entry.get("file_exists") is False and str(
            entry.get("primary_action") or ""
        ) != "next":
            return
        if str(entry.get("primary_action") or "") == "next" and isinstance(
            entry.get("next_item"), dict
        ):
            self.next_requested.emit(dict(entry["next_item"]))
            return
        primary_item = entry.get("primary_item") or entry.get("item") or {}
        if primary_item:
            self.play_requested.emit(dict(primary_item))

    def _show_menu(self, anchor: QWidget, entry: dict[str, Any]) -> None:
        item = dict(entry.get("item") or {})
        if not item:
            return
        menu = QMenu(self)
        progress = entry.get("progress") or {}
        state_key = str(entry.get("state_key") or progress.get("state") or "")
        duration = item.get("duration_ms")
        try:
            duration_n = int(duration) if duration is not None else None
        except (TypeError, ValueError):
            duration_n = None
        can_mark = state_key != "vista" and duration_n is not None and duration_n > 0

        act_seen = menu.addAction("✓ Marcar como visto")
        act_seen.setEnabled(can_mark)
        act_seen.setToolTip(
            "Usa la duración conocida. Sin duración no se puede marcar."
            if not can_mark
            else "Marca como visto usando la duración conocida."
        )
        act_seen.triggered.connect(
            lambda _c=False, it=dict(item): self.mark_seen_requested.emit(dict(it))
        )

        episodes = entry.get("episodes") or []
        if len(episodes) > 1:
            sub = menu.addMenu("Reiniciar progreso")
            act_ep = sub.addAction("Este episodio")
            act_ep.triggered.connect(
                lambda _c=False, it=dict(item): self.restart_requested.emit(dict(it))
            )
            act_all = sub.addAction("Toda la serie (historial)")
            all_items = [
                dict((ep.get("item") or {}))
                for ep in episodes
                if isinstance(ep, dict) and isinstance(ep.get("item"), dict)
            ]
            act_all.triggered.connect(
                lambda _c=False, its=list(all_items): self.delete_requested.emit(
                    [dict(i) for i in its]
                )
            )
        else:
            act_restart = menu.addAction("↺ Reiniciar progreso")
            act_restart.setToolTip(
                "Borra el progreso guardado. La próxima vez empezará desde el principio."
            )
            act_restart.triggered.connect(
                lambda _c=False, it=dict(item): self.restart_requested.emit(dict(it))
            )

        act_remove = menu.addAction("Quitar del historial")
        if len(episodes) > 1:
            all_items = [
                dict((ep.get("item") or {}))
                for ep in episodes
                if isinstance(ep, dict) and isinstance(ep.get("item"), dict)
            ]
            act_remove.triggered.connect(
                lambda _c=False, its=list(all_items): self.delete_requested.emit(
                    [dict(i) for i in its]
                )
            )
        else:
            act_remove.triggered.connect(
                lambda _c=False, it=dict(item): self.delete_requested.emit([dict(it)])
            )

        if len(episodes) > 1:
            act_expand = menu.addAction(
                "Ocultar episodios" if self._expanded else "Ver episodios"
            )
            act_expand.triggered.connect(lambda _c=False: self._toggle_expanded())

        try:
            anchor_pos = anchor.mapToGlobal(anchor.rect().bottomRight())
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/history_card.py:_show_menu fallo ignorado: %r", exc)
            anchor_pos = self.mapToGlobal(self.rect().topRight())
        menu.exec(anchor_pos)

    # -- teclado / ratón ---------------------------------------------
    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt API
        try:
            if event.key() in (
                Qt.Key.Key_Return,
                Qt.Key.Key_Enter,
                Qt.Key.Key_Space,
            ):
                self._activate_primary()
                event.accept()
                return
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/history_card.py:keyPressEvent fallo ignorado: %r", exc)
        super().keyPressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802 - Qt API
        if event.button() == Qt.MouseButton.LeftButton:
            self._activate_primary()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 - Qt API
        if event.button() == Qt.MouseButton.LeftButton:
            try:
                self.setFocus(Qt.FocusReason.MouseFocusReason)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/history_card.py:mouseReleaseEvent fallo ignorado: %r", exc)
            event.accept()
            return
        super().mouseReleaseEvent(event)


class HistoryListWidget(QScrollArea):
    """Scrollable vertical list of :class:`HistoryCard` items."""

    play_requested = Signal(dict)
    next_requested = Signal(dict)
    restart_requested = Signal(dict)
    mark_seen_requested = Signal(dict)
    delete_requested = Signal(list)
    entry_expanded = Signal(str, bool)

    def __init__(self, parent: QWidget | None = None, image_service: Any | None = None):
        super().__init__(parent)
        self._cards: list[HistoryCard] = []
        self._headings: list[QWidget] = []
        self._expanded_ids: set[str] = set()
        self._date_headings = False
        self._image_service = image_service
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        self.container = QWidget()
        self.container.setStyleSheet(f"background-color: {BG};")
        self._content_layout = QVBoxLayout(self.container)
        self._content_layout.setContentsMargins(0, 0, 0, 0)
        self._content_layout.setSpacing(8)
        self._content_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.setWidget(self.container)

    def set_image_service(self, service: Any | None) -> None:
        self._image_service = service
        for card in self._cards:
            try:
                card.set_image_service(service)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/history_card.py:set_image_service fallo ignorado: %r", exc)
                continue

    def set_date_headings(self, enabled: bool) -> None:
        self._date_headings = bool(enabled)

    def focus_entry(self, entry_id: str) -> bool:
        """Lleva el foco a la tarjeta de ``entry_id`` si está renderizada."""
        for card in self._cards:
            if not isinstance(card, HistoryCard):
                continue
            try:
                if str(card._entry.get("entry_id") or "") == str(entry_id or ""):
                    card.setFocus(Qt.FocusReason.OtherFocusReason)
                    try:
                        card.set_expanded(True)
                    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                        logger.debug("ui/history_card.py:focus_entry fallo ignorado: %r", exc)
                    return True
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/history_card.py:focus_entry fallo ignorado: %r", exc)
                continue
        return False

    def card_for_entry(self, entry_id: str) -> HistoryCard | None:
        for card in self._cards:
            if isinstance(card, HistoryCard):
                try:
                    if str(card._entry.get("entry_id") or "") == str(entry_id or ""):
                        return card
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/history_card.py:card_for_entry fallo ignorado: %r", exc)
                    continue
        return None

    def set_items(
        self, displays: list[dict[str, Any]], *, preserve_scroll: bool = False
    ) -> None:
        saved = 0
        if preserve_scroll:
            try:
                saved = int(self.verticalScrollBar().value())
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/history_card.py:<módulo> fallo ignorado: %r", exc)
                saved = 0
        self._clear()
        if not displays:
            empty = QLabel("Sin visionados todavía")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setStyleSheet(
                f"color: {TEXT_MUTED}; font-size: 14px; padding: 40px;"
            )
            self._cards.append(empty)  # type: ignore[arg-type]
            self._content_layout.addWidget(empty)
            return
        last_bucket = ""
        for display in displays:
            if self._date_headings:
                entry_probe = _as_entry(display)
                bucket = _date_bucket(entry_probe.get("watched_at"))
                if bucket and bucket != last_bucket:
                    last_bucket = bucket
                    heading = QLabel(bucket)
                    heading.setObjectName("ocioHistoryDateHeading")
                    heading.setStyleSheet(
                        f"color: {TEXT_MUTED}; font-size: 12px; font-weight: 700;"
                        " padding: 10px 2px 2px 2px;"
                    )
                    heading.setAttribute(
                        Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
                    )
                    self._headings.append(heading)
                    self._content_layout.addWidget(heading)
            card = HistoryCard(display, parent=self.container, image_service=self._image_service)
            card.play_requested.connect(self.play_requested.emit)
            card.next_requested.connect(self.next_requested.emit)
            card.restart_requested.connect(self.restart_requested.emit)
            card.mark_seen_requested.connect(self.mark_seen_requested.emit)
            card.delete_requested.connect(self.delete_requested.emit)
            card.expanded_toggled.connect(self._on_card_expanded)
            self._cards.append(card)
            self._content_layout.addWidget(card)
            try:
                if str(card._entry.get("entry_id") or "") in self._expanded_ids:
                    card.set_expanded(True)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/history_card.py:<módulo> fallo ignorado: %r", exc)
        self._content_layout.addStretch(1)
        if preserve_scroll and saved:
            def _restore(value=saved) -> None:
                try:
                    self.verticalScrollBar().setValue(value)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/history_card.py:_restore fallo ignorado: %r", exc)

            QTimer.singleShot(0, _restore)

    def alive_widgets(self) -> int:
        return len([c for c in self._cards if isinstance(c, HistoryCard)])

    def cancel_image_requests(self) -> None:
        service = self._image_service
        for card in list(self._cards):
            if not isinstance(card, HistoryCard):
                continue
            try:
                card.unbind()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/history_card.py:cancel_image_requests fallo ignorado: %r", exc)
                continue
            if service is not None:
                try:
                    cancel = getattr(service, "cancel_for_receiver", None)
                    if callable(cancel):
                        cancel(card)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/history_card.py:cancel_image_requests fallo ignorado: %r", exc)
                    continue

    def _clear(self) -> None:
        for widget in self._cards:
            try:
                self._content_layout.removeWidget(widget)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/history_card.py:_clear fallo ignorado: %r", exc)
            if isinstance(widget, HistoryCard):
                try:
                    widget.unbind()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/history_card.py:_clear fallo ignorado: %r", exc)
            try:
                widget.deleteLater()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/history_card.py:_clear fallo ignorado: %r", exc)
        self._cards.clear()
        self._headings.clear()
        while self._content_layout.count():
            child = self._content_layout.takeAt(0)
            w = child.widget() if child is not None else None
            if w is not None:
                try:
                    w.deleteLater()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/history_card.py:_clear fallo ignorado: %r", exc)

    def _on_card_expanded(self, entry_id: str, expanded: bool) -> None:
        if expanded:
            self._expanded_ids.add(str(entry_id or ""))
        else:
            self._expanded_ids.discard(str(entry_id or ""))
        try:
            self.entry_expanded.emit(str(entry_id or ""), bool(expanded))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/history_card.py:_on_card_expanded fallo ignorado: %r", exc)


def _date_bucket(value: Any) -> str:
    """Bucket de fecha para separadores: Hoy/Ayer/Esta semana/Anteriores."""
    try:
        from core.history_progress import _parse_dt

        dt = _parse_dt(value)
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("ui/history_card.py:_date_bucket fallo ignorado: %r", exc)
        dt = None
    if dt is None:
        return ""
    try:
        local = dt.astimezone()
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("ui/history_card.py:_date_bucket fallo ignorado: %r", exc)
        local = dt
    today = datetime.now().astimezone().date()
    delta = (today - local.date()).days
    if delta <= 0:
        return "Hoy"
    if delta == 1:
        return "Ayer"
    if delta < 7:
        return "Esta semana"
    if delta < 31:
        return "Este mes"
    return "Anteriores"
