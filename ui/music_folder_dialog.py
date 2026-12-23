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

from ui.theme import BG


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
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(10)

        try:
            no = self._track.get("track_no")
            num_text = f"{int(no):02d}" if no is not None else "♪"
        except (TypeError, ValueError):
            num_text = "♪"
        num_label = QLabel(num_text)
        num_label.setObjectName("musicTrackNum")
        num_label.setFixedWidth(34)
        num_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(num_label)

        info = QVBoxLayout()
        info.setSpacing(2)
        title = str(self._track.get("title") or "Sin título")
        title_label = QLabel(title)
        title_label.setObjectName("musicTrackTitle")
        title_label.setWordWrap(True)
        info.addWidget(title_label)
        artist = str(self._track.get("artist") or self._track.get("display_artist") or "").strip()
        state = _track_state(self._track, watched_paths)
        sub = f"{artist} · {state}" if artist else state
        sub_label = QLabel(sub)
        sub_label.setObjectName("musicTrackSub")
        sub_label.setWordWrap(True)
        info.addWidget(sub_label)
        layout.addLayout(info, 1)

        btn_play = QPushButton("▶")
        btn_play.setObjectName("primaryButton")
        btn_play.setToolTip("Reproducir esta canción")
        btn_play.setAccessibleName(f"Reproducir {title}")
        btn_play.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_play.setFixedSize(44, 36)
        btn_play.clicked.connect(lambda _=False: self.play_clicked.emit(dict(self._track)))
        layout.addWidget(btn_play)

        btn_add = QPushButton("+ Cola")
        btn_add.setObjectName("ghostButton")
        btn_add.setToolTip("Añadir a la cola de reproducción")
        btn_add.setAccessibleName(f"Añadir {title} a la cola")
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

        header_row = QHBoxLayout()
        header_row.setSpacing(12)
        try:
            from ui.music_covers import cover_label

            _cover_path = str(group.get("cover") or group.get("poster") or "")
            if not _cover_path and tracks:
                _cover_path = str(tracks[0].get("cover") or tracks[0].get("poster") or "")
            header_row.addWidget(cover_label(title, _cover_path, 64))
        except Exception:  # noqa: BLE001 - cabecera sin portada si falla
            pass
        _head_col = QVBoxLayout()
        _head_col.setSpacing(4)
        header = QLabel(f"📁 {title}")
        header.setObjectName("musicDialogTitle")
        header.setWordWrap(True)
        _head_col.addWidget(header)

        rel = str(group.get("rel_dir") or "")
        count = len(tracks)
        sub = f"🎵 {count} {'canción' if count == 1 else 'canciones'}"
        if rel:
            sub += f" · {rel}"
        sub_label = QLabel(sub)
        sub_label.setObjectName("musicDialogSub")
        sub_label.setWordWrap(True)
        _head_col.addWidget(sub_label)
        header_row.addLayout(_head_col, 1)
        outer.addLayout(header_row)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.btn_play_all = QPushButton("▶ Reproducir carpeta")
        self.btn_play_all.setObjectName("primaryButton")
        self.btn_play_all.setToolTip("Reproduce todas las canciones en orden")
        self.btn_play_all.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_play_all.setEnabled(bool(tracks))
        self.btn_play_all.clicked.connect(self._on_play_all)
        actions.addWidget(self.btn_play_all)
        self.btn_enqueue_all = QPushButton("+ Añadir carpeta a la cola")
        self.btn_enqueue_all.setObjectName("ghostButton")
        self.btn_enqueue_all.setEnabled(bool(tracks))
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
            empty.setObjectName("musicDialogEmpty")
            empty.setWordWrap(True)
            rows.addWidget(empty)
        scroll.setWidget(container)
        outer.addWidget(scroll, 1)

        bottom = QHBoxLayout()
        bottom.addStretch(1)
        btn_close = QPushButton("Cerrar")
        btn_close.setObjectName("ghostButton")
        btn_close.clicked.connect(self.accept)
        bottom.addWidget(btn_close)
        outer.addLayout(bottom)

    def _on_play_all(self) -> None:
        self.play_folder_requested.emit(dict(self._group))

    def _on_enqueue_all(self) -> None:
        self.enqueue_requested.emit(dict(self._group))
