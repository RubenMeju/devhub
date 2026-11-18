"""Diálogo de ficha de detalle para película o serie."""

from __future__ import annotations

import urllib.request
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, QThread, Signal, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QFont, QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ui.theme import ACCENT, ACCENT_HOVER, BG, BORDER, SURFACE, SURFACE_ALT, SURFACE_HOVER, TEXT, TEXT_MUTED


class MediaDetailFetchThread(QThread):
    """Worker to fetch TMDB details and download images in background."""

    ready = Signal(object, object, object)  # details dict, poster pixmap, backdrop pixmap
    error = Signal(str)

    def __init__(
        self,
        tmdb_client,
        kind: str,
        title: str,
        year: int | None = None,
        parent=None,
    ):
        super().__init__(parent)
        self._client = tmdb_client
        self._kind = kind
        self._title = title
        self._year = year

    def run(self) -> None:  # noqa: D401
        try:
            details = self._client.find_details(self._kind, self._title, self._year)
            if details.get("error"):
                self.error.emit(details["error"])
                return

            poster_pix = self._download_image(details.get("poster_url"), (300, 450))
            backdrop_pix = self._download_image(details.get("backdrop_url"), (640, 360))

            self.ready.emit(details, poster_pix, backdrop_pix)
        except Exception as exc:
            self.error.emit(str(exc))

    def _download_image(self, url: str | None, max_size: tuple[int, int]) -> QPixmap | None:
        if not url:
            return None
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "devhub/1.0"})
            with urllib.request.urlopen(req, timeout=10) as resp:
                if resp.status != 200:
                    return None
                data = resp.read()
            pix = QPixmap()
            pix.loadFromData(data)
            if pix.isNull():
                return None
            return pix.scaled(max_size[0], max_size[1], Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        except Exception:
            return None


class MediaDetailDialog(QDialog):
    """Diálogo bonito con póster, sinopsis, géneros, tráiler y botones de acción."""

    play_requested = Signal(dict)  # emits the original item dict
    poster_redownload_requested = Signal(dict)  # emits the item to re-download poster
    trailer_requested = Signal(str)  # emits the trailer YouTube URL

    def __init__(
        self,
        item: dict[str, Any],
        tmdb_client,
        api_key: str,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self._item = item
        self._client = tmdb_client
        self._api_key = api_key
        self._title = item.get("title", "")
        self._kind = item.get("kind", "movie")
        self._year = item.get("year")
        self._local_poster = item.get("poster")
        self._trailer_url: str | None = None

        self.setWindowTitle(self._title)
        self.setModal(True)
        self.setMinimumSize(800, 560)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._build_ui()
        self._fetch_details()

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
            QPushButton#danger {{
                background-color: transparent;
                color: #ff7a72;
                border-color: #6b3535;
            }}
        """)

        main = QHBoxLayout(self)
        main.setContentsMargins(0, 0, 0, 0)
        main.setSpacing(0)

        # Columna izquierda: póster + backdrop
        self.left_widget = QWidget()
        self.left_widget.setFixedWidth(360)
        self.left_widget.setStyleSheet(f"background-color: {SURFACE}; border-right: 1px solid {BORDER};")
        left_layout = QVBoxLayout(self.left_widget)
        left_layout.setContentsMargins(16, 16, 16, 16)
        left_layout.setSpacing(12)

        # Póster
        self.poster_label = QLabel()
        self.poster_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.poster_label.setFixedSize(320, 480)
        self.poster_label.setStyleSheet(f"background-color: {SURFACE_ALT}; border-radius: 8px;")
        left_layout.addWidget(self.poster_label, alignment=Qt.AlignmentFlag.AlignHCenter)

        # Backdrop pequeño (opcional)
        self.backdrop_label = QLabel()
        self.backdrop_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.backdrop_label.setFixedSize(320, 180)
        self.backdrop_label.setStyleSheet(f"background-color: {SURFACE_ALT}; border-radius: 8px;")
        left_layout.addWidget(self.backdrop_label, alignment=Qt.AlignmentFlag.AlignHCenter)
        left_layout.addStretch(1)

        main.addWidget(self.left_widget)

        # Columna derecha: info
        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(24, 24, 24, 24)
        right_layout.setSpacing(12)

        self.title_label = QLabel(self._title)
        self.title_label.setObjectName("title")
        self.title_label.setWordWrap(True)
        right_layout.addWidget(self.title_label)

        self.meta_label = QLabel("")
        self.meta_label.setObjectName("meta")
        right_layout.addWidget(self.meta_label)

        # Géneros
        self.genres_widget = QWidget()
        self.genres_layout = QHBoxLayout(self.genres_widget)
        self.genres_layout.setContentsMargins(0, 0, 0, 0)
        self.genres_layout.setSpacing(6)
        right_layout.addWidget(self.genres_widget)

        # Separador
        sep = QWidget()
        sep.setFixedHeight(1)
        sep.setStyleSheet(f"background-color: {BORDER};")
        right_layout.addWidget(sep)

        # Sinopsis
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet(f"QScrollArea {{ border: none; background: transparent; }}")
        self.overview_label = QLabel("")
        self.overview_label.setObjectName("overview")
        self.overview_label.setWordWrap(True)
        self.overview_label.setAlignment(Qt.AlignmentFlag.AlignTop)
        scroll.setWidget(self.overview_label)
        right_layout.addWidget(scroll, 1)

        # Botones de acción
        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)

        self.btn_play = QPushButton("▶ Reproducir")
        self.btn_play.setObjectName("primary")
        self.btn_play.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_play.clicked.connect(self._on_play)
        btn_row.addWidget(self.btn_play)

        self.btn_trailer = QPushButton("🎬 Ver tráiler")
        self.btn_trailer.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_trailer.clicked.connect(self._on_trailer)
        btn_row.addWidget(self.btn_trailer)

        self.btn_folder = QPushButton("📁 Abrir carpeta")
        self.btn_folder.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_folder.clicked.connect(self._on_folder)
        btn_row.addWidget(self.btn_folder)

        self.btn_redownload_poster = QPushButton("🔄 Re-descargar póster")
        self.btn_redownload_poster.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_redownload_poster.clicked.connect(self._on_redownload)
        btn_row.addWidget(self.btn_redownload_poster)

        btn_row.addStretch(1)
        right_layout.addLayout(btn_row)

        main.addWidget(right, 1)

    def _fetch_details(self) -> None:
        # Mostrar póster local mientras tanto
        if self._local_poster:
            pix = QPixmap(self._local_poster)
            if not pix.isNull():
                pix = pix.scaled(320, 480, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
                self.poster_label.setPixmap(pix)

        if self._client is None:
            kind_text = "Serie" if self._kind == "series" else "Película"
            meta_parts = [kind_text]
            if self._year:
                meta_parts.append(str(self._year))
            self.meta_label.setText(" · ".join(meta_parts))
            self.overview_label.setText(
                "Sin sinopsis disponible (configura la clave de TMDB para ver la información online)."
            )
            self.btn_trailer.setEnabled(False)
            self.btn_trailer.setToolTip("Configura la clave de TMDB para ver el tráiler")
            return

        self.overview_label.setText("Cargando información de TMDB…")

        self._fetch_thread = MediaDetailFetchThread(self._client, self._kind, self._title, self._year, self)
        self._fetch_thread.ready.connect(self._on_details_ready)
        self._fetch_thread.error.connect(self._on_details_error)
        self._fetch_thread.start()

    def _on_details_ready(self, details: dict[str, Any], poster: QPixmap | None, backdrop: QPixmap | None) -> None:
        if details.get("error"):
            self.overview_label.setText(f"No se pudo obtener información: {details['error']}")
            return

        # Update title
        title = details.get("title", self._title)
        self.title_label.setText(title)
        self.setWindowTitle(title)

        # Meta line
        meta_parts = []
        if details.get("year"):
            meta_parts.append(str(details["year"]))
        if details.get("rating") is not None:
            meta_parts.append(f"★ {details['rating']:.1f}")
        if details.get("runtime"):
            hrs = details["runtime"] // 60
            mins = details["runtime"] % 60
            meta_parts.append(f"{hrs}h {mins:02d}min" if hrs else f"{mins}min")
        kind_text = "Serie" if self._kind == "series" else "Película"
        meta_parts.append(kind_text)
        self.meta_label.setText(" · ".join(meta_parts))

        # Genres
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

        # Overview
        overview = details.get("overview", "")
        self.overview_label.setText(overview if overview else "Sin sinopsis disponible.")

        # Poster
        if poster:
            self.poster_label.setPixmap(poster)

        # Backdrop
        if backdrop:
            self.backdrop_label.setPixmap(backdrop)

        # Trailer button state
        if details.get("trailer_url"):
            self._trailer_url = details["trailer_url"]
            self.btn_trailer.setEnabled(True)
        else:
            self._trailer_url = None
            self.btn_trailer.setEnabled(False)
            self.btn_trailer.setToolTip("No hay tráiler disponible en TMDB")

    def _on_details_error(self, msg: str) -> None:
        self.overview_label.setText(f"Error al cargar detalles: {msg}")

    def _on_play(self) -> None:
        self.play_requested.emit(self._item)
        self.accept()

    def _on_trailer(self) -> None:
        url = self._trailer_url
        if not url:
            return
        QDesktopServices.openUrl(QUrl(url))

    def _on_folder(self) -> None:
        path = self._item.get("path")
        if path:
            from pathlib import Path
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(path).parent)))

    def _on_redownload(self) -> None:
        # Signal to parent to trigger poster re-download for this single item
        self.poster_redownload_requested.emit(self._item)
        self.accept()


class GenreChip(QLabel):
    """Chips de género reutilizables."""
    pass