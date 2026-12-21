"""Ficha de carpeta musical: lista de canciones + reproducir carpeta + cola.

Estilo análogo a SeriesDetailDialog pero sin TMDB: cabecera con nombre
de carpeta / nº canciones + botones de acción, y lista de pistas con
nº, título, artista y estado del historial.
"""

from __future__ import annotations

import logging

from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ui.theme import ACCENT, BG, BORDER, SURFACE, TEXT, TEXT_MUTED


logger = logging.getLogger(__name__)
def _track_state(track: dict[str, Any], watched_paths: set[str]) -> str:
    try:
        from core.history_progress import movie_progress

        info = movie_progress(
            track.get("progress_ms"), track.get("duration_ms"), track.get("watched_at")
        )
        state = info.get("state")
        if state == "en_progreso":
            percent = info.get("percent")
            return f"Continuar · {percent}%" if isinstance(percent, int) else "Continuar"
        if state == "vista":
            return "✓ Escuchada"
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("ui/music_folder_dialog.py:_track_state fallo ignorado: %r", exc)
    try:
        if str(track.get("path") or "") in watched_paths:
            return "✓ Escuchada"
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("ui/music_folder_dialog.py:_track_state fallo ignorado: %r", exc)
    return "· Sin escuchar"


class _TrackRow(QFrame):
    play_clicked = Signal(dict)
    enqueue_clicked = Signal(dict)

    def __init__(
        self,
        track: dict[str, Any],
        watched_paths: set[str],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._track = dict(track)
        self.setObjectName("musicTrackRow")
        self.setStyleSheet(
            f"""
            QFrame#musicTrackRow {{
                background-color: {SURFACE};
                border: 1px solid {BORDER};
                border-radius: 10px;
            }}
            """
        )
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(10)

        try:
            no = self._track.get("track_no")
            num_text = f"{int(no):02d}" if no is not None else "♪"
        except (TypeError, ValueError):
            num_text = "♪"
        num_label = QLabel(num_text)
        num_label.setFixedWidth(34)
        num_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        num_label.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 16px; font-weight: 800;")
        layout.addWidget(num_label)

        info = QVBoxLayout()
        info.setSpacing(2)
        title = str(self._track.get("title") or "Sin título")
        title_label = QLabel(title)
        title_label.setWordWrap(True)
        title_label.setStyleSheet(f"color: {TEXT}; font-size: 14px; font-weight: 700;")
        info.addWidget(title_label)
        artist = str(self._track.get("artist") or "").strip()
        state = _track_state(self._track, watched_paths)
        sub = f"{artist} · {state}" if artist else state
        sub_label = QLabel(sub)
        sub_label.setWordWrap(True)
        sub_label.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
        info.addWidget(sub_label)
        layout.addLayout(info, 1)

        btn_play = QPushButton("▶")
        btn_play.setToolTip("Reproducir esta canción")
        btn_play.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_play.setFixedWidth(44)
        btn_play.clicked.connect(lambda _=False: self.play_clicked.emit(dict(self._track)))
        layout.addWidget(btn_play)

        btn_add = QPushButton("+ Cola")
        btn_add.setToolTip("Añadir a la cola de reproducción")
        btn_add.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_add.clicked.connect(lambda _=False: self.enqueue_clicked.emit(dict(self._track)))
        layout.addWidget(btn_add)


class MusicFolderDialog(QDialog):
    """Ficha de una carpeta musical (grupo ``musicdir``)."""

    play_requested = Signal(dict)  # pista suelta
    play_folder_requested = Signal(dict)  # grupo completo
    enqueue_requested = Signal(dict)  # pista o grupo a la cola

    def __init__(
        self,
        group: dict[str, Any],
        watched_paths: set[str] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._group = dict(group)
        self._watched = set(watched_paths or set())
        tracks = [dict(t) for t in (group.get("tracks") or []) if isinstance(t, dict)]
        self._tracks = tracks

        title = str(group.get("title") or "Música")
        self.setWindowTitle(title)
        self.setMinimumSize(560, 480)
        self.setStyleSheet(f"QDialog {{ background-color: {BG}; }}")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 16, 16, 12)
        outer.setSpacing(10)

        header = QLabel(f"📁 {title}")
        header.setWordWrap(True)
        header.setStyleSheet(f"color: {TEXT}; font-size: 18px; font-weight: 800;")
        outer.addWidget(header)

        rel = str(group.get("rel_dir") or "")
        count = len(tracks)
        sub = f"🎵 {count} {'canción' if count == 1 else 'canciones'}"
        if rel:
            sub += f" · {rel}"
        sub_label = QLabel(sub)
        sub_label.setWordWrap(True)
        sub_label.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
        outer.addWidget(sub_label)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.btn_play_all = QPushButton("▶ Reproducir carpeta")
        self.btn_play_all.setToolTip("Reproduce todas las canciones en orden")
        self.btn_play_all.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_play_all.setStyleSheet(
            f"QPushButton {{ background-color: {ACCENT}; color: #08111c; "
            "border: none; border-radius: 8px; padding: 8px 14px; font-weight: 700; }"
        )
        self.btn_play_all.clicked.connect(self._on_play_all)
        actions.addWidget(self.btn_play_all)
        self.btn_enqueue_all = QPushButton("+ Añadir carpeta a la cola")
        self.btn_enqueue_all.setToolTip("Añade todas las canciones a la cola")
        self.btn_enqueue_all.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_enqueue_all.clicked.connect(self._on_enqueue_all)
        actions.addWidget(self.btn_enqueue_all)
        actions.addStretch(1)
        outer.addLayout(actions)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        container = QWidget()
        container.setStyleSheet(f"background-color: {BG};")
        rows = QVBoxLayout(container)
        rows.setContentsMargins(0, 0, 0, 0)
        rows.setSpacing(8)
        rows.setAlignment(Qt.AlignmentFlag.AlignTop)
        if tracks:
            for track in tracks:
                row = _TrackRow(track, self._watched, parent=container)
                row.play_clicked.connect(self.play_requested.emit)
                row.enqueue_clicked.connect(self.enqueue_requested.emit)
                rows.addWidget(row)
        else:
            empty = QLabel("Esta carpeta no tiene canciones reproducibles.")
            empty.setWordWrap(True)
            empty.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 13px;")
            rows.addWidget(empty)
        scroll.setWidget(container)
        outer.addWidget(scroll, 1)

        bottom = QHBoxLayout()
        bottom.addStretch(1)
        btn_close = QPushButton("Cerrar")
        btn_close.clicked.connect(self.accept)
        bottom.addWidget(btn_close)
        outer.addLayout(bottom)

    def _on_play_all(self) -> None:
        self.play_folder_requested.emit(dict(self._group))

    def _on_enqueue_all(self) -> None:
        self.enqueue_requested.emit(dict(self._group))
