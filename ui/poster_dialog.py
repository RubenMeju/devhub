"""Diálogo para elegir qué descargar al pulsar 'Descargar portadas'."""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from ui.theme import BORDER, SURFACE_ALT, TEXT, TEXT_MUTED


class PosterDownloadDialog(QDialog):
    """Selector de categorías y modo para la descarga de portadas."""

    def __init__(
        self,
        parent: QWidget | None = None,
        movies_count: int = 0,
        series_count: int = 0,
        downloads_count: int = 0,
        music_count: int = 0,
        no_key: bool = False,
    ):
        super().__init__(parent)
        self.setWindowTitle("Descargar portadas")
        self.setMinimumWidth(460)

        self.only_missing = True
        self.want_movies = movies_count > 0
        self.want_series = series_count > 0
        self.want_downloads = downloads_count > 0
        self.want_music = music_count > 0
        self.no_key = bool(no_key)
        self._counts = (movies_count, series_count, downloads_count, music_count)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 16)
        layout.setSpacing(14)

        title = QLabel("¿Qué quieres descargar?")
        title.setStyleSheet(f"color: {TEXT}; font-size: 15px; font-weight: 700;")
        layout.addWidget(title)

        # Opciones de categoría
        layout.addWidget(QLabel("Categorías:"))
        categories_box = QWidget()
        categories_box.setStyleSheet(
            f"background-color: {SURFACE_ALT}; border-radius: 8px; border: 1px solid {BORDER}; padding: 8px;"
        )
        # Rejilla 2×2: con Música son 4 categorías y en fila no caben.
        from PySide6.QtWidgets import QGridLayout

        cat_layout = QGridLayout(categories_box)
        cat_layout.setHorizontalSpacing(14)
        cat_layout.setVerticalSpacing(6)

        self.chk_movies = QCheckBox(f"Películas ({movies_count})")
        self.chk_movies.setChecked(self.want_movies)
        self.chk_movies.stateChanged.connect(self._toggle_movies)
        cat_layout.addWidget(self.chk_movies, 0, 0)

        self.chk_series = QCheckBox(f"Series ({series_count})")
        self.chk_series.setChecked(self.want_series)
        self.chk_series.stateChanged.connect(self._toggle_series)
        cat_layout.addWidget(self.chk_series, 0, 1)
        self.chk_downloads = QCheckBox(f"Descargadas ({downloads_count})")
        self.chk_downloads.setChecked(self.want_downloads)
        self.chk_downloads.stateChanged.connect(self._toggle_downloads)
        cat_layout.addWidget(self.chk_downloads, 1, 0)
        self.chk_music = QCheckBox(f"Música ({music_count})")
        self.chk_music.setChecked(self.want_music)
        self.chk_music.setToolTip(
            "Portadas de álbumes de música que faltan (buscadas en iTunes; no necesitan TMDB)"
        )
        self.chk_music.stateChanged.connect(self._toggle_music)
        cat_layout.addWidget(self.chk_music, 1, 1)
        layout.addWidget(categories_box)

        # Modo
        layout.addWidget(QLabel("¿Qué descargar?"))

        mode_box = QWidget()
        mode_box.setStyleSheet(
            f"background-color: {SURFACE_ALT}; border-radius: 8px; border: 1px solid {BORDER}; padding: 8px;"
        )
        mode_layout = QVBoxLayout(mode_box)

        self.radio_missing = QRadioButton("Solo portadas que faltan (recomendado)")
        self.radio_missing.setChecked(True)
        self.radio_missing.toggled.connect(self._set_only_missing)
        mode_layout.addWidget(self.radio_missing)

        self.radio_force = QRadioButton("Forzar re-descarga de todas las portadas")
        self.radio_force.toggled.connect(self._set_only_missing)
        mode_layout.addWidget(self.radio_force)
        mode_layout.addStretch(1)
        layout.addWidget(mode_box)

        # Info
        self.info_label = QLabel()
        self.info_label.setWordWrap(True)
        self.info_label.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
        if self.no_key:
            self.info_label.setToolTip(
                "Sin clave TMDB: las portadas se buscan en fuentes públicas "
                "gratuitas (IMDb para películas/series y TVmaze como respaldo)."
            )
        self.info_label.setText(
            self._source_text()
            + self._info_text(movies_count, series_count, downloads_count, music_count)
        )
        layout.addWidget(self.info_label)

        # Botones
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Descargar")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Cancelar")
        buttons.button(QDialogButtonBox.StandardButton.Ok).setDefault(True)
        layout.addWidget(buttons)

        self.chk_movies.stateChanged.connect(
            lambda *_: self._update_info(movies_count, series_count, downloads_count, music_count)
        )
        self.chk_series.stateChanged.connect(
            lambda *_: self._update_info(movies_count, series_count, downloads_count, music_count)
        )
        self.chk_downloads.stateChanged.connect(
            lambda *_: self._update_info(movies_count, series_count, downloads_count, music_count)
        )
        self.chk_music.stateChanged.connect(
            lambda *_: self._update_info(movies_count, series_count, downloads_count, music_count)
        )

    def _toggle_movies(self, state: int) -> None:
        self.want_movies = bool(state)

    def _toggle_series(self, state: int) -> None:
        self.want_series = bool(state)

    def _toggle_downloads(self, state: int) -> None:
        self.want_downloads = bool(state)

    def _toggle_music(self, state: int) -> None:
        self.want_music = bool(state)

    def _set_only_missing(self, _checked: bool = False) -> None:
        # Leer el estado real del radio: fiarse del próximo `checked`
        # depende del orden de señales toggled entre ambos radios
        # (bug cazado por el test de construcción, re-auditoría).
        self.only_missing = self.radio_missing.isChecked()
        self._update_info(*getattr(self, "_counts", (0, 0, 0, 0)))

    def _source_text(self) -> str:
        if not self.no_key:
            return ""
        return (
            "Sin clave TMDB: se usarán fuentes públicas sin clave "
            "(IMDb para películas/series y TVmaze como respaldo). "
        )

    def _info_text(
        self, movies_count: int, series_count: int, downloads_count: int = 0, music_count: int = 0
    ) -> str:
        total = 0
        if self.want_movies:
            total += movies_count
        if self.want_series:
            total += series_count
        if getattr(self, "want_downloads", False):
            total += downloads_count
        if getattr(self, "want_music", False):
            total += music_count
        modo = "que faltan" if self.only_missing else "todas (re-descarga)"
        return f"Se procesarán hasta {total} elemento{'s' if total != 1 else ''} ({modo})."

    def _update_info(
        self, movies_count: int, series_count: int, downloads_count: int = 0, music_count: int = 0
    ) -> None:
        self.info_label.setText(
            self._source_text()
            + self._info_text(movies_count, series_count, downloads_count, music_count)
        )

    def selections(self) -> dict[str, Any]:
        return {
            "movies": self.want_movies,
            "series": self.want_series,
            "downloads": getattr(self, "want_downloads", False),
            "music": getattr(self, "want_music", False),
            "only_missing": self.only_missing,
        }
