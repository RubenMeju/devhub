"""Página Música de Ocio: biblioteca navegable sin modales.

Sustituye a la rejilla genérica de Películas para música:

- Biblioteca con sub-vistas Cantantes | Álbumes | Canciones |
  Colecciones (incluidas playlists .m3u), búsqueda local y orden.
- Página de cantante/colección en línea: portada, álbumes y sueltas.
- Página de álbum en línea: portada, metadatos y lista de canciones
  compacta (nº · título — artista · duración · ✓ escuchada).
- Migas de pan y "Volver" con historial; conserva el modelo al
  cambiar de vista (las páginas son widgets persistentes).

La página solo emite intenciones (reproducir pista/álbum/cantante,
añadir a la cola); la reproducción y la cola siguen viviendo en
``OcioTab`` (``ui/ocio_music.py``). Contrato compatible con
``_GridPage`` (``grid``, ``set_model``, ``refresh``, ``model_size``)
para ``OcioStack`` y la cancelación de suscripciones de imágenes.
"""

from __future__ import annotations

import logging
import unicodedata
from typing import Any

from PySide6.QtCore import QTimer, Qt, QSize, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ui.music_covers import placeholder_pixmap, rounded_cover_pixmap
from ui.ocio_empty import OcioEmptyState
from ui.player_time import format_time_ms
from ui.rail_widget import VirtualCardGrid
from ui.theme import (
    BORDER,
    OCIO_BG,
    OCIO_HOME_QSS,
    RAIL_CARD_WIDTH,
    SURFACE_ALT,
    TEXT,
)

logger = logging.getLogger(__name__)


def _initials(title: str) -> str:
    try:
        words = [w for w in str(title or "").replace("&", " ").split() if w]
        return "".join(w[0] for w in words[:2]).upper() or "♪"
    except Exception:  # noqa: BLE001 - nunca lanza
        return "♪"


def _fmt_duration(ms: Any) -> str:
    try:
        if isinstance(ms, int) and not isinstance(ms, bool) and ms > 0:
            return format_time_ms(ms)
    except Exception:  # noqa: BLE001 - nunca lanza
        pass
    return ""


def _tracks_duration(tracks: list[dict[str, Any]]) -> int | None:
    total = 0
    known = 0
    for t in tracks or []:
        d = t.get("duration_ms") if isinstance(t, dict) else None
        if isinstance(d, int) and not isinstance(d, bool) and d > 0:
            total += d
            known += 1
    return total if known else None


def _fold_search(text: str) -> str:
    """Minúsculas sin tildes para buscar («cancion» encuentra «Canción»)."""
    try:
        folded = unicodedata.normalize("NFKD", str(text or ""))
        ascii_txt = "".join(
            c for c in folded if not unicodedata.combining(c))
        return ascii_txt.lower()
    except Exception:  # noqa: BLE001 - nunca lanza
        return str(text or "").lower()


def _recent_ts_value(raw: Any) -> tuple[float, str]:
    """Clave comparable de una fecha ISO: (timestamp, texto).

    Comparar las ISO como strings (como antes) solo funciona si
    TODAS tienen idéntico formato; mezclas con/sin fracción o zona
    ordenaban mal en silencio. Parseo tolerante: naive = UTC,
    ilegible = (0, texto) para conservar el desempate léxico.
    """
    text = str(raw or "")
    if not text:
        return (0.0, "")
    try:
        from datetime import datetime, timezone

        parsed = datetime.fromisoformat(text)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return (parsed.timestamp(), text)
    except Exception:  # noqa: BLE001 - nunca lanza: queda el texto
        return (0.0, text)


def _recent_ts(item: dict[str, Any]) -> tuple[float, str]:
    """Última fecha de escucha legible del item, o (0.0, "") si ninguna."""
    try:
        best = _recent_ts_value(item.get("watched_at"))
        for t in (item.get("tracks") or []):
            if isinstance(t, dict):
                best = max(best, _recent_ts_value(t.get("watched_at")))
        for t in (item.get("loose_tracks") or []):
            if isinstance(t, dict):
                best = max(best, _recent_ts_value(t.get("watched_at")))
        for album in (item.get("albums") or []):
            if isinstance(album, dict):
                best = max(best, _recent_ts(album))
        return best
    except Exception:  # noqa: BLE001 - nunca lanza
        return (0.0, "")


def make_cover_label(title: str, cover_path: Any, size: int) -> QLabel:
    """Etiqueta de portada cuadrada: crop centrado + esquinas (helper único)."""
    label = QLabel()
    label.setFixedSize(size, size)
    label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    label.setStyleSheet(
        f"QLabel {{ background-color: {SURFACE_ALT}; border: 1px solid {BORDER};"
        f" border-radius: 12px; }}"
    )
    dpr = 1.0
    try:
        dpr = float(label.devicePixelRatioF()) or 1.0
    except Exception:  # noqa: BLE001 - DPR por defecto si Qt no lo da
        dpr = 1.0
    pixmap = None
    try:
        pixmap = rounded_cover_pixmap(cover_path, size, 12, dpr)
        if pixmap is None:
            pixmap = placeholder_pixmap(title, size, dpr)
    except Exception as exc:  # noqa: BLE001 - nunca rompe la página
        logger.debug("ui/music_page.py:make_cover_label fallo ignorado: %r", exc)
        pixmap = None
    if pixmap is not None and not pixmap.isNull():
        label.setPixmap(pixmap)
        label.setText("")
    else:
        label.setText(_initials(title))
        label.setStyleSheet(
            f"QLabel {{ background-color: {SURFACE_ALT}; color: {TEXT};"
            f" border: 1px solid {BORDER}; border-radius: 12px;"
            f" font-size: {max(20, size // 4)}px; font-weight: 800; }}"
        )
    return label


def _accent_button(text: str, tooltip: str) -> QPushButton:
    # Estilo global theme.py:148 (hover/pressed/disabled incluidos).
    btn = QPushButton(text)
    btn.setObjectName("primaryButton")
    btn.setToolTip(tooltip)
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    return btn


def _ghost_button(text: str, tooltip: str) -> QPushButton:
    btn = QPushButton(text)
    btn.setObjectName("ghostButton")
    btn.setToolTip(tooltip)
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    return btn


class MusicPage(QWidget):
    """Página completa de Música (biblioteca + artista + álbum)."""

    play_track_requested = Signal(dict)
    play_album_requested = Signal(dict)
    play_artist_requested = Signal(dict)
    enqueue_requested = Signal(dict)
    playlist_rename_requested = Signal(dict)
    playlist_delete_requested = Signal(dict)
    empty_action_requested = Signal(str)
    scan_music_requested = Signal()

    def __init__(self, image_service: Any | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ocioMusicPage")
        # Fondo oscuro propio: los textos usan tokens del tema oscuro.
        self.setStyleSheet(
            OCIO_HOME_QSS
            + f"\nQWidget#ocioMusicPage {{ background-color: {OCIO_BG}; }}"
        )
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._artists: list[dict[str, Any]] = []
        self._albums: list[dict[str, Any]] = []
        self._tracks: list[dict[str, Any]] = []
        self._collections: list[dict[str, Any]] = []
        self._watched: set[str] = set()
        self._now_path = ""
        self._now_playing = False
        self._view = "artists"
        self._sort = "az"
        self._search = ""
        self._search_raw = ""
        # Debounce de búsqueda: cada pulsación reconstruía la lista
        # completa (con iconos); con miles de pistas teclear era un
        # dolor. La vista se aplica 180 ms tras la última pulsación.
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(180)
        self._search_timer.timeout.connect(self._apply_view)
        self._history: list[tuple[str, dict[str, Any] | None]] = []
        self._current_artist: dict[str, Any] | None = None
        self._current_album: dict[str, Any] | None = None
        self._album_artist_ref: dict[str, Any] | None = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 12, 16, 16)
        outer.setSpacing(8)

        # Barra de navegación (solo en detalle): Volver + migas.
        self._crumb_bar = QWidget()
        crumb_layout = QHBoxLayout(self._crumb_bar)
        crumb_layout.setContentsMargins(0, 0, 0, 0)
        crumb_layout.setSpacing(8)
        self.btn_back = _ghost_button("‹ Volver", "Volver atrás")
        self.btn_back.clicked.connect(self.go_back)
        crumb_layout.addWidget(self.btn_back)
        self.crumb_label = QLabel("")
        self.crumb_label.setObjectName("musicCrumb")
        crumb_layout.addWidget(self.crumb_label)
        crumb_layout.addStretch(1)
        self._crumb_bar.setVisible(False)
        outer.addWidget(self._crumb_bar)

        self._stack = QStackedWidget()
        outer.addWidget(self._stack, 1)
        self._library_page = self._build_library_page(image_service)
        self._artist_page = self._build_artist_page()
        self._album_page = self._build_album_page()
        self._stack.addWidget(self._library_page)
        self._stack.addWidget(self._artist_page)
        self._stack.addWidget(self._album_page)
        self._stack.setCurrentWidget(self._library_page)

    # ------------------------------------------------------------------
    # Compatibilidad _GridPage (OcioStack / cancelación de imágenes)
    # ------------------------------------------------------------------
    @property
    def grid(self):  # noqa: D102 - atributo de compatibilidad
        return self._card_grid

    def set_model(self, items: list[dict[str, Any]]) -> None:
        """Compat: reparte por kind y delega en ``set_library``."""
        artists, albums, tracks, collections = [], [], [], []
        for item in items or []:
            if not isinstance(item, dict):
                continue
            kind = str(item.get("kind") or "")
            if kind == "musicartist":
                artists.append(item)
            elif kind == "musicdir":
                albums.append(item)
            elif kind in ("musiccollection", "musicplaylist"):
                collections.append(item)
            elif kind == "music":
                tracks.append(item)
            else:
                artists.append(item)
        self.set_library(artists=artists, albums=albums, tracks=tracks, collections=collections)

    def refresh(self) -> None:
        try:
            self._card_grid.refresh()
        except Exception:  # noqa: BLE001 - nunca lanza
            pass

    def set_scan_busy(self, busy: bool) -> None:
        """Refleja el escaneo musical manual en curso (botón cabecera)."""
        try:
            btn = getattr(self, "btn_scan_music", None)
            if btn is None:
                return
            btn.setEnabled(not bool(busy))
            btn.setText("Buscando música…" if busy else "🔄 Buscar música")
        except Exception:  # noqa: BLE001 - nunca lanza
            pass

    def model_size(self) -> int:
        return self._current_count

    def alive_widgets(self) -> int:
        try:
            return self._card_grid.alive_widgets()
        except Exception:  # noqa: BLE001 - nunca lanza
            return 0

    def set_watched_paths(self, paths: Any) -> None:
        try:
            self._watched = {str(p) for p in (paths or set())}
        except Exception:  # noqa: BLE001 - nunca lanza
            self._watched = set()

    def set_now_playing(self, path: Any, playing: bool) -> None:
        """Marca la pista en reproducción (▶ sonando / ❚❚ pausa)."""
        try:
            new_path = str(path or "")
            new_playing = bool(playing)
            if new_path == self._now_path and new_playing == self._now_playing:
                return
            self._now_path = new_path
            self._now_playing = new_playing
            self._refresh_now_markers()
        except Exception:  # noqa: BLE001 - nunca lanza
            pass

    def _refresh_now_markers(self) -> None:
        """Repinta solo el texto de las listas de canciones (sin rebuild)."""
        try:
            for attr in ("track_list", "_artist_loose_list", "_album_tracks_list"):
                widget = getattr(self, attr, None)
                if widget is None:
                    continue
                tracks = self._tracks_of(widget)  # type: ignore[arg-type]
                for i, track in enumerate(tracks):
                    item = widget.item(i)
                    if item is None:
                        continue
                    full = self._track_line(track, i)
                    item.setData(Qt.ItemDataRole.UserRole + 1, full)
                    item.setToolTip(full)
                    item.setText(self._elide_for_widget(widget, full))
        except Exception:  # noqa: BLE001 - nunca lanza
            pass

    def _elide_for_widget(self, widget: QListWidget, full: str) -> str:
        try:
            width = int(widget.width() or 0)
            if width <= 0 or not full:
                return full
            avail = max(40, width - 56)
            metrics = widget.fontMetrics()
            if metrics.horizontalAdvance(full) <= avail:
                return full
            # Elidir por la derecha cortaba el último segmento (la
            # duración " · 3:00" quedaba "3:…" con métricas anchas,
            # p. ej. Windows): se elide la cabecera y se conserva el
            # sufijo tras el último " · " (duración ± ✓) siempre que
            # quepa.
            head, sep, tail = str(full).rpartition(" · ")
            if sep and tail:
                suffix = sep + tail
                suffix_w = metrics.horizontalAdvance(suffix)
                if suffix_w < avail:
                    return metrics.elidedText(
                        head, Qt.TextElideMode.ElideRight, avail - suffix_w
                    ) + suffix
            return metrics.elidedText(full, Qt.TextElideMode.ElideRight, avail)
        except Exception:  # noqa: BLE001 - texto completo si falla
            return full

    def _fit_detail_labels(self) -> None:
        """Acota el alto de los títulos de detalle a su contenido.

        Sin esto, los QLabel con wordwrap dentro del scroll miden su
        alto al construirse (página oculta, ancho mínimo) y se quedan
        con ~300px vacíos empujando el resto de la página.
        """
        try:
            for attr in ("_artist_title", "_artist_sub",
                         "_artist_albums_title", "_artist_loose_title",
                         "_album_title", "_album_sub"):
                lbl = getattr(self, attr, None)
                if lbl is None:
                    continue
                try:
                    hint = int(lbl.sizeHint().height())
                    if lbl.wordWrap() and int(lbl.width() or 0) > 0:
                        hint = max(hint, int(lbl.heightForWidth(int(lbl.width()))))
                    lbl.setMaximumHeight(max(1, hint))
                except Exception:  # noqa: BLE001 - sin acotar si falla
                    continue
        except Exception:  # noqa: BLE001 - nunca lanza
            pass

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API
        try:
            super().resizeEvent(event)
        except Exception:  # noqa: BLE001 - nunca lanza
            pass
        self._fit_detail_labels()
        try:
            for attr in ("track_list", "_artist_loose_list", "_album_tracks_list"):
                widget = getattr(self, attr, None)
                if widget is None:
                    continue
                for row in range(widget.count()):
                    item = widget.item(row)
                    if item is None:
                        continue
                    full = str(item.data(Qt.ItemDataRole.UserRole + 1) or "")
                    if full:
                        item.setText(self._elide_for_widget(widget, full))
        except Exception:  # noqa: BLE001 - nunca lanza
            pass

    # ------------------------------------------------------------------
    # Datos
    # ------------------------------------------------------------------
    def set_library(
        self,
        *,
        artists: list[dict[str, Any]] | None = None,
        albums: list[dict[str, Any]] | None = None,
        tracks: list[dict[str, Any]] | None = None,
        collections: list[dict[str, Any]] | None = None,
    ) -> None:
        self._artists = [dict(a) for a in (artists or []) if isinstance(a, dict)]
        self._albums = [dict(a) for a in (albums or []) if isinstance(a, dict)]
        self._tracks = [dict(t) for t in (tracks or []) if isinstance(t, dict)]
        self._collections = [dict(c) for c in (collections or []) if isinstance(c, dict)]
        total_dur = _tracks_duration(self._tracks)
        parts = [
            f"{len(self._artists)} cantantes",
            f"{len(self._albums)} álbumes",
            f"{len(self._tracks)} canciones",
        ]
        if self._collections:
            parts.append(f"{len(self._collections)} colecciones")
        if total_dur:
            hours = total_dur // 3_600_000
            parts.append(f"{hours} h" if hours >= 10 else _fmt_duration(total_dur))
        self.stats_label.setText(" · ".join(parts))
        self._seg_artists.setText(f"Cantantes ({len(self._artists)})")
        self._seg_albums.setText(f"Álbumes ({len(self._albums)})")
        self._seg_tracks.setText(f"Canciones ({len(self._tracks)})")
        self._seg_collections.setText(f"Colecciones ({len(self._collections)})")
        self._seg_collections.setEnabled(bool(self._collections))
        is_empty = not (self._artists or self._albums or self._tracks or self._collections)
        self.empty_state.setVisible(is_empty)
        self._library_stack.setVisible(not is_empty)
        self._apply_view()
        self._refresh_view_empty()

    def _refresh_view_empty(self) -> None:
        """Muestra el vacío de la vista actual si el filtro deja 0."""
        try:
            lbl = getattr(self, "_view_empty_label", None)
            if lbl is None:
                return
            has_library = bool(
                self._artists or self._albums or self._tracks or self._collections)
            show = has_library and self._current_count == 0
            if show:
                if self._search:
                    shown = getattr(self, "_search_raw", "") or self._search
                    text = f"Sin resultados para «{shown}»."
                else:
                    text = {
                        "artists": "No hay cantantes en esta vista.",
                        "albums": "No hay álbumes en esta vista.",
                        "tracks": "No hay canciones en esta vista.",
                        "collections": "No hay colecciones en esta vista.",
                    }.get(self._view, "Sin elementos en esta vista.")
                lbl.setText(text)
            lbl.setVisible(show)
        except Exception:  # noqa: BLE001 - nunca lanza
            pass

    # ------------------------------------------------------------------
    # Biblioteca
    # ------------------------------------------------------------------
    def _build_library_page(self, image_service: Any) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        head = QHBoxLayout()
        head.setSpacing(8)
        title = QLabel("Música")
        title.setObjectName("musicPageTitle")
        head.addWidget(title)
        self.stats_label = QLabel("")
        self.stats_label.setObjectName("musicStats")
        head.addWidget(self.stats_label)
        head.addStretch(1)
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Buscar en mi música…")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setMaximumWidth(260)
        self.search_edit.textChanged.connect(self._on_search_changed)
        head.addWidget(self.search_edit)
        self.sort_combo = QComboBox()
        self.sort_combo.setToolTip("Orden de la lista")
        for label, key in (
            ("A–Z", "az"),
            ("Más canciones", "tracks"),
            ("Más álbumes", "albums"),
            ("Escuchados hace poco", "recent"),
        ):
            self.sort_combo.addItem(label, key)
        self.sort_combo.currentIndexChanged.connect(
            lambda _i: self._on_sort_changed()
        )
        head.addWidget(self.sort_combo)
        # Escaneo musical SOLO manual: la biblioteca se carga desde
        # caché al abrir y esto busca novedades cuando lo pulsas tú.
        self.btn_scan_music = _ghost_button(
            "🔄 Buscar música",
            "Escanea la carpeta de música en busca de novedades")
        self.btn_scan_music.setAccessibleName("Buscar música nueva")
        self.btn_scan_music.clicked.connect(
            lambda _=False: self.scan_music_requested.emit())
        head.addWidget(self.btn_scan_music)
        layout.addLayout(head)

        seg_frame = QFrame()
        seg_frame.setObjectName("segmentBar")
        seg_row = QHBoxLayout(seg_frame)
        seg_row.setContentsMargins(3, 3, 3, 3)
        seg_row.setSpacing(2)
        self._seg_group = QButtonGroup(self)
        self._seg_group.setExclusive(True)
        self._seg_artists = self._make_seg_button("Cantantes", "artists")
        self._seg_albums = self._make_seg_button("Álbumes", "albums")
        self._seg_tracks = self._make_seg_button("Canciones", "tracks")
        self._seg_collections = self._make_seg_button("Colecciones", "collections")
        for btn in (
            self._seg_artists, self._seg_albums, self._seg_tracks, self._seg_collections,
        ):
            seg_row.addWidget(btn)
            self._seg_group.addButton(btn)
        self._seg_artists.setChecked(True)
        seg_row.addStretch(1)
        layout.addWidget(seg_frame)
        self.search_edit.setAccessibleName("Buscar en mi música")
        self.sort_combo.setAccessibleName("Ordenar música")

        self._library_stack = QStackedWidget()
        _progress_of = None
        try:
            from ui.ocio_home import progress_percent

            _progress_of = progress_percent
        except Exception:  # noqa: BLE001 - sin barra de progreso si no carga
            _progress_of = None
        self._card_grid = VirtualCardGrid(
            card_width=RAIL_CARD_WIDTH,
            image_service=image_service,
            progress_of=_progress_of,
            square_cards=True,
            parent=page,
        )
        self._card_grid.clicked.connect(self._on_card_open)
        self._card_grid.card_double_clicked.connect(self._on_card_play)
        self._library_stack.addWidget(self._card_grid)

        self.track_list = QListWidget()
        self.track_list.setObjectName("musicTrackList")
        self.track_list.setAccessibleName("Lista de canciones")
        self._wire_track_menu(self.track_list)
        self.track_list.setToolTip("Doble clic o Enter reproduce la canción")
        self.track_list.itemActivated.connect(lambda it: self._on_track_list_double(it, self.track_list))
        self._library_stack.addWidget(self.track_list)
        self._current_count = 0
        layout.addWidget(self._library_stack, 1)
        # Vacío por vista (búsqueda/filtro sin resultados con biblioteca
        # no vacía): la biblioteca vacía sigue usando OcioEmptyState.
        self._view_empty_label = QLabel("")
        self._view_empty_label.setObjectName("musicEmptyView")
        self._view_empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._view_empty_label.setWordWrap(True)
        self._view_empty_label.setVisible(False)
        layout.addWidget(self._view_empty_label)

        self.empty_state = OcioEmptyState(
            title="No hay música en la biblioteca.",
            subtitle="",
            icon="🎵",
            primary_text="Abrir Ajustes…",
            secondary_text="Escanear ahora",
            parent=page,
        )
        self.empty_state.primary_clicked.connect(
            lambda: self.empty_action_requested.emit("music:primary")
        )
        self.empty_state.secondary_clicked.connect(
            lambda: self.empty_action_requested.emit("music:secondary")
        )
        self.empty_state.setVisible(False)
        layout.addWidget(self.empty_state)
        return page

    def _make_seg_button(self, text: str, view: str) -> QPushButton:
        btn = QPushButton(text)
        btn.setObjectName("segmentButton")
        btn.setCheckable(True)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setProperty("musicView", view)
        btn.clicked.connect(lambda _=False, v=view: self._set_view(v))
        return btn

    def _set_view(self, view: str) -> None:
        self._view = view
        for btn in self._seg_group.buttons():
            btn.setChecked(btn.property("musicView") == view)
        self._apply_view()

    def _on_search_changed(self, text: str) -> None:
        self._search_raw = str(text or "").strip()
        self._search = _fold_search(self._search_raw)
        self._search_timer.start()

    def _on_sort_changed(self) -> None:
        try:
            self._sort = str(self.sort_combo.currentData() or "az")
        except Exception:  # noqa: BLE001 - nunca lanza
            self._sort = "az"
        self._apply_view()

    def _matches(self, item: dict[str, Any]) -> bool:
        if not self._search:
            return True
        try:
            hay = _fold_search(" ".join(str(item.get(k) or "") for k in (
                "title", "artist", "album", "album_artist", "display_artist", "subtitle", "rel_dir", "genre",
            )))
            return self._search in hay
        except Exception:  # noqa: BLE001 - nunca lanza
            return False

    def _sorted(self, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        try:
            if self._sort == "tracks":
                return sorted(items, key=lambda a: (-int(a.get("track_count") or 0), str(a.get("title") or "").lower()))
            if self._sort == "albums":
                return sorted(items, key=lambda a: (-int(a.get("album_count") or 0), str(a.get("title") or "").lower()))
            if self._sort == "recent":
                return sorted(items, key=lambda a: _recent_ts(a), reverse=True)
        except Exception:  # noqa: BLE001 - nunca lanza: cae a A–Z
            pass
        return sorted(items, key=lambda a: str(a.get("title") or "").lower())

    def _apply_view(self) -> None:
        try:
            view = self._view
            if view == "tracks":
                tracks = self._sorted([t for t in self._tracks if self._matches(t)])
                self._fill_track_list(self.track_list, tracks)
                self._current_count = len(tracks)
                self._library_stack.setCurrentWidget(self.track_list)
                self._refresh_view_empty()
                return
            self._library_stack.setCurrentWidget(self._card_grid)
            if view == "albums":
                items = []
                for album in self._albums:
                    if not self._matches(album):
                        continue
                    clone = dict(album)
                    artist = str(album.get("artist") or "").strip()
                    count = int(album.get("track_count") or len(album.get("tracks") or []))
                    sub = f"🎵 {count} {'canción' if count == 1 else 'canciones'}"
                    clone["subtitle"] = f"{artist} · {sub}" if artist else sub
                    items.append(clone)
                items = self._sorted(items)
            elif view == "collections":
                items = self._sorted([c for c in self._collections if self._matches(c)])
            else:
                items = self._sorted([a for a in self._artists if self._matches(a)])
            self._current_count = len(items)
            self._card_grid.set_model(items)
            self._refresh_view_empty()
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/music_page.py:_apply_view fallo ignorado: %r", exc)

    # ------------------------------------------------------------------
    # Listas de canciones (compartida biblioteca/artista/álbum)
    # ------------------------------------------------------------------
    def _track_line(self, track: dict[str, Any], index: int) -> str:
        try:
            no = track.get("track_no")
            num = f"{int(no):02d}" if isinstance(no, int) else f"{index + 1:02d}"
        except Exception:  # noqa: BLE001 - nunca lanza
            num = f"{index + 1:02d}"
        title = str(track.get("title") or "Sin título")
        artist = str(track.get("artist") or track.get("album_artist") or track.get("display_artist") or "").strip()
        album = str(track.get("album") or "").strip()
        marker = ""
        try:
            _path = str(track.get("path") or "")
            if _path and _path == self._now_path:
                marker = "▶ " if self._now_playing else "❚❚ "
        except Exception:  # noqa: BLE001 - sin marcador si falla
            marker = ""
        text = f"{marker}{num} · {title}"
        if artist:
            text += f"  —  {artist}"
        if album:
            text += f" · {album}"
        dur = _fmt_duration(track.get("duration_ms"))
        if dur:
            text += f" · {dur}"
        if str(track.get("path") or "") in self._watched:
            text += "  ✓"
        return text

    def _fill_track_list(self, widget: QListWidget, tracks: list[dict[str, Any]]) -> None:
        widget.clear()
        stored = [dict(t) for t in (tracks or []) if isinstance(t, dict)]
        widget.setProperty("musicTracks", stored)
        try:
            widget.setIconSize(QSize(36, 36))
        except Exception:  # noqa: BLE001 - tamaño por defecto si falla
            pass
        try:
            from ui.music_covers import cover_icon
        except Exception:  # noqa: BLE001 - sin iconos si el helper no carga
            cover_icon = None  # type: ignore[assignment]
        dpr = 1.0
        try:
            dpr = float(widget.devicePixelRatioF()) or 1.0
        except Exception:  # noqa: BLE001 - DPR por defecto
            dpr = 1.0
        for i, track in enumerate(stored):
            full = self._track_line(track, i)
            item = QListWidgetItem(self._elide_for_widget(widget, full))
            item.setData(Qt.ItemDataRole.UserRole, i)
            item.setData(Qt.ItemDataRole.UserRole + 1, full)
            item.setToolTip(full)
            try:
                if cover_icon is not None:
                    icon = cover_icon(
                        str(track.get("cover") or track.get("poster") or ""),
                        32, dpr, blank=True)
                    if icon is not None:
                        item.setIcon(icon)
            except Exception:  # noqa: BLE001 - sin icono si la portada falla
                pass
            widget.addItem(item)

    def _tracks_of(self, widget: QListWidget) -> list[dict[str, Any]]:
        try:
            return list(widget.property("musicTracks") or [])
        except Exception:  # noqa: BLE001 - nunca lanza
            return []

    def _emit_play_track(self, widget: Any, track: dict[str, Any]) -> None:
        """Emite ``play_track_requested``; desde «Canciones» adjunta la
        lista visible (filtrada/ordenada) como ``_queue_context`` para
        que la cola siga los resultados en vez del álbum entero. El
        puente la consume y la retira del dict antes de usarlo."""
        try:
            payload = dict(track)
            if widget is getattr(self, "track_list", None) and self._view == "tracks":
                visible = [
                    dict(t) for t in self._tracks_of(widget)
                    if isinstance(t, dict)
                ]
                if len(visible) > 1:
                    payload["_queue_context"] = visible
            self.play_track_requested.emit(payload)
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/music_page.py:_emit_play_track fallo ignorado: %r", exc)

    def _wire_track_menu(self, widget: QListWidget) -> None:
        try:
            widget.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            widget.customContextMenuRequested.connect(
                lambda pos, w=widget: self._track_context_menu(w, pos))
        except Exception:  # noqa: BLE001 - sin menú si Qt no lo da
            pass

    def _track_context_menu(self, widget: QListWidget, pos: Any) -> None:
        try:
            item = widget.itemAt(pos)
            if item is None:
                return
            idx = int(item.data(Qt.ItemDataRole.UserRole))
            tracks = self._tracks_of(widget)
            if not (0 <= idx < len(tracks)):
                return
            track = dict(tracks[idx])
            menu = QMenu(widget)
            act_play = menu.addAction("Reproducir")
            act_enqueue = menu.addAction("Añadir a la cola")
            act_album = None
            album_name = str(track.get("album") or "").strip()
            rel_dir = str(track.get("rel_dir") or "")
            album_found = None
            # Por carpeta primero (misma fuente que agrupó el álbum);
            # el tag de álbum y el título visible limpio no suelen
            # coincidir literalmente, así que el título exacto dejaba
            # la opción sin aparecer. Respaldo: nombre plegado.
            if rel_dir:
                for cand in self._albums:
                    if str(cand.get("rel_dir") or "") == rel_dir:
                        album_found = cand
                        break
            if album_found is None and album_name:
                folded_album = _fold_search(album_name)
                for cand in self._albums:
                    if _fold_search(str(cand.get("title") or "")) == folded_album:
                        album_found = cand
                        break
            if album_found is not None:
                act_album = menu.addAction("Abrir álbum")
            artist_name = str(
                track.get("artist") or track.get("album_artist") or "").strip()
            act_artist = None
            artist_found = None
            if artist_name:
                folded_artist = _fold_search(artist_name)
                for cand in list(self._artists) + list(self._collections):
                    cand_title = str(cand.get("title") or "")
                    if cand_title == artist_name or (
                        folded_artist
                        and _fold_search(cand_title) == folded_artist
                    ):
                        artist_found = cand
                        break
                if artist_found is not None:
                    act_artist = menu.addAction("Abrir cantante")
            chosen = menu.exec(widget.viewport().mapToGlobal(pos))
            if chosen is act_play:
                self._emit_play_track(widget, track)
            elif chosen is act_enqueue:
                self.enqueue_requested.emit(dict(track))
            elif act_album is not None and chosen is act_album and album_found is not None:
                self.show_album(dict(album_found), artist=artist_found)
            elif act_artist is not None and chosen is act_artist and artist_found is not None:
                self.show_artist(dict(artist_found))
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/music_page.py:_track_context_menu fallo ignorado: %r", exc)

    def _on_track_list_double(self, item: QListWidgetItem, widget: Any = None) -> None:
        try:
            widget = widget or self.sender()
            if widget is None:
                return
            idx = int(item.data(Qt.ItemDataRole.UserRole))
            tracks = self._tracks_of(widget)  # type: ignore[arg-type]
            if 0 <= idx < len(tracks):
                self._emit_play_track(widget, tracks[idx])
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/music_page.py:_on_track_list_double fallo ignorado: %r", exc)

    # ------------------------------------------------------------------
    # Clics en tarjetas de la biblioteca
    # ------------------------------------------------------------------
    def _on_card_open(self, item: dict[str, Any]) -> None:
        try:
            kind = str(item.get("kind") or "")
            if kind in ("musicartist", "musiccollection", "musicplaylist"):
                self.show_artist(item)
            elif kind == "musicdir":
                self.show_album(item)
            elif kind == "music":
                self.play_track_requested.emit(dict(item))
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/music_page.py:_on_card_open fallo ignorado: %r", exc)

    def _on_card_play(self, item: dict[str, Any]) -> None:
        try:
            kind = str(item.get("kind") or "")
            if kind in ("musicartist", "musiccollection", "musicplaylist"):
                full = self._find_artist(item) or item
                self.play_artist_requested.emit(dict(full))
            elif kind == "musicdir":
                full = self._find_album(item) or item
                self.play_album_requested.emit(dict(full))
            elif kind == "music":
                self.play_track_requested.emit(dict(item))
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/music_page.py:_on_card_play fallo ignorado: %r", exc)

    def _find_artist(self, item: dict[str, Any]) -> dict[str, Any] | None:
        try:
            iid = str(item.get("id") or "")
            for cand in list(self._artists) + list(self._collections):
                if str(cand.get("id") or "") == iid:
                    return cand
        except Exception:  # noqa: BLE001 - nunca lanza
            pass
        return None

    def _find_album(self, item: dict[str, Any]) -> dict[str, Any] | None:
        try:
            iid = str(item.get("id") or "")
            rel = str(item.get("rel_dir") or "")
            for cand in self._albums:
                if str(cand.get("id") or "") == iid and str(cand.get("rel_dir") or "") == rel:
                    return cand
            for cand in self._albums:
                if str(cand.get("id") or "") == iid:
                    return cand
        except Exception:  # noqa: BLE001 - nunca lanza
            pass
        return None

    # ------------------------------------------------------------------
    # Página de artista / colección / playlist
    # ------------------------------------------------------------------
    def _build_artist_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        container = QWidget()
        lay = QVBoxLayout(container)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        lay.setAlignment(Qt.AlignmentFlag.AlignTop)

        head = QHBoxLayout()
        head.setSpacing(14)
        self._artist_cover_slot = QHBoxLayout()
        head.addLayout(self._artist_cover_slot)
        info = QVBoxLayout()
        info.setSpacing(4)
        self._artist_title = QLabel("")
        self._artist_title.setWordWrap(True)
        self._artist_title.setObjectName("musicDetailTitle")
        # Sin esto el QLabel expanding absorbe el alto del scroll.
        self._artist_title.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        info.addWidget(self._artist_title)
        self._artist_sub = QLabel("")
        self._artist_sub.setWordWrap(True)
        self._artist_sub.setObjectName("musicDetailSub")
        self._artist_sub.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        info.addWidget(self._artist_sub)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        self._btn_artist_play = _accent_button("▶ Reproducir todo", "Reproduce todo el cantante en orden")
        self._btn_artist_play.clicked.connect(
            lambda _=False: self._current_artist and self.play_artist_requested.emit(dict(self._current_artist))
        )
        actions.addWidget(self._btn_artist_play)
        self._btn_artist_enqueue = _ghost_button("+ Cola", "Añade todo a la cola")
        self._btn_artist_enqueue.clicked.connect(
            lambda _=False: self._current_artist and self.enqueue_requested.emit(dict(self._current_artist))
        )
        actions.addWidget(self._btn_artist_enqueue)
        self._btn_playlist_rename = _ghost_button(
            "Renombrar lista", "Renombrar esta playlist en el disco")
        self._btn_playlist_rename.clicked.connect(
            lambda _=False: self._current_artist and self.playlist_rename_requested.emit(dict(self._current_artist))
        )
        actions.addWidget(self._btn_playlist_rename)
        self._btn_playlist_delete = _ghost_button(
            "Borrar lista", "Borrar esta playlist del disco")
        self._btn_playlist_delete.clicked.connect(
            lambda _=False: self._current_artist and self.playlist_delete_requested.emit(dict(self._current_artist))
        )
        actions.addWidget(self._btn_playlist_delete)
        actions.addStretch(1)
        info.addLayout(actions)
        head.addLayout(info, 1)
        lay.addLayout(head)

        self._artist_albums_title = QLabel("Álbumes")
        self._artist_albums_title.setObjectName("musicSectionLabel")
        self._artist_albums_title.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        lay.addWidget(self._artist_albums_title)
        self._artist_albums_list = QListWidget()
        self._artist_albums_list.setObjectName("musicAlbumList")
        self._artist_albums_list.setIconSize(QSize(36, 36))
        self._artist_albums_list.setToolTip("Doble clic o Enter abre el álbum")
        self._artist_albums_list.itemActivated.connect(self._on_artist_album_double)
        lay.addWidget(self._artist_albums_list)

        self._artist_loose_title = QLabel("Sueltas")
        self._artist_loose_title.setObjectName("musicSectionLabel")
        self._artist_loose_title.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        lay.addWidget(self._artist_loose_title)
        self._artist_loose_list = QListWidget()
        self._artist_loose_list.setObjectName("musicTrackList")
        self._wire_track_menu(self._artist_loose_list)
        self._artist_loose_list.setToolTip("Doble clic o Enter reproduce la canción")
        self._artist_loose_list.itemActivated.connect(lambda it: self._on_track_list_double(it, self._artist_loose_list))
        lay.addWidget(self._artist_loose_list)

        self._artist_empty = QLabel("Este cantante no tiene canciones reproducibles.")
        self._artist_empty.setObjectName("musicEmptyView")
        lay.addWidget(self._artist_empty)
        scroll.setWidget(container)
        layout.addWidget(scroll, 1)
        return page

    def show_artist(self, artist: dict[str, Any]) -> None:
        """Muestra la página del cantante/colección (en línea)."""
        try:
            full = self._find_artist(artist) or artist
            if not isinstance(full, dict):
                return
            self._push_history()
            self._current_artist = dict(full)
            self._current_album = None
            title = str(full.get("title") or "Cantante")
            # Portada
            self._clear_layout(self._artist_cover_slot)
            self._artist_cover_slot.addWidget(
                make_cover_label(title, full.get("cover") or full.get("poster"), 168)
            )
            self._artist_title.setText(title)
            sub = str(full.get("subtitle") or "")
            dur = full.get("duration_ms")
            if not dur:
                all_tracks = list(full.get("loose_tracks") or [])
                for album in (full.get("albums") or []):
                    if isinstance(album, dict):
                        all_tracks.extend(album.get("tracks") or [])
                dur = _tracks_duration(all_tracks)  # type: ignore[arg-type]
            dur_text = _fmt_duration(dur)
            self._artist_sub.setText(f"{sub} · {dur_text}" if dur_text and sub else (sub or dur_text))
            # Gestionar la playlist solo cuando la página ES una
            # (cantantes/colecciones no tienen fichero que tocar).
            _is_playlist = (
                str(full.get("kind") or "") == "musicplaylist"
                and bool(full.get("source_path"))
            )
            for _btn in (self._btn_playlist_rename, self._btn_playlist_delete):
                try:
                    _btn.setVisible(_is_playlist)
                except Exception:  # noqa: BLE001 - nunca lanza
                    pass
            # Álbumes
            albums = [dict(a) for a in (full.get("albums") or []) if isinstance(a, dict)]
            # Resolver álbumes completos desde la biblioteca si faltan pistas.
            resolved_albums = []
            for album in albums:
                found = self._find_album(album)
                resolved_albums.append(found if found is not None else album)
            self._artist_albums_list.clear()
            self._artist_albums_list.setProperty("musicAlbums", resolved_albums)
            for i, album in enumerate(resolved_albums):
                year = album.get("album_year")
                count = int(album.get("track_count") or len(album.get("tracks") or []))
                text = f"📁 {album.get('title') or 'Álbum'}"
                if isinstance(year, int) and not isinstance(year, bool):
                    text += f" · {year}"
                text += f" · 🎵 {count} {'canción' if count == 1 else 'canciones'}"
                item = QListWidgetItem(text)
                item.setData(Qt.ItemDataRole.UserRole, i)
                item.setData(Qt.ItemDataRole.UserRole + 1, text)
                item.setToolTip(text)
                try:
                    from ui.music_covers import cover_icon

                    _dpr = 1.0
                    try:
                        _dpr = float(self._artist_albums_list.devicePixelRatioF()) or 1.0
                    except Exception:  # noqa: BLE001 - DPR por defecto
                        _dpr = 1.0
                    _icon = cover_icon(
                        str(album.get("cover") or album.get("poster") or ""),
                        32, _dpr, blank=True)
                    if _icon is not None:
                        item.setIcon(_icon)
                except Exception:  # noqa: BLE001 - sin icono si falla la portada
                    pass
                self._artist_albums_list.addItem(item)
            loose = [dict(t) for t in (full.get("loose_tracks") or []) if isinstance(t, dict)]
            self._fill_track_list(self._artist_loose_list, loose)
            self._artist_albums_title.setVisible(bool(resolved_albums))
            self._artist_albums_list.setVisible(bool(resolved_albums))
            self._artist_loose_title.setVisible(bool(loose))
            self._artist_loose_list.setVisible(bool(loose))
            self._artist_empty.setVisible(not resolved_albums and not loose)
            # Listas dentro del scroll: altura explícita según filas para
            # que no colapsen ni empujen el resto de la página.
            for _lst in (self._artist_albums_list, self._artist_loose_list):
                _rows = _lst.count()
                _lst.setFixedHeight(min(max(36, _rows * 38), 320) if _rows else 0)
            _total_tracks = len(loose) + sum(
                int(a.get("track_count") or len(a.get("tracks") or []))
                for a in resolved_albums)
            self._btn_artist_play.setEnabled(_total_tracks > 0)
            self._btn_artist_enqueue.setEnabled(_total_tracks > 0)
            icon = "📁" if str(full.get("kind") or "") == "musiccollection" else "🎤"
            self.crumb_label.setText(f"Música  /  {icon} {title}")
            self._crumb_bar.setVisible(True)
            self._stack.setCurrentWidget(self._artist_page)
            self._fit_detail_labels()
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/music_page.py:show_artist fallo ignorado: %r", exc)

    def _on_artist_album_double(self, item: QListWidgetItem) -> None:
        try:
            idx = int(item.data(Qt.ItemDataRole.UserRole))
            albums = list(self._artist_albums_list.property("musicAlbums") or [])
            if 0 <= idx < len(albums):
                self.show_album(albums[idx], artist=self._current_artist)
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/music_page.py:_on_artist_album_double fallo ignorado: %r", exc)

    # ------------------------------------------------------------------
    # Página de álbum
    # ------------------------------------------------------------------
    def _build_album_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        head = QHBoxLayout()
        head.setSpacing(14)
        self._album_cover_slot = QHBoxLayout()
        head.addLayout(self._album_cover_slot)
        info = QVBoxLayout()
        info.setSpacing(4)
        self._album_title = QLabel("")
        self._album_title.setWordWrap(True)
        self._album_title.setObjectName("musicDetailTitle")
        self._album_title.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        info.addWidget(self._album_title)
        self._album_artist_btn = _ghost_button("", "Ver el cantante")
        self._album_artist_btn.setObjectName("musicAlbumArtistBtn")
        # Ancho al texto: sin esto el botón-enlace ocupa toda la columna
        # y su borde de foco se ve como una píldora vacía.
        self._album_artist_btn.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        self._album_artist_btn.clicked.connect(self._on_album_artist_clicked)
        info.addWidget(
            self._album_artist_btn, 0,
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self._album_sub = QLabel("")
        self._album_sub.setWordWrap(True)
        self._album_sub.setObjectName("musicDetailSub")
        self._album_sub.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        info.addWidget(self._album_sub)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        self._btn_album_play = _accent_button("▶ Reproducir álbum", "Reproduce el álbum en orden")
        self._btn_album_play.clicked.connect(
            lambda _=False: self._current_album and self.play_album_requested.emit(dict(self._current_album))
        )
        actions.addWidget(self._btn_album_play)
        self._btn_album_enqueue = _ghost_button("+ Cola", "Añade el álbum a la cola")
        self._btn_album_enqueue.clicked.connect(
            lambda _=False: self._current_album and self.enqueue_requested.emit(dict(self._current_album))
        )
        actions.addWidget(self._btn_album_enqueue)
        actions.addStretch(1)
        info.addLayout(actions)
        head.addLayout(info, 1)
        layout.addLayout(head)
        self._album_tracks_list = QListWidget()
        self._album_tracks_list.setObjectName("musicTrackList")
        self._wire_track_menu(self._album_tracks_list)
        self._album_tracks_list.setToolTip("Doble clic o Enter reproduce la canción")
        self._album_tracks_list.itemActivated.connect(lambda it: self._on_track_list_double(it, self._album_tracks_list))
        layout.addWidget(self._album_tracks_list, 1)
        return page

    def _on_album_artist_clicked(self) -> None:
        try:
            target = self._album_artist_ref
            if isinstance(target, dict) and target:
                self.show_artist(target)
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/music_page.py:_on_album_artist_clicked fallo ignorado: %r", exc)

    def show_album(self, album: dict[str, Any], artist: dict[str, Any] | None = None) -> None:
        """Muestra la página del álbum (en línea)."""
        try:
            full = self._find_album(album) or album
            if not isinstance(full, dict):
                return
            self._push_history()
            self._current_album = dict(full)
            title = str(full.get("title") or "Álbum")
            self._clear_layout(self._album_cover_slot)
            self._album_cover_slot.addWidget(
                make_cover_label(title, full.get("cover") or full.get("poster"), 180)
            )
            self._album_title.setText(title)
            # Artista del álbum: el pasado, el votado en el dict o el
            # resuelto desde la biblioteca por artist_key.
            artist_ref: dict[str, Any] | None = None
            artist_name = ""
            if isinstance(artist, dict) and artist:
                artist_ref = self._find_artist(artist) or artist
                artist_name = str(artist_ref.get("title") or "")
            if not artist_name:
                artist_name = str(full.get("artist") or "")
            if artist_name and not artist_ref:
                akey = str(full.get("artist_key") or "")
                for cand in list(self._artists) + list(self._collections):
                    if str(cand.get("artist_key") or "") == akey:
                        artist_ref = cand
                        artist_name = str(cand.get("title") or artist_name)
                        break
            self._album_artist_ref = artist_ref
            self._album_artist_btn.setText(f"🎤 {artist_name}" if artist_name else "")
            self._album_artist_btn.setVisible(bool(artist_name and artist_ref is not None))
            tracks = [dict(t) for t in (full.get("tracks") or []) if isinstance(t, dict)]
            count = len(tracks)
            year = full.get("album_year")
            if not isinstance(year, int) or isinstance(year, bool):
                years = [t.get("year") for t in tracks if isinstance(t.get("year"), int)]
                year = max(set(years), key=years.count) if years else None
            dur_text = _fmt_duration(_tracks_duration(tracks))
            meta = []
            if isinstance(year, int) and not isinstance(year, bool):
                meta.append(str(year))
            meta.append(f"🎵 {count} {'canción' if count == 1 else 'canciones'}")
            if dur_text:
                meta.append(dur_text)
            rel = str(full.get("rel_dir") or "")
            if rel:
                meta.append(rel)
            self._album_sub.setText(" · ".join(meta))
            self._fill_track_list(self._album_tracks_list, tracks)
            self._btn_album_play.setEnabled(len(tracks) > 0)
            self._btn_album_enqueue.setEnabled(len(tracks) > 0)
            crumb = "Música"
            if artist_name:
                crumb += f"  /  {artist_name}"
            crumb += f"  /  📁 {title}"
            self.crumb_label.setText(crumb)
            self._crumb_bar.setVisible(True)
            self._stack.setCurrentWidget(self._album_page)
            self._fit_detail_labels()
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/music_page.py:show_album fallo ignorado: %r", exc)

    # ------------------------------------------------------------------
    # Navegación
    # ------------------------------------------------------------------
    def _clear_layout(self, layout: QHBoxLayout) -> None:
        try:
            while layout.count():
                item = layout.takeAt(0)
                widget = item.widget()
                if widget is not None:
                    widget.deleteLater()
        except Exception:  # noqa: BLE001 - nunca lanza
            pass

    def _push_history(self) -> None:
        try:
            current = self._stack.currentWidget()
            if current is self._library_page:
                self._history.append(("library", None))
            elif current is self._artist_page and self._current_artist is not None:
                self._history.append(("artist", dict(self._current_artist)))
            elif current is self._album_page and self._current_album is not None:
                self._history.append(("album", dict(self._current_album)))
        except Exception:  # noqa: BLE001 - nunca lanza
            pass

    def show_library(self) -> None:
        try:
            self._history.clear()
            self._current_artist = None
            self._current_album = None
            self._crumb_bar.setVisible(False)
            self._stack.setCurrentWidget(self._library_page)
            self.refresh()
        except Exception:  # noqa: BLE001 - nunca lanza
            pass

    def go_back(self) -> None:
        """Vuelve al estado anterior (biblioteca/artista) si lo hay."""
        try:
            if not self._history:
                self.show_library()
                return
            kind, payload = self._history.pop()
            if kind == "library" or payload is None:
                self._current_artist = None
                self._current_album = None
                self._crumb_bar.setVisible(False)
                self._stack.setCurrentWidget(self._library_page)
                self.refresh()
            elif kind == "artist":
                # Restaurar sin apilar de nuevo.
                current_artist, current_album = self._current_artist, self._current_album
                self._current_artist, self._current_album = current_artist, current_album
                self._restore_artist(payload)
            elif kind == "album":
                self._restore_album(payload)
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/music_page.py:go_back fallo ignorado: %r", exc)

    def _restore_artist(self, artist: dict[str, Any]) -> None:
        saved = list(self._history)
        self._history = []
        # show_artist apila el estado actual; lo deshacemos tras restaurar.
        self.show_artist(artist)
        self._history = saved

    def _restore_album(self, album: dict[str, Any]) -> None:
        saved = list(self._history)
        self._history = []
        self.show_album(album)
        self._history = saved

    def current_view(self) -> str:
        """Nombre de la vista visible (tests/diagnóstico)."""
        try:
            current = self._stack.currentWidget()
            if current is self._artist_page:
                return "artist"
            if current is self._album_page:
                return "album"
        except Exception:  # noqa: BLE001 - nunca lanza
            pass
        return "library"
