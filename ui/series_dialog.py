"""Diálogo de ficha para una serie completa: temporadas y episodios.

Estilo Netflix: cabecera con póster/sinopsis + selector horizontal de
temporadas (píldoras con scroll, sin botones de overflow de tabs) + lista
vertical de episodios con número grande, título, estado, barra de
progreso y botón de reproducción.
"""

from __future__ import annotations

import logging

from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, Signal, QUrl
from PySide6.QtGui import QDesktopServices, QImage, QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from core.media_manager import show_search_title
from core.tmdb_provider import TmdbContext
from ui.media_detail_dialog import MediaDetailFetchThread
from ui.theme import (
    ACCENT,
    ACCENT_HOVER,
    BG,
    BORDER,
    BORDER_LIGHT,
    SUCCESS,
    SURFACE,
    SURFACE_ALT,
    SURFACE_HOVER,
    TEXT,
    TEXT_MUTED,
)


logger = logging.getLogger(__name__)


def _episode_state(ep: dict[str, Any], watched_paths: set[str]) -> tuple[str, int | None]:
    """(etiqueta, percent|None) para un episodio.

    - ``en_progreso`` -> ("Continuar · NN%", percent)
    - ``vista`` o ruta ya vista -> ("✓ Visto", percent o None)
    - resto -> ("· Sin ver", None)
    """
    try:
        from core.history_progress import movie_progress

        info = movie_progress(ep.get("progress_ms"), ep.get("duration_ms"), ep.get("watched_at"))
        state = info.get("state")
        percent = info.get("percent")
        if state == "en_progreso" and isinstance(percent, int):
            return (f"Continuar · {percent}%", percent)
        if state == "vista":
            return ("✓ Visto", percent if isinstance(percent, int) else None)
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("ui/series_dialog.py:_episode_state fallo ignorado: %r", exc)
    if str(ep.get("path") or "") in watched_paths:
        return ("✓ Visto", None)
    return ("· Sin ver", None)


class _EpisodeCard(QFrame):
    """Fila de episodio estilo Netflix: número + info + progreso + play."""

    play_clicked = Signal(dict)
    send_clicked = Signal(dict)

    def __init__(
        self,
        ep: dict[str, Any],
        watched_paths: set[str],
        is_resume: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._ep = dict(ep)
        self.setObjectName("episodeCard")
        if is_resume:
            self.setProperty("resume", "true")
        self.setStyleSheet(
            f"""
            QFrame#episodeCard {{
                background-color: {SURFACE};
                border: 1px solid {BORDER};
                border-radius: 10px;
            }}
            QFrame#episodeCard[resume="true"] {{
                border: 1px solid {ACCENT};
            }}
            QLabel#epNumber {{
                color: {TEXT_MUTED};
                font-size: 26px;
                font-weight: 800;
            }}
            QLabel#epTitle {{
                color: {TEXT};
                font-size: 14px;
                font-weight: 700;
            }}
            QLabel#epSub {{
                color: {TEXT_MUTED};
                font-size: 12px;
            }}
            QLabel#epStateSeen {{
                color: {SUCCESS};
                font-size: 12px;
                font-weight: 700;
            }}
            QLabel#epStateResume {{
                color: {ACCENT};
                font-size: 12px;
                font-weight: 700;
            }}
            QLabel#epStateTodo {{
                color: {TEXT_MUTED};
                font-size: 12px;
            }}
            """
        )
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(14)

        number = ep.get("episode")
        num = QLabel(str(number) if number is not None else "–")
        num.setObjectName("epNumber")
        num.setFixedWidth(44)
        num.setAlignment(Qt.AlignmentFlag.AlignCenter | Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(num)

        mid = QVBoxLayout()
        mid.setContentsMargins(0, 0, 0, 0)
        mid.setSpacing(4)
        title = str(
            ep.get("episode_title") or (f"Episodio {number}" if number is not None else "Episodio")
        )
        title_label = QLabel(title)
        title_label.setObjectName("epTitle")
        title_label.setWordWrap(True)
        title_label.setToolTip(str(ep.get("path") or ""))
        mid.addWidget(title_label)

        label = str(ep.get("episode_label") or "")
        state_text, percent = _episode_state(ep, watched_paths)
        if label:
            sub = QLabel(f"{label}  ·  {state_text}")
        else:
            sub = QLabel(state_text)
        sub.setObjectName("epSub")
        sub.setWordWrap(True)
        if state_text.startswith("✓"):
            sub.setObjectName("epStateSeen")
        elif state_text.startswith("Continuar"):
            sub.setObjectName("epStateResume")
        else:
            sub.setObjectName("epStateTodo")
        mid.addWidget(sub)

        if percent is not None:
            bar = QProgressBar()
            bar.setRange(0, 100)
            bar.setValue(int(percent))
            bar.setTextVisible(False)
            bar.setFixedHeight(5)
            bar.setStyleSheet(
                f"""
                QProgressBar {{
                    background-color: {SURFACE_ALT};
                    border: none;
                    border-radius: 2px;
                }}
                QProgressBar::chunk {{
                    background-color: {ACCENT};
                    border-radius: 2px;
                }}
                """
            )
            mid.addWidget(bar)

        layout.addLayout(mid, 1)

        state_text_only, _ = _episode_state(ep, watched_paths)
        btn = QPushButton("▶ Continuar" if state_text_only.startswith("Continuar") else "▶ Ver")
        if is_resume or state_text_only.startswith("Continuar"):
            btn.setObjectName("primary")
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setFixedHeight(34)
        btn.clicked.connect(lambda _checked=False, e=dict(ep): self.play_clicked.emit(e))
        layout.addWidget(btn)
        self._play_btn = btn

        # Descargadas: enviar el episodio a la carpeta de series.
        self._send_btn = QPushButton("➡")
        self._send_btn.setToolTip("Enviar este episodio a la carpeta de series")
        self._send_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._send_btn.setFixedHeight(34)
        self._send_btn.clicked.connect(lambda _checked=False, e=dict(ep): self.send_clicked.emit(e))
        is_download = isinstance(ep, dict) and ep.get("source") == "downloads"
        self._send_btn.setVisible(bool(is_download))
        layout.addWidget(self._send_btn)

    def episode(self) -> dict[str, Any]:
        return dict(self._ep)


class SeriesDetailDialog(QDialog):
    """Ficha de serie con sinopsis de TMDB y episodios por temporada.

    ``show`` es el dict de grupo de ``build_series_groups``: title, poster,
    year, seasons {n: [episodios]}, episode_count, show_key.
    """

    play_requested = Signal(dict)  # emits the episode dict
    poster_redownload_requested = Signal(dict)  # emits the show dict
    send_requested = Signal(dict)  # Descargadas: emits the episode dict
    send_show_requested = Signal(dict)  # Descargadas: emits the show dict

    def __init__(
        self,
        show: dict[str, Any],
        tmdb: TmdbContext | None,
        tmdb_status: str = "ok",
        watched_paths: set[str] | None = None,
        parent: QWidget | None = None,
        worker_registry=None,
    ):
        super().__init__(parent)
        self._show = show
        self._tmdb = tmdb
        self._tmdb_status = tmdb_status
        self._worker_registry = worker_registry
        self._watched_paths: set[str] = set(watched_paths or set())
        self._title = str(show.get("title") or "")
        self._local_poster = show.get("poster")
        self._fetch_thread: MediaDetailFetchThread | None = None
        # Handles QMetaObject.Connection de ready/error/stale del hilo
        # en curso. La desconexión es SIEMPRE por handle
        # (QObject.disconnect(handle)): disconnect(callable) drena el
        # refcount de True en PySide6 6.12.0/CPython 3.10 hasta SIGABRT.
        self._fetch_conns: list = []
        # Compatibilidad: antes eran QTableWidget por temporada.
        self._tables: list = []
        # Temporadas ordenadas + selección actual (estilo Netflix).
        try:
            seasons = show.get("seasons") or {}
            self._seasons_sorted: list[int] = sorted(seasons)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/series_dialog.py:<módulo> fallo ignorado: %r", exc)
            self._seasons_sorted = []
        self._current_season: int | None = None
        self._season_buttons: dict[int, QPushButton] = {}
        self._episode_rows: list[_EpisodeCard] = []

        self.setWindowTitle(self._title)
        self.setModal(True)
        self.setMinimumSize(960, 680)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._build_ui()
        self._fetch_details()

    # ------------------------------------------------------------------
    # UI
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        self.setStyleSheet(f"""
            QDialog {{
                background-color: {BG};
                color: {TEXT};
            }}
            QLabel#title {{
                font-size: 24px;
                font-weight: 800;
                color: {TEXT};
            }}
            QLabel#meta {{
                color: {TEXT_MUTED};
                font-size: 13px;
            }}
            QLabel#overview {{
                color: {TEXT};
                font-size: 13px;
                line-height: 1.5;
            }}
            QLabel#genre {{
                color: {TEXT_MUTED};
                font-size: 12px;
                padding: 3px 8px;
                background-color: {SURFACE_ALT};
                border-radius: 10px;
            }}
            QLabel#sectionCaption {{
                color: {TEXT};
                font-size: 15px;
                font-weight: 800;
            }}
            QLabel#seasonCount {{
                color: {TEXT_MUTED};
                font-size: 12px;
            }}
            QPushButton {{
                background-color: {SURFACE_ALT};
                color: {TEXT};
                border: 1px solid {BORDER};
                border-radius: 8px;
                padding: 9px 18px;
                font-weight: 600;
                font-size: 12px;
            }}
            QPushButton:hover {{
                background-color: {SURFACE_HOVER};
                border-color: {BORDER_LIGHT};
            }}
            QPushButton#primary {{
                background-color: {ACCENT};
                color: #08111c;
                border-color: {ACCENT};
            }}
            QPushButton#primary:hover {{
                background-color: {ACCENT_HOVER};
                border-color: {ACCENT_HOVER};
            }}
            QPushButton#seasonPill {{
                background-color: {SURFACE_ALT};
                border: 1px solid {BORDER};
                border-radius: 14px;
                padding: 7px 16px;
                font-weight: 700;
                font-size: 12px;
                color: {TEXT_MUTED};
            }}
            QPushButton#seasonPill:hover {{
                color: {TEXT};
                border-color: {BORDER_LIGHT};
            }}
            QPushButton#seasonPill:checked {{
                background-color: {ACCENT};
                color: #08111c;
                border-color: {ACCENT};
            }}
        """)

        main = QHBoxLayout(self)
        main.setContentsMargins(0, 0, 0, 0)
        main.setSpacing(0)

        # Columna izquierda: póster + meta
        self.left_widget = QWidget()
        self.left_widget.setFixedWidth(300)
        self.left_widget.setStyleSheet(
            f"background-color: {SURFACE}; border-right: 1px solid {BORDER};"
        )
        left_layout = QVBoxLayout(self.left_widget)
        left_layout.setContentsMargins(16, 16, 16, 16)
        left_layout.setSpacing(12)

        self.poster_label = QLabel()
        self.poster_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.poster_label.setFixedSize(264, 396)
        self.poster_label.setStyleSheet(f"background-color: {SURFACE_ALT}; border-radius: 8px;")
        left_layout.addWidget(self.poster_label, alignment=Qt.AlignmentFlag.AlignHCenter)

        self.meta_label = QLabel("")
        self.meta_label.setObjectName("meta")
        self.meta_label.setWordWrap(True)
        self.meta_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        left_layout.addWidget(self.meta_label)
        left_layout.addStretch(1)

        main.addWidget(self.left_widget)

        # Columna derecha
        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(24, 20, 24, 20)
        right_layout.setSpacing(10)

        self.title_label = QLabel(self._title)
        self.title_label.setObjectName("title")
        self.title_label.setWordWrap(True)
        right_layout.addWidget(self.title_label)

        self.genres_widget = QWidget()
        self.genres_layout = QHBoxLayout(self.genres_widget)
        self.genres_layout.setContentsMargins(0, 0, 0, 0)
        self.genres_layout.setSpacing(6)
        right_layout.addWidget(self.genres_widget)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setMaximumHeight(96)
        scroll.setStyleSheet("QScrollArea { border: none; background: transparent; }")
        self.overview_label = QLabel("")
        self.overview_label.setObjectName("overview")
        self.overview_label.setWordWrap(True)
        self.overview_label.setAlignment(Qt.AlignmentFlag.AlignTop)
        scroll.setWidget(self.overview_label)
        right_layout.addWidget(scroll)

        # Botones principales
        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)

        self.btn_play = QPushButton("▶ Continuar")
        self.btn_play.setObjectName("primary")
        self.btn_play.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_play.clicked.connect(self._on_continue)
        btn_row.addWidget(self.btn_play)

        self.btn_folder = QPushButton("📁 Carpeta")
        self.btn_folder.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_folder.clicked.connect(self._on_folder)
        btn_row.addWidget(self.btn_folder)

        self.btn_poster = QPushButton("🔄 Póster")
        self.btn_poster.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_poster.clicked.connect(self._on_redownload)
        btn_row.addWidget(self.btn_poster)

        self.btn_send_show = QPushButton("➡ Enviar serie a Series")
        self.btn_send_show.setToolTip(
            "Copiar todos los episodios a la carpeta de series (Serie/T1, T2…)"
        )
        self.btn_send_show.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_send_show.clicked.connect(self._on_send_show)
        is_download = isinstance(self._show, dict) and self._show.get("source") == "downloads"
        self.btn_send_show.setVisible(bool(is_download))
        btn_row.addWidget(self.btn_send_show)

        btn_row.addStretch(1)
        right_layout.addLayout(btn_row)

        # ---- Selector de temporadas estilo Netflix ----
        head_row = QHBoxLayout()
        head_row.setSpacing(8)
        section = QLabel("Episodios")
        section.setObjectName("sectionCaption")
        head_row.addWidget(section)
        self.season_count_label = QLabel("")
        self.season_count_label.setObjectName("seasonCount")
        head_row.addWidget(self.season_count_label)
        head_row.addStretch(1)
        right_layout.addLayout(head_row)

        # Píldoras con scroll horizontal: todas las temporadas siempre
        # accesibles sin botón de overflow (el problema de los tabs).
        self.season_scroll = QScrollArea()
        self.season_scroll.setFixedHeight(46)
        self.season_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.season_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.season_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.season_scroll.setWidgetResizable(True)
        self.season_strip = QWidget()
        self.season_layout = QHBoxLayout(self.season_strip)
        self.season_layout.setContentsMargins(0, 2, 0, 2)
        self.season_layout.setSpacing(8)
        self.season_layout.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.season_scroll.setWidget(self.season_strip)
        right_layout.addWidget(self.season_scroll)
        self._build_season_pills()

        # ---- Lista de episodios (scroll vertical) ----
        self.episodes_scroll = QScrollArea()
        self.episodes_scroll.setWidgetResizable(True)
        self.episodes_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.episodes_container = QWidget()
        self.episodes_layout = QVBoxLayout(self.episodes_container)
        self.episodes_layout.setContentsMargins(0, 4, 4, 4)
        self.episodes_layout.setSpacing(10)
        self.episodes_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.episodes_scroll.setWidget(self.episodes_container)
        right_layout.addWidget(self.episodes_scroll, 1)

        main.addWidget(right, 1)

        # Temporada inicial: la del episodio a reanudar (p. ej. T7 si
        # estabas en S07E24), no siempre la primera.
        initial: int | None = None
        try:
            resume = self._first_unwatched()
            _season = resume.get("season") if resume is not None else None
            if _season is not None and _season in self._seasons_sorted:
                initial = int(_season)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/series_dialog.py:_build_ui fallo ignorado: %r", exc)
            initial = None
        if initial is None and self._seasons_sorted:
            initial = self._seasons_sorted[0]
        self._set_season(initial, rebuild_pills=False)
        self._update_continue_button()
        self._update_season_count()

    # -- Temporadas: píldoras ----------------------------------------
    def _build_season_pills(self) -> None:
        # Limpia por si se reconstruye.
        while self.season_layout.count():
            item = self.season_layout.takeAt(0)
            w = item.widget() if item is not None else None
            if w is not None:
                w.deleteLater()
        self._season_buttons = {}
        seasons: dict[int, list[dict[str, Any]]] = self._show.get("seasons") or {}
        for season in self._seasons_sorted:
            try:
                count = len(seasons.get(season) or [])
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/series_dialog.py:_build_season_pills fallo ignorado: %r", exc)
                count = 0
            pill = QPushButton(f"T{season} · {count}" if count else f"T{season}")
            pill.setToolTip(f"Temporada {season} ({count} episodios)")
            pill.setObjectName("seasonPill")
            pill.setCheckable(True)
            pill.setCursor(Qt.CursorShape.PointingHandCursor)
            pill.clicked.connect(lambda _checked=False, s=season: self._set_season(s))
            self.season_layout.addWidget(pill)
            self._season_buttons[season] = pill
        self.season_layout.addStretch(1)

    def _update_season_count(self) -> None:
        try:
            total = sum(len(v) for v in (self._show.get("seasons") or {}).values())
            self.season_count_label.setText(
                f"{len(self._seasons_sorted)} temporadas · {total} episodios"
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/series_dialog.py:_update_season_count fallo ignorado: %r", exc)

    def _set_season(self, season: int | None, rebuild_pills: bool = True) -> None:
        if season is None:
            return
        if season not in self._seasons_sorted:
            return
        self._current_season = season
        for s, btn in self._season_buttons.items():
            try:
                btn.setChecked(s == season)
            except RuntimeError:
                pass
        self._rebuild_episode_list()
        # Arriba de la lista al cambiar de temporada.
        try:
            self.episodes_scroll.verticalScrollBar().setValue(0)
        except RuntimeError:
            pass

    # -- Episodios: tarjetas -----------------------------------------
    def _episodes_of_current(self) -> list[dict[str, Any]]:
        seasons: dict[int, list[dict[str, Any]]] = self._show.get("seasons") or {}
        if self._current_season is None:
            return []
        return list(seasons.get(self._current_season) or [])

    def _rebuild_episode_list(self) -> None:
        while self.episodes_layout.count():
            item = self.episodes_layout.takeAt(0)
            w = item.widget() if item is not None else None
            if w is not None:
                try:
                    w.deleteLater()
                except RuntimeError:
                    pass
        self._episode_rows = []
        resume = None
        try:
            resume = self._first_unwatched()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/series_dialog.py:_rebuild_episode_list fallo ignorado: %r", exc)
            resume = None
        resume_path = str((resume or {}).get("path") or "")
        for ep in self._episodes_of_current():
            try:
                card = _EpisodeCard(
                    ep,
                    self._watched_paths,
                    is_resume=bool(resume_path and str(ep.get("path") or "") == resume_path),
                    parent=self.episodes_container,
                )
                card.play_clicked.connect(self._play_episode)
                card.send_clicked.connect(self.send_requested.emit)
                self.episodes_layout.addWidget(card)
                self._episode_rows.append(card)
            except RuntimeError:
                continue
        if not self._episode_rows:
            empty = QLabel("Sin episodios en esta temporada.")
            empty.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 13px; padding: 12px;")
            self.episodes_layout.addWidget(empty)

    # ------------------------------------------------------------------
    # Playback
    # ------------------------------------------------------------------
    def _ordered_episodes(self) -> list[dict[str, Any]]:
        seasons: dict[int, list[dict[str, Any]]] = self._show.get("seasons") or {}
        ordered: list[dict[str, Any]] = []
        for season in sorted(seasons):
            ordered.extend(seasons[season])
        return ordered

    def _first_unwatched(self) -> dict[str, Any] | None:
        # "Continuar" debe reanudar el episodio a medias antes que el
        # primer episodio nunca abierto (antes siempre devolvía p. ej.
        # S01E07 aunque se estuviera viendo S07E24, porque el episodio
        # en curso ya estaba en ``_watched_paths`` y se saltaba).
        try:
            from core.history_progress import select_resume_episode
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/series_dialog.py:_first_unwatched fallo ignorado: %r", exc)
            select_resume_episode = None  # type: ignore[assignment]
        try:
            if callable(select_resume_episode):
                return select_resume_episode(self._ordered_episodes(), self._watched_paths)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/series_dialog.py:_first_unwatched fallo ignorado: %r", exc)
        for ep in self._ordered_episodes():
            if str(ep.get("path") or "") not in self._watched_paths:
                return ep
        ordered = self._ordered_episodes()
        return ordered[0] if ordered else None

    def _update_continue_button(self) -> None:
        ep = self._first_unwatched()
        if ep is None:
            self.btn_play.setEnabled(False)
            self.btn_play.setText("▶ Sin episodios")
            return
        label = ep.get("episode_label") or ""
        try:
            from core.history_progress import episode_in_progress as _in_prog

            resuming = bool(_in_prog(ep))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/series_dialog.py:_update_continue_button fallo ignorado: %r", exc)
            # Fallback sin helper: a medias se detecta por progreso.
            try:
                from core.history_progress import movie_progress as _mp

                resuming = (
                    _mp(
                        ep.get("progress_ms"),
                        ep.get("duration_ms"),
                        ep.get("watched_at"),
                    ).get("state")
                    == "en_progreso"
                )
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/series_dialog.py:_update_continue_button fallo ignorado: %r", exc)
                resuming = str(ep.get("path") or "") not in self._watched_paths
        # En progreso -> "Continuar"; primer visionado o re-visionado ->
        # "Ver". Antes la etiqueta se decidía solo por pertenencia al
        # historial, así que un episodio a medias mostraba "Ver".
        self.btn_play.setText(f"▶ Continuar: {label}" if resuming else f"▶ Ver: {label}")

    def _on_continue(self) -> None:
        ep = self._first_unwatched()
        if ep is not None:
            self._play_episode(ep)

    def _play_episode(self, ep: dict[str, Any]) -> None:
        self.play_requested.emit(ep)

    def _on_send_show(self) -> None:
        self.send_show_requested.emit(dict(self._show))

    def refresh_watched(self, watched_paths: set[str]) -> None:
        """Refresh ✓ marks after playback (called by the parent tab)."""
        self._watched_paths = set(watched_paths)
        self._rebuild_episode_list()
        self._update_continue_button()

    # ------------------------------------------------------------------
    # TMDB details
    # ------------------------------------------------------------------
    def _fetch_details(self) -> None:
        if self._local_poster:
            pix = QPixmap(self._local_poster)
            if not pix.isNull():
                pix = pix.scaled(
                    264,
                    396,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
                self.poster_label.setPixmap(pix)

        seasons: dict[int, list[dict[str, Any]]] = self._show.get("seasons") or {}
        total = sum(len(eps) for eps in seasons.values())
        self.meta_label.setText(f"📺 {len(seasons)} temporadas · {total} episodios")

        if self._tmdb is None:
            if self._tmdb_status == "missing":
                self.overview_label.setText(
                    "Sin sinopsis disponible (no hay clave TMDB en la bóveda). "
                    "Puedes descargar el póster con «🔄 Póster»."
                )
            else:
                self.overview_label.setText(
                    "Sin sinopsis disponible (desbloquea la Bóveda para ver la información online)."
                )
            return

        self.overview_label.setText("Cargando información de TMDB…")

        thread = MediaDetailFetchThread(
            self._tmdb, "series", show_search_title(self._title), None, self
        )
        self._drop_fetch_conns()
        try:
            self._fetch_conns = [
                thread.ready.connect(self._on_details_ready),
                thread.error.connect(self._on_details_error),
                thread.stale.connect(self._on_details_stale),
            ]
        except RuntimeError:
            self._fetch_conns = []
        if self._worker_registry is not None:
            try:
                if not self._worker_registry.track(thread):
                    # Registro en drenaje: no iniciar el hilo (H-2C-03).
                    thread.deleteLater()
                    self.overview_label.setText(
                        "Sesión de bóveda cambiada; esta ficha usa contenido local."
                    )
                    return
            except RuntimeError:
                pass
        # Retención fuerte local hasta finished (vale también sin registro).
        self._retain_fetch_thread(thread)
        thread.start()

    def _retain_fetch_thread(self, thread) -> None:
        """Conserva la referencia fuerte hasta ``finished`` (H-2C-02).

        Garantiza la supervivencia del objeto Python incluso con
        ``worker_registry=None``. Al terminar, se libera la referencia
        y se programa ``deleteLater``.
        """
        if thread is None:
            return
        self._fetch_thread = thread
        try:
            thread.finished.connect(self._on_fetch_finished)
        except RuntimeError:
            pass
        try:
            thread.finished.connect(thread.deleteLater)
        except RuntimeError:
            pass

    def _on_fetch_finished(self) -> None:
        """Libera la referencia fuerte retenida hasta la finalización."""
        thread = self.sender()
        if thread is None or thread is self._fetch_thread:
            self._fetch_thread = None

    def _abort_fetch(self) -> None:
        """Cancela el fetch y desvincula el hilo (Fase 2C, C2). Idempotente.

        Desvincula con ``setParent(None)`` para que la destrucción del
        diálogo no destruya el QThread en marcha; la referencia fuerte
        se conserva hasta ``finished`` y ``deleteLater`` solo se programa
        entonces. Sin esperas en GUI.
        """
        thread = self._fetch_thread
        if thread is None:
            return
        try:
            thread.abort()
        except RuntimeError:
            pass
        # Desconexión por handle (nunca por callable): conserva la
        # semántica (los slots dejan de recibir) sin tocar refcounts.
        self._drop_fetch_conns()
        try:
            thread.setParent(None)
        except RuntimeError:
            pass

    def _drop_fetch_conns(self) -> None:
        """Desconecta por handle las señales del fetch en curso (idempotente).

        Seguro si el hilo ya terminó o fue destruido: Qt retira las
        conexiones al destruirse y ``QObject.disconnect(handle)`` sobre
        un handle inválido es un no-op.
        """
        from PySide6.QtCore import QObject as _QObject

        conns, self._fetch_conns = list(self._fetch_conns), []
        for conn in conns:
            try:
                _QObject.disconnect(conn)
            except (RuntimeError, TypeError, AttributeError):
                pass

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt API
        self._abort_fetch()
        super().closeEvent(event)

    def reject(self) -> None:  # noqa: N802 - Qt API
        self._abort_fetch()
        super().reject()

    def _on_details_ready(
        self, details: dict[str, Any], poster: QImage | None, backdrop: QImage | None
    ) -> None:
        if details.get("error"):
            self.overview_label.setText(f"No se pudo obtener información: {details['error']}")
            return
        # QImage (worker) -> QPixmap (hilo GUI, este método). El
        # backdrop no se pinta en esta ficha; se convierte igual para
        # dejar un contrato único con MediaDetailFetchThread.
        poster_pix = (
            QPixmap.fromImage(poster) if poster is not None and not poster.isNull() else None
        )

        title = details.get("title", self._title)
        self.title_label.setText(title)
        self.setWindowTitle(title)

        meta_parts = []
        if details.get("year"):
            meta_parts.append(str(details["year"]))
        if details.get("rating") is not None:
            meta_parts.append(f"★ {details['rating']:.1f}")
        seasons: dict[int, list[dict[str, Any]]] = self._show.get("seasons") or {}
        total = sum(len(eps) for eps in seasons.values())
        meta_parts.append(f"{len(seasons)} temp. · {total} ep.")
        self.meta_label.setText(" · ".join(meta_parts))

        for i in reversed(range(self.genres_layout.count())):
            item = self.genres_layout.itemAt(i)
            w = item.widget() if item is not None else None
            if w is not None:
                w.deleteLater()
        for g in details.get("genres", [])[:6]:
            chip = QLabel(g)
            chip.setObjectName("genre")
            chip.setStyleSheet(
                f"color: {TEXT}; font-size: 12px; padding: 3px 8px; background-color: {SURFACE_ALT}; border-radius: 10px;"
            )
            self.genres_layout.addWidget(chip)
        self.genres_layout.addStretch(1)

        overview = details.get("overview", "")
        self.overview_label.setText(overview if overview else "Sin sinopsis disponible.")

        if poster_pix is not None and not poster_pix.isNull() and not self._local_poster:
            self.poster_label.setPixmap(poster_pix)

    def _on_details_error(self, msg: str) -> None:
        self.overview_label.setText(f"Error al cargar detalles: {msg}")

    def _on_details_stale(self, reason: str) -> None:
        if reason == "interrupted":
            return
        self.overview_label.setText(
            "Sesión de bóveda cambiada; vuelve a abrir la ficha para ver la información online."
        )

    def _on_folder(self) -> None:
        ordered = self._ordered_episodes()
        if ordered:
            QDesktopServices.openUrl(
                QUrl.fromLocalFile(str(Path(str(ordered[0].get("path", ""))).parent))
            )

    def _on_redownload(self) -> None:
        self.poster_redownload_requested.emit(self._show)
        self.accept()
