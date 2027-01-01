"""Contrato estatico del host de los mixins del reproductor.

Los mixins de ``ui.player_*`` usan atributos y metodos que viven en
``PlayerWidget`` (reproductor, video, overlays, senales) o en Qt.
Sin este contrato, mypy los ve como attr-defined (~190 errores)
aunque en runtime el widget los provee. Este stub solo declara
nombres: nunca se instancia y queda al final del MRO (las
implementaciones reales estan en ``PlayerWidget``/Qt/mixins).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

if TYPE_CHECKING:
    from PySide6.QtWidgets import QWidget


class PlayerHostAttrs:
    """Contrato de host para los mixins (ver docstring del modulo)."""
    def _qwidget(self) -> QWidget:
        """Devuelve ``self`` tipado como QWidget (el host real lo es)."""
        return cast("QWidget", self)


    NEXT_SUGGEST_MS: Any
    _audio: Any
    audio_output_changed: Any
    _player: Any
    error_message: Any
    _audio_output_pref: Any
    _autoplay_countdown_seconds: Any
    _autoplay_enabled: Any
    _cached_active_audio: Any
    _cached_active_subs: Any
    _cached_audio_entries: Any
    _cached_subs_entries: Any
    _chapters: Any
    _chapters_for_path: Any
    _chapters_process: Any
    _chapters_timer: Any
    _emb_bar: Any
    _duration_ms: Any
    _emb_follow_timer: Any
    _emb_overlay: Any
    _emb_win_tracked: Any
    _ended: Any
    _fs_flash: Any
    _fs_flash_suppress_until: Any
    _fs_key_value: Any
    _fs_last_cursor_pos: Any
    _fs_overlay: Any
    _fs_title: Any
    _fs_window: Any
    _hide_timer: Any
    _idle_inhibit_mode: Any
    _idle_inhibitor: Any
    _inhibit_retry_at_ms: Any
    _is_fullscreen: Any
    _item: Any
    _led_fail_warned: Any
    _led_retry_at_ms: Any
    _mouse_led: Any
    _mouse_led_off_in_fullscreen: Any
    _next_card: Any
    _next_card_fs: Any
    _next_cards_hidden: Any
    _next_dismissed: Any
    _next_item: Any
    _next_no_rearm: Any
    _poll_timer: Any
    _position_ms: Any
    _preferred_audio_language: Any
    _preferred_subtitle_preference: Any
    _seeking_resume: Any
    _session_file: Any
    _session_heartbeat_timer: Any
    _session_meta: Any
    _session_open: Any
    _session_tracker: Any
    _stopping: Any
    _track_prefs_applied_source: Any
    _video: Any
    chapters: Any
    btn_mute: Any
    btn_move_library: Any
    btn_output: Any
    btn_tracks: Any
    video_container: Any
    volume_slider: Any

    def _schedule_stream_gain(self, *args: Any, **kwargs: Any) -> Any: ...
    def _connect_controls_bar(self, *args: Any, **kwargs: Any) -> Any: ...
    def mapToGlobal(self, *args: Any, **kwargs: Any) -> Any: ...
    def _on_next_cancel(self, *args: Any, **kwargs: Any) -> Any: ...
    def _on_next_clicked(self, *args: Any, **kwargs: Any) -> Any: ...
    def _on_next_dismissed(self, *args: Any, **kwargs: Any) -> Any: ...
    def _fill_next_cards(self, *args: Any, **kwargs: Any) -> Any: ...
    def _install_track_menu(self, *args: Any, **kwargs: Any) -> Any: ...
    def _next_eligible(self, *args: Any, **kwargs: Any) -> Any: ...
    def _refresh_output_button(self, *args: Any, **kwargs: Any) -> Any: ...
    def _refresh_move_library_button(self, *args: Any, **kwargs: Any) -> Any: ...
    def _relocate_next_card(self, *args: Any, **kwargs: Any) -> Any: ...
    def _sender_is_active_player(self, *args: Any, **kwargs: Any) -> Any: ...
    def _set_status_message(self, *args: Any, **kwargs: Any) -> Any: ...
    def _sync_idle_inhibit(self, *args: Any, **kwargs: Any) -> Any: ...
    def _sync_mouse_led(self, *args: Any, **kwargs: Any) -> Any: ...
    def isVisible(self, *args: Any, **kwargs: Any) -> Any: ...
    def screen(self, *args: Any, **kwargs: Any) -> Any: ...
    def seek_by(self, *args: Any, **kwargs: Any) -> Any: ...
    def sender(self, *args: Any, **kwargs: Any) -> Any: ...
    def toggle_mute(self, *args: Any, **kwargs: Any) -> Any: ...
    def toggle_play(self, *args: Any, **kwargs: Any) -> Any: ...
    def unsetCursor(self, *args: Any, **kwargs: Any) -> Any: ...
    def width(self, *args: Any, **kwargs: Any) -> Any: ...
    def window(self, *args: Any, **kwargs: Any) -> Any: ...
