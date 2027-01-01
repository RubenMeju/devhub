"""Diálogo para elegir el destino al mover un vídeo a la biblioteca.

Pregunta Películas o Series (con la ruta configurada de cada una); si
es serie permite elegir/editar la serie y la temporada, inferidas del
nombre del archivo. El movimiento real corre después en un worker.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QLabel,
    QRadioButton,
    QSpinBox,
    QVBoxLayout,
)

from core.library_move import (
    format_episode_label,
    infer_move_defaults,
    resolve_move_destination,
)


class MoveLibraryDialog(QDialog):
    """Pide destino (Películas/Series), serie y temporada si aplica."""

    def __init__(
        self,
        path: object,
        *,
        item: dict[str, Any] | None = None,
        movies_folder: object = "",
        series_folder: object = "",
        existing_series: list[str] | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Mover a la biblioteca")
        self.setMinimumWidth(460)
        self._path = str(path or "")
        self._defaults = infer_move_defaults(self._path, item)
        self._movies_folder = str(movies_folder or "").strip()
        self._series_folder = str(series_folder or "").strip()

        layout = QVBoxLayout(self)
        name = self._defaults.filename or self._path
        intro = QLabel(f"Archivo: {name}")
        intro.setWordWrap(True)
        layout.addWidget(intro)

        dest_group = QGroupBox("Carpeta de destino")
        dest_layout = QVBoxLayout(dest_group)
        self.radio_movie = QRadioButton("Películas")
        self.radio_movie.setAccessibleName("Mover a Películas")
        self.radio_movie.setEnabled(bool(self._movies_folder))
        self.path_movie = QLabel(self._movies_folder or "Sin carpeta de Películas configurada")
        self.path_movie.setWordWrap(True)
        self.path_movie.setObjectName("muted")
        self.path_movie.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.radio_series = QRadioButton("Series")
        self.radio_series.setAccessibleName("Mover a Series")
        self.radio_series.setEnabled(bool(self._series_folder))
        self.path_series = QLabel(self._series_folder or "Sin carpeta de Series configurada")
        self.path_series.setWordWrap(True)
        self.path_series.setObjectName("muted")
        self.path_series.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        dest_layout.addWidget(self.radio_movie)
        _movie_indent = QVBoxLayout()
        _movie_indent.setContentsMargins(24, 0, 0, 8)
        _movie_indent.addWidget(self.path_movie)
        dest_layout.addLayout(_movie_indent)
        dest_layout.addWidget(self.radio_series)
        _series_indent = QVBoxLayout()
        _series_indent.setContentsMargins(24, 0, 0, 0)
        _series_indent.addWidget(self.path_series)
        dest_layout.addLayout(_series_indent)
        layout.addWidget(dest_group)

        self.series_box = QGroupBox("Datos de la serie")
        form = QFormLayout(self.series_box)
        self.combo_show = QComboBox()
        self.combo_show.setEditable(True)
        self.combo_show.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.combo_show.setAccessibleName("Nombre de la serie")
        shows: list[str] = []
        for raw in list(existing_series or []):
            text = str(raw or "").strip()
            if text and text.casefold() not in {s.casefold() for s in shows}:
                shows.append(text)
        shows.sort(key=str.casefold)
        self.combo_show.addItems(shows)
        self.combo_show.setCurrentText(self._defaults.show)
        show_edit = self.combo_show.lineEdit()
        if show_edit is not None:
            show_edit.setPlaceholderText("Nombre de la serie")
        form.addRow("Serie:", self.combo_show)

        self.spin_season = QSpinBox()
        self.spin_season.setRange(1, 99)
        self.spin_season.setValue(max(1, int(self._defaults.season or 1)))
        self.spin_season.setAccessibleName("Temporada")
        form.addRow("Temporada:", self.spin_season)

        episode_info = ""
        if self._defaults.episode is not None:
            episode_info = "Episodio detectado: " + format_episode_label(
                self._defaults.season,
                self._defaults.episode,
                self._defaults.episode_title,
            )
        elif self._defaults.episode_label:
            episode_info = f"Episodio: {self._defaults.episode_label}"
        self.episode_label = QLabel(episode_info or "Sin episodio detectado en el nombre")
        self.episode_label.setWordWrap(True)
        self.episode_label.setObjectName("muted")
        form.addRow("", self.episode_label)
        layout.addWidget(self.series_box)

        self.preview_label = QLabel("")
        self.preview_label.setWordWrap(True)
        self.preview_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.preview_label)

        self.button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self._ok_button = self.button_box.button(QDialogButtonBox.StandardButton.Ok)
        if self._ok_button is not None:
            self._ok_button.setText("Mover")
        cancel_btn = self.button_box.button(QDialogButtonBox.StandardButton.Cancel)
        if cancel_btn is not None:
            cancel_btn.setText("Cancelar")
        self.button_box.accepted.connect(self.accept)
        self.button_box.rejected.connect(self.reject)
        layout.addWidget(self.button_box)

        self.radio_movie.toggled.connect(self._sync_state)
        self.radio_series.toggled.connect(self._sync_state)
        self.combo_show.currentTextChanged.connect(self._update_preview)
        self.spin_season.valueChanged.connect(self._update_preview)

        initial = self._defaults.category
        if initial == "series" and not self._series_folder:
            initial = "movie"
        if initial == "movie" and not self._movies_folder:
            initial = "series" if self._series_folder else "movie"
        if initial == "series" and self.radio_series.isEnabled():
            self.radio_series.setChecked(True)
        elif self.radio_movie.isEnabled():
            self.radio_movie.setChecked(True)
        elif self.radio_series.isEnabled():
            self.radio_series.setChecked(True)
        self._sync_state()

    # ------------------------------------------------------------------
    def current_category(self) -> str:
        """``"series"`` si está marcada Series; si no ``"movie"``."""
        return "series" if self.radio_series.isChecked() else "movie"

    def select_category(self, category: str) -> bool:
        """Marca una categoría si está disponible. Devuelve si quedó marcada."""
        if category == "series" and self.radio_series.isEnabled():
            self.radio_series.setChecked(True)
            return True
        if category == "movie" and self.radio_movie.isEnabled():
            self.radio_movie.setChecked(True)
            return True
        return False

    def set_show(self, show: str) -> None:
        self.combo_show.setCurrentText(str(show or ""))

    def set_season(self, season: int) -> None:
        self.spin_season.setValue(max(1, min(99, int(season))))

    def _sync_state(self, *_args: object) -> None:
        is_series = self.current_category() == "series"
        self.series_box.setVisible(is_series)
        self._update_preview()

    def _update_preview(self, *_args: object) -> None:
        try:
            category = self.current_category()
            dest_dir = resolve_move_destination(
                category,
                movies_folder=self._movies_folder,
                series_folder=self._series_folder,
                show=self.combo_show.currentText(),
                season=self.spin_season.value(),
            )
            final_path = Path(dest_dir) / self._defaults.filename
            self.preview_label.setText(f"Se moverá a:\n{final_path}")
            if self._ok_button is not None:
                self._ok_button.setEnabled(True)
        except (ValueError, OSError) as exc:
            self.preview_label.setText(str(exc))
            if self._ok_button is not None:
                self._ok_button.setEnabled(False)

    def selected_data(self) -> dict[str, Any]:
        """Destino y metadatos elegidos; lanza ``ValueError`` si no es válido."""
        category = self.current_category()
        show = self.combo_show.currentText().strip() if category == "series" else ""
        season = int(self.spin_season.value()) if category == "series" else 0
        dest_dir = resolve_move_destination(
            category,
            movies_folder=self._movies_folder,
            series_folder=self._series_folder,
            show=show,
            season=season,
        )
        if category == "series":
            if self._defaults.episode is not None:
                episode_label = format_episode_label(
                    season,
                    self._defaults.episode,
                    self._defaults.episode_title,
                )
            elif season == self._defaults.season and self._defaults.episode_label:
                episode_label = self._defaults.episode_label
            else:
                episode_label = format_episode_label(season)
            kind = "series"
            title = show
        else:
            episode_label = ""
            kind = "movie"
            title = self._defaults.movie_title
        return {
            "category": category,
            "kind": kind,
            "title": title,
            "show": show,
            "season": season,
            "episode": self._defaults.episode,
            "episode_title": self._defaults.episode_title,
            "episode_label": episode_label,
            "movie_title": self._defaults.movie_title,
            "year": self._defaults.year,
            "dest_dir": str(dest_dir),
            "filename": self._defaults.filename,
        }


__all__ = ["MoveLibraryDialog"]
