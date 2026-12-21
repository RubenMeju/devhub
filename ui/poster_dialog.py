"""Diálogo para elegir qué descargar al pulsar 'Descargar portadas'."""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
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
    ):
        super().__init__(parent)
        self.setWindowTitle("Descargar portadas")
        self.setMinimumWidth(420)

        self.only_missing = True
        self.want_movies = movies_count > 0
        self.want_series = series_count > 0
        self.want_downloads = downloads_count > 0
        self._counts = (movies_count, series_count, downloads_count)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 16)
        layout.setSpacing(14)

        title = QLabel("¿Qué quieres descargar?")
        title.setStyleSheet(f"color: {TEXT}; font-size: 15px; font-weight: 700;")
        layout.addWidget(title)

        # Opciones de categoría
        layout.addWidget(QLabel("Categorías:"))
        categories_box = QWidget()
        categories_box.setStyleSheet(f"background-color: {SURFACE_ALT}; border-radius: 8px; border: 1px solid {BORDER}; padding: 8px;")
        cat_layout = QHBoxLayout(categories_box)

        self.chk_movies = QCheckBox(f"Películas ({movies_count})")
        self.chk_movies.setChecked(self.want_movies)
        self.chk_movies.stateChanged.connect(self._toggle_movies)
        cat_layout.addWidget(self.chk_movies)

        self.chk_series = QCheckBox(f"Series ({series_count})")
        self.chk_series.setChecked(self.want_series)
        self.chk_series.stateChanged.connect(self._toggle_series)
        cat_layout.addWidget(self.chk_series)
        self.chk_downloads = QCheckBox(f"Descargadas ({downloads_count})")
        self.chk_downloads.setChecked(self.want_downloads)
        self.chk_downloads.stateChanged.connect(self._toggle_downloads)
        cat_layout.addWidget(self.chk_downloads)
        cat_layout.addStretch(1)
        layout.addWidget(categories_box)

        # Modo
        layout.addWidget(QLabel("¿Qué descargar?"))

        mode_box = QWidget()
        mode_box.setStyleSheet(f"background-color: {SURFACE_ALT}; border-radius: 8px; border: 1px solid {BORDER}; padding: 8px;")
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
        self.info_label.setText(self._info_text(movies_count, series_count, downloads_count))
        layout.addWidget(self.info_label)

        # Botones
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Descargar")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Cancelar")
        buttons.button(QDialogButtonBox.StandardButton.Ok).setDefault(True)
        layout.addWidget(buttons)

        self.chk_movies.stateChanged.connect(lambda *_: self._update_info(movies_count, series_count, downloads_count))
        self.chk_series.stateChanged.connect(lambda *_: self._update_info(movies_count, series_count, downloads_count))
        self.chk_downloads.stateChanged.connect(lambda *_: self._update_info(movies_count, series_count, downloads_count))

    def _toggle_movies(self, state: int) -> None:
        self.want_movies = bool(state)

    def _toggle_series(self, state: int) -> None:
        self.want_series = bool(state)

    def _toggle_downloads(self, state: int) -> None:
        self.want_downloads = bool(state)

    def _set_only_missing(self, _checked: bool = False) -> None:
        # Leer el estado real del radio: fiarse del próximo `checked`
        # depende del orden de señales toggled entre ambos radios
        # (bug cazado por el test de construcción, re-auditoría).
        self.only_missing = self.radio_missing.isChecked()
        self._update_info(*getattr(self, "_counts", (0, 0, 0)))

    def _info_text(self, movies_count: int, series_count: int, downloads_count: int = 0) -> str:
        total = 0
        if self.want_movies:
            total += movies_count
        if self.want_series:
            total += series_count
        if getattr(self, "want_downloads", False):
            total += downloads_count
        modo = "que faltan" if self.only_missing else "todas (re-descarga)"
        return f"Se procesarán hasta {total} elemento{'s' if total != 1 else ''} ({modo})."

    def _update_info(self, movies_count: int, series_count: int, downloads_count: int = 0) -> None:
        self.info_label.setText(self._info_text(movies_count, series_count, downloads_count))

    def selections(self) -> dict[str, Any]:
        return {
            "movies": self.want_movies,
            "series": self.want_series,
            "downloads": getattr(self, "want_downloads", False),
            "only_missing": self.only_missing,
        }


class PosterDownloadProgressWidget(QWidget):
    """Inline compact widget: progress bar + elided title label."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        from PySide6.QtWidgets import QHBoxLayout, QProgressBar

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        self.bar = QProgressBar()
        self.bar.setMinimumWidth(260)
        self.bar.setMaximumWidth(600)
        self.bar.setValue(0)
        self.bar.setVisible(True)

        self.label = QLabel("")
        self.label.setWordWrap(False)
        self.label.setToolTip("")
        self.label.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
        self.label.setMinimumWidth(200)

        layout.addWidget(self.label, 1)
        layout.addWidget(self.bar)

    def set_value(self, current: int, total: int) -> None:
        self.bar.setMaximum(max(1, total))
        self.bar.setValue(current)
        self.bar.setFormat(f"{current} de {total}")

    def set_title(self, title: str) -> None:
        elided = title[:60] + ("…" if len(title) > 60 else "")
        self.label.setText(f"Descargando: {elided}" if title else "")
        self.label.setToolTip(title)

    def set_busy(self, text: str = "Descargando portadas...") -> None:
        self.label.setText(text)
        self.bar.setMaximum(0)
        self.bar.setValue(0)

    def set_done(self) -> None:
        self.bar.setMaximum(100)
        self.bar.setValue(100)
