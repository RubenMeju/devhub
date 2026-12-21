"""Subsistema de ``OcioTab`` (Fase C, troceo de dioses).

Extraidos tal cual de ``ui.ocio_tab``: mismos metodos y
contratos; ``OcioTab`` compone este mixin y la API publica
(senal ``scan_state_changed`` incluida) no cambia.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtWidgets import (
    QMessageBox,
    QWidget,
)

from ui.ocio_workers import (
    _DETACHED_WORKERS,  # noqa: F401 - re-export (tests: mod._DETACHED_WORKERS)
    )


import logging

logger = logging.getLogger("ui.ocio_tab")

class OcioMusicMixin:
    def _close_music_dialogs(self) -> None:
        for child in self.findChildren(QWidget):
            try:
                if child.__class__.__name__ in ("MusicFolderDialog", "MusicArtistDialog"):
                    child.accept()
            except (RuntimeError, AttributeError):
                continue

    def _open_music_artist_dialog(self, artist: dict[str, Any]) -> None:
        from ui.music_artist_dialog import MusicArtistDialog

        try:
            dialog = MusicArtistDialog(
                artist=artist,
                watched_paths=self._watched_paths(),
                parent=self,
            )
            dialog.play_requested.connect(self._on_music_dialog_play)
            dialog.play_album_requested.connect(self._on_music_folder_play)
            dialog.open_album_requested.connect(self._on_music_album_open)
            dialog.play_artist_requested.connect(self._on_music_artist_play)
            dialog.enqueue_requested.connect(self._on_music_enqueue)
            try:
                win = self.window()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_music.py:_open_music_artist_dialog fallo ignorado: %r", exc)
                win = None
            if win is not None:
                try:
                    avail = win.geometry()
                    dw = max(640, min(900, int(avail.width() * 0.62)))
                    dh = max(560, min(760, int(avail.height() * 0.78)))
                    dialog.resize(dw, dh)
                    frame = dialog.frameGeometry()
                    frame.moveCenter(avail.center())
                    dialog.move(frame.topLeft())
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/ocio_music.py:_open_music_artist_dialog fallo ignorado: %r", exc)
            dialog.exec()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_music.py:_open_music_artist_dialog fallo ignorado: %r", exc)
            try:
                QMessageBox.critical(self, "Error", f"No se pudo abrir el cantante: {exc}")
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_music.py:_open_music_artist_dialog fallo ignorado: %r", exc)

    def _on_music_album_open(self, album: dict[str, Any]) -> None:
        """Abrir la ficha del álbum encima de la del cantante."""
        try:
            self._open_music_folder_dialog(dict(album) if isinstance(album, dict) else {})
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_music.py:_on_music_album_open fallo ignorado: %r", exc)

    def _on_music_artist_play(self, artist: dict[str, Any]) -> None:
        self._close_music_dialogs()
        try:
            self._play_music_artist(dict(artist) if isinstance(artist, dict) else {})
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_music.py:_on_music_artist_play fallo ignorado: %r", exc)

    @staticmethod
    def _artist_all_tracks(artist: dict[str, Any]) -> list[dict[str, Any]]:
        """Todas las pistas del cantante: álbumes en orden + sueltas."""
        ordered: list[dict[str, Any]] = []
        try:
            for album in (artist.get("albums") or []):
                if not isinstance(album, dict):
                    continue
                for t in (album.get("tracks") or []):
                    if isinstance(t, dict) and t.get("path"):
                        ordered.append(dict(t))
            for t in (artist.get("loose_tracks") or []):
                if isinstance(t, dict) and t.get("path"):
                    ordered.append(dict(t))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_music.py:_artist_all_tracks fallo ignorado: %r", exc)
        return ordered

    def _play_music_artist(self, artist: dict[str, Any]) -> None:
        """Reproduce un cantante completo (álbumes ordenados + sueltas)."""
        tracks = self._artist_all_tracks(artist)
        tracks = [t for t in tracks if t.get("path") and Path(str(t["path"])).is_file()]
        if not tracks:
            try:
                QMessageBox.information(self, "Música", "Este cantante no tiene canciones reproducibles.")
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_music.py:_play_music_artist fallo ignorado: %r", exc)
            return
        self._music_queue = tracks
        self._music_queue_pos = 0
        self._music_queue_active = True
        self._play_item(dict(tracks[0]))

    def _open_music_folder_dialog(self, group: dict[str, Any]) -> None:
        from ui.music_folder_dialog import MusicFolderDialog

        try:
            dialog = MusicFolderDialog(
                group=group,
                watched_paths=self._watched_paths(),
                parent=self,
            )
            dialog.play_requested.connect(self._on_music_dialog_play)
            dialog.play_folder_requested.connect(self._on_music_folder_play)
            dialog.enqueue_requested.connect(self._on_music_enqueue)
            try:
                win = self.window()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_music.py:_open_music_folder_dialog fallo ignorado: %r", exc)
                win = None
            if win is not None:
                try:
                    avail = win.geometry()
                    dw = max(620, min(860, int(avail.width() * 0.6)))
                    dh = max(520, min(720, int(avail.height() * 0.75)))
                    dialog.resize(dw, dh)
                    frame = dialog.frameGeometry()
                    frame.moveCenter(avail.center())
                    dialog.move(frame.topLeft())
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/ocio_music.py:_open_music_folder_dialog fallo ignorado: %r", exc)
            dialog.exec()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_music.py:_open_music_folder_dialog fallo ignorado: %r", exc)
            try:
                QMessageBox.critical(self, "Error", f"No se pudo abrir la carpeta: {exc}")
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_music.py:_open_music_folder_dialog fallo ignorado: %r", exc)

    def _on_music_dialog_play(self, track: dict[str, Any]) -> None:
        """Reproducir una canción desde la ficha: cierra y reproduce."""
        try:
            target = dict(track) if isinstance(track, dict) else {}
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_music.py:_on_music_dialog_play fallo ignorado: %r", exc)
            target = {}
        # Cerrar todas las fichas de música abiertas (modal exec).
        self._close_music_dialogs()
        if target:
            self._play_music_track(target)

    def _on_music_folder_play(self, group: dict[str, Any]) -> None:
        self._close_music_dialogs()
        try:
            self._play_music_folder(dict(group) if isinstance(group, dict) else {})
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_music.py:_on_music_folder_play fallo ignorado: %r", exc)

    def _on_music_enqueue(self, item: dict[str, Any]) -> None:
        """Añade pista, carpeta o cantante entero a la cola (sin reproducir)."""
        try:
            if not isinstance(item, dict):
                return
            if item.get("kind") == "musicartist":
                tracks = self._artist_all_tracks(item)
                added = 0
                for t in tracks:
                    if self._enqueue_track(t, notify=False):
                        added += 1
                self._notify_music_queue(f"Añadidas {added} canciones a la cola.")
            elif item.get("kind") == "musicdir":
                tracks = [dict(t) for t in (item.get("tracks") or []) if isinstance(t, dict)]
                added = 0
                for t in tracks:
                    if self._enqueue_track(t, notify=False):
                        added += 1
                self._notify_music_queue(f"Añadidas {added} canciones a la cola.")
            else:
                if self._enqueue_track(dict(item), notify=True):
                    pass
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_music.py:_on_music_enqueue fallo ignorado: %r", exc)

    def _enqueue_track(self, track: dict[str, Any], notify: bool = True) -> bool:
        try:
            path = str(track.get("path") or "")
            if not path or not Path(path).is_file():
                return False
            queue = getattr(self, "_music_queue", None)
            if not isinstance(queue, list):
                queue = []
                self._music_queue = queue
            known = {str(t.get("path") or "") for t in queue if isinstance(t, dict)}
            if path in known:
                if notify:
                    self._notify_music_queue("Ya está en la cola.")
                return False
            queue.append(dict(track))
            if notify:
                self._notify_music_queue(f"Añadida a la cola ({len(queue)}).")
            return True
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_music.py:_enqueue_track fallo ignorado: %r", exc)
            return False

    def _notify_music_queue(self, text: str) -> None:
        # Fase 1: la cola musical avisa por toast, no por scan_label
        # (reservado al progreso de escaneo). Fallback al label si el
        # toast aún no existe (p. ej. tests sin _build_ui completo).
        try:
            toast = getattr(self, "_toast", None)
            if toast is not None:
                self.show_toast(f"🎵 {text}")
                return
            self.scan_label.setText(f"🎵 {text}")
            self.scan_label.setToolTip(f"Cola de música: {len(getattr(self, '_music_queue', None) or [])} canciones")
        except (RuntimeError, AttributeError):
            pass

    def _play_music_track(self, track: dict[str, Any]) -> None:
        """Reproduce una canción suelta (reinicia la cola a ese punto)."""
        try:
            target = dict(track) if isinstance(track, dict) else {}
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_music.py:_play_music_track fallo ignorado: %r", exc)
            return
        if not target.get("path"):
            return
        # Cola = carpeta de la pista si se conoce, si no la pista sola.
        group = self._find_music_group_for(target)
        if group is not None:
            tracks = [dict(t) for t in (group.get("tracks") or []) if isinstance(t, dict)]
            if target.get("path") in {str(t.get("path") or "") for t in tracks}:
                self._music_queue = tracks
                self._music_queue_active = True
                self._music_queue_pos = next(
                    (i for i, t in enumerate(tracks) if str(t.get("path") or "") == str(target.get("path") or "")),
                    0,
                )
                self._play_item(target)
                return
        self._music_queue = [target]
        self._music_queue_pos = 0
        self._music_queue_active = True
        self._play_item(target)

    def _play_music_folder(self, group: dict[str, Any]) -> None:
        """Reproduce una carpeta completa en orden (nº pista → título)."""
        try:
            tracks = [dict(t) for t in (group.get("tracks") or []) if isinstance(t, dict)]
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_music.py:_play_music_folder fallo ignorado: %r", exc)
            tracks = []
        tracks = [t for t in tracks if t.get("path") and Path(str(t["path"])).is_file()]
        if not tracks:
            try:
                QMessageBox.information(self, "Música", "Esta carpeta no tiene canciones reproducibles.")
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_music.py:_play_music_folder fallo ignorado: %r", exc)
            return
        self._music_queue = tracks
        self._music_queue_pos = 0
        self._music_queue_active = True
        self._play_item(dict(tracks[0]))

    def _find_music_group_for(self, track: dict[str, Any]) -> dict[str, Any] | None:
        try:
            path = str(track.get("path") or "")
            rel = str(track.get("rel_dir") or "")
            for g in (getattr(self, "_music_groups", None) or []):
                if not isinstance(g, dict):
                    continue
                if rel and str(g.get("rel_dir") or "") == rel:
                    return g
                for t in (g.get("tracks") or []):
                    if isinstance(t, dict) and str(t.get("path") or "") == path:
                        return g
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_music.py:_find_music_group_for fallo ignorado: %r", exc)
        return None

    def _advance_music_queue(self) -> bool:
        """Avanza a la siguiente canción de la cola musical, si la hay."""
        try:
            if not getattr(self, "_music_queue_active", False):
                return False
            queue = getattr(self, "_music_queue", None) or []
            # Ojo: `pos or -1` convertiría el 0 legítimo en -1 (repetiría
            # la primera pista); solo None cae al centinela.
            _raw_pos = getattr(self, "_music_queue_pos", -1)
            pos = int(_raw_pos) if _raw_pos is not None else -1
            nxt = pos + 1
            if 0 <= nxt < len(queue):
                self._music_queue_pos = nxt
                self._play_item(dict(queue[nxt]))
                return True
            self._music_queue_active = False
            self._music_queue_pos = -1
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_music.py:_advance_music_queue fallo ignorado: %r", exc)
        return False
