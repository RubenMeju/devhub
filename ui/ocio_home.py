"""Home de Ocio: fondo negro y stack.

- ``OcioHomeView``: fondo negro sólido y las filas de Inicio
  siempre visibles. Los rails se reutilizan por
  ``row_id`` y conservan su orden canónico.
- ``OcioStack``: páginas persistentes Inicio | Películas | Series |
  Música | Historial | Buscar | Estadísticas | Novedades | Descargadas.
  Cambiar de vista no reconstruye nada: conserva modelos, widgets y
  posiciones de scroll.
"""

from __future__ import annotations

import logging

from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ui.ocio_empty import OcioEmptyState
from ui.rail_widget import RailWidget, VirtualCardGrid
from ui.theme import (
    OCIO_BG,
    OCIO_HOME_QSS,
    RAIL_CARD_WIDTH,
    TEXT,
    TEXT_MUTED,
)


logger = logging.getLogger(__name__)
def cancel_stack_subscriptions(stack: Any, service: Any) -> int:
    """Cancela las suscripciones propias del stack de Ocio (Fase 1.1, P6).

    Recorre los rails del Home y parrillas de Películas/Series/Buscar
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
            elif cancel_one is not None:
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
    try:
        history_page = getattr(stack, "history_page", None)
        cancel_images = getattr(history_page, "cancel_image_requests", None)
        if history_page is not None and callable(cancel_images):
            cancel_images()
            visited += 1
    except (RuntimeError, AttributeError, TypeError):
        pass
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
                        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                            logger.debug("ui/ocio_home.py:progress_percent fallo ignorado: %r", exc)
                            continue
            return best
        if item.get("kind") == "musicartist":
            try:
                from core.history_progress import movie_progress as _mp
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_home.py:progress_percent fallo ignorado: %r", exc)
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
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/ocio_home.py:progress_percent fallo ignorado: %r", exc)
                    continue
            return best
        if isinstance(item.get("tracks"), list):
            best = None
            try:
                from core.history_progress import movie_progress as _mp
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_home.py:progress_percent fallo ignorado: %r", exc)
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
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/ocio_home.py:progress_percent fallo ignorado: %r", exc)
                    continue
            return best
        from core.history_progress import movie_progress

        info = movie_progress(
            item.get("progress_ms"), item.get("duration_ms"), item.get("watched_at")
        )
        if info.get("state") == "en_progreso" and isinstance(info.get("percent"), int):
            return int(info["percent"])
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("ui/ocio_home.py:progress_percent fallo ignorado: %r", exc)
    return None


class OcioHomeView(QWidget):
    """Página Inicio: fondo negro y rails."""

    card_clicked = Signal(dict)
    card_double_clicked = Signal(dict)
    more_requested = Signal(str)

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
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self._scroll = QScrollArea()
        self._scroll.setObjectName("ocioHomeScroll")
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setStyleSheet(OCIO_HOME_QSS)
        try:
            from PySide6.QtGui import QPalette as _QPalette

            viewport = self._scroll.viewport()
            viewport.setAutoFillBackground(True)
            palette = viewport.palette()
            base = QColor(OCIO_BG)
            palette.setColor(_QPalette.ColorRole.Base, base)
            palette.setColor(_QPalette.ColorRole.Window, base)
            viewport.setPalette(palette)
        except RuntimeError:
            pass
        outer.addWidget(self._scroll, 1)

        self.container = QWidget()
        self.container.setObjectName("ocioHomeContainer")
        self.container.setStyleSheet(OCIO_HOME_QSS)
        self.container.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        layout = QVBoxLayout(self.container)
        layout.setContentsMargins(16, 10, 16, 16)
        layout.setSpacing(14)

        self.rows_container = QWidget()
        self.rows_container.setObjectName("ocioRowsContainer")
        self.rows_container.setStyleSheet(OCIO_HOME_QSS)
        self.rows_container.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.rows_layout = QVBoxLayout(self.rows_container)
        self.rows_layout.setContentsMargins(0, 0, 0, 0)
        self.rows_layout.setSpacing(22)
        self.rows_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        layout.addWidget(self.rows_container, 1)

        self._scroll.setWidget(self.container)

    # ------------------------------------------------------------------
    # API pública
    # ------------------------------------------------------------------
    def set_rows(self, rows: list) -> None:
        """Sincroniza rails por row_id: reutiliza, añade, retira y ordena."""
        wanted = [row.row_id for row in rows if len(row.items) > 0]
        for row_id in list(self._rails):
            if row_id not in wanted:
                rail: RailWidget | None = self._rails.pop(row_id)
                if rail is None:
                    continue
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
                    square_cards=(row.row_id == "music"),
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
    home_more_requested = Signal(str)
    history_play_requested = Signal(dict)
    history_next_requested = Signal(dict)
    history_restart_requested = Signal(dict)
    history_mark_seen_requested = Signal(dict)
    history_delete_requested = Signal(list)
    history_restore_requested = Signal(list)
    history_clear_requested = Signal(str)
    history_home_requested = Signal()
    empty_action_requested = Signal(str)
    # Intenciones de la página Música dedicada (ui/music_page.py).
    music_play_track_requested = Signal(dict)
    music_play_album_requested = Signal(dict)
    music_play_artist_requested = Signal(dict)
    music_enqueue_requested = Signal(dict)
    scan_music_requested = Signal()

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
        from ui.music_page import MusicPage

        self.music_page = MusicPage(image_service=image_service, parent=self)
        self.music_page.play_track_requested.connect(self.music_play_track_requested.emit)
        self.music_page.play_album_requested.connect(self.music_play_album_requested.emit)
        self.music_page.play_artist_requested.connect(self.music_play_artist_requested.emit)
        self.music_page.enqueue_requested.connect(self.music_enqueue_requested.emit)
        self.music_page.scan_music_requested.connect(self.scan_music_requested.emit)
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
        from ui.history_view import HistoryView
        from ui.stats_view import StatsView

        self.history_page = HistoryView(image_service=image_service, parent=self)
        self.history_page.play_requested.connect(self.history_play_requested.emit)
        self.history_page.next_requested.connect(self.history_next_requested.emit)
        self.history_page.restart_requested.connect(self.history_restart_requested.emit)
        self.history_page.mark_seen_requested.connect(self.history_mark_seen_requested.emit)
        self.history_page.delete_requested.connect(self.history_delete_requested.emit)
        self.history_page.restore_requested.connect(self.history_restore_requested.emit)
        self.history_page.clear_requested.connect(self.history_clear_requested.emit)
        self.history_page.home_requested.connect(self.history_home_requested.emit)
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
            try:
                total += page.alive_widgets()
            except RuntimeError:
                pass
        try:
            total += int(self.history_page.alive_widgets())
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_home.py:alive_widgets fallo ignorado: %r", exc)
        return total
