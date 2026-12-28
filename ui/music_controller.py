"""Controlador de reproducción musical (composición, F1).

Absorbe la lógica que antes era ``OcioMusicMixin``: cola, navegación,
EOF/gapless, payload de estado, panel de cola, playlists y drops.
``OcioTab`` lo compone; ``ui.ocio_music`` queda como adaptador fino
(nombres históricos delegando) para no romper bridge/tests.

El host (``OcioTab``) cumple el contrato declarado en
:class:`MusicHost`; el controlador accede a él solo vía ese contrato
(``self._host``), nunca como ``self``. Las invariantes de posición
viven en :class:`ui.music_queue_state.MusicQueueState` (``go_to`` /
``deactivate`` / ``take_detached``): nadie escribe ``pos`` a pelo.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any, Protocol

from PySide6.QtCore import QObject, QThread, Signal
from PySide6.QtWidgets import QMessageBox, QWidget

from core.config import (
    sanitize_music_ambient,
    sanitize_music_repeat,
    sanitize_music_shuffle,
    update_media_preferences,
)
from core.music_consts import KIND_ALBUM, KIND_ARTIST, KIND_TRACK
from core.music_schema import QUEUE_CONTEXT_KEY, item_cover, visible_artist
from ui.music_queue_state import MusicQueueState

logger = logging.getLogger(__name__)


class MusicHost(Protocol):
    """Contrato explícito del host (OcioTab) con el controlador."""

    config: Any
    view_stack: Any
    player_page: Any
    music_page: Any
    _home_stack: Any
    _player_widget: Any
    _player_item: Any
    _music_transport: Any
    _music_queue_panel: Any
    _toast: Any
    scan_label: Any
    _worker_registry: Any
    _music_groups: Any

    def _play_item(self, item: dict[str, Any]) -> None: ...
    def _show_music_view(self) -> None: ...
    def _watched_paths(self) -> Any: ...
    def _republish_music_collections(self, folder: str) -> None: ...
    def _scrobble_begin(self, item: dict[str, Any]) -> None: ...
    def _scrobble_maybe_finish(self, item: dict[str, Any]) -> None: ...
    def _notify_config_fresh(self, fresh: Any) -> None: ...
    def show_toast(self, text: str) -> None: ...
    def window(self) -> Any: ...
    def findChildren(self, type: Any) -> Any: ...


class MusicSurface(Protocol):
    """Superficie que refleja la foto musical (mini/transporte...)."""

    def set_state(self, payload: dict[str, Any]) -> None: ...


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
            logger.debug("ui/music_controller.py:_DropExpandThread fallo ignorado: %r", exc)
            self.expanded.emit(items)
            return
        try:
            from ui.player_helpers import build_dropped_item, is_supported_audio_path
        except Exception as exc:  # noqa: BLE001 - fallback a dict mínimo
            logger.debug("ui/music_controller.py:_DropExpandThread fallo ignorado: %r", exc)
            build_dropped_item = None  # type: ignore[assignment]
            is_supported_audio_path = None  # type: ignore[assignment]

        def _item_for(file_path: Path) -> dict[str, Any] | None:
            try:
                if callable(build_dropped_item):
                    built = build_dropped_item(str(file_path))
                    if isinstance(built, dict) and built.get("path"):
                        return built
            except Exception as exc:  # noqa: BLE001 - nunca lanza: dict mínimo
                logger.debug("ui/music_controller.py:_DropExpandThread fallo ignorado: %r", exc)
            return {
                "path": str(file_path),
                "title": file_path.stem,
                "kind": KIND_TRACK,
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
                    logger.debug("ui/music_controller.py:_DropExpandThread fallo ignorado: %r", exc)
                    continue
        except Exception as exc:  # noqa: BLE001 - nunca lanza: emite lo acumulado
            logger.debug("ui/music_controller.py:_DropExpandThread fallo ignorado: %r", exc)
        self.expanded.emit(items)


def _queue_property(field: str) -> property:
    """Propiedad delegante al :class:`MusicQueueState` del host.

    Los nombres históricos (``_music_queue``, ...) siguen siendo
    asignables como antes (tests/stubs los escriben directamente);
    el dato vive en el objeto de estado perezoso del mixin.
    """

    def getter(self: Any) -> Any:
        return getattr(self._mq(), field)

    def setter(self: Any, value: Any) -> None:
        setattr(self._mq(), field, value)

    return property(getter, setter)


class MusicController(QObject):
    # Señales propias: OcioTab las reenvía como sus señales públicas
    # (music_playback_changed / music_queue_changed). API estable.
    playback_changed = Signal(dict)
    queue_changed = Signal(list, int)

    # Protocolo de intenciones ÚNICO (dispatch explícito, sin getattr
    # disperso ni nombres privados): métodos del controlador...
    _CTRL_INTENTS = frozenset({
        "show_music_queue_panel", "enqueue_media_paths",
        "music_queue_jump", "music_queue_remove", "music_queue_reorder",
    })
    # ...y del host (transporte vive en el puente del reproductor).
    _HOST_INTENTS = frozenset({
        "music_toggle_play", "music_next_track", "music_prev_track",
        "music_seek", "music_seek_final", "music_set_volume",
        "music_toggle_mute", "music_set_shuffle", "music_cycle_repeat",
        "music_stop",
    })

    def __init__(self, host: Any) -> None:
        parent = host if isinstance(host, QObject) else None
        super().__init__(parent)
        self._host = host

    @property
    def state(self) -> MusicQueueState:
        """Estado de cola (creación perezosa vía ``_mq``)."""
        return self._mq()

    def dispatch_intent(self, name: str, *args: Any) -> bool:
        """Resuelve una intención musical por tabla explícita.

        Devuelve True si el nombre es una intención musical conocida
        (aunque el destino no exista aún); False en caso contrario
        (el llamante puede caer a su ``getattr`` histórico).
        """
        try:
            if name in self._CTRL_INTENTS:
                getattr(self, name)(*args)
                return True
            if name in self._HOST_INTENTS:
                fn = getattr(self._host, name, None)
                if callable(fn):
                    fn(*args)
                return True
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug(
                "ui/music_controller.py:dispatch_intent %s fallo ignorado: %r",
                name, exc,
            )
            return True  # conocida: no reintentar por getattr
        return False

    def stop_queue(self) -> None:
        """Desactiva la cola (✕ de la mini-barra); el puente oculta."""
        self._mq().deactivate()

    # -- Estado de cola: objeto único (MusicQueueState) tras los
    #    nombres históricos. Creación perezosa: los stubs con
    #    object.__new__ no pasan por __init__.
    def _mq(self) -> MusicQueueState:
        state = self.__dict__.get("_music_queue_state")
        if state is None:
            state = MusicQueueState()
            self.__dict__["_music_queue_state"] = state
        return state

    _music_queue = _queue_property("queue")
    _music_queue_pos = _queue_property("pos")
    _music_queue_active = _queue_property("active")
    _music_shuffle_order = _queue_property("shuffle_order")
    _music_detached_pos = _queue_property("detached_pos")
    _music_play_history = _queue_property("play_history")
    _music_exists_cache = _queue_property("exists_cache")
    _music_repeat = _queue_property("repeat")
    _music_shuffle = _queue_property("shuffle")
    _music_ambient = _queue_property("ambient")

    def _music_page(self) -> Any:
        """Página Música dedicada del stack, o None si no existe aún."""
        try:
            stack = getattr(self._host, "_home_stack", None)
            page = getattr(stack, "music_page", None) if stack is not None else None
            return page
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/music_controller.py:_music_page fallo ignorado: %r", exc)
            return None

    def _show_music_artist_page(self, artist: dict[str, Any]) -> bool:
        """Abre el cantante/colección en la página Música (sin modal).

        Devuelve True si la página lo mostró (las fichas modales
        legacy se retiraron en F2: sin página no se abre nada).
        """
        try:
            page = self._music_page()
            show = getattr(page, "show_artist", None) if page is not None else None
            if callable(show):
                self._host._show_music_view()
                show(dict(artist) if isinstance(artist, dict) else {})
                return True
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/music_controller.py:_show_music_artist_page fallo ignorado: %r", exc)
        return False

    def _show_music_album_page(self, album: dict[str, Any]) -> bool:
        """Abre el álbum en la página Música (sin modal)."""
        try:
            page = self._music_page()
            show = getattr(page, "show_album", None) if page is not None else None
            if callable(show):
                self._host._show_music_view()
                show(dict(album) if isinstance(album, dict) else {})
                return True
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/music_controller.py:_show_music_album_page fallo ignorado: %r", exc)
        return False

    def _on_music_artist_play(self, artist: dict[str, Any]) -> None:
        try:
            self._play_music_artist(dict(artist) if isinstance(artist, dict) else {})
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_controller.py:_on_music_artist_play fallo ignorado: %r", exc)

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
            logger.debug("ui/music_controller.py:_artist_all_tracks fallo ignorado: %r", exc)
        return ordered

    def _music_start_queue(
        self,
        tracks: list[dict[str, Any]],
        pos: int = 0,
        *,
        item: dict[str, Any] | None = None,
    ) -> None:
        """Arranca una cola nueva: reset completo + reproduce ``pos``.

        Centraliza la secuencia que se repetía en cada punto de
        arranque (olvidar un término dejaba invariantes rotos:
        permutación shuffle de la cola anterior, historial
        «anterior» ajeno). ``item`` reproduce ese dict tal cual
        (p. ej. la pista objetivo ya sin su contexto); por
        defecto, una copia de ``tracks[pos]``.
        """
        try:
            target = self._mq().start(tracks, pos)
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/music_controller.py:_music_start_queue fallo ignorado: %r", exc)
            return
        if target is None:
            return
        self._host._play_item(dict(item) if isinstance(item, dict) else target)

    def _play_music_artist(self, artist: dict[str, Any]) -> None:
        """Reproduce un cantante completo (álbumes ordenados + sueltas)."""
        tracks = self._artist_all_tracks(artist)
        tracks = [t for t in tracks if self._music_track_exists(t)]
        if not tracks:
            try:
                QMessageBox.information(self._host, "Música", "Este cantante no tiene canciones reproducibles.")
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/music_controller.py:_play_music_artist fallo ignorado: %r", exc)
            return
        self._music_start_queue(tracks)

    def _on_music_dialog_play(self, track: dict[str, Any]) -> None:
        """Reproducir una canción desde la biblioteca (página/ficha)."""
        queue_context = None
        try:
            target = dict(track) if isinstance(track, dict) else {}
            # Contexto explícito (contrato en music_schema): la lista
            # visible pasa como parámetro, no viaja en la cola.
            queue_context = target.pop(QUEUE_CONTEXT_KEY, None)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_controller.py:_on_music_dialog_play fallo ignorado: %r", exc)
            target = {}
        if target:
            self._play_music_track(target, queue_context=queue_context)

    def _on_music_folder_play(self, group: dict[str, Any]) -> None:
        try:
            self._play_music_folder(dict(group) if isinstance(group, dict) else {})
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_controller.py:_on_music_folder_play fallo ignorado: %r", exc)

    def _on_music_enqueue(self, item: dict[str, Any]) -> None:
        """Añade pista, carpeta o cantante entero a la cola (sin reproducir)."""
        try:
            if not isinstance(item, dict):
                return
            if item.get("kind") == KIND_ARTIST:
                tracks = self._artist_all_tracks(item)
                added = 0
                for t in tracks:
                    if self._enqueue_track(t, notify=False):
                        added += 1
                self._notify_music_queue(f"Añadidas {added} canciones a la cola.")
            elif item.get("kind") == KIND_ALBUM:
                tracks = [dict(t) for t in (item.get("tracks") or []) if isinstance(t, dict)]
                added = 0
                for t in tracks:
                    if self._enqueue_track(t, notify=False):
                        added += 1
                self._notify_music_queue(f"Añadidas {added} canciones a la cola.")
            else:
                self._enqueue_track(dict(item), notify=True)
            self._refresh_music_queue_panel()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_controller.py:_on_music_enqueue fallo ignorado: %r", exc)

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
            logger.debug("ui/music_controller.py:_enqueue_track fallo ignorado: %r", exc)
            return False

    def _notify_music_queue(self, text: str) -> None:
        # Fase 1: la cola musical avisa por toast, no por scan_label
        # (reservado al progreso de escaneo). Fallback al label si el
        # toast aún no existe (p. ej. tests sin _build_ui completo).
        try:
            toast = getattr(self._host, "_toast", None)
            if toast is not None:
                self._host.show_toast(f"🎵 {text}")
                return
            self._host.scan_label.setText(f"🎵 {text}")
            self._host.scan_label.setToolTip(f"Cola de música: {len(getattr(self, '_music_queue', None) or [])} canciones")
        except (RuntimeError, AttributeError):
            pass

    def _play_music_track(
        self, track: dict[str, Any], queue_context: Any = None,
    ) -> None:
        """Reproduce una canción suelta (reinicia la cola a ese punto).

        ``queue_context`` explícito (lista visible filtrada) manda
        sobre el grupo; si es None se retira del propio dict la clave
        del contrato (``music_schema.QUEUE_CONTEXT_KEY``) para no
        contaminar la cola — ruta legacy de tarjetas/fichas.
        """
        try:
            target = dict(track) if isinstance(track, dict) else {}
            if queue_context is None:
                queue_context = target.pop(QUEUE_CONTEXT_KEY, None)
            else:
                target.pop(QUEUE_CONTEXT_KEY, None)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_controller.py:_play_music_track fallo ignorado: %r", exc)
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
                self._music_start_queue(
                    ctx_tracks, ctx_paths.index(str(target["path"])),
                    item=target)
                return
        # Cola = carpeta de la pista si se conoce, si no la pista sola.
        group = self._find_music_group_for(target)
        if group is not None:
            tracks = [dict(t) for t in (group.get("tracks") or []) if isinstance(t, dict)]
            if target.get("path") in {str(t.get("path") or "") for t in tracks}:
                _pos = next(
                    (i for i, t in enumerate(tracks)
                     if str(t.get("path") or "") == str(target.get("path") or "")),
                    0,
                )
                self._music_start_queue(tracks, _pos, item=target)
                return
        self._music_start_queue([target], 0, item=target)

    def _play_music_folder(self, group: dict[str, Any]) -> None:
        """Reproduce una carpeta completa en orden (nº pista → título)."""
        try:
            tracks = [dict(t) for t in (group.get("tracks") or []) if isinstance(t, dict)]
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_controller.py:_play_music_folder fallo ignorado: %r", exc)
            tracks = []
        tracks = [t for t in tracks if self._music_track_exists(t)]
        if not tracks:
            try:
                QMessageBox.information(self._host, "Música", "Esta carpeta no tiene canciones reproducibles.")
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/music_controller.py:_play_music_folder fallo ignorado: %r", exc)
            return
        self._music_start_queue(tracks)

    def _find_music_group_for(self, track: dict[str, Any]) -> dict[str, Any] | None:
        try:
            path = str(track.get("path") or "")
            rel = str(track.get("rel_dir") or "")
            for g in (getattr(self._host, "_music_groups", None) or []):
                if not isinstance(g, dict):
                    continue
                if rel and str(g.get("rel_dir") or "") == rel:
                    return g
                for t in (g.get("tracks") or []):
                    if isinstance(t, dict) and str(t.get("path") or "") == path:
                        return g
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_controller.py:_find_music_group_for fallo ignorado: %r", exc)
        return None

    # ------------------------------------------------------------------
    # Modos de cola (repeat/shuffle) + navegación siguiente/anterior.
    # La cola vive en OcioTab (_music_queue/_pos/_active); el orden
    # efectivo es secuencial o la permutación shuffle vigente. Todos
    # los métodos son defensivos: nunca lanzan.
    # ------------------------------------------------------------------
    def _sanitized_mode(self, field: str, sanitizer: Any, fallback: Any) -> Any:
        """Modo de cola sanitizado (helper único de los tres getters)."""
        raw = getattr(self, field, fallback)
        try:
            return sanitizer(raw)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_controller.py:_sanitized_mode %s fallo ignorado: %r", field, exc)
            return fallback

    def _music_repeat_mode(self) -> str:
        return self._sanitized_mode("_music_repeat", sanitize_music_repeat, "off")

    def _music_shuffle_enabled(self) -> bool:
        # Fallback histórico: el bool crudo si el sanitizer falla.
        return self._sanitized_mode(
            "_music_shuffle", sanitize_music_shuffle,
            bool(getattr(self, "_music_shuffle", False)))

    def _music_ambient_enabled(self) -> bool:
        return self._sanitized_mode("_music_ambient", sanitize_music_ambient, True)

    def _music_set_ambient(self, enabled: bool) -> bool:
        """Aplica el tinte ambiental (la persistencia va por Ajustes)."""
        try:
            self._music_ambient = bool(enabled) and sanitize_music_ambient(True)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_controller.py:_music_set_ambient fallo ignorado: %r", exc)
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
            notify = getattr(self._host, "_notify_config_fresh", None)
            if callable(notify):
                notify(fresh)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_controller.py:_music_persist_modes fallo ignorado: %r", exc)

    def _music_set_repeat(self, mode: str) -> str:
        try:
            self._music_repeat = sanitize_music_repeat(mode)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_controller.py:_music_set_repeat fallo ignorado: %r", exc)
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
            logger.debug("ui/music_controller.py:_music_set_shuffle fallo ignorado: %r", exc)
            self._music_shuffle = bool(enabled)
        # Orden nuevo al activar (y al desactivar no hace falta: el
        # efectivo pasa a ser secuencial).
        try:
            self._music_shuffle_order = None
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_controller.py:_music_set_shuffle fallo ignorado: %r", exc)
        self._music_persist_modes()
        self._music_push_state()
        return self._music_shuffle_enabled()

    def _music_effective_order(self) -> list[int]:
        """Orden de reproducción: secuencial o permutación shuffle."""
        try:
            return self._mq().effective_order(self._music_shuffle_enabled())
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_controller.py:_music_effective_order fallo ignorado: %r", exc)
            try:
                return list(range(len(getattr(self, "_music_queue", None) or [])))
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/music_controller.py:_music_effective_order fallo ignorado: %r", exc)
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
            return self._mq().path_exists(str(path or ""))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_controller.py:_music_path_exists fallo ignorado: %r", exc)
            return False

    def _music_track_exists(self, track: Any) -> bool:
        try:
            return self._mq().track_exists(track)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_controller.py:_music_track_exists fallo ignorado: %r", exc)
            return False

    def _music_queue_pos_int(self) -> int:
        return self._mq().pos_int()

    def _music_walk(self, direction: int, from_pos: int | None = None) -> int | None:
        """Recorre el orden efectivo en ``direction`` (+1/−1).

        Salta archivos ausentes; repeat "all" envuelve al extremo
        opuesto del orden. Repeat "one" se trata como "off" aquí
        (lo resuelve el fin de tema). Núcleo común de
        ``_music_next_index``/``_music_prev_index`` (antes dos
        cuerpos espejo que debían mantenerse en sync a mano).
        """
        try:
            return self._mq().walk(
                direction,
                from_pos,
                shuffle_enabled=self._music_shuffle_enabled(),
                repeat_mode=self._music_repeat_mode(),
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_controller.py:_music_walk fallo ignorado: %r", exc)
            return None

    def _music_next_index(self, from_pos: int | None = None) -> int | None:
        """Índice de la siguiente pista (salta archivos ausentes)."""
        return self._music_walk(1, from_pos)

    def _music_prev_index(self, from_pos: int | None = None) -> int | None:
        """Índice de la pista anterior (espejo de `_music_next_index`)."""
        return self._music_walk(-1, from_pos)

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
            self._mq().note_played(index)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_controller.py:_music_note_played fallo ignorado: %r", exc)

    def _music_reset_play_history(self) -> None:
        try:
            self._mq().reset_history()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_controller.py:_music_reset_play_history fallo ignorado: %r", exc)

    def _music_prev_from_history(self) -> int | None:
        """«Anterior» SEGÚN LO ESCUCHADO (no el orden): consume la pila.

        Descarta la pista actual y devuelve la anterior reproducida
        que siga en la cola y en disco. Solo si la cima de la pila es
        la posición actual (invariante mantenido al reproducir);
        en caso contrario el llamante cae al orden efectivo.
        """
        try:
            return self._mq().prev_from_history()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_controller.py:_music_prev_from_history fallo ignorado: %r", exc)
            return None

    def _music_has_nav(self) -> tuple[bool, bool]:
        """(hay siguiente, hay anterior) según el orden EFECTIVO.

        Sin tocar disco (ver _music_push_state): solo posición en la
        permutación/orden secuencial y repeat-all. La existencia real
        de los ficheros la valida el avance al pulsar.
        """
        try:
            return self._mq().has_nav(
                shuffle_enabled=self._music_shuffle_enabled(),
                repeat_mode=self._music_repeat_mode(),
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_controller.py:_music_has_nav fallo ignorado: %r", exc)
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
            payload, item = self._music_state_payload(snapshot)
            self._music_apply_state_to_surfaces(payload, item)
            # Señal propia; OcioTab la reenvía como pública.
            self.playback_changed.emit(dict(payload))
        except (RuntimeError, AttributeError):
            return
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_controller.py:_music_push_state fallo ignorado: %r", exc)

    def _music_state_payload(
        self, snapshot: Any = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Foto musical completa (payload + item en curso). Nunca lanza.

        Extraído de ``_music_state_payload`` (Fase 3): construir la foto
        no difunde nada; la difusión vive en
        ``_music_apply_state_to_surfaces``.
        """
        payload: dict[str, Any] = {}
        item: dict[str, Any] = {}
        try:
            try:
                snap_data = snapshot if isinstance(snapshot, dict) else None
                if snap_data is None:
                    player = getattr(self._host, "_player_widget", None)
                    snap = getattr(player, "playback_snapshot", None)
                    if callable(snap):
                        maybe = snap()
                        if isinstance(maybe, dict):
                            snap_data = maybe
                if isinstance(snap_data, dict):
                    payload.update(snap_data)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/music_controller.py:_music_state_payload fallo ignorado: %r", exc)
            try:
                item = payload.get("item") if isinstance(payload.get("item"), dict) else None  # type: ignore[assignment]
                if item is None:
                    item = getattr(self._host, "_player_item", None)
                if not isinstance(item, dict):
                    item = {}
                kind = str(payload.get("kind") or item.get("kind") or "")
                # Activa = música cargada y en marcha/pausa/reanudando.
                # Al parar (Volver/Detener) o terminar sin siguiente la
                # foto deja de cumplirlo y la mini-barra se oculta,
                # aunque la cola siga marcada como activa.
                if "playing" in payload or "paused" in payload:
                    active = bool(
                        kind == KIND_TRACK
                        and item
                        and (
                            payload.get("playing")
                            or payload.get("paused")
                            or payload.get("seeking_resume")
                        )
                    )
                else:
                    active = bool(
                        kind == KIND_TRACK
                        and getattr(self, "_music_queue_active", False)
                    )
                queue = getattr(self, "_music_queue", None) or []
                payload.update({
                    "active": bool(active and kind == KIND_TRACK),
                    "kind": kind,
                    "title": str(payload.get("title") or item.get("title") or ""),
                    # Cascada ÚNICA (music_schema): antes faltaba
                    # album_artist/display_artist en esta foto.
                    "artist": str(
                        payload.get("artist") or visible_artist(item) or ""
                    ),
                    "cover": str(
                        payload.get("cover") or item_cover(item) or ""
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
                    logger.debug("ui/music_controller.py:_music_state_payload fallo ignorado: %r", exc)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/music_controller.py:_music_state_payload fallo ignorado: %r", exc)
            # ¿Se está viendo Now Playing? La mini-barra global se
            # oculta en ese caso (controles duplicados en pantalla).
            try:
                _stack = getattr(self._host, "view_stack", None)
                _page = getattr(self._host, "player_page", None)
                payload["now_playing"] = bool(
                    payload.get("active")
                    and _stack is not None
                    and _page is not None
                    and _stack.currentWidget() is _page
                )
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/music_controller.py:_music_state_payload fallo ignorado: %r", exc)
                payload["now_playing"] = False
            return payload, item
        except Exception as exc:  # noqa: BLE001 - nunca lanza: payload parcial
            # El payload lo construimos nosotros: un fallo aquí es un
            # bug propio (p. ej. KeyError tipográfico), no datos
            # externos. Warning para que se vea en producción (F0).
            logger.warning("ui/music_controller.py:_music_state_payload fallo ignorado: %r", exc)
            return payload, item

    def _music_apply_state_to_surfaces(
        self, payload: dict[str, Any], item: dict[str, Any],
    ) -> None:
        """Difunde la foto a transporte/ambiente/biblioteca/cola.

        Cada superficie en su propio try (como antes): un fallo en
        una no debe impedir el resto ni la emisión de la señal.
        Nunca lanza.
        """
        try:
            # La barra Now Playing (página del reproductor) comparte foto.
            try:
                bar = getattr(self._host, "_music_transport", None)
                if bar is not None:
                    bar.set_state(dict(payload))
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/music_controller.py:_music_apply_state_to_surfaces fallo ignorado: %r", exc)
            try:
                _pw = getattr(self._host, "_player_widget", None)
                _set_amb = getattr(_pw, "set_music_ambient", None)
                if callable(_set_amb):
                    _set_amb(bool(payload.get("ambient", True)))
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/music_controller.py:_music_apply_state_to_surfaces ambiente fallo ignorado: %r", exc)
            # Marcador «sonando ahora» en la biblioteca + estado de la
            # fila actual del diálogo de cola (sin rebuilds).
            try:
                _stack = getattr(self._host, "view_stack", None)
                _mp = getattr(_stack, "music_page", None) or getattr(
                    self._host, "music_page", None)
                # Contrato MusicSurface: set_state(payload) si la
                # superficie lo implementa; si no, setter histórico.
                _state_setter = getattr(_mp, "set_state", None)
                if callable(_state_setter):
                    _state_setter(dict(payload))
                else:
                    _setter = getattr(_mp, "set_now_playing", None)
                    if callable(_setter):
                        _now_path = ""
                        if payload.get("active") and isinstance(item, dict):
                            _now_path = str(item.get("path") or "")
                        _setter(_now_path, bool(payload.get("playing")))
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/music_controller.py:_music_apply_state_to_surfaces now fallo ignorado: %r", exc)
            try:
                _panel = getattr(self._host, "_music_queue_panel", None)
                _qlist = getattr(_panel, "list_widget", None)
                _state_setter = getattr(_qlist, "set_state", None)
                if callable(_state_setter):
                    _state_setter(dict(payload))
                else:
                    _set_playing = getattr(_qlist, "set_playing", None)
                    if callable(_set_playing):
                        _set_playing(bool(payload.get("playing")))
                # Sin música el diálogo de cola no tiene nada que
                # enseñar: se oculta (quedaba abierto y vacío tras
                # Detener/fin de cola).
                if (
                    _panel is not None
                    and bool(_panel.isVisible())
                    and not payload.get("active")
                    and not payload.get("queue_active")
                ):
                    _panel.hide()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/music_controller.py:_music_apply_state_to_surfaces cola fallo ignorado: %r", exc)
        except (RuntimeError, AttributeError):
            return
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug(
                "ui/music_controller.py:_music_apply_state_to_surfaces fallo ignorado: %r", exc)

    def _on_music_track_finished(self, item: dict[str, Any]) -> None:
        """Fin natural de una canción: repeat-one, siguiente o parar.

        Lo emite `PlayerWidget.track_finished` (EndOfMedia). Para
        series/películas no hace nada (la cola musical no está activa
        o el item no es música).
        """
        try:
            if not getattr(self, "_music_queue_active", False):
                return
            if not isinstance(item, dict) or str(item.get("kind") or "") != KIND_TRACK:
                return
            # Scrobbling: haber llegado al final también cuenta (si el
            # umbral de posición no llegó a dispararse).
            finish = getattr(self._host, "_scrobble_maybe_finish", None)
            if callable(finish):
                try:
                    finish(item)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/music_controller.py:_on_music_track_finished scrobble fallo ignorado: %r", exc)
            player = getattr(self._host, "_player_widget", None)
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
                    if player is not None:
                        player._gapless_swapped_path = ""
                except Exception as exc:  # noqa: BLE001 - el flag se limpia igual abajo
                    logger.debug("ui/music_controller.py: fallo ignorado %r", exc)
                _found_at = None
                for _i, _t in enumerate(queue):
                    if isinstance(_t, dict) and str(_t.get("path") or "") == _swapped:
                        _found_at = _i
                        break
                if _found_at is not None:
                    # Invariante en el estado (go_to anota historial).
                    self._mq().go_to(_found_at)
                    _begin = getattr(self._host, "_scrobble_begin", None)
                    if callable(_begin):
                        try:
                            _begin(dict(queue[_found_at]))
                        except Exception as exc2:  # noqa: BLE001 - sin scrobble si falla
                            logger.debug(
                                "ui/music_controller.py:_on_music_track_finished "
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
                            "ui/music_controller.py:_on_music_track_finished "
                            "gapless cancel fallo ignorado: %r", exc2)
            # Pista desacoplada: sonó una canción eliminada de la cola a
            # mitad de reproducción (ver _music_queue_remove). Al
            # terminar manda su sucesora —la que ocupó su hueco— sobre
            # repeat-one (el usuario la quitó a propósito) y sobre
            # _music_next_index (que saltaría a la siguiente tras ella).
            # El flag se consume en este EOF sí o sí; la comprobación
            # por ruta protege ante flags obsoletos.
            detached = self._mq().take_detached()
            detached_next: int | None = None
            if detached is not None and 0 <= detached < len(queue):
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
                    logger.debug("ui/music_controller.py:_on_music_track_finished fallo ignorado: %r", exc)
                self._music_push_state()
                return
            nxt = (
                detached_next
                if detached_next is not None
                else self._music_next_index()
            )
            if nxt is None:
                self._mq().deactivate()
                self._music_push_state()
                return
            if not self._mq().go_to(nxt):
                return
            self._host._play_item(dict(queue[nxt]))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_controller.py:_on_music_track_finished fallo ignorado: %r", exc)

    def _on_music_prev_requested(self) -> None:
        """Anterior: reinicia el tema si llevas >3 s; si no, pista previa."""
        try:
            if not getattr(self, "_music_queue_active", False):
                return
            player = getattr(self._host, "_player_widget", None)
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
            # «Anterior» no anota historial (la pila ya se consumió).
            if not self._mq().go_to(prv, note=False, clear_detached=True):
                return
            self._host._play_item(dict(queue[prv]))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_controller.py:_on_music_prev_requested fallo ignorado: %r", exc)

    # ------------------------------------------------------------------
    # Panel de cola (no modal): ver / saltar / quitar / limpiar.
    # ------------------------------------------------------------------
    def show_music_queue_panel(self) -> None:
        """Muestra el panel de cola (creándolo una sola vez)."""
        try:
            panel = getattr(self._host, "_music_queue_panel", None)
            if panel is None:
                from ui.music_queue_panel import MusicQueuePanel

                panel = MusicQueuePanel(parent=self._host)
                panel.jump_requested.connect(self.music_queue_jump)
                panel.remove_requested.connect(self.music_queue_remove)
                panel.clear_requested.connect(self._music_queue_clear)
                panel.save_requested.connect(self._on_music_save_playlist)
                try:
                    panel.reorder_requested.connect(self.music_queue_reorder)
                except Exception as exc:  # noqa: BLE001 - paneles antiguos sin la señal
                    logger.debug("ui/music_controller.py: fallo ignorado %r", exc)
                self._host._music_queue_panel = panel
            self._refresh_music_queue_panel()
            panel.show()
            panel.raise_()
            panel.activateWindow()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_controller.py:show_music_queue_panel fallo ignorado: %r", exc)

    def _refresh_music_queue_panel(self) -> None:
        """Publica la cola (señal para el compacto) y refresca el diálogo."""
        try:
            queue = getattr(self, "_music_queue", None) or []
            pos = self._music_queue_pos_int()
            # Señal estructural SIEMPRE (haya diálogo abierto o no):
            # el modo compacto Winamp pinta su lista desde aquí.
            try:
                self.queue_changed.emit(
                    [dict(t) for t in queue if isinstance(t, dict)], pos)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/music_controller.py:_refresh_music_queue_panel fallo ignorado: %r", exc)
            panel = getattr(self._host, "_music_queue_panel", None)
            if panel is None:
                return
            _playing = False
            try:
                _snap = getattr(getattr(self._host, "_player_widget", None),
                                "playback_snapshot", None)
                if callable(_snap):
                    _playing = bool((_snap() or {}).get("playing"))
            except Exception:  # noqa: BLE001 - sin marca de reproducción si falla
                _playing = False
            panel.set_queue(list(queue), pos, _playing)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_controller.py:_refresh_music_queue_panel fallo ignorado: %r", exc)

    def _music_folder_str(self) -> str:
        try:
            media = self._host.config.get("media") if isinstance(
                getattr(self._host, "config", None), dict) else None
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
                    self._host, "Guardar lista",
                    "Configura primero la carpeta de música en Ajustes.")
                return
            from PySide6.QtWidgets import QInputDialog

            name, ok = QInputDialog.getText(
                self._host, "Guardar como lista", "Nombre de la playlist:")
            if not ok or not str(name or "").strip():
                return
            from core.music_manager import save_music_playlist

            dest = save_music_playlist(folder, str(name), queue)
            if dest is None:
                answer = QMessageBox.question(
                    self._host, "Guardar lista",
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
                    self._host, "Guardar lista",
                    "No se pudo guardar la lista (nombre no válido o "
                    "carpeta de música no escribible).")
                return
            self._notify_music_queue(f"Lista guardada: {dest.stem}")
            republish = getattr(self._host, "_republish_music_collections", None)
            if callable(republish):
                republish(folder)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_controller.py:_on_music_save_playlist fallo ignorado: %r", exc)

    def _on_music_playlist_rename(self, item: dict[str, Any]) -> None:
        """«Renombrar lista» (página de la playlist): pide nombre nuevo."""
        try:
            source = str((item or {}).get("source_path") or "")
            if not source:
                return
            from PySide6.QtWidgets import QInputDialog

            current = Path(source).stem
            name, ok = QInputDialog.getText(
                self._host, "Renombrar lista", "Nuevo nombre:", text=current)
            if not ok or not str(name or "").strip():
                return
            from core.music_manager import rename_music_playlist

            dest = rename_music_playlist(source, str(name))
            if dest is None:
                QMessageBox.information(
                    self._host, "Renombrar lista",
                    "No se pudo renombrar (nombre no válido o ya existe "
                    "una lista con ese nombre).")
                return
            self._notify_music_queue(f"Lista renombrada: {dest.stem}")
            republish = getattr(self._host, "_republish_music_collections", None)
            if callable(republish):
                republish(self._music_folder_str())
            go_back = getattr(self._music_page(), "go_back", None)
            if callable(go_back):
                go_back()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_controller.py:_on_music_playlist_rename fallo ignorado: %r", exc)

    def _on_music_playlist_delete(self, item: dict[str, Any]) -> None:
        """«Borrar lista» (página de la playlist): confirma y borra el .m3u8."""
        try:
            source = str((item or {}).get("source_path") or "")
            if not source:
                return
            answer = QMessageBox.question(
                self._host, "Borrar lista",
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
                    self._host, "Borrar lista",
                    "No se pudo borrar la lista del disco.")
                return
            self._notify_music_queue(f"Lista borrada: {Path(source).stem}")
            republish = getattr(self._host, "_republish_music_collections", None)
            if callable(republish):
                republish(self._music_folder_str())
            go_back = getattr(self._music_page(), "go_back", None)
            if callable(go_back):
                go_back()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_controller.py:_on_music_playlist_delete fallo ignorado: %r", exc)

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
            previous = getattr(self._host, "_drop_expand_worker", None)
            if previous is not None:
                try:
                    previous.requestInterruption()
                except Exception as exc:  # noqa: BLE001 - dibujo defensivo
                    logger.debug("ui/music_controller.py: fallo ignorado %r", exc)
            worker = _DropExpandThread(raw_paths, self._host)  # type: ignore[arg-type]
            self._host._drop_expand_worker = worker
            # Registro global de apagado (como el hilo de covers): sin
            # esto, cerrar la app con una expansión en marcha destruía
            # un QThread corriendo (riesgo de crash al salir).
            registry = getattr(self._host, "_worker_registry", None)
            if registry is not None:
                try:
                    accepted = registry.track(worker)
                except RuntimeError:
                    accepted = False
                if not accepted:
                    # Registro drenando: no arrancar un hilo que nadie
                    # esperará ni cancelará.
                    self._host._drop_expand_worker = None
                    return
            worker.expanded.connect(self._on_drop_expanded)
            worker.finished.connect(worker.deleteLater)
            worker.start()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_controller.py:enqueue_media_paths fallo ignorado: %r", exc)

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
            logger.debug("ui/music_controller.py:_on_drop_expanded fallo ignorado: %r", exc)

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
            if not self._mq().go_to(idx, activate=True, clear_detached=True):
                return
            self._host._play_item(dict(track))
            self._refresh_music_queue_panel()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_controller.py:_music_queue_jump fallo ignorado: %r", exc)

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
            if not self._mq().remove_at(idx):
                return
            # Quitado incremental del panel (sin rebuild O(n) ni
            # re-decodificar iconos por cada Supr); si el panel no
            # puede (no creado/desfasado), foto completa como siempre.
            _panel_done = False
            try:
                _panel = getattr(self._host, "_music_queue_panel", None)
                _remover = getattr(_panel, "remove_at", None) if _panel is not None else None
                if callable(_remover):
                    _panel_done = bool(_remover(idx, self._music_queue_pos_int()))
            except Exception:  # noqa: BLE001 - si falla, foto completa abajo
                _panel_done = False
            if _panel_done:
                # La foto estructural sigue llegando al compacto por la
                # señal, como con el refresh completo.
                try:
                    self.queue_changed.emit(
                        [dict(t) for t in queue if isinstance(t, dict)],
                        self._music_queue_pos_int())
                except Exception as exc:  # noqa: BLE001 - el panel ya quedó bien
                    logger.debug("ui/music_controller.py: fallo ignorado %r", exc)
            else:
                self._refresh_music_queue_panel()
            self._music_push_state()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_controller.py:_music_queue_remove fallo ignorado: %r", exc)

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
            if not self._mq().reorder(order):
                return
            self._refresh_music_queue_panel()
            self._music_push_state()
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/music_controller.py:music_queue_reorder fallo ignorado: %r", exc)

    def _music_queue_clear(self) -> None:
        """Limpia la cola dejando solo la canción actual (si la hay)."""
        try:
            self._mq().clear()
            self._refresh_music_queue_panel()
            self._music_push_state()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_controller.py:_music_queue_clear fallo ignorado: %r", exc)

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
                if not self._mq().go_to(nxt, clear_detached=True):
                    return False
                self._host._play_item(dict(queue[nxt]))
                return True
            self._mq().deactivate()
            self._music_push_state()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_controller.py:_advance_music_queue fallo ignorado: %r", exc)
        return False

    # Nombres públicos del protocolo (sin ``_``): los históricos
    # privados quedan como alias para bridge/tests existentes.
    music_queue_jump = _music_queue_jump
    music_queue_remove = _music_queue_remove
