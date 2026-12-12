"""Home cinematográfico de Ocio: fondo estrella + filas + stack de vistas.

- ``OcioHomeView``: el arte de la película estrella del día ocupa todo
  el fondo de la vista (pintado en ``paintEvent``, estilo plataforma de
  streaming) y las secciones (``RailWidget`` por colección) desfilan
  encima con fondo transparente. Arriba solo hay una cabecera compacta
  con el título de la estrella + acceso a su ficha (sin banner grande).
  Los rails se reutilizan por ``row_id`` y se reordenan según el orden
  canónico de las filas: Continuar viendo, Novedades, Descargadas,
  Películas, Series.
- ``OcioStack``: páginas persistentes Inicio | Películas | Series |
  Buscar | Estadísticas. Cambiar de vista no reconstruye nada: conserva modelos, widgets
  y posiciones de scroll.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from core.row_model import item_id_of as _row_item_id
from ui.hero_banner import HeroBanner
from ui.rail_widget import RailWidget, VirtualCardGrid
from ui.theme import OCIO_BG, OCIO_HOME_QSS, TEXT, TEXT_MUTED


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
    for page_attr in ("movies_page", "series_page", "search_page"):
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
        from core.history_progress import movie_progress

        info = movie_progress(
            item.get("progress_ms"), item.get("duration_ms"), item.get("watched_at")
        )
        if info.get("state") == "en_progreso" and isinstance(info.get("percent"), int):
            return int(info["percent"])
    except Exception:
        pass
    return None


class _SpotlightHeader(QWidget):
    """Cabecera compacta sobre el fondo estrella: kicker + título + meta.

    Transparente y de altura modesta: identifica la película del fondo
    sin ocupar una franja de banner. Para estrenos externos solo ofrece
    "Más información" (sin reproducción local); para biblioteca,
    Reproducir/Reanudar + información.
    """

    play_requested = Signal(dict)
    info_requested = Signal(dict)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ocioSpotlight")
        self._item: dict[str, Any] | None = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 6, 4, 2)
        layout.setSpacing(4)

        self.kicker_label = QLabel("")
        self.kicker_label.setStyleSheet(
            f"color: {TEXT_MUTED}; font-size: 11px; font-weight: 700;"
            " letter-spacing: 2px; background: transparent;"
        )
        layout.addWidget(self.kicker_label)

        self.title_label = QLabel("")
        self.title_label.setWordWrap(True)
        self.title_label.setStyleSheet(
            f"color: {TEXT}; font-size: 26px; font-weight: 800;"
            " background: transparent;"
        )
        layout.addWidget(self.title_label)

        self.meta_label = QLabel("")
        self.meta_label.setStyleSheet(
            f"color: {TEXT_MUTED}; font-size: 13px; background: transparent;"
        )
        layout.addWidget(self.meta_label)

        buttons = QHBoxLayout()
        buttons.setSpacing(10)
        self.btn_play = QPushButton("▶ Reproducir")
        self.btn_play.setObjectName("primaryButton")
        self.btn_play.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_play.clicked.connect(self._on_play)
        buttons.addWidget(self.btn_play)
        self.btn_info = QPushButton("ⓘ Más información")
        self.btn_info.setObjectName("ghostButton")
        self.btn_info.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_info.clicked.connect(self._on_info)
        buttons.addWidget(self.btn_info)
        buttons.addStretch(1)
        layout.addLayout(buttons)

    def set_candidate(self, item: dict[str, Any] | None, meta_line: str = "") -> None:
        """Refresca textos y botones según el candidato estrella."""
        self._item = dict(item) if isinstance(item, dict) else None
        if not self._item:
            self.kicker_label.setText("")
            self.title_label.setText("Tu cine en casa")
            self.meta_label.setText("")
            self.btn_play.setVisible(False)
            self.btn_info.setVisible(False)
            return
        self.btn_info.setVisible(True)
        title = str(self._item.get("title") or "Sin título")
        self.title_label.setText(title)
        self.meta_label.setText(meta_line)
        if self._item.get("external"):
            self.kicker_label.setText("★ PELÍCULA DEL DÍA · TMDB")
            self.btn_play.setVisible(False)
            return
        is_series = "seasons" in self._item
        self.kicker_label.setText(
            "SERIE DESTACADA" if is_series else "PELÍCULA DESTACADA"
        )
        try:
            progress = self._item.get("progress_ms")
            duration = self._item.get("duration_ms")
            resume = bool(progress) and bool(duration) and int(progress) > 0
        except (TypeError, ValueError):
            resume = False
        self.btn_play.setText("▶ Reanudar" if resume else "▶ Reproducir")
        self.btn_play.setVisible(True)

    def _on_play(self) -> None:
        if self._item is not None:
            self.play_requested.emit(dict(self._item))

    def _on_info(self) -> None:
        if self._item is not None:
            self.info_requested.emit(dict(self._item))


class OcioHomeView(QWidget):
    """Página Inicio: fondo estrella + cabecera compacta + rails."""

    card_clicked = Signal(dict)
    card_double_clicked = Signal(dict)
    hero_play_requested = Signal(dict)
    hero_info_requested = Signal(dict)

    def __init__(
        self,
        image_service: Any | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._image_service = image_service
        self.setObjectName("ocioHomeView")
        # El fondo lo pinta paintEvent (arte estrella a pantalla completa);
        # sin color de fondo en hoja para no taparlo.
        self._rails: dict[str, RailWidget] = {}
        self._hero_item_id: str | None = None
        self._hero_poster: str | None = None
        self._hero_token: str | None = None
        self._hero_box: dict[str, Any] | None = None
        self._bg_art: QPixmap | None = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        # Transparente: deja ver el fondo estrella pintado por la vista.
        # El viewport necesita paleta Base transparente + hoja propia;
        # solo autoFillBackground no evita que pinte el fondo.
        self.scroll.setStyleSheet(
            "QScrollArea { background: transparent; border: none; }"
        )
        try:
            from PySide6.QtGui import QColor as _QColor
            from PySide6.QtGui import QPalette as _QPalette

            viewport = self.scroll.viewport()
            viewport.setAutoFillBackground(False)
            palette = viewport.palette()
            palette.setColor(_QPalette.ColorRole.Base, _QColor(0, 0, 0, 0))
            viewport.setPalette(palette)
            viewport.setStyleSheet("background: transparent; border: none;")
        except RuntimeError:
            pass
        outer.addWidget(self.scroll, 1)

        self.container = QWidget()
        # Selector cualificado (no universal): un background-color sin
        # selector actúa como ``*`` y pisaría el fondo de los botones
        # descendientes (p. ej. el fondo ACCENT de primaryButton, que
        # quedaba en BG con texto oscuro = ilegible).
        self.container.setObjectName("ocioHomeContainer")
        self.container.setStyleSheet(
            "QWidget#ocioHomeContainer { background: transparent; }"
        )
        layout = QVBoxLayout(self.container)
        layout.setContentsMargins(16, 12, 16, 16)
        layout.setSpacing(18)

        # Cabecera compacta sobre el fondo (sin banner grande). El objeto
        # HeroBanner se conserva fuera del layout como receptor del
        # servicio de imágenes (cancelación por receptor) y por
        # compatibilidad con tests/herramientas que usan ``home.hero``.
        self.hero = HeroBanner(parent=self)
        self.hero.setVisible(False)
        self.spotlight = _SpotlightHeader(parent=self.container)
        self.spotlight.play_requested.connect(self.hero_play_requested.emit)
        self.spotlight.info_requested.connect(self.hero_info_requested.emit)
        layout.addWidget(self.spotlight)

        self.rows_container = QWidget()
        self.rows_container.setObjectName("ocioRowsContainer")
        self.rows_container.setStyleSheet(
            "QWidget#ocioRowsContainer { background: transparent; }"
        )
        self.rows_layout = QVBoxLayout(self.rows_container)
        self.rows_layout.setContentsMargins(0, 0, 0, 0)
        self.rows_layout.setSpacing(18)
        self.rows_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        layout.addWidget(self.rows_container, 1)

        self.scroll.setWidget(self.container)

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt API
        """Fondo estrella a pantalla completa + velos para legibilidad."""
        painter = QPainter(self)
        try:
            width = max(1, self.width())
            height = max(1, self.height())
            art = self._bg_art
            if art is not None and not art.isNull():
                scaled = art.scaled(
                    width,
                    height,
                    Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                    Qt.TransformationMode.SmoothTransformation,
                )
                x = max(0, (scaled.width() - width) // 2)
                y = max(0, (scaled.height() - height) // 2)
                painter.drawPixmap(0, 0, width, height, scaled, x, y, width, height)
                # Velo general + degradados superior/inferior: el fondo se
                # aprecia pero títulos y tarjetas siempre se leen.
                painter.fillRect(0, 0, width, height, QColor(0, 0, 0, 110))
                top = QLinearGradient(0, 0, 0, max(1, int(height * 0.35)))
                top.setColorAt(0.0, QColor(0, 0, 0, 200))
                top.setColorAt(1.0, QColor(0, 0, 0, 0))
                painter.fillRect(0, 0, width, max(1, int(height * 0.35)), top)
                bottom = QLinearGradient(
                    0, height, 0, height - max(1, int(height * 0.45))
                )
                bottom.setColorAt(0.0, QColor(0, 0, 0, 220))
                bottom.setColorAt(1.0, QColor(0, 0, 0, 0))
                painter.fillRect(
                    0, height - max(1, int(height * 0.45)),
                    width, max(1, int(height * 0.45)), bottom,
                )
            else:
                painter.fillRect(0, 0, width, height, QColor(OCIO_BG))
        finally:
            try:
                painter.end()
            except RuntimeError:
                pass

    # ------------------------------------------------------------------
    # API pública
    # ------------------------------------------------------------------
    def set_hero(self, item: dict[str, Any] | None, meta_line: str = "") -> None:
        self.hero.set_candidate(item, meta_line)
        try:
            self.spotlight.set_candidate(item, meta_line)
        except RuntimeError:
            pass
        if not item:
            self._cancel_hero_request()
            self._hero_item_id = None
            self._hero_poster = None
            # Fallback diseñado (nunca vacío): sin candidato no hay imagen.
            self.hero.set_artwork(None)
            self._bg_art = None
            self.update()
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
            self._bg_art = None
            self.update()
            return
        # Mismo héroe con la misma imagen ya vigente: solo se actualizaron
        # los textos; no se recarga ni se parpadea el arte.
        try:
            current = self.hero._artwork
            has_art = current is not None and not current.isNull()
        except (RuntimeError, AttributeError):
            has_art = False
        if (
            item_id == self._hero_item_id
            and poster == self._hero_poster
            and has_art
        ):
            # Textos ya refrescados arriba (spotlight + hero oculto).
            return
        self._cancel_hero_request()
        self._hero_item_id = item_id
        self._hero_poster = str(poster)
        # Limpieza inmediata al cambiar de candidato: no se muestra arte
        # obsoleto bajo los nuevos textos (el fallback pinta hasta que
        # llegue el resultado asíncrono).
        self.hero.set_artwork(None)
        self._bg_art = None
        self.update()
        box: dict[str, Any] = {"token": None}
        self._hero_box = box
        try:
            from functools import partial

            token = self._image_service.request(
                str(poster),
                1280,
                720,
                dpr=1.0,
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
            # Petición rechazada (fichero ausente/ilegible): el callback
            # nunca llegará; el fallback ya está pintado.
            self._hero_box = None
            self._hero_token = None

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
                    card_width=200,
                    image_service=self._image_service,
                    progress_of=progress_percent,
                    parent=self.rows_container,
                )
                rail.clicked.connect(self.card_clicked.emit)
                rail.card_double_clicked.connect(self.card_double_clicked.emit)
                self._rails[row.row_id] = rail
                self.rows_layout.addWidget(rail)
            rail.set_title(row.title)
            # La fila de estrenos lleva su origen TMDB a la vista.
            try:
                rail.set_badge("TMDB" if row.row_id == "novedades" else "")
            except (RuntimeError, AttributeError):
                pass
            rail.set_model(list(row.items))
        # Orden canónico (Continuar viendo, Novedades, Descargadas,
        # Películas, Series): las rails nuevas nacen al final; recolocar
        # según ``rows`` para que Novedades no quede abajo cuando llega
        # tarde (worker TMDB).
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

    # ------------------------------------------------------------------
    # Héroe asíncrono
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
            # El mismo arte viste todo el fondo de la vista.
            self._bg_art = pixmap
            self.update()
        except RuntimeError:
            pass


class _GridPage(QWidget):
    """Página con rejilla virtualizada y contador (Películas/Series/Buscar)."""

    card_clicked = Signal(dict)
    card_double_clicked = Signal(dict)

    def __init__(
        self,
        empty_text: str,
        image_service: Any | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._image_service = image_service
        self.setObjectName("ocioGridPage")
        self.setStyleSheet(OCIO_HOME_QSS)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 16)
        layout.setSpacing(8)
        self.count_label = QLabel("")
        self.count_label.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
        layout.addWidget(self.count_label)
        self.grid = VirtualCardGrid(
            card_width=200,
            image_service=image_service,
            progress_of=progress_percent,
            parent=self,
        )
        self.grid.clicked.connect(self.card_clicked.emit)
        self.grid.card_double_clicked.connect(self.card_double_clicked.emit)
        layout.addWidget(self.grid, 1)
        self._empty_text = empty_text

    def set_model(self, items: list[dict[str, Any]]) -> None:
        self.grid.set_model(items)
        count = self.grid.model_size()
        if count == 0:
            self.count_label.setText(self._empty_text)
        elif count == 1:
            self.count_label.setText("1 elemento")
        else:
            self.count_label.setText(f"{count} elementos")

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
    """Las cinco vistas persisten: sin reconstrucción al alternar."""

    card_clicked = Signal(dict)
    card_double_clicked = Signal(dict)
    hero_play_requested = Signal(dict)
    hero_info_requested = Signal(dict)

    HOME, MOVIES, SERIES, SEARCH, STATS = 0, 1, 2, 3, 4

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
        self.movies_page = _GridPage("No hay películas en la biblioteca.", image_service, self)
        self.movies_page.card_clicked.connect(self.card_clicked.emit)
        self.movies_page.card_double_clicked.connect(self.card_double_clicked.emit)
        self.series_page = _GridPage("No hay series en la biblioteca.", image_service, self)
        self.series_page.card_clicked.connect(self.card_clicked.emit)
        self.series_page.card_double_clicked.connect(self.card_double_clicked.emit)
        self.search_page = _GridPage("Sin resultados para la búsqueda.", image_service, self)
        self.search_page.card_clicked.connect(self.card_clicked.emit)
        self.search_page.card_double_clicked.connect(self.card_double_clicked.emit)
        from ui.stats_view import StatsView

        self.stats_page = StatsView(self)
        self.addWidget(self.home)
        self.addWidget(self.movies_page)
        self.addWidget(self.series_page)
        self.addWidget(self.search_page)
        self.addWidget(self.stats_page)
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

    def show_search(self) -> None:
        self.setCurrentIndex(self.SEARCH)
        try:
            self.search_page.refresh()
        except (RuntimeError, AttributeError):
            pass

    def show_stats(self) -> None:
        self.setCurrentIndex(self.STATS)

    def alive_widgets(self) -> int:
        total = self.home.alive_widgets()
        for page in (self.movies_page, self.series_page, self.search_page):
            try:
                total += page.alive_widgets()
            except RuntimeError:
                pass
        return total
