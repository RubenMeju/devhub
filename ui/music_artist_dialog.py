"""Ficha de cantante: sus álbumes ordenados + sueltas + reproducir todo.

Nivel 1 de la biblioteca musical (1 tarjeta = 1 cantante). Cada álbum
puede abrirse en :class:`ui.music_folder_dialog.MusicFolderDialog`.
"""

from __future__ import annotations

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

from ui.music_folder_dialog import _TrackRow
from ui.theme import BG


class _AlbumHeader(QFrame):
    open_clicked = Signal(dict)
    play_clicked = Signal(dict)
    enqueue_clicked = Signal(dict)

    def __init__(self, album: dict[str, Any], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._album = dict(album)
        self.setObjectName("musicAlbumHeader")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(10)

        title = str(album.get("title") or "Álbum")
        year = album.get("album_year")
        count = int(album.get("track_count") or len(album.get("tracks") or []))
        head = f"📁 {title}"
        if isinstance(year, int) and not isinstance(year, bool):
            head += f" · {year}"
        title_label = QLabel(head)
        title_label.setObjectName("musicTrackTitle")
        title_label.setWordWrap(True)
        layout.addWidget(title_label, 1)

        sub = f"🎵 {count} {'canción' if count == 1 else 'canciones'}"
        sub_label = QLabel(sub)
        sub_label.setObjectName("musicDialogSub")
        layout.addWidget(sub_label)

        btn_open = QPushButton("Abrir")
        btn_open.setObjectName("ghostButton")
        btn_open.setToolTip("Ver las canciones del álbum")
        btn_open.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_open.clicked.connect(lambda _=False: self.open_clicked.emit(dict(self._album)))
        layout.addWidget(btn_open)

        btn_play = QPushButton("▶")
        btn_play.setObjectName("primaryButton")
        btn_play.setToolTip("Reproducir el álbum")
        btn_play.setAccessibleName(f"Reproducir {title}")
        btn_play.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_play.setFixedSize(44, 36)
        btn_play.clicked.connect(lambda _=False: self.play_clicked.emit(dict(self._album)))
        layout.addWidget(btn_play)

        btn_add = QPushButton("+ Cola")
        btn_add.setObjectName("ghostButton")
        btn_add.setToolTip("Añadir el álbum a la cola")
        btn_add.setAccessibleName(f"Añadir {title} a la cola")
        btn_add.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_add.clicked.connect(lambda _=False: self.enqueue_clicked.emit(dict(self._album)))
        layout.addWidget(btn_add)


class MusicArtistDialog(QDialog):
    """Ficha de un cantante (grupo ``musicartist``)."""

    play_requested = Signal(dict)  # pista suelta
    play_album_requested = Signal(dict)  # álbum (musicdir)
    open_album_requested = Signal(dict)  # abrir ficha del álbum
    play_artist_requested = Signal(dict)  # artista completo
    enqueue_requested = Signal(dict)  # pista, álbum o artista a la cola

    def __init__(
        self,
        artist: dict[str, Any],
        watched_paths: set[str] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._artist = dict(artist)
        self._watched = set(watched_paths or set())
        albums = [dict(a) for a in (artist.get("albums") or []) if isinstance(a, dict)]
        loose = [dict(t) for t in (artist.get("loose_tracks") or []) if isinstance(t, dict)]
        self._albums = albums
        self._loose = loose

        title = str(artist.get("title") or "Cantante")
        self.setWindowTitle(title)
        self.setMinimumSize(600, 520)
        self.setStyleSheet(f"QDialog {{ background-color: {BG}; }}")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 16, 16, 12)
        outer.setSpacing(10)

        header_row = QHBoxLayout()
        header_row.setSpacing(12)
        try:
            from ui.music_covers import cover_label

            _cover_path = str(artist.get("cover") or artist.get("poster") or "")
            if not _cover_path and albums:
                _cover_path = str(albums[0].get("cover") or albums[0].get("poster") or "")
            header_row.addWidget(cover_label(title, _cover_path, 64))
        except Exception:  # noqa: BLE001 - cabecera sin portada si falla
            pass
        _head_col = QVBoxLayout()
        _head_col.setSpacing(4)
        header = QLabel(f"🎤 {title}")
        header.setObjectName("musicDialogTitle")
        header.setWordWrap(True)
        _head_col.addWidget(header)

        sub_label = QLabel(str(artist.get("subtitle") or ""))
        sub_label.setObjectName("musicDialogSub")
        sub_label.setWordWrap(True)
        _head_col.addWidget(sub_label)
        header_row.addLayout(_head_col, 1)
        outer.addLayout(header_row)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.btn_play_all = QPushButton("▶ Reproducir artista")
        self.btn_play_all.setObjectName("primaryButton")
        self.btn_play_all.setEnabled(bool(albums or loose))
        self.btn_play_all.setToolTip("Reproduce sus álbumes en orden + sueltas")
        self.btn_play_all.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_play_all.clicked.connect(self._on_play_all)
        actions.addWidget(self.btn_play_all)
        self.btn_enqueue_all = QPushButton("+ Añadir artista a la cola")
        self.btn_enqueue_all.setObjectName("ghostButton")
        self.btn_enqueue_all.setEnabled(bool(albums or loose))
        self.btn_enqueue_all.setToolTip("Añade todo el cantante a la cola")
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

        if albums:
            section = QLabel("Álbumes")
            section.setObjectName("musicDialogSection")
            rows.addWidget(section)
            for album in albums:
                head = _AlbumHeader(album, parent=container)
                head.open_clicked.connect(self.open_album_requested.emit)
                head.play_clicked.connect(self.play_album_requested.emit)
                head.enqueue_clicked.connect(self.enqueue_requested.emit)
                rows.addWidget(head)
        if loose:
            section = QLabel("Sueltas")
            section.setObjectName("musicDialogSection")
            rows.addWidget(section)
            for track in loose:
                row = _TrackRow(track, self._watched, parent=container)
                row.play_clicked.connect(self.play_requested.emit)
                row.enqueue_clicked.connect(self.enqueue_requested.emit)
                rows.addWidget(row)
        if not albums and not loose:
            empty = QLabel("Este cantante no tiene canciones reproducibles.")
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
        self.play_artist_requested.emit(dict(self._artist))

    def _on_enqueue_all(self) -> None:
        self.enqueue_requested.emit(dict(self._artist))
