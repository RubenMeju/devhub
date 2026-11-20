"""Home cinematográfico de Ocio (Fase 1): héroe + filas + stack de vistas.

- ``OcioHomeView``: scroll vertical con ``HeroBanner`` y ``RailWidget``
  por colección. Los rails se reutilizan por ``row_id`` (sin reconstruir
  al alternar vistas) y solo existen para filas con contenido.
- ``OcioStack``: páginas persistentes Inicio | Películas | Series |
  Buscar. Cambiar de vista no reconstruye nada: conserva modelos, widgets
  y posiciones de scroll.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QLabel,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from core.row_model import item_id_of as _row_item_id
from ui.hero_banner import HeroBanner
from ui.rail_widget import RailWidget, VirtualCardGrid
from ui.theme import BG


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
    for page_attr in ("movies_page", "series_page", "search_page", "mylist_page"):
        try:
            page = getattr(stack, page_attr, None)
            grid = getattr(page, "grid", None)
            cards = list(getattr(getattr(grid, "_pool", None), "_cards", []) or [])
        except (RuntimeError, AttributeError, TypeError):
            continue
        visited += _cancel(cards)
    return visited


def refresh_mylist_context(
    stack: Any,
    *,
    is_member: Any = None,
    on_add: Any = None,
    on_remove: Any = None,
) -> int:
    """Conecta el menú contextual de Mi lista en tarjetas (Fase 2A).

    Recorre rails del Home y parrillas (incluida Mi lista) y arma en cada
    tarjeta un menú con «Añadir a Mi lista» o «Quitar de Mi lista» según
    ``is_member(item)``. Idempotente por tarjeta (atributo
    ``_mylist_ctx``): no duplica conexiones aunque los pools creen
    tarjetas nuevas entre llamadas. No altera clic simple ni doble clic.
    Devuelve el número de tarjetas cableadas en esta llamada.
    """
    from PySide6.QtCore import Qt

    if stack is None or not callable(is_member):
        return 0
    wired = 0

    def _item_for(pool: Any, owner: Any, card: Any) -> dict[str, Any] | None:
        # Lectura en vivo: _bound_items se reasigna en cada layout.
        try:
            pool_cards = list(getattr(pool, "_cards", []) or [])
            bound = list(getattr(owner, "_bound_items", []) or [])
        except (RuntimeError, AttributeError, TypeError):
            return None
        try:
            index = pool_cards.index(card)
        except (ValueError, TypeError):
            return None
        if 0 <= index < len(bound):
            item = bound[index]
            return dict(item) if isinstance(item, dict) else None
        return None

    def _wire(pool: Any, owner: Any) -> None:
        nonlocal wired
        try:
            from PySide6.QtWidgets import QMenu
        except ImportError:
            return
        try:
            cards = list(getattr(pool, "_cards", []) or [])
        except (RuntimeError, AttributeError, TypeError):
            return
        for card in cards:
            try:
                if getattr(card, "_mylist_ctx", False):
                    continue
                card._mylist_ctx = True
                card.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)

                def _show(pos: Any, _card: Any = card) -> None:
                    try:
                        item = _item_for(pool, owner, _card)
                    except RuntimeError:
                        return
                    if not item:
                        return
                    try:
                        member = bool(is_member(item))
                    except Exception:
                        return
                    try:
                        menu = QMenu(_card)
                        if member:
                            action = menu.addAction("Quitar de Mi lista")
                            if callable(on_remove):
                                action.triggered.connect(lambda _=False, _it=dict(item): on_remove(_it))
                        else:
                            action = menu.addAction("Añadir a Mi lista")
                            if callable(on_add):
                                action.triggered.connect(lambda _=False, _it=dict(item): on_add(_it))
                        menu.exec(_card.mapToGlobal(pos))
                    except RuntimeError:
                        pass

                # Conexión normal (sin UniqueConnection: PySide6 lo rechaza
                # para callables Python con solo un aviso, sin excepción).
                # La idempotencia la garantiza el atributo _mylist_ctx.
                try:
                    card.customContextMenuRequested.connect(_show)
                except (RuntimeError, TypeError):
                    pass
                wired += 1
            except RuntimeError:
                continue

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
                _wire(getattr(rail, "_pool", None), rail)
            except (RuntimeError, AttributeError, TypeError):
                continue
    for page_attr in ("movies_page", "series_page", "search_page", "mylist_page"):
        try:
            grid = getattr(getattr(stack, page_attr, None), "grid", None)
            _wire(getattr(grid, "_pool", None), grid)
        except (RuntimeError, AttributeError, TypeError):
            continue
    return wired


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


class OcioHomeView(QWidget):
    """Página Inicio: héroe + rails automáticas."""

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
        self._rails: dict[str, RailWidget] = {}
        self._hero_item_id: str | None = None
        self._hero_poster: str | None = None
        self._hero_token: str | None = None
        self._hero_box: dict[str, Any] | None = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        outer.addWidget(self.scroll, 1)

        self.container = QWidget()
        # Selector cualificado (no universal): un background-color sin
        # selector actúa como ``*`` y pisaría el fondo de los botones
        # descendientes (p. ej. el fondo ACCENT de primaryButton, que
        # quedaba en BG con texto oscuro = ilegible).
        self.container.setObjectName("ocioHomeContainer")
        self.container.setStyleSheet(
            f"QWidget#ocioHomeContainer {{ background-color: {BG}; }}"
        )
        layout = QVBoxLayout(self.container)
        layout.setContentsMargins(16, 12, 16, 16)
        layout.setSpacing(18)

        self.hero = HeroBanner()
        self.hero.play_requested.connect(self.hero_play_requested.emit)
        self.hero.info_requested.connect(self.hero_info_requested.emit)
        layout.addWidget(self.hero)

        self.rows_container = QWidget()
        self.rows_layout = QVBoxLayout(self.rows_container)
        self.rows_layout.setContentsMargins(0, 0, 0, 0)
        self.rows_layout.setSpacing(18)
        self.rows_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        layout.addWidget(self.rows_container, 1)

        self.scroll.setWidget(self.container)

    # ------------------------------------------------------------------
    # API pública
    # ------------------------------------------------------------------
    def set_hero(self, item: dict[str, Any] | None, meta_line: str = "") -> None:
        self.hero.set_candidate(item, meta_line)
        if not item:
            self._cancel_hero_request()
            self._hero_item_id = None
            self._hero_poster = None
            # Fallback diseñado (nunca vacío): sin candidato no hay imagen.
            self.hero.set_artwork(None)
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
            return
        self._cancel_hero_request()
        self._hero_item_id = item_id
        self._hero_poster = str(poster)
        # Limpieza inmediata al cambiar de candidato: no se muestra arte
        # obsoleto bajo los nuevos textos (el fallback pinta hasta que
        # llegue el resultado asíncrono).
        self.hero.set_artwork(None)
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
        """Sincroniza rails por row_id: reutiliza, añade o retira."""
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
            rail.set_model(list(row.items))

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
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 16)
        layout.setSpacing(8)
        self.count_label = QLabel("")
        self.count_label.setStyleSheet("color: #9a9aa4; font-size: 12px;")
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

    def model_size(self) -> int:
        return self.grid.model_size()

    def alive_widgets(self) -> int:
        try:
            return self.grid.alive_widgets()
        except RuntimeError:
            return 0


class OcioStack(QStackedWidget):
    """Las cuatro vistas persisten: sin reconstrucción al alternar."""

    card_clicked = Signal(dict)
    card_double_clicked = Signal(dict)
    hero_play_requested = Signal(dict)
    hero_info_requested = Signal(dict)

    HOME, MOVIES, SERIES, SEARCH, MYLIST = 0, 1, 2, 3, 4

    def __init__(
        self,
        image_service: Any | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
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
        self.mylist_page = _GridPage(
            "Tu lista está vacía.\nUsa el menú contextual de una tarjeta para añadirla.",
            image_service,
            self,
        )
        self.mylist_page.card_clicked.connect(self.card_clicked.emit)
        self.mylist_page.card_double_clicked.connect(self.card_double_clicked.emit)
        self.addWidget(self.home)
        self.addWidget(self.movies_page)
        self.addWidget(self.series_page)
        self.addWidget(self.search_page)
        self.addWidget(self.mylist_page)
        self.setCurrentIndex(self.HOME)

    def show_home(self) -> None:
        self.setCurrentIndex(self.HOME)

    def show_movies(self) -> None:
        self.setCurrentIndex(self.MOVIES)

    def show_series(self) -> None:
        self.setCurrentIndex(self.SERIES)

    def show_search(self) -> None:
        self.setCurrentIndex(self.SEARCH)

    def show_mylist(self) -> None:
        self.setCurrentIndex(self.MYLIST)

    def alive_widgets(self) -> int:
        total = self.home.alive_widgets()
        for page in (self.movies_page, self.series_page, self.search_page, self.mylist_page):
            try:
                total += page.alive_widgets()
            except RuntimeError:
                pass
        return total
