"""Contrato estatico del host de los mixins de Ajustes.

Los mixins de ``ui.settings_tabs_*`` usan atributos y metodos que
realmente viven en ``SettingsDialog`` (o en widgets Qt). Sin este
contrato, mypy los ve como attr-defined (~200 errores) aunque en
runtime el host los provee. Este stub solo declara nombres: las
implementaciones reales estan en ``SettingsDialog``/Qt y este no
se instancia nunca (queda al final del MRO)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

if TYPE_CHECKING:
    from PySide6.QtWidgets import QWidget


class SettingsHostAttrs:
    """Contrato de host para los mixins (ver docstring del modulo)."""
    def _qwidget(self) -> QWidget:
        """Devuelve ``self`` tipado como QWidget (el host real lo es)."""
        return cast("QWidget", self)


    _DENSITY_LABELS: Any
    _THEME_LABELS: Any
    _appearance_tab: Any
    _config: Any
    _config_dir: Any
    _data_dir: Any
    _general_tab: Any
    _maintenance_tab: Any
    _media_tab: Any
    _ocio: Any
    _panel_tab: Any
    _playback_tab: Any
    _query: Any
    _scrobble_user: Any
    _storage_thread: Any
    tmdbKeyStateChanged: Any
    _tmdb_key_state_emitted: Any
    _tmdb_store: Any
    _updates_tab: Any
    _vault: Any
    _vault_tab: Any
    _weather_results_data: Any
    _weather_search_thread: Any
    appearance_status: Any
    autolock_label: Any
    btn_audio_refresh: Any
    btn_browse_movies: Any
    btn_browse_music: Any
    btn_browse_series: Any
    btn_check_updates_now: Any
    btn_clean_cache: Any
    btn_clean_orphans: Any
    btn_clear_skipped_update: Any
    btn_downloads_add: Any
    btn_downloads_clear: Any
    btn_downloads_remove: Any
    btn_migrate: Any
    btn_movies_clear: Any
    btn_music_clear: Any
    btn_open_folder: Any
    btn_posters_now: Any
    btn_reset_defaults: Any
    btn_scan_now: Any
    btn_scrobble_delete: Any
    btn_scrobble_retry: Any
    btn_scrobble_save: Any
    btn_series_clear: Any
    btn_shortcuts: Any
    btn_storage_refresh: Any
    btn_tmdb_delete: Any
    btn_tmdb_retry: Any
    btn_tmdb_save: Any
    btn_verify_backups: Any
    btn_weather_pick: Any
    btn_weather_search: Any
    chk_auto_update_check: Any
    chk_autolock: Any
    chk_autoplay_next: Any
    chk_autostart: Any
    chk_backup: Any
    chk_close_to_tray: Any
    chk_headset_low: Any
    chk_mouse_led_off: Any
    chk_music_ambient: Any
    chk_music_mini: Any
    chk_music_resume: Any
    chk_music_shuffle: Any
    chk_notifications: Any
    chk_ping: Any
    chk_player_pip: Any
    chk_scan_startup: Any
    chk_video_resume: Any
    chk_weather: Any
    chk_weather_show_humidity: Any
    chk_weather_show_precip: Any
    chk_weather_show_wind: Any
    chk_weather_update_open: Any
    combo_audio_language: Any
    combo_audio_output: Any
    combo_finished_threshold: Any
    combo_idle_inhibit: Any
    combo_music_repeat: Any
    combo_skip_interval: Any
    combo_subtitle_preference: Any
    corrupt_label: Any
    density_combo: Any
    downloads_list: Any
    general_status: Any
    lbl_app_version: Any
    lbl_last_update_check: Any
    maintenance_status: Any
    media_status: Any
    migration_label: Any
    monitor_status: Any
    movies_edit: Any
    music_edit: Any
    network_status: Any
    ping_host_edit: Any
    playback_status: Any
    scrobble_locked_note: Any
    scrobble_status_label: Any
    series_edit: Any
    spin_autolock: Any
    spin_autoplay_countdown: Any
    spin_backup_count: Any
    spin_monitor_interval: Any
    spin_notif_expire: Any
    spin_ping_port: Any
    spin_task_history_limit: Any
    spin_update_interval: Any
    spin_volume_initial: Any
    spin_weather_minutes: Any
    storage_table: Any
    storage_total_label: Any
    theme_combo: Any
    tmdb_locked_note: Any
    tmdb_status_label: Any
    update_skipped_label: Any
    updates_status: Any
    vault_status: Any
    weather_results: Any
    weather_search_edit: Any
    weather_selected_label: Any
    weather_status: Any

    def _apply_appearance_live(self, *args: Any, **kwargs: Any) -> Any: ...
    def _block_signals(self, *args: Any, **kwargs: Any) -> Any: ...
    def _combo_value(self, *args: Any, **kwargs: Any) -> Any: ...
    def _data_dir_resolved(self, *args: Any, **kwargs: Any) -> Any: ...
    def _emit_fresh(self, *args: Any, **kwargs: Any) -> Any: ...
    def _make_info_label(self, *args: Any, **kwargs: Any) -> Any: ...
    def _make_status_label(self, *args: Any, **kwargs: Any) -> Any: ...
    def _refresh_from_config(self, *args: Any, **kwargs: Any) -> Any: ...
    def _refresh_vault_autolock(self, *args: Any, **kwargs: Any) -> Any: ...
    def _save_media(self, *args: Any, **kwargs: Any) -> Any: ...
    def _scrollable_content(self, *args: Any, **kwargs: Any) -> Any: ...
    def _select_combo_value(self, *args: Any, **kwargs: Any) -> Any: ...
    def _vault_path_resolved(self, *args: Any, **kwargs: Any) -> Any: ...
    def accept(self, *args: Any, **kwargs: Any) -> Any: ...
    def parent(self, *args: Any, **kwargs: Any) -> Any: ...
    def refresh(self, *args: Any, **kwargs: Any) -> Any: ...
    def window(self, *args: Any, **kwargs: Any) -> Any: ...
