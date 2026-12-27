"""Diálogo global de Ajustes de DevHub.

Accesible desde cualquier sección por el botón ⚙ de la barra de título,
``Ctrl+,`` o la bandeja. Punto único para la configuración que antes
vivía dispersa en la cabecera de Ocio y en la bandeja. Extensible: cada
área temática es una pestaña (Biblioteca, Reproducción, General,
Apariencia, Bóveda, Panel, Mantenimiento, Actualizaciones).

No contiene lógica de negocio: delega en OcioTab para escanear/descargar
y en ``core.config`` / ``core.autostart`` / ``core.notifications`` para
La clave TMDB se gestiona aquí (Biblioteca) delegando en
``TmdbKeyStore`` —única fuente— y vive cifrada en la bóveda: este
diálogo nunca la muestra ni la lee en claro (solo ``has_key()``).
"""

from __future__ import annotations

import logging

from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFrame,
    QLabel,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ui.settings_nav import SettingsNav
from ui.theme import TEXT_MUTED
from ui.worker_detach import detach_running_worker as _detach_running_thread
from ui.settings_tabs_appearance import AppearanceTabMixin
from ui.settings_tabs_general import GeneralTabMixin
from ui.settings_tabs_maintenance import MaintenanceTabMixin, _StorageInfoThread  # noqa: F401 - re-export
from ui.settings_tabs_media import MIGRATION_AVAILABLE, MIGRATION_CONFLICT, MIGRATION_DONE, MIGRATION_HIDDEN_LOCKED, MIGRATION_NONE, TMDB_COMPAT_WARNING, TMDB_STATUS_ERROR, TMDB_STATUS_LOCKED, TMDB_STATUS_MISSING, TMDB_STATUS_OK, MediaTabMixin  # noqa: F401 - re-export
from ui.settings_tabs_panel import PanelTabMixin, _PlaceSearchThread  # noqa: F401 - re-export
from ui.settings_tabs_playback import PlaybackTabMixin
from ui.settings_tabs_updates import UpdatesTabMixin
from ui.settings_tabs_vault import VaultTabMixin



logger = logging.getLogger(__name__)
class SettingsDialog(
    QDialog,
    MediaTabMixin,
    PlaybackTabMixin,
    GeneralTabMixin,
    AppearanceTabMixin,
    VaultTabMixin,
    PanelTabMixin,
    MaintenanceTabMixin,
    UpdatesTabMixin,
):
    """Ajustes globales organizados por pestañas temáticas.

    Pestañas: Biblioteca · Reproducción · General · Apariencia · Bóveda ·
    Panel (Meteorología + Red) · Mantenimiento · Actualizaciones.
    """

    # True/False = clave TMDB presente tras guardar/sustituir/eliminar/
    # migrar con éxito. Solo existencia; nunca la clave.
    tmdbKeyStateChanged = Signal(bool)

    _THEME_LABELS = (("Oscuro", "dark"), ("Oscuro de alto contraste", "dark-high-contrast"))
    _DENSITY_LABELS = (("Cómoda", "comfortable"), ("Compacta", "compact"))

    #: Alias históricos aceptados por ``show_tab``.
    _TAB_ALIASES = {
        "multimedia": "Biblioteca",
        "biblioteca": "Biblioteca",
        "reproducción": "Reproducción",
        "reproduccion": "Reproducción",
        "general": "General",
        "apariencia": "Apariencia",
        "bóveda": "Bóveda",
        "boveda": "Bóveda",
        "meteorología": "Panel",
        "meteorologia": "Panel",
        "red": "Panel",
        "panel": "Panel",
        "mantenimiento": "Mantenimiento",
        "actualizaciones": "Actualizaciones",
        "updates": "Actualizaciones",
    }

    def __init__(
        self,
        parent: QWidget | None = None,
        config: dict[str, Any] | None = None,
        ocio_tab: Any | None = None,
        on_config_fresh: Callable[[dict[str, Any]], None] | None = None,
        data_dir: Path | str | None = None,
        vault_path: Path | str | None = None,
        vault: Any | None = None,
        tmdb_store: Any | None = None,
        scrobble_store: Any | None = None,
    ):
        super().__init__(parent)
        self.setWindowTitle("Ajustes")
        self.setMinimumWidth(960)
        self.setMinimumHeight(680)
        self.resize(1060, 740)
        self._ocio = ocio_tab
        self._on_config_fresh = on_config_fresh
        self._config: dict[str, Any] = config if isinstance(config, dict) else {}
        # Fase 4: directorios explícitos para poder aislar en pruebas;
        # en producción (None) se resuelven a los reales de la plataforma.
        self._data_dir = Path(data_dir) if data_dir is not None else None
        self._vault_path = Path(vault_path) if vault_path is not None else None
        # Clave TMDB: sin instancias nuevas; las pasa MainWindow (las
        # mismas que usa la pestaña Bóveda/Ocio). Sin inyección, el
        # grupo TMDB queda en estado bloqueado.
        if tmdb_store is not None and vault is not None:
            store_vault = getattr(tmdb_store, "vault", None)
            if store_vault is not None and store_vault is not vault:
                raise ValueError(
                    "El TmdbKeyStore inyectado no está asociado "
                    "al VaultManager compartido."
                )
        self._vault = vault
        self._tmdb_store = tmdb_store
        # Token de ListenBrainz (scrobbling): misma inyección que TMDB;
        # sin store, el grupo queda en estado bloqueado.
        if scrobble_store is not None and vault is not None:
            store_vault = getattr(scrobble_store, "vault", None)
            if store_vault is not None and store_vault is not vault:
                raise ValueError(
                    "El ListenBrainzKeyStore inyectado no está asociado "
                    "al VaultManager compartido."
                )
        self._scrobble_store = scrobble_store
        self._tmdb_key_state_emitted: bool | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 12)
        layout.setSpacing(12)

        self.tabs = SettingsNav()
        self.tabs.setAccessibleName("Secciones de Ajustes")
        layout.addWidget(self.tabs, 1)

        self._build_media_tab()
        self._build_playback_tab()
        self._build_general_tab()
        self._build_appearance_tab()
        self._build_vault_tab()
        self._build_panel_tab()
        self._build_maintenance_tab()
        self._build_updates_tab()
        self.tabs.addTab(self._media_tab, "Biblioteca")
        self.tabs.addTab(self._playback_tab, "Reproducción")
        self.tabs.addTab(self._general_tab, "General")
        self.tabs.addTab(self._appearance_tab, "Apariencia")
        self.tabs.addTab(self._vault_tab, "Bóveda")
        self.tabs.addTab(self._panel_tab, "Panel")
        self.tabs.addTab(self._maintenance_tab, "Mantenimiento")
        self.tabs.addTab(self._updates_tab, "Actualizaciones")

        self._refresh_from_config(self._config)
        try:
            self.refresh_tmdb_status()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_dialog.py:<módulo> fallo ignorado: %r", exc)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.button(QDialogButtonBox.StandardButton.Close).setText("Cerrar")
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    # ------------------------------------------------------------------
    # Utilidades de construcción
    # ------------------------------------------------------------------
    @staticmethod
    def _scrollable_content(tab: QWidget) -> QVBoxLayout:
        """Devuelve un layout con scroll para pestañas con mucho contenido."""
        outer = QVBoxLayout(tab)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        inner = QWidget()
        layout = QVBoxLayout(inner)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(10)
        scroll.setWidget(inner)
        outer.addWidget(scroll)
        return layout

    @staticmethod
    def _make_info_label(text: str) -> QLabel:
        info = QLabel(text)
        info.setWordWrap(True)
        info.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
        return info

    @staticmethod
    def _make_status_label() -> QLabel:
        label = QLabel("")
        label.setWordWrap(True)
        label.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
        return label

    def showEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().showEvent(event)
        # La clave TMDB se consulta al abrir (la bóveda puede haberse
        # desbloqueado/bloqueado desde la pestaña Bóveda).
        try:
            self.refresh_tmdb_status()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_dialog.py:showEvent fallo ignorado: %r", exc)

    def show_tab(self, name: str) -> bool:
        """Selecciona una pestaña por nombre (alias incluidos)."""
        try:
            key = str(name or "").strip()
            target = self._TAB_ALIASES.get(key.lower(), key)
            for index in range(self.tabs.count()):
                if self.tabs.tabText(index) == target:
                    self.tabs.setCurrentIndex(index)
                    if target == "Mantenimiento":
                        try:
                            self._refresh_storage()
                        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                            logger.debug("ui/settings_dialog.py:show_tab fallo ignorado: %r", exc)
                    return True
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_dialog.py:show_tab fallo ignorado: %r", exc)
        return False

    # ------------------------------------------------------------------
    # Tab Multimedia
    # ------------------------------------------------------------------





    # -- clave TMDB: helpers del anfitrión (Ajustes) -------------------


























    # ------------------------------------------------------------------
    # Tab Reproducción (autoplay, reanudación, música, PiP y audio)
    # ------------------------------------------------------------------


    # ------------------------------------------------------------------
    # Tab General
    # ------------------------------------------------------------------


    # ------------------------------------------------------------------
    # Tab Apariencia (Fase 4: solo oscuro / alto contraste + densidad)
    # ------------------------------------------------------------------


    # ------------------------------------------------------------------
    # Tab Bóveda (autobloqueo + copias automáticas)
    # ------------------------------------------------------------------


    # ------------------------------------------------------------------
    # Tab Panel (Meteorología + Monitor + Red: widgets del Dashboard)
    # ------------------------------------------------------------------


    # ------------------------------------------------------------------
    # Sección Monitor del sistema (intervalo del Dashboard, en caliente)
    # ------------------------------------------------------------------


    # ------------------------------------------------------------------
    # Sección Meteorología (Open-Meteo, sin API key ni bóveda)
    # ------------------------------------------------------------------


    # ------------------------------------------------------------------
    # Sección Red (Fase C: velocidades locales + latencia TCP opt-in)
    # ------------------------------------------------------------------


    # ------------------------------------------------------------------
    # Tab Mantenimiento (Fase 4: informar + limpiar solo regenerable)
    # ------------------------------------------------------------------


    # ------------------------------------------------------------------
    # Tab Actualizaciones
    # ------------------------------------------------------------------


    def show_maintenance(self) -> None:
        """Selecciona la pestaña de Mantenimiento (best-effort)."""
        try:
            self.tabs.setCurrentWidget(self._maintenance_tab)
            self._refresh_storage()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_dialog.py:show_maintenance fallo ignorado: %r", exc)

    # ------------------------------------------------------------------
    # Carga / refresco
    # ------------------------------------------------------------------
    def refresh(self, config: dict[str, Any] | None = None) -> None:
        """Recarga los controles desde ``config`` (o la vigente de Ocio)."""
        cfg = config
        if not isinstance(cfg, dict) and self._ocio is not None:
            try:
                cfg = self._ocio.config
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/settings_dialog.py:refresh fallo ignorado: %r", exc)
                cfg = None
        if not isinstance(cfg, dict):
            cfg = self._config
        if isinstance(cfg, dict):
            self._config = cfg
            self._refresh_from_config(cfg)

    def _refresh_from_config(self, cfg: dict[str, Any]) -> None:
        self._block_signals(True)
        try:
            self._refresh_media_from_config(cfg)
            self._refresh_playback_from_config(cfg)
            self._refresh_vault_from_config(cfg)
            self._refresh_general_from_config(cfg)
            self._refresh_appearance_from_config(cfg)
            self._refresh_updates_from_config(cfg)
            self._refresh_panel_from_config(cfg)
        finally:
            self._block_signals(False)

    def _block_signals(self, block: bool) -> None:
        for w in (
            getattr(self, "chk_scan_startup", None),
            getattr(self, "chk_autoplay_next", None),
            getattr(self, "chk_mouse_led_off", None),
            getattr(self, "combo_audio_output", None),
            getattr(self, "chk_video_resume", None),
            getattr(self, "spin_autoplay_countdown", None),
            getattr(self, "combo_finished_threshold", None),
            getattr(self, "combo_skip_interval", None),
            getattr(self, "combo_idle_inhibit", None),
            getattr(self, "spin_volume_initial", None),
            getattr(self, "combo_audio_language", None),
            getattr(self, "combo_subtitle_preference", None),
            getattr(self, "chk_close_to_tray", None),
            getattr(self, "chk_autostart", None),
            getattr(self, "chk_notifications", None),
            getattr(self, "spin_notif_expire", None),
            getattr(self, "chk_headset_low", None),
            getattr(self, "spin_monitor_interval", None),
            getattr(self, "spin_task_history_limit", None),
            getattr(self, "chk_autolock", None),
            getattr(self, "spin_autolock", None),
            getattr(self, "chk_backup", None),
            getattr(self, "spin_backup_count", None),
            getattr(self, "theme_combo", None),
            getattr(self, "density_combo", None),
            getattr(self, "chk_weather", None),
            getattr(self, "spin_weather_minutes", None),
            getattr(self, "chk_weather_update_open", None),
            getattr(self, "chk_weather_show_precip", None),
            getattr(self, "chk_weather_show_humidity", None),
            getattr(self, "chk_weather_show_wind", None),
            getattr(self, "chk_ping", None),
            getattr(self, "ping_host_edit", None),
            getattr(self, "spin_ping_port", None),
            getattr(self, "chk_auto_update_check", None),
            getattr(self, "spin_update_interval", None),
        ):
            try:
                if w is not None:
                    w.blockSignals(block)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/settings_dialog.py:_block_signals fallo ignorado: %r", exc)

    def _emit_fresh(self, fresh: dict[str, Any]) -> None:
        self._config = fresh
        cb = getattr(self, "_on_config_fresh", None)
        if cb is not None:
            try:
                cb(fresh)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/settings_dialog.py:_emit_fresh fallo ignorado: %r", exc)
        # Mantener Ocio al día aunque el callback falle
        if self._ocio is not None:
            try:
                self._ocio.config = fresh
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/settings_dialog.py:_emit_fresh fallo ignorado: %r", exc)

    # ------------------------------------------------------------------
    # Multimedia: carpetas y preferencias
    # ------------------------------------------------------------------


































    # ------------------------------------------------------------------
    # Salida de audio (Reproducción)
    # ------------------------------------------------------------------












    # ------------------------------------------------------------------
    # General
    # ------------------------------------------------------------------


    # ------------------------------------------------------------------
    # Apariencia (Fase 4)
    # ------------------------------------------------------------------
    @staticmethod
    def _select_combo_value(combo: QComboBox, value: str) -> None:
        try:
            row = combo.findData(value)
            if row >= 0:
                combo.setCurrentIndex(row)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_dialog.py:_select_combo_value fallo ignorado: %r", exc)

    @staticmethod
    def _combo_value(combo: QComboBox, fallback: str) -> str:
        try:
            data = combo.currentData()
            if isinstance(data, str) and data:
                return data
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_dialog.py:_combo_value fallo ignorado: %r", exc)
        return fallback





    # ------------------------------------------------------------------
    # Meteorología (Open-Meteo, sin API key; nada en la bóveda)
    # ------------------------------------------------------------------


















    # ------------------------------------------------------------------
    # Tab Red (Fase C: latencia TCP opt-in)
    # ------------------------------------------------------------------














    def closeEvent(self, event) -> None:  # noqa: N802 - Qt API
        # Con WA_DeleteOnClose, cerrar destruye el diálogo: ningún
        # QThread hijo en marcha puede quedar colgando de él.
        search_thread = getattr(self, "_weather_search_thread", None)
        if search_thread is not None:
            try:
                if search_thread.isRunning():
                    _detach_running_thread(
                        search_thread,
                        search_thread.search_ok,
                        search_thread.search_failed,
                    )
            except RuntimeError:
                pass
        storage_thread = getattr(self, "_storage_thread", None)
        if storage_thread is not None:
            try:
                if storage_thread.isRunning():
                    _detach_running_thread(storage_thread, storage_thread.done)
            except RuntimeError:
                pass
        super().closeEvent(event)



    # ------------------------------------------------------------------
    # Mantenimiento (Fase 4)
    # ------------------------------------------------------------------
    def _data_dir_resolved(self) -> Path | None:
        if self._data_dir is not None:
            return self._data_dir
        try:
            from core.config import get_data_dir

            return get_data_dir()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_dialog.py:_data_dir_resolved fallo ignorado: %r", exc)
            return None

    def _vault_path_resolved(self) -> Path | None:
        if self._vault_path is not None:
            return self._vault_path
        try:
            from core.config import VAULT_FILE

            return VAULT_FILE
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_dialog.py:_vault_path_resolved fallo ignorado: %r", exc)
            return None































    # ------------------------------------------------------------------
    # Opciones avanzadas (Actividad) y monitor del Dashboard (Panel)
    # ------------------------------------------------------------------




    # ------------------------------------------------------------------
    # Restablecer valores por defecto
    # ------------------------------------------------------------------


    # ------------------------------------------------------------------
    # Actualizaciones
    # ------------------------------------------------------------------










    # ------------------------------------------------------------------
    # Bloqueo automático (Fase 1, F3)
    # ------------------------------------------------------------------








    # ------------------------------------------------------------------
    # Copias automáticas de la bóveda
    # ------------------------------------------------------------------







def open_settings(
    parent: QWidget | None = None,
    config: dict[str, Any] | None = None,
    ocio_tab: Any | None = None,
    on_config_fresh: Callable[[dict[str, Any]], None] | None = None,
    vault: Any | None = None,
    tmdb_store: Any | None = None,
    scrobble_store: Any | None = None,
) -> SettingsDialog:
    """Crea, muestra (modal) y devuelve el diálogo de Ajustes."""
    dlg = SettingsDialog(
        parent=parent,
        config=config,
        ocio_tab=ocio_tab,
        on_config_fresh=on_config_fresh,
        vault=vault,
        tmdb_store=tmdb_store,
        scrobble_store=scrobble_store,
    )
    try:
        dlg.exec()
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("ui/settings_dialog.py:<módulo> fallo ignorado: %r", exc)
    return dlg
