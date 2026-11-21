"""Diálogo de ficha para una serie completa: temporadas y episodios."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, Signal, QUrl
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.media_manager import show_search_title
from core.tmdb_provider import TmdbContext
from ui.media_detail_dialog import MediaDetailFetchThread
from ui.theme import ACCENT, ACCENT_HOVER, BG, BORDER, SURFACE, SURFACE_ALT, SURFACE_HOVER, TEXT, TEXT_MUTED


class SeriesDetailDialog(QDialog):
    """Ficha de serie con sinopsis de TMDB y episodios por temporada.

    ``show`` es el dict de grupo de ``build_series_groups``: title, poster,
    year, seasons {n: [episodios]}, episode_count, show_key.
    """

    play_requested = Signal(dict)  # emits the episode dict
    poster_redownload_requested = Signal(dict)  # emits the show dict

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

        self.setWindowTitle(self._title)
        self.setModal(True)
        self.setMinimumSize(860, 600)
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
                font-size: 22px;
                font-weight: 700;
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
            QPushButton {{
                background-color: #333338;
                color: {TEXT};
                border: 1px solid {BORDER};
                border-radius: 8px;
                padding: 9px 18px;
                font-weight: 600;
                font-size: 12px;
            }}
            QPushButton:hover {{
                background-color: {SURFACE_HOVER};
                border-color: #55555f;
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
        """)

        main = QHBoxLayout(self)
        main.setContentsMargins(0, 0, 0, 0)
        main.setSpacing(0)

        # Columna izquierda: póster + meta
        self.left_widget = QWidget()
        self.left_widget.setFixedWidth(300)
        self.left_widget.setStyleSheet(f"background-color: {SURFACE}; border-right: 1px solid {BORDER};")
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
        right_layout.setContentsMargins(24, 24, 24, 24)
        right_layout.setSpacing(12)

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
        scroll.setMaximumHeight(110)
        scroll.setStyleSheet("QScrollArea { border: none; background: transparent; }")
        self.overview_label = QLabel("")
        self.overview_label.setObjectName("overview")
        self.overview_label.setWordWrap(True)
        self.overview_label.setAlignment(Qt.AlignmentFlag.AlignTop)
        scroll.setWidget(self.overview_label)
        right_layout.addWidget(scroll)

        # Temporadas
        self.season_tabs = QTabWidget()
        self.season_tabs.setDocumentMode(True)
        right_layout.addWidget(self.season_tabs, 1)
        self._build_season_tabs()

        # Botones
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

        btn_row.addStretch(1)
        right_layout.addLayout(btn_row)

        main.addWidget(right, 1)
        self._update_continue_button()

    def _build_season_tabs(self) -> None:
        self._tables: list[tuple[int, QTableWidget]] = []
        seasons: dict[int, list[dict[str, Any]]] = self._show.get("seasons") or {}
        for season in sorted(seasons):
            episodes = seasons[season]
            table = QTableWidget()
            table.setColumnCount(4)
            table.setHorizontalHeaderLabels(["Ep.", "Título", "Estado", ""])
            table.verticalHeader().setVisible(False)
            table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
            table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
            table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
            table.setShowGrid(False)
            table.setAlternatingRowColors(True)
            table.setWordWrap(False)
            header = table.horizontalHeader()
            header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
            header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
            header.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
            header.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
            table.setColumnWidth(0, 56)
            table.setColumnWidth(2, 90)
            table.setColumnWidth(3, 110)
            table.setStyleSheet(f"""
                QTableWidget {{
                    background-color: {SURFACE};
                    alternate-background-color: {SURFACE_ALT};
                    color: {TEXT};
                    border: 1px solid {BORDER};
                    border-radius: 9px;
                    gridline-color: #33333a;
                }}
                QHeaderView::section {{
                    background-color: #2f2f34;
                    color: #b8b8c0;
                    padding: 7px 8px;
                    border: none;
                    border-bottom: 1px solid {BORDER};
                    font-weight: 600;
                }}
            """)
            table.setRowCount(0)
            for ep in episodes:
                self._append_episode_row(table, ep)
            table.cellDoubleClicked.connect(
                lambda _r, _c, eps=episodes, tbl=table: self._on_row_activated(tbl, eps)
            )
            self._tables.append((season, table))
            count = len(episodes)
            self.season_tabs.addTab(table, f"Temporada {season} ({count})")

    def _append_episode_row(self, table: QTableWidget, ep: dict[str, Any]) -> None:
        row = table.rowCount()
        table.insertRow(row)

        number = ep.get("episode")
        num_item = QTableWidgetItem(str(number).zfill(2) if number is not None else "–")
        num_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter | Qt.AlignmentFlag.AlignVCenter)
        table.setItem(row, 0, num_item)

        title = ep.get("episode_title") or f"Episodio {number}" if number is not None else "Episodio"
        title_item = QTableWidgetItem(str(title))
        title_item.setToolTip(str(ep.get("path") or ""))
        table.setItem(row, 1, title_item)

        watched = str(ep.get("path") or "") in self._watched_paths
        state_item = QTableWidgetItem("✓ Visto" if watched else "· Sin ver")
        state_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter | Qt.AlignmentFlag.AlignVCenter)
        state_item.setForeground(Qt.GlobalColor.green if watched else Qt.GlobalColor.gray)
        table.setItem(row, 2, state_item)

        btn = QPushButton("▶ Ver")
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.clicked.connect(lambda _, episode=ep: self._play_episode(episode))
        table.setCellWidget(row, 3, btn)

    def _on_row_activated(self, table: QTableWidget, episodes: list[dict[str, Any]]) -> None:
        row = table.currentRow()
        if 0 <= row < len(episodes):
            self._play_episode(episodes[row])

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
        self.btn_play.setText(f"▶ Continuar: {label}" if str(ep.get("path") or "") not in self._watched_paths else f"▶ Ver: {label}")

    def _on_continue(self) -> None:
        ep = self._first_unwatched()
        if ep is not None:
            self._play_episode(ep)

    def _play_episode(self, ep: dict[str, Any]) -> None:
        self.play_requested.emit(ep)

    def refresh_watched(self, watched_paths: set[str]) -> None:
        """Refresh ✓ marks after playback (called by the parent tab)."""
        self._watched_paths = set(watched_paths)
        for _season, table in self._tables:
            for row in range(table.rowCount()):
                title_item = table.item(row, 1)
                if title_item is None:
                    continue
                # Recover the episode via tooltip path.
                path = title_item.toolTip()
                watched = path in self._watched_paths
                state_item = table.item(row, 2)
                if state_item is not None:
                    state_item.setText("✓ Visto" if watched else "· Sin ver")
                    state_item.setForeground(Qt.GlobalColor.green if watched else Qt.GlobalColor.gray)
        self._update_continue_button()

    # ------------------------------------------------------------------
    # TMDB details
    # ------------------------------------------------------------------
    def _fetch_details(self) -> None:
        if self._local_poster:
            pix = QPixmap(self._local_poster)
            if not pix.isNull():
                pix = pix.scaled(264, 396, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
                self.poster_label.setPixmap(pix)

        seasons: dict[int, list[dict[str, Any]]] = self._show.get("seasons") or {}
        total = sum(len(eps) for eps in seasons.values())
        self.meta_label.setText(f"📺 {len(seasons)} temporadas · {total} episodios")

        if self._tmdb is None:
            if self._tmdb_status == "missing":
                self.overview_label.setText(
                    "Sin sinopsis disponible (no hay clave TMDB en la bóveda)."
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

    def _on_details_ready(self, details: dict[str, Any], poster: QPixmap | None, backdrop: QPixmap | None) -> None:
        if details.get("error"):
            self.overview_label.setText(f"No se pudo obtener información: {details['error']}")
            return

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
            w = self.genres_layout.itemAt(i).widget()
            if w:
                w.deleteLater()
        for g in details.get("genres", [])[:6]:
            chip = QLabel(g)
            chip.setObjectName("genre")
            chip.setStyleSheet(f"color: {TEXT}; font-size: 12px; padding: 3px 8px; background-color: {SURFACE_ALT}; border-radius: 10px;")
            self.genres_layout.addWidget(chip)
        self.genres_layout.addStretch(1)

        overview = details.get("overview", "")
        self.overview_label.setText(overview if overview else "Sin sinopsis disponible.")

        if poster and not self._local_poster:
            self.poster_label.setPixmap(poster)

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
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(str(ordered[0].get("path", ""))).parent)))

    def _on_redownload(self) -> None:
        self.poster_redownload_requested.emit(self._show)
        self.accept()
