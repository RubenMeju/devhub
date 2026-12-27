"""Subsistema de ``OcioTab`` (Fase C, troceo de dioses).

Extraidos tal cual de ``ui.ocio_tab``: mismos metodos y
contratos; ``OcioTab`` compone este mixin y la API publica
(senal ``scan_state_changed`` incluida) no cambia.
"""

from __future__ import annotations

import os
import random
import time
from pathlib import Path
from typing import Any

from core.config import (
    sanitize_music_ambient,
    sanitize_music_repeat,
    sanitize_music_shuffle,
    update_media_preferences,
)

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (
    QMessageBox,
    QWidget,
)

from ui.ocio_workers import (
    _DETACHED_WORKERS,  # noqa: F401 - re-export (tests: mod._DETACHED_WORKERS)
    )


import logging

logger = logging.getLogger("ui.ocio_tab")

# Tope de items aceptados en una sola operación de arrastre/soltado.
_MAX_DROP_ITEMS = 5000


class _DropExpandThread(QThread):
    """Expande rutas soltadas (ficheros y carpetas) fuera del hilo GUI.

    Soltar una carpeta grande recorría el disco con ``os.walk`` en el
    hilo de UI (congelaba la ventana hasta terminar). El worker solo
    enumera y construye los dicts de item; encolarlos (estado de la
    cola) sigue ocurriendo en el hilo GUI vía la señal ``expanded``.
    """

    expanded = Signal(list)

    def __init__(self, paths: list[Any], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._paths = list(paths or [])

    def run(self) -> None:  # noqa: D102 - Qt API
        items: list[dict[str, Any]] = []
        try:
            from core.music_manager import AUDIO_EXTENSIONS, PARTIAL_SUFFIXES
        except Exception as exc:  # noqa: BLE001 - nunca lanza: sin items
            logger.debug("ui/ocio_music.py:_DropExpandThread fallo ignorado: %r", exc)
            self.expanded.emit(items)
            return
        try:
            from ui.player_helpers import build_dropped_item, is_supported_audio_path
        except Exception as exc:  # noqa: BLE001 - fallback a dict mínimo
            logger.debug("ui/ocio_music.py:_DropExpandThread fallo ignorado: %r", exc)
            build_dropped_item = None  # type: ignore[assignment]
            is_supported_audio_path = None  # type: ignore[assignment]

        def _item_for(file_path: Path) -> dict[str, Any] | None:
            try:
                if callable(build_dropped_item):
                    built = build_dropped_item(str(file_path))
                    if isinstance(built, dict) and built.get("path"):
                        return built
            except Exception as exc:  # noqa: BLE001 - nunca lanza: dict mínimo
                logger.debug("ui/ocio_music.py:_DropExpandThread fallo ignorado: %r", exc)
            return {
                "path": str(file_path),
                "title": file_path.stem,
                "kind": "music",
                "artist": "",
                "subtitle": "",
            }

        try:
            for raw in self._paths:
                if len(items) >= _MAX_DROP_ITEMS or self.isInterruptionRequested():
                    break
                try:
                    candidate = Path(str(raw)).expanduser()
                    if candidate.is_dir():
                        for dirpath, _dirs, files in os.walk(candidate):
                            if (
                                len(items) >= _MAX_DROP_ITEMS
                                or self.isInterruptionRequested()
                            ):
                                break
                            for name in sorted(files):
                                if name.lower().endswith(PARTIAL_SUFFIXES):
                                    continue
                                fpath = Path(dirpath) / name
                                if fpath.suffix.lower() not in AUDIO_EXTENSIONS:
                                    continue
                                item = _item_for(fpath)
                                if item is not None:
                                    items.append(item)
                    elif candidate.is_file():
                        if callable(is_supported_audio_path) and (
                            not is_supported_audio_path(str(candidate))
                        ):
                            continue
                        item = _item_for(candidate)
                        if item is not None:
                            items.append(item)
                except Exception as exc:  # noqa: BLE001 - por ruta, nunca aborta el lote
                    logger.debug("ui/ocio_music.py:_DropExpandThread fallo ignorado: %r", exc)
                    continue
        except Exception as exc:  # noqa: BLE001 - nunca lanza: emite lo acumulado
            logger.debug("ui/ocio_music.py:_DropExpandThread fallo ignorado: %r", exc)
        self.expanded.emit(items)


class OcioMusicMixin:
    def _music_page(self) -> Any:
        """Página Música dedicada del stack, o None si no existe aún."""
        try:
            stack = getattr(self, "_home_stack", None)
            page = getattr(stack, "music_page", None) if stack is not None else None
            return page
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/ocio_music.py:_music_page fallo ignorado: %r", exc)
            return None

    def _show_music_artist_page(self, artist: dict[str, Any]) -> bool:
        """Abre el cantante/colección en la página Música (sin modal).

        Devuelve True si la página lo mostró; False -> el llamante
        usa la ficha modal histórica (respaldo en tests/legacy).
        """
        try:
            page = self._music_page()
            show = getattr(page, "show_artist", None) if page is not None else None
            if callable(show):
                self._show_music_view()
                show(dict(artist) if isinstance(artist, dict) else {})
                return True
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/ocio_music.py:_show_music_artist_page fallo ignorado: %r", exc)
        return False

    def _show_music_album_page(self, album: dict[str, Any]) -> bool:
        """Abre el álbum en la página Música (sin modal)."""
        try:
            page = self._music_page()
            show = getattr(page, "show_album", None) if page is not None else None
            if callable(show):
                self._show_music_view()
                show(dict(album) if isinstance(album, dict) else {})
                return True
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/ocio_music.py:_show_music_album_page fallo ignorado: %r", exc)
        return False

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
        tracks = [t for t in tracks if self._music_track_exists(t)]
        if not tracks:
            try:
                QMessageBox.information(self, "Música", "Este cantante no tiene canciones reproducibles.")
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_music.py:_play_music_artist fallo ignorado: %r", exc)
            return
        self._music_queue = tracks
        self._music_queue_pos = 0
        self._music_queue_active = True
        self._music_shuffle_order = None
        self._music_detached_pos = None
        self._music_reset_play_history()
        self._music_note_played(0)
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
            self._refresh_music_queue_panel()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_music.py:_on_music_enqueue fallo ignorado: %r", exc)

    def _enqueue_track(self, track: dict[str, Any], notify: bool = True) -> bool:
        try:
            path = str(track.get("path") or "")
            if not self._music_path_exists(path):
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
            # La permutación shuffle se calculó sin esta pista: si
            # luego se quita otra, la longitud volvería a coincidir y
            # la permutación vieja parecería válida sobre esta cola.
            self._music_shuffle_order = None
            if notify:
                self._notify_music_queue(f"Añadida a la cola ({len(queue)}).")
            self._music_push_state()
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
        # Contexto de vista (p. ej. «Canciones» filtrada): manda sobre
        # el grupo; se retira del payload para no contaminar la cola.
        queue_context = None
        try:
            target = dict(track) if isinstance(track, dict) else {}
            queue_context = target.pop("_queue_context", None)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_music.py:_play_music_track fallo ignorado: %r", exc)
            return
        if not target.get("path"):
            return
        if isinstance(queue_context, list) and queue_context:
            ctx_tracks = [
                dict(t) for t in queue_context
                if isinstance(t, dict) and t.get("path")
            ]
            ctx_paths = [str(t["path"]) for t in ctx_tracks]
            if str(target["path"]) in ctx_paths:
                self._music_queue = ctx_tracks
                self._music_queue_active = True
                self._music_shuffle_order = None
                self._music_detached_pos = None
                self._music_queue_pos = ctx_paths.index(str(target["path"]))
                self._music_reset_play_history()
                self._music_note_played(self._music_queue_pos_int())
                self._play_item(target)
                return
        # Cola = carpeta de la pista si se conoce, si no la pista sola.
        group = self._find_music_group_for(target)
        if group is not None:
            tracks = [dict(t) for t in (group.get("tracks") or []) if isinstance(t, dict)]
            if target.get("path") in {str(t.get("path") or "") for t in tracks}:
                self._music_queue = tracks
                self._music_queue_active = True
                self._music_shuffle_order = None
                self._music_detached_pos = None
                self._music_queue_pos = next(
                    (i for i, t in enumerate(tracks) if str(t.get("path") or "") == str(target.get("path") or "")),
                    0,
                )
                self._music_reset_play_history()
                self._music_note_played(self._music_queue_pos_int())
                self._play_item(target)
                return
        self._music_queue = [target]
        self._music_queue_pos = 0
        self._music_queue_active = True
        self._music_shuffle_order = None
        self._music_detached_pos = None
        self._music_reset_play_history()
        self._music_note_played(0)
        self._play_item(target)

    def _play_music_folder(self, group: dict[str, Any]) -> None:
        """Reproduce una carpeta completa en orden (nº pista → título)."""
        try:
            tracks = [dict(t) for t in (group.get("tracks") or []) if isinstance(t, dict)]
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_music.py:_play_music_folder fallo ignorado: %r", exc)
            tracks = []
        tracks = [t for t in tracks if self._music_track_exists(t)]
        if not tracks:
            try:
                QMessageBox.information(self, "Música", "Esta carpeta no tiene canciones reproducibles.")
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_music.py:_play_music_folder fallo ignorado: %r", exc)
            return
        self._music_queue = tracks
        self._music_queue_pos = 0
        self._music_queue_active = True
        self._music_shuffle_order = None
        self._music_detached_pos = None
        self._music_reset_play_history()
        self._music_note_played(0)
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

    # ------------------------------------------------------------------
    # Modos de cola (repeat/shuffle) + navegación siguiente/anterior.
    # La cola vive en OcioTab (_music_queue/_pos/_active); el orden
    # efectivo es secuencial o la permutación shuffle vigente. Todos
    # los métodos son defensivos: nunca lanzan.
    # ------------------------------------------------------------------
    def _music_repeat_mode(self) -> str:
        try:
            return sanitize_music_repeat(getattr(self, "_music_repeat", "off"))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_music.py:_music_repeat_mode fallo ignorado: %r", exc)
            return "off"

    def _music_shuffle_enabled(self) -> bool:
        try:
            return sanitize_music_shuffle(getattr(self, "_music_shuffle", False))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_music.py:_music_shuffle_enabled fallo ignorado: %r", exc)
            return bool(getattr(self, "_music_shuffle", False))

    def _music_ambient_enabled(self) -> bool:
        try:
            return sanitize_music_ambient(getattr(self, "_music_ambient", True))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_music.py:_music_ambient_enabled fallo ignorado: %r", exc)
            return True

    def _music_set_ambient(self, enabled: bool) -> bool:
        """Aplica el tinte ambiental (la persistencia va por Ajustes)."""
        try:
            self._music_ambient = bool(enabled) and sanitize_music_ambient(True)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_music.py:_music_set_ambient fallo ignorado: %r", exc)
            self._music_ambient = bool(enabled)
        self._music_push_state()
        return self._music_ambient_enabled()

    def _music_persist_modes(self) -> None:
        """Persiste repeat/shuffle (media.*) sin romper la reproducción."""
        try:
            fresh, _res = update_media_preferences(
                music_repeat=self._music_repeat_mode(),
                music_shuffle=self._music_shuffle_enabled(),
            )
            notify = getattr(self, "_notify_config_fresh", None)
            if callable(notify):
                notify(fresh)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_music.py:_music_persist_modes fallo ignorado: %r", exc)

    def _music_set_repeat(self, mode: str) -> str:
        try:
            self._music_repeat = sanitize_music_repeat(mode)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_music.py:_music_set_repeat fallo ignorado: %r", exc)
            self._music_repeat = "off"
        self._music_persist_modes()
        self._music_push_state()
        return self._music_repeat_mode()

    def _music_cycle_repeat(self) -> str:
        order = ("off", "all", "one")
        cur = self._music_repeat_mode()
        try:
            nxt = order[(order.index(cur) + 1) % len(order)]
        except ValueError:
            nxt = "off"
        return self._music_set_repeat(nxt)

    def _music_set_shuffle(self, enabled: bool) -> bool:
        try:
            self._music_shuffle = bool(enabled) and sanitize_music_shuffle(True)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_music.py:_music_set_shuffle fallo ignorado: %r", exc)
            self._music_shuffle = bool(enabled)
        # Orden nuevo al activar (y al desactivar no hace falta: el
        # efectivo pasa a ser secuencial).
        try:
            self._music_shuffle_order = None
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_music.py:_music_set_shuffle fallo ignorado: %r", exc)
        self._music_persist_modes()
        self._music_push_state()
        return self._music_shuffle_enabled()

    def _music_effective_order(self) -> list[int]:
        """Orden de reproducción: secuencial o permutación shuffle."""
        try:
            queue = getattr(self, "_music_queue", None) or []
            n = len(queue)
            if n == 0:
                return []
            if not self._music_shuffle_enabled():
                return list(range(n))
            order = getattr(self, "_music_shuffle_order", None)
            valid = (
                isinstance(order, list)
                and len(order) == n
                and set(order) == set(range(n))
            )
            if not valid:
                order = list(range(n))
                random.shuffle(order)
                # La pista actual primero: al activar shuffle a mitad
                # de cola, "siguiente" recorre el resto sin repetirla.
                cur = getattr(self, "_music_queue_pos", -1)
                try:
                    cur_i = int(cur) if cur is not None else -1
                except (TypeError, ValueError):
                    cur_i = -1
                if cur_i in order:
                    order.remove(cur_i)
                    order.insert(0, cur_i)
                try:
                    self._music_shuffle_order = list(order)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/ocio_music.py:_music_effective_order fallo ignorado: %r", exc)
            return list(order)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_music.py:_music_effective_order fallo ignorado: %r", exc)
            try:
                return list(range(len(getattr(self, "_music_queue", None) or [])))
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_music.py:_music_effective_order fallo ignorado: %r", exc)
                return []

    def _music_path_exists(self, path: str) -> bool:
        """Existencia en disco con caché de 30 s (patrón de PlayerWidget).

        Sin esto, reproducir un artista/álbum en NAS/red hacía cientos
        de ``stat()`` síncronos en el hilo GUI al filtrar la cola.
        Durante la ventana TTL una pista recién borrada "parece"
        existir; se resuelve al abrir: la cola salta borradas de forma
        perezosa y ``_play_item`` avisa si el fichero ya no está.
        """
        try:
            key = str(path or "")
            if not key:
                return False
            cache = getattr(self, "_music_exists_cache", None)
            if not isinstance(cache, dict):
                cache = {}
                self._music_exists_cache = cache
            now = time.monotonic()
            hit = cache.get(key)
            if hit is not None:
                checked_at, exists = hit
                if now - checked_at < 30.0:
                    return bool(exists)
            exists = Path(key).is_file()
            cache[key] = (now, bool(exists))
            return bool(exists)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_music.py:_music_path_exists fallo ignorado: %r", exc)
            return False

    def _music_track_exists(self, track: Any) -> bool:
        try:
            path = str(track.get("path") or "") if isinstance(track, dict) else ""
            return self._music_path_exists(path)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_music.py:_music_track_exists fallo ignorado: %r", exc)
            return False

    def _music_queue_pos_int(self) -> int:
        raw = getattr(self, "_music_queue_pos", -1)
        try:
            return int(raw) if raw is not None else -1
        except (TypeError, ValueError):
            return -1

    def _music_next_index(self, from_pos: int | None = None) -> int | None:
        """Índice de la siguiente pista (salta archivos ausentes).

        Repeat "one" se trata como "off" aquí (lo resuelve el fin de
        tema); repeat "all" envuelve al principio del orden.
        """
        try:
            if not getattr(self, "_music_queue_active", False):
                return None
            queue = getattr(self, "_music_queue", None) or []
            if not queue:
                return None
            cur = self._music_queue_pos_int() if from_pos is None else int(from_pos)
            order = self._music_effective_order()
            if cur in order:
                start = order.index(cur) + 1
                candidates = order[start:]
            else:
                candidates = list(order)
            for idx in candidates:
                if 0 <= idx < len(queue) and self._music_track_exists(queue[idx]):
                    return idx
            if self._music_repeat_mode() == "all":
                for idx in order:
                    if 0 <= idx < len(queue) and self._music_track_exists(queue[idx]):
                        return idx
            return None
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_music.py:_music_next_index fallo ignorado: %r", exc)
            return None

    def _music_prev_index(self, from_pos: int | None = None) -> int | None:
        """Índice de la pista anterior (espejo de `_music_next_index`)."""
        try:
            if not getattr(self, "_music_queue_active", False):
                return None
            queue = getattr(self, "_music_queue", None) or []
            if not queue:
                return None
            cur = self._music_queue_pos_int() if from_pos is None else int(from_pos)
            order = self._music_effective_order()
            if cur in order:
                start = order.index(cur) - 1
                candidates = list(reversed(order[: start + 1])) if start >= 0 else []
            else:
                candidates = list(reversed(order))
            for idx in candidates:
                if 0 <= idx < len(queue) and self._music_track_exists(queue[idx]):
                    return idx
            if self._music_repeat_mode() == "all":
                for idx in reversed(order):
                    if 0 <= idx < len(queue) and self._music_track_exists(queue[idx]):
                        return idx
            return None
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_music.py:_music_prev_index fallo ignorado: %r", exc)
            return None

    # -- Historial de reproducción (para «anterior» real) ------------

    def _music_play_history_list(self) -> list[int]:
        hist = getattr(self, "_music_play_history", None)
        if not isinstance(hist, list):
            hist = []
            self._music_play_history = hist
        return hist

    def _music_note_played(self, index: int) -> None:
        """Anota una reproducción en la pila de «anterior» (acotada)."""
        try:
            idx = int(index)
        except (TypeError, ValueError):
            return
        try:
            hist = self._music_play_history_list()
            if not hist or hist[-1] != idx:
                hist.append(idx)
                del hist[:-200]
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_music.py:_music_note_played fallo ignorado: %r", exc)

    def _music_reset_play_history(self) -> None:
        try:
            self._music_play_history_list().clear()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_music.py:_music_reset_play_history fallo ignorado: %r", exc)

    def _music_prev_from_history(self) -> int | None:
        """«Anterior» SEGÚN LO ESCUCHADO (no el orden): consume la pila.

        Descarta la pista actual y devuelve la anterior reproducida
        que siga en la cola y en disco. Solo si la cima de la pila es
        la posición actual (invariante mantenido al reproducir);
        en caso contrario el llamante cae al orden efectivo.
        """
        try:
            hist = self._music_play_history_list()
            pos = self._music_queue_pos_int()
            if len(hist) < 2 or hist[-1] != pos:
                return None
            queue = getattr(self, "_music_queue", None) or []
            hist.pop()
            while hist:
                cand = hist[-1]
                if 0 <= cand < len(queue) and self._music_track_exists(queue[cand]):
                    return cand
                hist.pop()
            return None
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_music.py:_music_prev_from_history fallo ignorado: %r", exc)
            return None

    def _music_has_nav(self) -> tuple[bool, bool]:
        """(hay siguiente, hay anterior) según el orden EFECTIVO.

        Sin tocar disco (ver _music_push_state): solo posición en la
        permutación/orden secuencial y repeat-all. La existencia real
        de los ficheros la valida el avance al pulsar.
        """
        try:
            if not getattr(self, "_music_queue_active", False):
                return False, False
            queue = getattr(self, "_music_queue", None) or []
            if not queue:
                return False, False
            order = self._music_effective_order()
            if not order:
                return False, False
            pos = self._music_queue_pos_int()
            repeat_all = self._music_repeat_mode() == "all"
            if pos in order:
                idx = order.index(pos)
                return (
                    bool(idx + 1 < len(order) or repeat_all),
                    bool(idx > 0 or repeat_all),
                )
            return bool(order), bool(order)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_music.py:_music_has_nav fallo ignorado: %r", exc)
            return False, False

    def _music_push_state(self, snapshot: Any = None) -> None:
        """Publica el estado musical (mini-barra global) si hay señal.

        Payload vacío = sin música activa (la mini-barra se oculta).
        Lee la foto del reproductor si existe (`playback_snapshot`);
        en tabs sintéticos sin señal simplemente no hace nada.

        ``snapshot`` (opcional): foto ya construida por el emisor de
        ``playback_state_changed`` — evita construirla dos veces por
        tick (antes el slot del puente recibía el payload y lo
        descartaba, fotografiando otra vez el mismo player).
        """
        try:
            signal = getattr(self, "music_playback_changed", None)
            if signal is None:
                return
            payload: dict[str, Any] = {}
            try:
                snap_data = snapshot if isinstance(snapshot, dict) else None
                if snap_data is None:
                    player = getattr(self, "_player_widget", None)
                    snap = getattr(player, "playback_snapshot", None)
                    if callable(snap):
                        maybe = snap()
                        if isinstance(maybe, dict):
                            snap_data = maybe
                if isinstance(snap_data, dict):
                    payload.update(snap_data)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_music.py:_music_push_state fallo ignorado: %r", exc)
            try:
                item = payload.get("item") if isinstance(payload.get("item"), dict) else None
                if item is None:
                    item = getattr(self, "_player_item", None)
                if not isinstance(item, dict):
                    item = {}
                kind = str(payload.get("kind") or item.get("kind") or "")
                # Activa = música cargada y en marcha/pausa/reanudando.
                # Al parar (Volver/Detener) o terminar sin siguiente la
                # foto deja de cumplirlo y la mini-barra se oculta,
                # aunque la cola siga marcada como activa.
                if "playing" in payload or "paused" in payload:
                    active = bool(
                        kind == "music"
                        and item
                        and (
                            payload.get("playing")
                            or payload.get("paused")
                            or payload.get("seeking_resume")
                        )
                    )
                else:
                    active = bool(
                        kind == "music"
                        and getattr(self, "_music_queue_active", False)
                    )
                queue = getattr(self, "_music_queue", None) or []
                payload.update({
                    "active": bool(active and kind == "music"),
                    "kind": kind,
                    "title": str(payload.get("title") or item.get("title") or ""),
                    "artist": str(
                        payload.get("artist")
                        or item.get("artist")
                        or item.get("subtitle")
                        or ""
                    ),
                    "cover": str(
                        payload.get("cover")
                        or item.get("cover")
                        or item.get("poster")
                        or ""
                    ),
                    "album": str(payload.get("album") or item.get("album") or ""),
                    "year": payload.get("year", item.get("year")),
                    "status": str(payload.get("status") or ""),
                    "ambient": self._music_ambient_enabled(),
                    "repeat": self._music_repeat_mode(),
                    "shuffle": self._music_shuffle_enabled(),
                    "queue_len": len(queue) if isinstance(queue, list) else 0,
                    "queue_pos": self._music_queue_pos_int(),
                    "queue_active": bool(getattr(self, "_music_queue_active", False)),
                    "has_next": payload.get("has_next", False),
                    "has_prev": False,
                })
                # Habilitar anterior/siguiente según la cola vigente,
                # SIN stat por pista: esto corre a 10 Hz en modo audio
                # y _music_next_index/_prev hacen Path.is_file() por
                # candidato (en NAS era jitter constante). La validez
                # en disco se resuelve al pulsar (el avance salta las
                # borradas igualmente), así que basta saber si hay
                # candidato en el orden efectivo.
                try:
                    has_next, has_prev = self._music_has_nav()
                    payload["has_next"] = has_next
                    payload["has_prev"] = has_prev
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/ocio_music.py:_music_push_state fallo ignorado: %r", exc)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_music.py:_music_push_state fallo ignorado: %r", exc)
            # ¿Se está viendo Now Playing? La mini-barra global se
            # oculta en ese caso (controles duplicados en pantalla).
            try:
                _stack = getattr(self, "view_stack", None)
                _page = getattr(self, "player_page", None)
                payload["now_playing"] = bool(
                    payload.get("active")
                    and _stack is not None
                    and _page is not None
                    and _stack.currentWidget() is _page
                )
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_music.py:_music_push_state fallo ignorado: %r", exc)
                payload["now_playing"] = False
            # La barra Now Playing (página del reproductor) comparte foto.
            try:
                bar = getattr(self, "_music_transport", None)
                if bar is not None:
                    bar.set_state(dict(payload))
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_music.py:_music_push_state fallo ignorado: %r", exc)
            # La miniatura PiP musical (si existe) comparte la misma foto.
            try:
                _pip_win = getattr(self, "_pip_music_window", None)
                if _pip_win is not None:
                    _pip_win.set_state(dict(payload))
                    # Fin de cola (o parada): el envoltorio no debe quedar
                    # flotando vacío. Con la cola aún activa (cambio de
                    # pista en curso) no se toca: parpadearía entre temas.
                    if (
                        _pip_win.isVisible()
                        and not payload.get("active")
                        and not payload.get("queue_active")
                    ):
                        _pip_win.hide()
                        try:
                            self._save_pip_music_geometry(_pip_win)
                        except Exception as exc:  # noqa: BLE001 - nunca lanza
                            logger.debug("ui/ocio_music.py:_music_push_state PiP guardar fallo ignorado: %r", exc)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_music.py:_music_push_state PiP fallo ignorado: %r", exc)
            try:
                _pw = getattr(self, "_player_widget", None)
                _set_amb = getattr(_pw, "set_music_ambient", None)
                if callable(_set_amb):
                    _set_amb(bool(payload.get("ambient", True)))
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_music.py:_music_push_state ambiente fallo ignorado: %r", exc)
            # Marcador «sonando ahora» en la biblioteca + estado de la
            # fila actual del diálogo de cola (sin rebuilds).
            try:
                _stack = getattr(self, "view_stack", None)
                _mp = getattr(_stack, "music_page", None) or getattr(
                    self, "music_page", None)
                _setter = getattr(_mp, "set_now_playing", None)
                if callable(_setter):
                    _now_path = ""
                    if payload.get("active") and isinstance(item, dict):
                        _now_path = str(item.get("path") or "")
                    _setter(_now_path, bool(payload.get("playing")))
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_music.py:_music_push_state now fallo ignorado: %r", exc)
            try:
                _panel = getattr(self, "_music_queue_panel", None)
                _qlist = getattr(_panel, "list_widget", None)
                _set_playing = getattr(_qlist, "set_playing", None)
                if callable(_set_playing):
                    _set_playing(bool(payload.get("playing")))
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_music.py:_music_push_state cola fallo ignorado: %r", exc)
            signal.emit(dict(payload))
        except (RuntimeError, AttributeError):
            return
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_music.py:_music_push_state fallo ignorado: %r", exc)

    def _on_music_track_finished(self, item: dict[str, Any]) -> None:
        """Fin natural de una canción: repeat-one, siguiente o parar.

        Lo emite `PlayerWidget.track_finished` (EndOfMedia). Para
        series/películas no hace nada (la cola musical no está activa
        o el item no es música).
        """
        try:
            if not getattr(self, "_music_queue_active", False):
                return
            if not isinstance(item, dict) or str(item.get("kind") or "") != "music":
                return
            # Scrobbling: haber llegado al final también cuenta (si el
            # umbral de posición no llegó a dispararse).
            finish = getattr(self, "_scrobble_maybe_finish", None)
            if callable(finish):
                try:
                    finish(item)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/ocio_music.py:_on_music_track_finished scrobble fallo ignorado: %r", exc)
            player = getattr(self, "_player_widget", None)
            queue = getattr(self, "_music_queue", None) or []
            # Gapless: el widget YA cambió al tema precargado y suena;
            # solo hay que sincronizar la cola (sin reaperturas ni
            # repeat-one: sonar desde 0 ya es la repetición).
            _swapped = (
                str(getattr(player, "_gapless_swapped_path", "") or "")
                if player is not None else ""
            )
            if _swapped:
                try:
                    player._gapless_swapped_path = ""
                except Exception:  # noqa: BLE001 - el flag se limpia igual abajo
                    pass
                _found_at = None
                for _i, _t in enumerate(queue):
                    if isinstance(_t, dict) and str(_t.get("path") or "") == _swapped:
                        _found_at = _i
                        break
                if _found_at is not None:
                    self._music_queue_pos = _found_at
                    self._music_note_played(_found_at)
                    _begin = getattr(self, "_scrobble_begin", None)
                    if callable(_begin):
                        try:
                            _begin(dict(queue[_found_at]))
                        except Exception as exc2:  # noqa: BLE001 - sin scrobble si falla
                            logger.debug(
                                "ui/ocio_music.py:_on_music_track_finished "
                                "gapless scrobble begin fallo ignorado: %r", exc2)
                    self._music_push_state()
                    return
                # La precargada ya no está en la cola (quitada tras
                # precargar): se cancela el swap y se avanza normal.
                _cancel = getattr(player, "_gapless_cancel_swap", None)
                if callable(_cancel):
                    try:
                        _cancel()
                    except Exception as exc2:  # noqa: BLE001 - el flujo normal sigue
                        logger.debug(
                            "ui/ocio_music.py:_on_music_track_finished "
                            "gapless cancel fallo ignorado: %r", exc2)
            # Pista desacoplada: sonó una canción eliminada de la cola a
            # mitad de reproducción (ver _music_queue_remove). Al
            # terminar manda su sucesora —la que ocupó su hueco— sobre
            # repeat-one (el usuario la quitó a propósito) y sobre
            # _music_next_index (que saltaría a la siguiente tras ella).
            # El flag se consume en este EOF sí o sí; la comprobación
            # por ruta protege ante flags obsoletos.
            detached = getattr(self, "_music_detached_pos", None)
            self._music_detached_pos = None
            detached_next: int | None = None
            if isinstance(detached, int) and 0 <= detached < len(queue):
                finished_path = str(item.get("path") or "")
                queue_paths = {
                    str(t.get("path") or "")
                    for t in queue
                    if isinstance(t, dict)
                }
                if finished_path and finished_path not in queue_paths:
                    detached_next = detached
            if detached_next is None and self._music_repeat_mode() == "one":
                # Repetir el mismo tema sin reapertura completa.
                try:
                    if player is not None:
                        seek = getattr(player, "request_seek", None)
                        if callable(seek):
                            seek(0, origin="button")
                        toggle = getattr(player, "toggle_play", None)
                        if callable(toggle):
                            toggle()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/ocio_music.py:_on_music_track_finished fallo ignorado: %r", exc)
                self._music_push_state()
                return
            nxt = (
                detached_next
                if detached_next is not None
                else self._music_next_index()
            )
            if nxt is None:
                self._music_queue_active = False
                self._music_queue_pos = -1
                self._music_push_state()
                return
            self._music_queue_pos = nxt
            self._music_note_played(nxt)
            self._play_item(dict(queue[nxt]))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_music.py:_on_music_track_finished fallo ignorado: %r", exc)

    def _on_music_prev_requested(self) -> None:
        """Anterior: reinicia el tema si llevas >3 s; si no, pista previa."""
        try:
            if not getattr(self, "_music_queue_active", False):
                return
            player = getattr(self, "_player_widget", None)
            try:
                position = int(getattr(player, "_position_ms", 0) or 0)
            except (TypeError, ValueError, AttributeError):
                position = 0
            if position > 3000 and player is not None:
                seek = getattr(player, "request_seek", None)
                if callable(seek):
                    seek(0, origin="button")
                self._music_push_state()
                return
            # Primero lo ESCUCHADO (con shuffle, el orden no refleja
            # lo que sonó); respaldo: orden efectivo.
            prv = self._music_prev_from_history()
            if prv is None:
                prv = self._music_prev_index()
            if prv is None:
                if player is not None:
                    seek = getattr(player, "request_seek", None)
                    if callable(seek):
                        seek(0, origin="button")
                return
            queue = getattr(self, "_music_queue", None) or []
            self._music_queue_pos = prv
            self._music_detached_pos = None
            self._play_item(dict(queue[prv]))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_music.py:_on_music_prev_requested fallo ignorado: %r", exc)

    # ------------------------------------------------------------------
    # Panel de cola (no modal): ver / saltar / quitar / limpiar.
    # ------------------------------------------------------------------
    def show_music_queue_panel(self) -> None:
        """Muestra el panel de cola (creándolo una sola vez)."""
        try:
            panel = getattr(self, "_music_queue_panel", None)
            if panel is None:
                from ui.music_queue_panel import MusicQueuePanel

                panel = MusicQueuePanel(parent=self)
                panel.jump_requested.connect(self._music_queue_jump)
                panel.remove_requested.connect(self._music_queue_remove)
                panel.clear_requested.connect(self._music_queue_clear)
                panel.save_requested.connect(self._on_music_save_playlist)
                try:
                    panel.reorder_requested.connect(self.music_queue_reorder)
                except Exception:  # noqa: BLE001 - paneles antiguos sin la señal
                    pass
                self._music_queue_panel = panel
            self._refresh_music_queue_panel()
            panel.show()
            panel.raise_()
            panel.activateWindow()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_music.py:show_music_queue_panel fallo ignorado: %r", exc)

    def _refresh_music_queue_panel(self) -> None:
        """Publica la cola (señal para el compacto) y refresca el diálogo."""
        try:
            queue = getattr(self, "_music_queue", None) or []
            pos = self._music_queue_pos_int()
            # Señal estructural SIEMPRE (haya diálogo abierto o no):
            # el modo compacto Winamp pinta su lista desde aquí.
            try:
                sig = getattr(self, "music_queue_changed", None)
                if sig is not None:
                    sig.emit(
                        [dict(t) for t in queue if isinstance(t, dict)], pos)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_music.py:_refresh_music_queue_panel fallo ignorado: %r", exc)
            panel = getattr(self, "_music_queue_panel", None)
            if panel is None:
                return
            _playing = False
            try:
                _snap = getattr(getattr(self, "_player_widget", None),
                                "playback_snapshot", None)
                if callable(_snap):
                    _playing = bool((_snap() or {}).get("playing"))
            except Exception:  # noqa: BLE001 - sin marca de reproducción si falla
                _playing = False
            panel.set_queue(list(queue), pos, _playing)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_music.py:_refresh_music_queue_panel fallo ignorado: %r", exc)

    def _music_folder_str(self) -> str:
        try:
            media = self.config.get("media") if isinstance(
                getattr(self, "config", None), dict) else None
            return str((media or {}).get("music_folder", "") or "").strip()
        except Exception:  # noqa: BLE001 - sin carpeta si falla
            return ""

    def _on_music_save_playlist(self) -> None:
        """«Guardar como lista…» (panel de cola): escribe un .m3u8.

        Pide nombre, escribe con ``save_music_playlist`` (relativas a
        la carpeta de música cuando es posible) y re-publica las
        colecciones sin re-escanear la biblioteca. Nunca lanza.
        """
        try:
            queue = [
                dict(t) for t in (getattr(self, "_music_queue", None) or [])
                if isinstance(t, dict) and t.get("path")
            ]
            if not queue:
                self._notify_music_queue("La cola está vacía.")
                return
            folder = self._music_folder_str()
            if not folder:
                QMessageBox.information(
                    self, "Guardar lista",
                    "Configura primero la carpeta de música en Ajustes.")
                return
            from PySide6.QtWidgets import QInputDialog

            name, ok = QInputDialog.getText(
                self, "Guardar como lista", "Nombre de la playlist:")
            if not ok or not str(name or "").strip():
                return
            from core.music_manager import save_music_playlist

            dest = save_music_playlist(folder, str(name), queue)
            if dest is None:
                answer = QMessageBox.question(
                    self, "Guardar lista",
                    "Ya existe una lista con ese nombre. ¿Sobrescribirla?",
                    QMessageBox.StandardButton.Yes
                    | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No)
                if answer != QMessageBox.StandardButton.Yes:
                    return
                dest = save_music_playlist(
                    folder, str(name), queue, overwrite=True)
            if dest is None:
                QMessageBox.information(
                    self, "Guardar lista",
                    "No se pudo guardar la lista (nombre no válido o "
                    "carpeta de música no escribible).")
                return
            self._notify_music_queue(f"Lista guardada: {dest.stem}")
            republish = getattr(self, "_republish_music_collections", None)
            if callable(republish):
                republish(folder)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_music.py:_on_music_save_playlist fallo ignorado: %r", exc)

    def _on_music_playlist_rename(self, item: dict[str, Any]) -> None:
        """«Renombrar lista» (página de la playlist): pide nombre nuevo."""
        try:
            source = str((item or {}).get("source_path") or "")
            if not source:
                return
            from PySide6.QtWidgets import QInputDialog

            current = Path(source).stem
            name, ok = QInputDialog.getText(
                self, "Renombrar lista", "Nuevo nombre:", text=current)
            if not ok or not str(name or "").strip():
                return
            from core.music_manager import rename_music_playlist

            dest = rename_music_playlist(source, str(name))
            if dest is None:
                QMessageBox.information(
                    self, "Renombrar lista",
                    "No se pudo renombrar (nombre no válido o ya existe "
                    "una lista con ese nombre).")
                return
            self._notify_music_queue(f"Lista renombrada: {dest.stem}")
            republish = getattr(self, "_republish_music_collections", None)
            if callable(republish):
                republish(self._music_folder_str())
            go_back = getattr(self._music_page(), "go_back", None)
            if callable(go_back):
                go_back()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_music.py:_on_music_playlist_rename fallo ignorado: %r", exc)

    def _on_music_playlist_delete(self, item: dict[str, Any]) -> None:
        """«Borrar lista» (página de la playlist): confirma y borra el .m3u8."""
        try:
            source = str((item or {}).get("source_path") or "")
            if not source:
                return
            answer = QMessageBox.question(
                self, "Borrar lista",
                f"¿Borrar la lista «{Path(source).stem}»?\n"
                "Solo se borra el fichero .m3u8; las canciones no se tocan.",
                QMessageBox.StandardButton.Yes
                | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                return
            from core.music_manager import delete_music_playlist

            if not delete_music_playlist(source):
                QMessageBox.information(
                    self, "Borrar lista",
                    "No se pudo borrar la lista del disco.")
                return
            self._notify_music_queue(f"Lista borrada: {Path(source).stem}")
            republish = getattr(self, "_republish_music_collections", None)
            if callable(republish):
                republish(self._music_folder_str())
            go_back = getattr(self._music_page(), "go_back", None)
            if callable(go_back):
                go_back()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_music.py:_on_music_playlist_delete fallo ignorado: %r", exc)

    def enqueue_media_paths(self, paths: Any) -> None:
        """Añade ficheros de audio (y carpetas recursivas) a la cola.

        Lo usa el arrastre sobre la ventana compacta (estilo Winamp).
        La expansión de carpetas corre en ``_DropExpandThread`` (el
        ``os.walk`` ya no congela la UI); al terminar, ``_on_drop_expanded``
        encola en el hilo GUI reutilizando ``_enqueue_track`` (validación
        de existencia + dedupe + avisos). Nunca lanza.
        """
        try:
            if not paths:
                return
            raw_paths = list(paths)
            if not raw_paths:
                return
            previous = getattr(self, "_drop_expand_worker", None)
            if previous is not None:
                try:
                    previous.requestInterruption()
                except Exception:  # noqa: BLE001 - dibujo defensivo
                    pass
            worker = _DropExpandThread(raw_paths, self)  # type: ignore[arg-type]
            self._drop_expand_worker = worker
            # Registro global de apagado (como el hilo de covers): sin
            # esto, cerrar la app con una expansión en marcha destruía
            # un QThread corriendo (riesgo de crash al salir).
            registry = getattr(self, "_worker_registry", None)
            if registry is not None:
                try:
                    accepted = registry.track(worker)
                except RuntimeError:
                    accepted = False
                if not accepted:
                    # Registro drenando: no arrancar un hilo que nadie
                    # esperará ni cancelará.
                    self._drop_expand_worker = None
                    return
            worker.expanded.connect(self._on_drop_expanded)
            worker.finished.connect(worker.deleteLater)
            worker.start()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_music.py:enqueue_media_paths fallo ignorado: %r", exc)

    def _on_drop_expanded(self, items: Any) -> None:
        """Encola en el hilo GUI los items expandidos por el worker."""
        try:
            added = 0
            for item in items or []:
                if isinstance(item, dict) and self._enqueue_track(item, notify=False):
                    added += 1
            if added:
                self._notify_music_queue(f"Añadidas {added} canciones a la cola.")
            else:
                self._notify_music_queue("No se encontraron canciones para añadir.")
            self._refresh_music_queue_panel()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_music.py:_on_drop_expanded fallo ignorado: %r", exc)

    def _music_queue_jump(self, index: int) -> None:
        """Salta a la pista `index` de la cola y la reproduce."""
        try:
            idx = int(index)
        except (TypeError, ValueError):
            return
        try:
            queue = getattr(self, "_music_queue", None) or []
            if not (0 <= idx < len(queue)):
                return
            track = queue[idx]
            if not self._music_track_exists(track):
                self._notify_music_queue("Esa canción ya no está en el disco.")
                return
            self._music_queue_pos = idx
            self._music_queue_active = True
            self._music_detached_pos = None
            self._music_note_played(idx)
            self._play_item(dict(track))
            self._refresh_music_queue_panel()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_music.py:_music_queue_jump fallo ignorado: %r", exc)

    def _music_queue_remove(self, index: int) -> None:
        """Quita la pista `index`; la reproducción actual no se detiene."""
        try:
            idx = int(index)
        except (TypeError, ValueError):
            return
        try:
            queue = getattr(self, "_music_queue", None)
            if not isinstance(queue, list) or not (0 <= idx < len(queue)):
                return
            queue.pop(idx)
            # La permutación shuffle era de la cola anterior: descartar
            # (si luego se encola otra, la longitud volvería a coincidir
            # y la permutación vieja parecería válida).
            self._music_shuffle_order = None
            # La pila de «anterior» sigue a la cola: fuera el índice
            # quitado y recoloca los posteriores.
            try:
                self._music_play_history = [
                    (i - 1 if i > idx else i)
                    for i in self._music_play_history_list()
                    if i != idx
                ]
            except Exception:  # noqa: BLE001 - sin pila si falla: orden manda
                pass
            pos = self._music_queue_pos_int()
            detached = getattr(self, "_music_detached_pos", None)
            if not queue:
                self._music_queue_active = False
                self._music_queue_pos = -1
                self._music_detached_pos = None
            elif idx < pos:
                self._music_queue_pos = pos - 1
                if isinstance(detached, int) and idx < detached:
                    self._music_detached_pos = detached - 1
            elif idx == pos:
                # La pista que suena sale de la cola pero sigue sonando
                # hasta el final; su sucesora es la que se desliza a
                # este hueco. Se anota la posición desacoplada para que
                # el EOF la reproduzca a ella (sin esto, el siguiente
                # cálculo partía de pos y se saltaba una pista). Si era
                # la última no hay sucesora: pos retrocede y el EOF
                # parará según _music_next_index.
                if idx < len(queue):
                    self._music_queue_pos = idx
                    self._music_detached_pos = idx
                else:
                    self._music_queue_pos = len(queue) - 1
                    self._music_detached_pos = None
            elif isinstance(detached, int) and idx == detached:
                # Se quita también la sucesora de la pista desacoplada:
                # la que ocupe el hueco (si queda alguien) será la
                # siguiente al terminar la que suena.
                self._music_detached_pos = idx if idx < len(queue) else None
            self._refresh_music_queue_panel()
            self._music_push_state()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_music.py:_music_queue_remove fallo ignorado: %r", exc)

    def music_queue_reorder(self, order: Any) -> None:
        """Reordena la cola según la permutación arrastrada.

        ``order[i]`` = índice viejo que queda en la posición ``i``.
        La pista actual se sigue por identidad (nueva posición = su
        sitio en la permutación) y el orden shuffle se invalida.
        """
        try:
            queue = getattr(self, "_music_queue", None)
            if not isinstance(queue, list) or not queue:
                return
            new_order = [int(i) for i in (order or [])]
            if sorted(new_order) != list(range(len(queue))):
                return
            old_pos = self._music_queue_pos_int()
            self._music_queue = [dict(queue[i]) for i in new_order]
            if 0 <= old_pos < len(queue):
                self._music_queue_pos = new_order.index(old_pos)
            try:
                self._music_shuffle_order = None
                self._music_detached_pos = None
                _inverse = {old: new for new, old in enumerate(new_order)}
                self._music_play_history = [
                    _inverse[i]
                    for i in self._music_play_history_list()
                    if i in _inverse
                ]
            except Exception:  # noqa: BLE001 - nunca lanza
                pass
            self._refresh_music_queue_panel()
            self._music_push_state()
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/ocio_music.py:music_queue_reorder fallo ignorado: %r", exc)

    def _music_queue_clear(self) -> None:
        """Limpia la cola dejando solo la canción actual (si la hay)."""
        try:
            queue = getattr(self, "_music_queue", None) or []
            pos = self._music_queue_pos_int()
            if queue and 0 <= pos < len(queue):
                self._music_queue = [dict(queue[pos])]
                self._music_queue_pos = 0
                self._music_queue_active = True
            else:
                self._music_queue = []
                self._music_queue_pos = -1
                self._music_queue_active = False
            self._music_shuffle_order = None
            self._music_detached_pos = None
            self._music_reset_play_history()
            if self._music_queue:
                self._music_note_played(0)
            self._refresh_music_queue_panel()
            self._music_push_state()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_music.py:_music_queue_clear fallo ignorado: %r", exc)

    def _advance_music_queue(self) -> bool:
        """Avanza a la siguiente canción de la cola musical, si la hay.

        Respeta el orden efectivo (shuffle) y repeat-all; salta archivos
        ausentes. Contrato histórico (tests): sin siguiente desactiva
        la cola y devuelve False.
        """
        try:
            if not getattr(self, "_music_queue_active", False):
                return False
            queue = getattr(self, "_music_queue", None) or []
            nxt = self._music_next_index()
            if nxt is not None and 0 <= nxt < len(queue):
                self._music_queue_pos = nxt
                self._music_detached_pos = None
                self._music_note_played(nxt)
                self._play_item(dict(queue[nxt]))
                return True
            self._music_queue_active = False
            self._music_queue_pos = -1
            self._music_push_state()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_music.py:_advance_music_queue fallo ignorado: %r", exc)
        return False
