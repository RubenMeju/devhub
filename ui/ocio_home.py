"""Home de Ocio: fondo negro, destacado compacto, categorías y stack.

- ``OcioHomeView``: fondo negro sólido, tarjeta compacta de destacado y
  una barra de chips que filtra las filas de Inicio (Todas, Continuar
  viendo, Novedades, Descargadas, Películas, Series). Los rails se
  reutilizan por ``row_id`` y conservan su orden canónico.
- ``OcioStack``: páginas persistentes Inicio | Películas | Series |
  Música | Historial | Buscar | Estadísticas | Novedades | Descargadas.
  Cambiar de vista no reconstruye nada: conserva modelos, widgets y
  posiciones de scroll.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from core.row_model import item_id_of as _row_item_id
from ui.ocio_empty import OcioEmptyState
from ui.rail_widget import RailWidget, VirtualCardGrid
from ui.theme import (
    ACCENT,
    OCIO_BG,
    OCIO_HOME_QSS,
    RAIL_CARD_WIDTH,
    TEXT,
    TEXT_MUTED,
    placeholder_font,
    placeholder_gradient,
)


def cancel_stack_subscriptions(stack: Any, service: Any) -> int:
    """Cancela las suscripciones propias del stack de Ocio (Fase 1.1, P6).

    Recorre héroe, rails del Home y parrillas de Películas/Series/Buscar
    y cancela por receptor (``cancel_for_receivers``). Idempotente: una
    segunda llamada es no-op. No drena ni destruye el servicio compartido;
    las cargas compartidas continúan si otro receptor sigue suscrito.
    Devuelve el número de receptores visitados (solo informativo).
    """
    if stack is None or service is None:
        return 0
    cancel_many = getattr(service, "cancel_for_receivers", None)
    cancel_one = getattr(service, "cancel_for_receiver", None)
    if not callable(cancel_many) and not callable(cancel_one):
        return 0

    def _cancel(receivers: list[Any]) -> int:
        cleaned = [r for r in receivers if r is not None]
        if not cleaned:
            return 0
        try:
            if callable(cancel_many):
                cancel_many(cleaned)
            else:
                for receiver in cleaned:
                    try:
                        cancel_one(receiver)
                    except (RuntimeError, TypeError, ValueError, AttributeError):
                        continue
        except (RuntimeError, TypeError, ValueError, AttributeError):
            pass
        return len(cleaned)

    visited = 0
    try:
        home = getattr(stack, "home", None)
    except (RuntimeError, AttributeError):
        home = None
    if home is not None:
        hero = getattr(home, "hero", None)
        visited += _cancel([hero] if hero is not None else [])
        try:
            rails = list(getattr(home, "_rails", {}).values())
        except (RuntimeError, AttributeError, TypeError):
            rails = []
        for rail in rails:
            try:
                cards = list(getattr(getattr(rail, "_pool", None), "_cards", []) or [])
            except (RuntimeError, AttributeError, TypeError):
                cards = []
            visited += _cancel(cards)
    for page_attr in (
        "movies_page",
        "series_page",
        "music_page",
        "search_page",
        "novedades_page",
        "downloads_page",
    ):
        try:
            page = getattr(stack, page_attr, None)
            grid = getattr(page, "grid", None)
            cards = list(getattr(getattr(grid, "_pool", None), "_cards", []) or [])
        except (RuntimeError, AttributeError, TypeError):
            continue
        visited += _cancel(cards)
    return visited


def progress_percent(item: dict[str, Any]) -> int | None:
    """Porcentaje 0-100 para la barra de tarjeta, o None si no corresponde."""
    try:
        if "seasons" in item:
            best: int | None = None
            seasons = item.get("seasons") or {}
            if isinstance(seasons, dict):
                for episodes in seasons.values():
                    if not isinstance(episodes, list):
                        continue
                    for ep in episodes:
                        if not isinstance(ep, dict):
                            continue
                        try:
                            from core.history_progress import movie_progress

                            info = movie_progress(
                                ep.get("progress_ms"),
                                ep.get("duration_ms"),
                                ep.get("watched_at"),
                            )
                            if info.get("state") == "en_progreso" and isinstance(
                                info.get("percent"), int
                            ):
                                percent = int(info["percent"])
                                best = percent if best is None else max(best, percent)
                        except Exception:
                            continue
            return best
        if item.get("kind") == "musicartist":
            try:
                from core.history_progress import movie_progress as _mp
            except Exception:
                return None
            best = None
            candidates: list[dict[str, Any]] = []
            for album in (item.get("albums") or []):
                if isinstance(album, dict):
                    candidates.extend(
                        t for t in (album.get("tracks") or []) if isinstance(t, dict)
                    )
            candidates.extend(
                t for t in (item.get("loose_tracks") or []) if isinstance(t, dict)
            )
            for track in candidates:
                try:
                    info = _mp(
                        track.get("progress_ms"),
                        track.get("duration_ms"),
                        track.get("watched_at"),
                    )
                    if info.get("state") == "en_progreso" and isinstance(info.get("percent"), int):
                        percent = int(info["percent"])
                        best = percent if best is None else max(best, percent)
                except Exception:
                    continue
            return best
        if isinstance(item.get("tracks"), list):
            best = None
            try:
                from core.history_progress import movie_progress as _mp
            except Exception:
                return None
            for track in (item.get("tracks") or []):
                if not isinstance(track, dict):
                    continue
                try:
                    info = _mp(
                        track.get("progress_ms"),
                        track.get("duration_ms"),
                        track.get("watched_at"),
                    )
                    if info.get("state") == "en_progreso" and isinstance(info.get("percent"), int):
                        percent = int(info["percent"])
                        best = percent if best is None else max(best, percent)
                except Exception:
                    continue
            return best
        from core.history_progress import movie_progress

        info = movie_progress(
            item.get("progress_ms"), item.get("duration_ms"), item.get("watched_at")
        )
        if info.get("state") == "en_progreso" and isinstance(info.get("percent"), int):
            return int(info["percent"])
    except Exception:
        pass
    return None


def _format_remaining(progress_ms: Any, duration_ms: Any) -> str:
    """Texto humano del tiempo restante ("te quedan 42 min")."""
    try:
        progress = int(progress_ms or 0)
        duration = int(duration_ms or 0)
    except (TypeError, ValueError):
        return ""
    if progress <= 0 or duration <= 0 or progress >= duration:
        return ""
    remaining_min = max(1, (duration - progress) // 60000)
    if remaining_min >= 60:
        hours = remaining_min // 60
        minutes = remaining_min % 60
        if minutes:
            return f"te quedan {hours} h {minutes:02d} min"
        return f"te quedan {hours} h"
    return f"te quedan {remaining_min} min"


def _hero_resume(item: dict[str, Any]) -> tuple[bool, int | None]:
    """(reanudar, porcentaje 0-100) con umbral del 95% como las tarjetas."""
    try:
        progress = item.get("progress_ms")
        duration = item.get("duration_ms")
        if not progress or not duration:
            return False, None
        progress_i = int(progress)
        duration_i = int(duration)
        if progress_i <= 0 or duration_i <= 0:
            return False, None
        percent = int(progress_i * 100 / duration_i)
        if percent >= 95:
            return False, None
        return True, max(0, min(100, percent))
    except (TypeError, ValueError, AttributeError):
        return False, None


class _SpotlightHeader(QFrame):
    """Tarjeta compacta del destacado de Inicio.

    Sustituye al antiguo héroe a pantalla completa: póster pequeño a la
    izquierda, texto y acciones a la derecha, sobre una superficie sólida.
    Mantiene la API histórica (``hero``/``spotlight``, ``set_candidate``,
    ``set_artwork``, ``_artwork`` y ``art_label``) para no romper
    llamantes existentes.
    """

    play_requested = Signal(dict)
    info_requested = Signal(dict)

    POSTER_WIDTH = 120
    POSTER_HEIGHT = 180

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ocioFeaturedCard")
        self.setStyleSheet(OCIO_HOME_QSS)
        self._item: dict[str, Any] | None = None
        self._artwork: QPixmap | None = None
        self._poster_path: str | None = None
        self._backdrop_path: str | None = None

        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(16)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        self.art_label = QLabel()
        self.art_label.setObjectName("ocioFeaturedArt")
        self.art_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.art_label.setFixedSize(self.POSTER_WIDTH, self.POSTER_HEIGHT)
        layout.addWidget(self.art_label, 0, Qt.AlignmentFlag.AlignTop)

        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(4)
        layout.addLayout(text_col, 1)

        self.kicker_label = QLabel("")
        self.kicker_label.setStyleSheet(
            f"color: {TEXT_MUTED}; font-size: 11px; font-weight: 700;"
            " letter-spacing: 2px; background: transparent;"
        )
        text_col.addWidget(self.kicker_label)

        self.title_label = QLabel("")
        self.title_label.setWordWrap(True)
        self.title_label.setStyleSheet(
            f"color: {TEXT}; font-size: 22px; font-weight: 800;"
            " background: transparent;"
        )
        try:
            metrics = self.title_label.fontMetrics()
            self.title_label.setMaximumHeight(int(metrics.lineSpacing() * 2.4))
        except (RuntimeError, AttributeError):
            pass
        text_col.addWidget(self.title_label)

        self.meta_label = QLabel("")
        self.meta_label.setWordWrap(True)
        self.meta_label.setStyleSheet(
            f"color: {TEXT_MUTED}; font-size: 13px; background: transparent;"
        )
        text_col.addWidget(self.meta_label)

        self.overview_label = QLabel("")
        self.overview_label.setWordWrap(True)
        self.overview_label.setStyleSheet(
            f"color: {TEXT}; font-size: 13px; background: transparent;"
        )
        try:
            metrics = self.overview_label.fontMetrics()
            self.overview_label.setMaximumHeight(int(metrics.lineSpacing() * 2.6))
        except (RuntimeError, AttributeError):
            pass
        self.overview_label.setVisible(False)
        text_col.addWidget(self.overview_label)

        progress_row = QHBoxLayout()
        progress_row.setContentsMargins(0, 0, 0, 0)
        progress_row.setSpacing(8)
        from PySide6.QtWidgets import QProgressBar as _QProgressBar

        self.progress_bar = _QProgressBar()
        self.progress_bar.setFixedHeight(4)
        self.progress_bar.setFixedWidth(160)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setMinimum(0)
        self.progress_bar.setMaximum(100)
        self.progress_bar.setVisible(False)
        self.progress_bar.setStyleSheet(
            "QProgressBar { background-color: rgba(255, 255, 255, 60);"
            " border: none; border-radius: 2px; }"
            f"QProgressBar::chunk {{ background-color: {ACCENT}; border-radius: 2px; }}"
        )
        progress_row.addWidget(self.progress_bar)
        self.progress_label = QLabel("")
        self.progress_label.setStyleSheet(
            f"color: {TEXT_MUTED}; font-size: 12px; background: transparent;"
        )
        self.progress_label.setVisible(False)
        progress_row.addWidget(self.progress_label)
        progress_row.addStretch(1)
        text_col.addLayout(progress_row)

        buttons = QHBoxLayout()
        buttons.setSpacing(10)
        self.btn_play = QPushButton("▶ Reproducir")
        self.btn_play.setObjectName("primaryButton")
        self.btn_play.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_play.setToolTip("Reproducir (Enter con el foco en el destacado)")
        try:
            self.btn_play.setAccessibleName("Reproducir destacado")
            self.btn_play.setDefault(True)
        except (RuntimeError, AttributeError):
            pass
        self.btn_play.clicked.connect(self._on_play)
        buttons.addWidget(self.btn_play)
        self.btn_info = QPushButton("ⓘ Más información")
        self.btn_info.setObjectName("ghostButton")
        self.btn_info.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_info.setToolTip("Abrir la ficha del destacado")
        try:
            self.btn_info.setAccessibleName("Más información del destacado")
        except (RuntimeError, AttributeError):
            pass
        self.btn_info.clicked.connect(self._on_info)
        buttons.addWidget(self.btn_info)
        buttons.addStretch(1)
        text_col.addLayout(buttons)
        self._repaint_artwork()

    def set_candidate(self, item: dict[str, Any] | None, meta_line: str = "") -> None:
        """Refresca textos, sinopsis, progreso y botones del destacado."""
        self._item = dict(item) if isinstance(item, dict) else None
        self.setVisible(bool(self._item))
        if not self._item:
            self.kicker_label.setText("")
            self.title_label.setText("")
            self.meta_label.setText("")
            self.overview_label.setText("")
            self.overview_label.setVisible(False)
            self.progress_bar.setVisible(False)
            self.progress_label.setVisible(False)
            self.btn_play.setVisible(False)
            self.btn_info.setVisible(False)
            self._artwork = None
            self._repaint_artwork()
            return
        self.btn_info.setVisible(True)
        title = str(self._item.get("title") or "Sin título")
        self.title_label.setText(title)
        try:
            self.title_label.setToolTip(title)
        except (RuntimeError, AttributeError):
            pass
        self.meta_label.setText(meta_line)
        overview = str(self._item.get("overview") or "").strip()
        if len(overview) > 220:
            overview = overview[:217].rstrip() + "…"
        self.overview_label.setText(overview)
        self.overview_label.setVisible(bool(overview))
        if self._item.get("external"):
            self.kicker_label.setText("ESTRENO DE CINE · TMDB")
            self.btn_play.setVisible(False)
            self.progress_bar.setVisible(False)
            self.progress_label.setVisible(False)
            self._repaint_artwork()
            return
        is_series = "seasons" in self._item
        self.kicker_label.setText(
            "SERIE DESTACADA" if is_series else "PELÍCULA DESTACADA"
        )
        resume, percent = _hero_resume(self._item)
        self.btn_play.setText("▶ Reanudar" if resume else "▶ Reproducir")
        try:
            self.btn_play.setAccessibleName(
                "Reanudar destacado" if resume else "Reproducir destacado"
            )
        except (RuntimeError, AttributeError):
            pass
        self.btn_play.setVisible(True)
        if resume and percent is not None:
            remaining = _format_remaining(
                self._item.get("progress_ms"), self._item.get("duration_ms")
            )
            label = f"{percent}%"
            if remaining:
                label += f" · {remaining}"
            self.progress_bar.setValue(percent)
            self.progress_bar.setVisible(True)
            self.progress_label.setText(label)
            self.progress_label.setVisible(True)
        else:
            self.progress_bar.setVisible(False)
            self.progress_label.setVisible(False)
        self._repaint_artwork()

    def set_artwork(self, pixmap: QPixmap | None) -> None:
        """Fija el póster ya resuelto por el pipeline de imágenes."""
        self._artwork = pixmap if pixmap is not None and not pixmap.isNull() else None
        self._repaint_artwork()

    def set_artwork_paths(
        self, poster_path: str | None, backdrop_path: str | None = None
    ) -> None:
        self._poster_path = poster_path
        self._backdrop_path = backdrop_path

    def current_item(self) -> dict[str, Any] | None:
        return dict(self._item) if self._item is not None else None

    def _on_play(self) -> None:
        if self._item is not None:
            self.play_requested.emit(dict(self._item))

    def _on_info(self) -> None:
        if self._item is not None:
            self.info_requested.emit(dict(self._item))

    def _repaint_artwork(self) -> None:
        width = int(self.art_label.width() or self.POSTER_WIDTH)
        height = int(self.art_label.height() or self.POSTER_HEIGHT)
        if width < 16 or height < 16:
            width, height = self.POSTER_WIDTH, self.POSTER_HEIGHT
        canvas = QPixmap(width, height)
        canvas.fill(QColor(OCIO_BG))
        if self._artwork is None or self._artwork.isNull():
            self._paint_fallback(canvas, width, height)
        else:
            try:
                scaled = self._artwork.scaled(
                    width,
                    height,
                    Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                    Qt.TransformationMode.SmoothTransformation,
                )
                painter = QPainter(canvas)
                x = max(0, (scaled.width() - width) // 2)
                y = max(0, (scaled.height() - height) // 2)
                painter.drawPixmap(0, 0, width, height, scaled, x, y, width, height)
                painter.end()
            except (RuntimeError, ValueError, TypeError):
                pass
        try:
            self.art_label.setPixmap(canvas)
        except RuntimeError:
            pass

    def _paint_fallback(self, canvas: QPixmap, width: int, height: int) -> None:
        """Miniatura provisional: degradado + inicial del título."""
        try:
            from PySide6.QtCore import QRectF

            title = ""
            try:
                if isinstance(self._item, dict):
                    title = str(self._item.get("title") or "").strip()
            except (RuntimeError, AttributeError):
                title = ""
            initial = title[:1].upper() if title else "D"
            painter = QPainter(canvas)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.fillRect(QRectF(0, 0, width, height), placeholder_gradient(height, 46))
            painter.setFont(placeholder_font(min(88, max(40, height // 3)), True))
            painter.setPen(QColor(TEXT))
            painter.drawText(
                QRectF(width * 0.45, 0, width * 0.5, height),
                Qt.AlignmentFlag.AlignCenter,
                initial,
            )
            painter.end()
        except (RuntimeError, ValueError, TypeError, AttributeError):
            pass


class _CategoryChip(QPushButton):
    """Botón de categoría con navegación por flechas dentro de la barra."""

    def __init__(self, category: str, label: str, parent: QWidget | None = None) -> None:
        super().__init__(label, parent)
        self.category = category
        self.setObjectName("ocioCategoryChip")
        self.setCheckable(False)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt API
        key = event.key()
        if key in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            bar = self.parent()
            if isinstance(bar, _CategoryBar):
                bar.focus_neighbor(self.category, 1 if key == Qt.Key.Key_Right else -1)
                event.accept()
                return
        super().keyPressEvent(event)


class _CategoryBar(QFrame):
    """Chips de categorías de Inicio: filtran filas y muestran contadores."""

    category_changed = Signal(str)
    CATEGORIES = (
        ("all", "Todas"),
        ("continue", "Continuar viendo"),
        ("novedades", "Novedades"),
        ("downloads", "Descargadas"),
        ("movies", "Películas"),
        ("series", "Series"),
    )

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ocioCategoryBar")
        self.setStyleSheet(OCIO_HOME_QSS)
        self._current = "all"
        self._counts: dict[str, int] = {}
        self._buttons: dict[str, _CategoryChip] = {}

        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 4, 16, 6)
        layout.setSpacing(8)
        for category, label in self.CATEGORIES:
            chip = _CategoryChip(category, label, parent=self)
            chip.clicked.connect(
                lambda _checked=False, c=category: self._on_chip_clicked(c)
            )
            layout.addWidget(chip)
            self._buttons[category] = chip
        layout.addStretch(1)
        self.set_counts({}, "all")

    def _on_chip_clicked(self, category: str) -> None:
        if self.set_category(category):
            self.category_changed.emit(self._current)

    def set_category(self, category: str) -> bool:
        if category not in self._buttons:
            return False
        if category != "all" and int(self._counts.get(category, 0) or 0) <= 0:
            category = "all"
        changed = category != self._current
        self._current = category
        self._refresh()
        return changed

    def current_category(self) -> str:
        return self._current

    def set_counts(self, counts: dict[str, int], current: str | None = None) -> bool:
        self._counts = {
            str(k): max(0, int(v or 0))
            for k, v in (counts or {}).items()
            if str(k) != "all"
        }
        if current is not None and current in self._buttons:
            self._current = current
        fallback = False
        if self._current != "all" and int(self._counts.get(self._current, 0) or 0) <= 0:
            self._current = "all"
            fallback = True
        self._refresh()
        return fallback

    def _refresh(self) -> None:
        total = sum(self._counts.values())
        labels = dict(self.CATEGORIES)
        for category, chip in self._buttons.items():
            count = total if category == "all" else int(self._counts.get(category, 0) or 0)
            label = labels.get(category, category)
            if category == "all":
                chip.setText(f"{label} · {count}" if count else label)
                chip.setVisible(True)
            else:
                chip.setText(f"{label} · {count}" if count else label)
                chip.setVisible(count > 0)
            active = category == self._current
            chip.setProperty("active", "true" if active else "false")
            try:
                chip.setAccessibleName(
                    f"{label}" + (f", {count} elementos" if count else "")
                )
            except (RuntimeError, AttributeError):
                pass
            try:
                chip.style().unpolish(chip)
                chip.style().polish(chip)
            except (RuntimeError, AttributeError):
                pass

    def focus_neighbor(self, category: str, delta: int) -> None:
        visible = [
            cat for cat, _label in self.CATEGORIES
            if cat in self._buttons and self._buttons[cat].isVisible()
        ]
        if category not in visible or not visible:
            return
        idx = (visible.index(category) + delta) % len(visible)
        try:
            self._buttons[visible[idx]].setFocus(Qt.FocusReason.TabFocusReason)
        except (RuntimeError, AttributeError):
            pass


class OcioHomeView(QWidget):
    """Página Inicio: fondo negro, destacado compacto, chips y rails."""

    card_clicked = Signal(dict)
    card_double_clicked = Signal(dict)
    hero_play_requested = Signal(dict)
    hero_info_requested = Signal(dict)
    more_requested = Signal(str)
    category_changed = Signal(str)

    def __init__(
        self,
        image_service: Any | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._image_service = image_service
        self.setObjectName("ocioHomeView")
        self.setStyleSheet(OCIO_HOME_QSS)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._rails: dict[str, RailWidget] = {}
        self._hero_item_id: str | None = None
        self._hero_poster: str | None = None
        self._hero_token: str | None = None
        self._hero_box: dict[str, Any] | None = None
        self._has_hero = False
        self._category = "all"
        self._row_counts: dict[str, int] = {}

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.categories = _CategoryBar(parent=self)
        self.categories.category_changed.connect(self._on_category_changed)
        outer.addWidget(self.categories)

        self.scroll = QScrollArea()
        self.scroll.setObjectName("ocioHomeScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet(OCIO_HOME_QSS)
        try:
            from PySide6.QtGui import QPalette as _QPalette

            viewport = self.scroll.viewport()
            viewport.setAutoFillBackground(True)
            palette = viewport.palette()
            base = QColor(OCIO_BG)
            palette.setColor(_QPalette.ColorRole.Base, base)
            palette.setColor(_QPalette.ColorRole.Window, base)
            viewport.setPalette(palette)
        except RuntimeError:
            pass
        outer.addWidget(self.scroll, 1)

        self.container = QWidget()
        self.container.setObjectName("ocioHomeContainer")
        self.container.setStyleSheet(OCIO_HOME_QSS)
        self.container.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        layout = QVBoxLayout(self.container)
        layout.setContentsMargins(16, 10, 16, 16)
        layout.setSpacing(14)

        # Tarjeta compacta de destacado (también receptora del servicio de
        # imágenes y de la cancelación por receptor).
        self.hero = _SpotlightHeader(parent=self.container)
        self.hero.play_requested.connect(self.hero_play_requested.emit)
        self.hero.info_requested.connect(self.hero_info_requested.emit)
        self.spotlight = self.hero
        self.hero.setVisible(False)
        layout.addWidget(self.hero)

        self.rows_container = QWidget()
        self.rows_container.setObjectName("ocioRowsContainer")
        self.rows_container.setStyleSheet(OCIO_HOME_QSS)
        self.rows_container.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.rows_layout = QVBoxLayout(self.rows_container)
        self.rows_layout.setContentsMargins(0, 0, 0, 0)
        self.rows_layout.setSpacing(22)
        self.rows_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        layout.addWidget(self.rows_container, 1)

        self.scroll.setWidget(self.container)
        self._apply_category()

    # ------------------------------------------------------------------
    # API pública
    # ------------------------------------------------------------------
    def set_hero(self, item: dict[str, Any] | None, meta_line: str = "") -> None:
        self._has_hero = bool(isinstance(item, dict) and item)
        try:
            self.hero.set_candidate(item, meta_line)
        except RuntimeError:
            pass
        if not item:
            self._cancel_hero_request()
            self._hero_item_id = None
            self._hero_poster = None
            self.hero.set_artwork(None)
            self._apply_category()
            return
        try:
            item_id = _row_item_id(item)
        except Exception:
            item_id = ""
        poster = item.get("poster") if isinstance(item, dict) else None
        if not poster or self._image_service is None:
            self._cancel_hero_request()
            self._hero_item_id = item_id
            self._hero_poster = poster if isinstance(poster, str) else None
            self.hero.set_artwork(None)
            self._apply_category()
            return
        try:
            current = self.hero._artwork
            has_art = current is not None and not current.isNull()
        except (RuntimeError, AttributeError):
            has_art = False
        if item_id == self._hero_item_id and poster == self._hero_poster and has_art:
            self._apply_category()
            return
        self._cancel_hero_request()
        self._hero_item_id = item_id
        self._hero_poster = str(poster)
        self.hero.set_artwork(None)
        self._apply_category()
        box: dict[str, Any] = {"token": None}
        self._hero_box = box
        try:
            from functools import partial

            req_w, req_h, req_dpr = self._hero_target_size()
            token = self._image_service.request(
                str(poster),
                req_w,
                req_h,
                dpr=req_dpr,
                item_id=item_id,
                generation=0,
                receiver=self.hero,
                callback=partial(self._on_hero_artwork, box, item_id),
            )
        except (RuntimeError, TypeError, ValueError, OSError):
            token = None
        box["token"] = token
        self._hero_token = token
        if not token:
            self._hero_box = None
            self._hero_token = None

    def _hero_target_size(self) -> tuple[int, int, float]:
        """Tamaño de la miniatura del destacado (no del viewport)."""
        try:
            dpr = float(self.devicePixelRatioF())
        except (RuntimeError, AttributeError):
            dpr = 1.0
        if not dpr or dpr <= 0:
            dpr = 1.0
        dpr = min(3.0, max(1.0, dpr))
        return (
            _SpotlightHeader.POSTER_WIDTH,
            _SpotlightHeader.POSTER_HEIGHT,
            dpr,
        )

    def set_rows(self, rows: list) -> None:
        """Sincroniza rails por row_id: reutiliza, añade, retira y ordena."""
        wanted = [row.row_id for row in rows if len(row.items) > 0]
        for row_id in list(self._rails):
            if row_id not in wanted:
                rail = self._rails.pop(row_id)
                try:
                    self.rows_layout.removeWidget(rail)
                    rail.deleteLater()
                except RuntimeError:
                    pass
        for row in rows:
            if len(row.items) == 0:
                continue
            rail = self._rails.get(row.row_id)
            if rail is None:
                rail = RailWidget(
                    title=row.title,
                    card_width=RAIL_CARD_WIDTH,
                    image_service=self._image_service,
                    progress_of=progress_percent,
                    parent=self.rows_container,
                )
                rail.clicked.connect(self.card_clicked.emit)
                rail.card_double_clicked.connect(self.card_double_clicked.emit)
                rail.more_requested.connect(self.more_requested.emit)
                self._rails[row.row_id] = rail
                self.rows_layout.addWidget(rail)
            rail.set_row_id(row.row_id)
            rail.set_title(row.title)
            try:
                rail.set_badge("TMDB" if row.row_id == "novedades" else "")
                rail.set_count(len(row.items))
                more_label = (
                    "Ver historial ›" if row.row_id == "continue" else "Ver todo ›"
                )
                rail.set_see_all(True, more_label)
            except (RuntimeError, AttributeError):
                pass
            rail.set_model(list(row.items))
        try:
            for index, row_id in enumerate(wanted):
                rail = self._rails.get(row_id)
                if rail is None:
                    continue
                self.rows_layout.removeWidget(rail)
                self.rows_layout.insertWidget(index, rail)
        except RuntimeError:
            pass
        self._row_counts = {row.row_id: len(row.items) for row in rows if len(row.items) > 0}
        fallback = self.categories.set_counts(self._row_counts, self._category)
        if fallback:
            self._category = "all"
            self.category_changed.emit("all")
        self._apply_category()

    def current_category(self) -> str:
        return self._category

    def set_category(self, category: str) -> None:
        if not self.categories.set_category(category):
            return
        self._category = self.categories.current_category()
        self._apply_category()
        try:
            self.scroll.verticalScrollBar().setValue(0)
        except (RuntimeError, AttributeError):
            pass

    def _on_category_changed(self, category: str) -> None:
        self._category = category if category in self.categories._buttons else "all"
        self._apply_category()
        try:
            self.scroll.verticalScrollBar().setValue(0)
        except (RuntimeError, AttributeError):
            pass
        self.category_changed.emit(self._category)

    def _apply_category(self) -> None:
        try:
            rail_ids = list(self._rails.keys())
        except (RuntimeError, AttributeError):
            rail_ids = []
        selected = self._category
        for row_id in rail_ids:
            rail = self._rails.get(row_id)
            if rail is None:
                continue
            try:
                rail.setVisible(selected == "all" or row_id == selected)
            except RuntimeError:
                pass
        try:
            self.hero.setVisible(bool(self._has_hero and selected == "all"))
        except RuntimeError:
            pass

    def rail_count(self) -> int:
        return len(self._rails)

    def alive_widgets(self) -> int:
        total = 0
        for rail in self._rails.values():
            try:
                total += rail.alive_widgets()
            except RuntimeError:
                pass
        return total

    # ------------------------------------------------------------------
    # Destacado asíncrono
    # ------------------------------------------------------------------
    def _cancel_hero_request(self) -> None:
        service = self._image_service
        token = self._hero_token
        self._hero_token = None
        self._hero_box = None
        if service is not None and token:
            try:
                service.cancel(token)
            except (RuntimeError, TypeError, ValueError):
                pass

    def _on_hero_artwork(self, box: dict[str, Any], item_id: str, pixmap, key: str) -> None:
        try:
            if box is not self._hero_box:
                return
            if box.get("token") != self._hero_token:
                return
            if item_id != self._hero_item_id:
                return
            if pixmap is None or pixmap.isNull():
                return
            self.hero.set_artwork(pixmap)
        except RuntimeError:
            pass


class _GridPage(QWidget):
    """Página con rejilla virtualizada, cabecera y estado vacío con CTA."""

    card_clicked = Signal(dict)
    card_double_clicked = Signal(dict)
    empty_action_requested = Signal(str)

    def __init__(
        self,
        empty_text: str,
        image_service: Any | None = None,
        parent: QWidget | None = None,
        title: str = "",
        empty_icon: str = "◌",
        empty_cta: str = "",
        empty_cta_secondary: str = "",
        page_id: str = "",
    ) -> None:
        super().__init__(parent)
        self._image_service = image_service
        self.setObjectName("ocioGridPage")
        self.setStyleSheet(OCIO_HOME_QSS)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 16)
        layout.setSpacing(8)
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(8)
        self.title_label = QLabel(title)
        self.title_label.setStyleSheet(f"color: {TEXT}; font-size: 15px; font-weight: 700;")
        self.title_label.setVisible(bool(title))
        header.addWidget(self.title_label)
        header.addStretch(1)
        self.count_label = QLabel("")
        self.count_label.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
        header.addWidget(self.count_label)
        layout.addLayout(header)
        self.grid = VirtualCardGrid(
            card_width=RAIL_CARD_WIDTH,
            image_service=image_service,
            progress_of=progress_percent,
            parent=self,
        )
        self.grid.clicked.connect(self.card_clicked.emit)
        self.grid.card_double_clicked.connect(self.card_double_clicked.emit)
        layout.addWidget(self.grid, 1)
        self._empty_text = empty_text
        self._page_id = page_id
        self.empty_state = OcioEmptyState(
            title=empty_text,
            subtitle="",
            icon=empty_icon,
            primary_text=empty_cta,
            secondary_text=empty_cta_secondary,
            parent=self,
        )
        self.empty_state.primary_clicked.connect(
            lambda: self.empty_action_requested.emit(f"{self._page_id}:primary")
        )
        self.empty_state.secondary_clicked.connect(
            lambda: self.empty_action_requested.emit(f"{self._page_id}:secondary")
        )
        layout.addWidget(self.empty_state)
        self.empty_state.setVisible(False)

    def set_model(self, items: list[dict[str, Any]]) -> None:
        self.grid.set_model(items)
        count = self.grid.model_size()
        if count == 0:
            self.count_label.setText(self._empty_text)
        elif count == 1:
            self.count_label.setText("1 elemento")
        else:
            self.count_label.setText(f"{count} elementos")
        is_empty = count == 0
        self.grid.setVisible(not is_empty)
        self.empty_state.setVisible(is_empty)

    def refresh(self) -> None:
        """Recalcula columnas con el ancho ya visible."""
        try:
            self.grid.refresh()
        except (RuntimeError, AttributeError):
            pass

    def showEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().showEvent(event)
        self.refresh()

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)
        self.refresh()

    def model_size(self) -> int:
        return self.grid.model_size()

    def alive_widgets(self) -> int:
        try:
            return self.grid.alive_widgets()
        except RuntimeError:
            return 0


class OcioStack(QStackedWidget):
    """Las vistas persisten: sin reconstrucción al alternar."""

    card_clicked = Signal(dict)
    card_double_clicked = Signal(dict)
    hero_play_requested = Signal(dict)
    hero_info_requested = Signal(dict)
    home_more_requested = Signal(str)
    history_play_requested = Signal(dict)
    history_next_requested = Signal(dict)
    history_restart_requested = Signal(dict)
    history_mark_seen_requested = Signal(dict)
    empty_action_requested = Signal(str)

    HOME, MOVIES, SERIES, MUSIC, HISTORY, SEARCH, STATS = 0, 1, 2, 3, 4, 5, 6
    NOVEDADES, DOWNLOADS = 7, 8

    def __init__(
        self,
        image_service: Any | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("ocioStack")
        self.setStyleSheet(f"QStackedWidget#ocioStack {{ background-color: {OCIO_BG}; }}")
        self.home = OcioHomeView(image_service=image_service, parent=self)
        self.home.card_clicked.connect(self.card_clicked.emit)
        self.home.card_double_clicked.connect(self.card_double_clicked.emit)
        self.home.hero_play_requested.connect(self.hero_play_requested.emit)
        self.home.hero_info_requested.connect(self.hero_info_requested.emit)
        self.home.more_requested.connect(self.home_more_requested.emit)
        self.movies_page = _GridPage(
            "No hay películas en la biblioteca.",
            image_service,
            self,
            title="Películas",
            empty_icon="🎬",
            empty_cta="Abrir Ajustes…",
            empty_cta_secondary="Escanear ahora",
            page_id="movies",
        )
        self.movies_page.card_clicked.connect(self.card_clicked.emit)
        self.movies_page.card_double_clicked.connect(self.card_double_clicked.emit)
        self.movies_page.empty_action_requested.connect(self.empty_action_requested.emit)
        self.series_page = _GridPage(
            "No hay series en la biblioteca.",
            image_service,
            self,
            title="Series",
            empty_icon="📺",
            empty_cta="Abrir Ajustes…",
            empty_cta_secondary="Escanear ahora",
            page_id="series",
        )
        self.series_page.card_clicked.connect(self.card_clicked.emit)
        self.series_page.card_double_clicked.connect(self.card_double_clicked.emit)
        self.series_page.empty_action_requested.connect(self.empty_action_requested.emit)
        self.search_page = _GridPage(
            "Sin resultados para la búsqueda.",
            image_service,
            self,
            title="Buscar",
            empty_icon="🔍",
            empty_cta="Limpiar búsqueda",
            page_id="search",
        )
        self.search_page.card_clicked.connect(self.card_clicked.emit)
        self.search_page.card_double_clicked.connect(self.card_double_clicked.emit)
        self.search_page.empty_action_requested.connect(self.empty_action_requested.emit)
        self.music_page = _GridPage(
            "No hay música en la biblioteca.",
            image_service,
            self,
            title="Música",
            empty_icon="🎵",
            empty_cta="Abrir Ajustes…",
            empty_cta_secondary="Escanear ahora",
            page_id="music",
        )
        self.music_page.card_clicked.connect(self.card_clicked.emit)
        self.music_page.card_double_clicked.connect(self.card_double_clicked.emit)
        self.music_page.empty_action_requested.connect(self.empty_action_requested.emit)
        self.novedades_page = _GridPage(
            "No hay estrenos disponibles.",
            image_service,
            self,
            title="Novedades",
            empty_icon="🎬",
            page_id="novedades",
        )
        self.novedades_page.card_clicked.connect(self.card_clicked.emit)
        self.novedades_page.card_double_clicked.connect(self.card_double_clicked.emit)
        self.novedades_page.empty_action_requested.connect(
            self.empty_action_requested.emit
        )
        self.downloads_page = _GridPage(
            "No hay descargas detectadas.",
            image_service,
            self,
            title="Descargadas",
            empty_icon="📥",
            empty_cta="Abrir Ajustes…",
            empty_cta_secondary="Escanear ahora",
            page_id="downloads",
        )
        self.downloads_page.card_clicked.connect(self.card_clicked.emit)
        self.downloads_page.card_double_clicked.connect(self.card_double_clicked.emit)
        self.downloads_page.empty_action_requested.connect(
            self.empty_action_requested.emit
        )
        from ui.history_card import HistoryListWidget
        from ui.stats_view import StatsView

        self.history_page = HistoryListWidget(self)
        self.history_page.play_requested.connect(self.history_play_requested.emit)
        self.history_page.next_requested.connect(self.history_next_requested.emit)
        self.history_page.restart_requested.connect(self.history_restart_requested.emit)
        self.history_page.mark_seen_requested.connect(self.history_mark_seen_requested.emit)
        self.stats_page = StatsView(self)
        self.addWidget(self.home)
        self.addWidget(self.movies_page)
        self.addWidget(self.series_page)
        self.addWidget(self.music_page)
        self.addWidget(self.history_page)
        self.addWidget(self.search_page)
        self.addWidget(self.stats_page)
        self.addWidget(self.novedades_page)
        self.addWidget(self.downloads_page)
        self.setCurrentIndex(self.HOME)

    def show_home(self) -> None:
        self.setCurrentIndex(self.HOME)
        # Las rails horizontales también dependen del ancho visible:
        # recolocar la ventana al volver al Inicio.
        try:
            for rail in list(getattr(self.home, "_rails", {}).values()):
                try:
                    rail._layout_window()
                except (RuntimeError, AttributeError):
                    continue
        except (RuntimeError, AttributeError):
            pass

    def show_movies(self) -> None:
        self.setCurrentIndex(self.MOVIES)
        try:
            self.movies_page.refresh()
        except (RuntimeError, AttributeError):
            pass

    def show_series(self) -> None:
        self.setCurrentIndex(self.SERIES)
        try:
            self.series_page.refresh()
        except (RuntimeError, AttributeError):
            pass

    def show_music(self) -> None:
        self.setCurrentIndex(self.MUSIC)
        try:
            self.music_page.refresh()
        except (RuntimeError, AttributeError):
            pass

    def show_history(self) -> None:
        self.setCurrentIndex(self.HISTORY)

    def show_search(self) -> None:
        self.setCurrentIndex(self.SEARCH)
        try:
            self.search_page.refresh()
        except (RuntimeError, AttributeError):
            pass

    def show_stats(self) -> None:
        self.setCurrentIndex(self.STATS)

    def show_novedades(self) -> None:
        self.setCurrentIndex(self.NOVEDADES)
        try:
            self.novedades_page.refresh()
        except (RuntimeError, AttributeError):
            pass

    def show_downloads(self) -> None:
        self.setCurrentIndex(self.DOWNLOADS)
        try:
            self.downloads_page.refresh()
        except (RuntimeError, AttributeError):
            pass

    def alive_widgets(self) -> int:
        total = self.home.alive_widgets()
        for page in (
            self.movies_page,
            self.series_page,
            self.music_page,
            self.search_page,
            self.novedades_page,
            self.downloads_page,
        ):
            # HistoryListWidget no usa pool virtualizado: se ignora aquí.
            try:
                total += page.alive_widgets()
            except RuntimeError:
                pass
        return total
