"""Adaptador fino sobre :class:`ui.music_controller.MusicController`.

La lógica de reproducción musical vive en el controlador
(composición); este mixin conserva los nombres históricos
en ``OcioTab`` delegando 1:1, para que bridge, mini-player,
ajustes y tests sigan funcionando sin cambios de API.
"""

from __future__ import annotations

import logging
from typing import Any

from ui.music_controller import MusicController
from ui.music_queue_state import MusicQueueState


logger = logging.getLogger(__name__)


def _queue_property(field: str) -> property:
    """Propiedad delegante al estado del controlador.

    Los nombres históricos (``_music_queue``, ...) siguen siendo
    asignables como antes (tests/stubs los escriben directamente);
    el dato vive en el ``MusicQueueState`` del controlador.
    """

    def getter(self: Any) -> Any:
        return getattr(self._mq(), field)

    def setter(self: Any, value: Any) -> None:
        setattr(self._mq(), field, value)

    return property(getter, setter)


def _ctrl_of(host: Any) -> MusicController:
    """Controlador del host (perezoso, cacheado en el host).

    Tolera hosts sin el método ``_music_ctrl`` (llamadas unbound de
    tests con ``SimpleNamespace``): crea el controlador directamente.
    """
    cached = host.__dict__.get("_music_ctrl_obj") if hasattr(host, "__dict__") else None
    if cached is not None:
        return cached
    ctrl = MusicController(host)
    try:
        host.__dict__["_music_ctrl_obj"] = ctrl
    except Exception as exc:  # noqa: BLE001 - host sin __dict__ escribible: efímero
        logger.debug("ui/ocio_music.py: fallo ignorado %r", exc)
    # Reenvío como señales públicas de OcioTab (API estable para
    # MainWindow); si el host no las define, se omite.
    for src_name, dst_name in (
        ("playback_changed", "music_playback_changed"),
        ("queue_changed", "music_queue_changed"),
    ):
        src = getattr(ctrl, src_name, None)
        dst = getattr(host, dst_name, None)
        if src is not None and dst is not None:
            try:
                src.connect(dst)
            except Exception as exc:  # noqa: BLE001 - sin reenvío si falla
                logger.debug("ui/ocio_music.py: fallo ignorado %r", exc)
    return ctrl


class OcioMusicMixin:
    # -- Controlador (composición): acceso perezoso para que los
    #    stubs con object.__new__ (sin __init__) funcionen.
    def _music_ctrl(self) -> MusicController:
        return _ctrl_of(self)

    def _mq(self) -> MusicQueueState:
        return _ctrl_of(self).state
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



    @staticmethod
    def _artist_all_tracks(artist: dict[str, Any]) -> list[dict[str, Any]]:
        """Delega en el controlador (misma semántica histórica)."""
        return MusicController._artist_all_tracks(artist)

    def _music_page(self, *args: Any, **kwargs: Any) -> Any:
        return _ctrl_of(self)._music_page(*args, **kwargs)

    def _show_music_artist_page(self, *args: Any, **kwargs: Any) -> Any:
        return _ctrl_of(self)._show_music_artist_page(*args, **kwargs)

    def _show_music_album_page(self, *args: Any, **kwargs: Any) -> Any:
        return _ctrl_of(self)._show_music_album_page(*args, **kwargs)

    def _on_music_artist_play(self, *args: Any, **kwargs: Any) -> Any:
        return _ctrl_of(self)._on_music_artist_play(*args, **kwargs)

    def _music_start_queue(self, *args: Any, **kwargs: Any) -> Any:
        return _ctrl_of(self)._music_start_queue(*args, **kwargs)

    def _play_music_artist(self, *args: Any, **kwargs: Any) -> Any:
        return _ctrl_of(self)._play_music_artist(*args, **kwargs)

    def _on_music_dialog_play(self, *args: Any, **kwargs: Any) -> Any:
        return _ctrl_of(self)._on_music_dialog_play(*args, **kwargs)

    def _on_music_folder_play(self, *args: Any, **kwargs: Any) -> Any:
        return _ctrl_of(self)._on_music_folder_play(*args, **kwargs)

    def _on_music_enqueue(self, *args: Any, **kwargs: Any) -> Any:
        return _ctrl_of(self)._on_music_enqueue(*args, **kwargs)

    def _enqueue_track(self, *args: Any, **kwargs: Any) -> Any:
        return _ctrl_of(self)._enqueue_track(*args, **kwargs)

    def _notify_music_queue(self, *args: Any, **kwargs: Any) -> Any:
        return _ctrl_of(self)._notify_music_queue(*args, **kwargs)

    def _play_music_track(self, *args: Any, **kwargs: Any) -> Any:
        return _ctrl_of(self)._play_music_track(*args, **kwargs)

    def _play_music_folder(self, *args: Any, **kwargs: Any) -> Any:
        return _ctrl_of(self)._play_music_folder(*args, **kwargs)

    def _find_music_group_for(self, *args: Any, **kwargs: Any) -> Any:
        return _ctrl_of(self)._find_music_group_for(*args, **kwargs)

    def _music_repeat_mode(self, *args: Any, **kwargs: Any) -> Any:
        return _ctrl_of(self)._music_repeat_mode(*args, **kwargs)

    def _music_shuffle_enabled(self, *args: Any, **kwargs: Any) -> Any:
        return _ctrl_of(self)._music_shuffle_enabled(*args, **kwargs)

    def _music_ambient_enabled(self, *args: Any, **kwargs: Any) -> Any:
        return _ctrl_of(self)._music_ambient_enabled(*args, **kwargs)

    def _music_set_ambient(self, *args: Any, **kwargs: Any) -> Any:
        return _ctrl_of(self)._music_set_ambient(*args, **kwargs)

    def _music_persist_modes(self, *args: Any, **kwargs: Any) -> Any:
        return _ctrl_of(self)._music_persist_modes(*args, **kwargs)

    def _music_set_repeat(self, *args: Any, **kwargs: Any) -> Any:
        return _ctrl_of(self)._music_set_repeat(*args, **kwargs)

    def _music_cycle_repeat(self, *args: Any, **kwargs: Any) -> Any:
        return _ctrl_of(self)._music_cycle_repeat(*args, **kwargs)

    def _music_set_shuffle(self, *args: Any, **kwargs: Any) -> Any:
        return _ctrl_of(self)._music_set_shuffle(*args, **kwargs)

    def _music_effective_order(self, *args: Any, **kwargs: Any) -> Any:
        return _ctrl_of(self)._music_effective_order(*args, **kwargs)

    def _music_path_exists(self, *args: Any, **kwargs: Any) -> Any:
        return _ctrl_of(self)._music_path_exists(*args, **kwargs)

    def _music_track_exists(self, *args: Any, **kwargs: Any) -> Any:
        return _ctrl_of(self)._music_track_exists(*args, **kwargs)

    def _music_queue_pos_int(self, *args: Any, **kwargs: Any) -> Any:
        return _ctrl_of(self)._music_queue_pos_int(*args, **kwargs)

    def _music_walk(self, *args: Any, **kwargs: Any) -> Any:
        return _ctrl_of(self)._music_walk(*args, **kwargs)

    def _music_next_index(self, *args: Any, **kwargs: Any) -> Any:
        return _ctrl_of(self)._music_next_index(*args, **kwargs)

    def _music_prev_index(self, *args: Any, **kwargs: Any) -> Any:
        return _ctrl_of(self)._music_prev_index(*args, **kwargs)

    def _music_play_history_list(self, *args: Any, **kwargs: Any) -> Any:
        return _ctrl_of(self)._music_play_history_list(*args, **kwargs)

    def _music_note_played(self, *args: Any, **kwargs: Any) -> Any:
        return _ctrl_of(self)._music_note_played(*args, **kwargs)

    def _music_reset_play_history(self, *args: Any, **kwargs: Any) -> Any:
        return _ctrl_of(self)._music_reset_play_history(*args, **kwargs)

    def _music_prev_from_history(self, *args: Any, **kwargs: Any) -> Any:
        return _ctrl_of(self)._music_prev_from_history(*args, **kwargs)

    def _music_has_nav(self, *args: Any, **kwargs: Any) -> Any:
        return _ctrl_of(self)._music_has_nav(*args, **kwargs)

    def _music_push_state(self, *args: Any, **kwargs: Any) -> Any:
        return _ctrl_of(self)._music_push_state(*args, **kwargs)

    def _music_state_payload(self, *args: Any, **kwargs: Any) -> Any:
        return _ctrl_of(self)._music_state_payload(*args, **kwargs)

    def _music_apply_state_to_surfaces(self, *args: Any, **kwargs: Any) -> Any:
        return _ctrl_of(self)._music_apply_state_to_surfaces(*args, **kwargs)

    def _on_music_track_finished(self, *args: Any, **kwargs: Any) -> Any:
        return _ctrl_of(self)._on_music_track_finished(*args, **kwargs)

    def _on_music_prev_requested(self, *args: Any, **kwargs: Any) -> Any:
        return _ctrl_of(self)._on_music_prev_requested(*args, **kwargs)

    def show_music_queue_panel(self, *args: Any, **kwargs: Any) -> Any:
        return _ctrl_of(self).show_music_queue_panel(*args, **kwargs)

    def _refresh_music_queue_panel(self, *args: Any, **kwargs: Any) -> Any:
        return _ctrl_of(self)._refresh_music_queue_panel(*args, **kwargs)

    def _music_folder_str(self, *args: Any, **kwargs: Any) -> Any:
        return _ctrl_of(self)._music_folder_str(*args, **kwargs)

    def _on_music_save_playlist(self, *args: Any, **kwargs: Any) -> Any:
        return _ctrl_of(self)._on_music_save_playlist(*args, **kwargs)

    def _on_music_playlist_rename(self, *args: Any, **kwargs: Any) -> Any:
        return _ctrl_of(self)._on_music_playlist_rename(*args, **kwargs)

    def _on_music_playlist_delete(self, *args: Any, **kwargs: Any) -> Any:
        return _ctrl_of(self)._on_music_playlist_delete(*args, **kwargs)

    def enqueue_media_paths(self, *args: Any, **kwargs: Any) -> Any:
        return _ctrl_of(self).enqueue_media_paths(*args, **kwargs)

    def _on_drop_expanded(self, *args: Any, **kwargs: Any) -> Any:
        return _ctrl_of(self)._on_drop_expanded(*args, **kwargs)

    def _music_queue_jump(self, *args: Any, **kwargs: Any) -> Any:
        return _ctrl_of(self)._music_queue_jump(*args, **kwargs)

    def _music_queue_remove(self, *args: Any, **kwargs: Any) -> Any:
        return _ctrl_of(self)._music_queue_remove(*args, **kwargs)

    def music_queue_reorder(self, *args: Any, **kwargs: Any) -> Any:
        return _ctrl_of(self).music_queue_reorder(*args, **kwargs)

    def _music_queue_clear(self, *args: Any, **kwargs: Any) -> Any:
        return _ctrl_of(self)._music_queue_clear(*args, **kwargs)

    def _advance_music_queue(self, *args: Any, **kwargs: Any) -> Any:
        return _ctrl_of(self)._advance_music_queue(*args, **kwargs)
