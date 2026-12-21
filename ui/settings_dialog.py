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

from pathlib import Path
from typing import Any, Callable

from PySide6.QtGui import QDesktopServices
from PySide6.QtCore import QThread, QUrl, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.vault_manager import VaultLockedError
from ui.settings_nav import SettingsNav
from ui.theme import DANGER, TEXT_MUTED
from ui.vault_dialogs import TmdbKeyInputDialog


# Fase 2D.2-a: textos fijos de la tarjeta TMDB (solo consulta, sin clave).
TMDB_STATUS_LOCKED = "Gestión TMDB no disponible: desbloquea la bóveda."
TMDB_STATUS_OK = (
    "Clave TMDB configurada. Las funciones online de Ocio están disponibles."
)
TMDB_STATUS_MISSING = (
    "No hay una clave TMDB configurada. Ocio seguirá funcionando en modo local."
)
TMDB_STATUS_ERROR = "No se pudo consultar el estado de TMDB. Inténtalo de nuevo."
TMDB_COMPAT_WARNING = (
    "Importante: las versiones antiguas de DevHub pueden no conservar "
    "los datos TMDB al guardar la bóveda. Utiliza una versión actualizada."
)
# Fase 2E.3.7: migración voluntaria (sin mostrar ni pedir la clave).
MIGRATION_AVAILABLE = (
    "Existe una clave antigua en config.json pendiente de migrar a la bóveda."
)
MIGRATION_DONE = "Sin clave antigua en la configuración. Bóveda con clave TMDB."
MIGRATION_CONFLICT = (
    "Ya existe una clave TMDB diferente en la bóveda. "
    "No se sobrescribirá ni se borrará el origen."
)
MIGRATION_NONE = "Sin clave antigua en la configuración."
MIGRATION_HIDDEN_LOCKED = ""


class _PlaceSearchThread(QThread):
    """One-shot: busca localidades en Open-Meteo Geocoding y termina.

    Emite dicts simples (no dataclasses) para que la conexión queued
    entre hilos sea segura. Nunca toca la GUI.
    """

    search_ok = Signal(list)
    search_failed = Signal(str)

    def __init__(self, query: str, parent: QWidget | None = None):
        super().__init__(parent)
        self._query = str(query or "")

    def run(self) -> None:  # noqa: D401 - QThread entry point
        try:
            from core.weather_client import search_places

            results = search_places(self._query)
            payload = [
                {
                    "name": item.name,
                    "latitude": item.latitude,
                    "longitude": item.longitude,
                    "country": item.country,
                    "admin1": item.admin1,
                    "label": item.label,
                }
                for item in results
            ]
        except Exception as exc:
            try:
                self.search_failed.emit(str(exc) or "No se pudo buscar la localidad.")
            except RuntimeError:
                pass
            return
        try:
            self.search_ok.emit(payload)
        except RuntimeError:
            pass


# Hilos desvinculados al cerrar Ajustes con trabajo en curso: con
# WA_DeleteOnClose el diálogo se destruye al cerrar y no debe arrastrar
# a un QThread hijo todavía en marcha («Destroyed while running»).
# La referencia fuerte los conserva hasta `finished`.
_DETACHED_THREADS: set[QThread] = set()


def _detach_running_thread(thread: QThread, *signals: Any) -> None:
    """Desconecta resultados, desparenta y libera al terminar."""
    _DETACHED_THREADS.add(thread)
    for signal in signals:
        try:
            signal.disconnect()
        except (RuntimeError, TypeError):
            pass

    def _release(_ref: QThread = thread) -> None:
        _DETACHED_THREADS.discard(_ref)
        try:
            _ref.deleteLater()
        except RuntimeError:
            pass

    try:
        thread.finished.connect(_release)
    except (RuntimeError, TypeError):
        pass
    try:
        thread.setParent(None)
    except RuntimeError:
        pass


class _StorageInfoThread(QThread):
    """Mide el almacenamiento en segundo plano (puede recorrer 100k ficheros)."""

    done = Signal(object)  # dict de collect_storage_info

    def __init__(self, config_dir: Any, data_dir: Any, parent: QWidget | None = None):
        super().__init__(parent)
        self._config_dir = config_dir
        self._data_dir = data_dir

    def run(self) -> None:  # noqa: D401 - QThread entry point
        try:
            from core import storage_info

            info = storage_info.collect_storage_info(
                self._config_dir, self._data_dir
            )
        except Exception:
            info = {}
        try:
            self.done.emit(info)
        except RuntimeError:
            pass


class SettingsDialog(QDialog):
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
        except Exception:
            pass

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
        except Exception:
            pass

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
                        except Exception:
                            pass
                    return True
        except Exception:
            pass
        return False

    # ------------------------------------------------------------------
    # Tab Multimedia
    # ------------------------------------------------------------------
    def _build_media_tab(self) -> None:
        self._media_tab = QWidget()
        layout = self._scrollable_content(self._media_tab)
        layout.setSpacing(10)

        layout.addWidget(
            self._make_info_label(
                "Carpetas de la biblioteca y acciones de escaneo/portadas. "
                "Las preferencias de reproducción viven en su propia pestaña."
            )
        )

        form = QFormLayout()
        form.setSpacing(8)

        # Películas
        movies_row = QHBoxLayout()
        self.movies_edit = QLineEdit()
        self.movies_edit.setPlaceholderText("Sin carpeta seleccionada")
        self.movies_edit.setReadOnly(True)
        movies_row.addWidget(self.movies_edit, 1)
        self.btn_browse_movies = QPushButton("Examinar…")
        self.btn_browse_movies.clicked.connect(self._browse_movies)
        movies_row.addWidget(self.btn_browse_movies)
        self.btn_movies_clear = QPushButton("Quitar")
        self.btn_movies_clear.setToolTip(
            "Quitar la carpeta de películas configurada"
        )
        self.btn_movies_clear.setAccessibleName(
            "Quitar carpeta de películas"
        )
        self.btn_movies_clear.clicked.connect(self._clear_movies)
        movies_row.addWidget(self.btn_movies_clear)
        movies_wrap = QWidget()
        movies_wrap.setLayout(movies_row)
        form.addRow("Películas:", movies_wrap)

        # Series
        series_row = QHBoxLayout()
        self.series_edit = QLineEdit()
        self.series_edit.setPlaceholderText("Sin carpeta seleccionada")
        self.series_edit.setReadOnly(True)
        series_row.addWidget(self.series_edit, 1)
        self.btn_browse_series = QPushButton("Examinar…")
        self.btn_browse_series.clicked.connect(self._browse_series)
        series_row.addWidget(self.btn_browse_series)
        self.btn_series_clear = QPushButton("Quitar")
        self.btn_series_clear.setToolTip(
            "Quitar la carpeta de series configurada"
        )
        self.btn_series_clear.setAccessibleName("Quitar carpeta de series")
        self.btn_series_clear.clicked.connect(self._clear_series)
        series_row.addWidget(self.btn_series_clear)
        series_wrap = QWidget()
        series_wrap.setLayout(series_row)
        form.addRow("Series:", series_wrap)

        # Música
        music_row = QHBoxLayout()
        self.music_edit = QLineEdit()
        self.music_edit.setPlaceholderText("Sin carpeta seleccionada")
        self.music_edit.setReadOnly(True)
        music_row.addWidget(self.music_edit, 1)
        self.btn_browse_music = QPushButton("Examinar…")
        self.btn_browse_music.clicked.connect(self._browse_music)
        music_row.addWidget(self.btn_browse_music)
        self.btn_music_clear = QPushButton("Quitar")
        self.btn_music_clear.setToolTip(
            "Quitar la carpeta de música configurada"
        )
        self.btn_music_clear.setAccessibleName("Quitar carpeta de música")
        self.btn_music_clear.clicked.connect(self._clear_music)
        music_row.addWidget(self.btn_music_clear)
        music_wrap = QWidget()
        music_wrap.setLayout(music_row)
        form.addRow("Música:", music_wrap)

        layout.addLayout(form)

        # Descargas: directorios elegidos por el usuario para la fila
        # «Descargadas» de Ocio (p. ej. Incoming de eMule, Descargas).
        downloads_label = QLabel(
            "Descargas (aparecen en Ocio → Inicio → Descargadas):"
        )
        downloads_label.setWordWrap(True)
        downloads_label.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
        layout.addWidget(downloads_label)
        downloads_row = QHBoxLayout()
        self.downloads_list = QListWidget()
        self.downloads_list.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.downloads_list.setMinimumHeight(70)
        self.downloads_list.setMaximumHeight(110)
        downloads_row.addWidget(self.downloads_list, 1)
        downloads_btns = QVBoxLayout()
        self.btn_downloads_add = QPushButton("Añadir…")
        self.btn_downloads_add.setToolTip("Añadir una carpeta de descargas")
        self.btn_downloads_add.clicked.connect(self._browse_downloads)
        downloads_btns.addWidget(self.btn_downloads_add)
        self.btn_downloads_remove = QPushButton("Quitar")
        self.btn_downloads_remove.setToolTip("Quitar la carpeta seleccionada")
        self.btn_downloads_remove.clicked.connect(self._remove_downloads_selected)
        downloads_btns.addWidget(self.btn_downloads_remove)
        self.btn_downloads_clear = QPushButton("Quitar todas")
        self.btn_downloads_clear.setToolTip("Vaciar la lista de descargas")
        self.btn_downloads_clear.clicked.connect(self._clear_downloads)
        downloads_btns.addWidget(self.btn_downloads_clear)
        downloads_btns.addStretch(1)
        downloads_btns_wrap = QWidget()
        downloads_btns_wrap.setLayout(downloads_btns)
        downloads_row.addWidget(downloads_btns_wrap)
        downloads_wrap = QWidget()
        downloads_wrap.setLayout(downloads_row)
        layout.addWidget(downloads_wrap)

        self.chk_scan_startup = QCheckBox("Escanear al iniciar")
        self.chk_scan_startup.setToolTip("Si está activo, Ocio escanea solo al arrancar")
        self.chk_scan_startup.toggled.connect(self._on_scan_startup_toggled)
        layout.addWidget(self.chk_scan_startup)

        self.chk_download_posters = QCheckBox("Descargar portadas desde TMDB")
        self.chk_download_posters.setToolTip(
            "Al escanear, busca en TMDB las portadas que falten"
        )
        self.chk_download_posters.toggled.connect(
            self._on_download_posters_toggled
        )
        layout.addWidget(self.chk_download_posters)
        layout.addWidget(self._build_tmdb_group())

        # Acciones (antes en la cabecera de Ocio)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.btn_scan_now = QPushButton("🔄 Escanear bibliotecas ahora")
        self.btn_scan_now.setToolTip("Vuelve a escanear las carpetas configuradas")
        self.btn_scan_now.clicked.connect(self._on_scan_now)
        actions.addWidget(self.btn_scan_now)

        self.btn_posters_now = QPushButton("🖼️ Descargar portadas…")
        self.btn_posters_now.setToolTip("Busca en TMDB las portadas que falten")
        self.btn_posters_now.clicked.connect(self._on_posters_now)
        actions.addWidget(self.btn_posters_now)
        actions.addStretch(1)
        actions_wrap = QWidget()
        actions_wrap.setLayout(actions)
        layout.addWidget(actions_wrap)

        self.media_status = self._make_status_label()
        layout.addWidget(self.media_status)
        layout.addStretch(1)


    def _build_tmdb_group(self) -> QGroupBox:
        """Grupo «Clave TMDB» (Biblioteca): configurar/sustituir/eliminar.

        La clave vive cifrada en la bóveda (``TmdbKeyStore``); aquí solo
        se consulta su existencia. Sin bóveda desbloqueada el grupo
        queda deshabilitado con una nota visible.
        """
        group = QGroupBox("Clave TMDB")
        glayout = QVBoxLayout(group)
        glayout.setSpacing(8)

        glayout.addWidget(
            self._make_info_label(
                "Permite pósters y estrenos de TMDB en Ocio. La clave se "
                "guarda cifrada en la bóveda y nunca se muestra. Sin "
                "clave, Ocio funciona en modo local."
            )
        )

        row = QHBoxLayout()
        row.setSpacing(8)
        self.tmdb_status_label = QLabel(TMDB_STATUS_LOCKED)
        self.tmdb_status_label.setObjectName("muted")
        self.tmdb_status_label.setWordWrap(True)
        row.addWidget(self.tmdb_status_label, 1)
        self.btn_tmdb_retry = QPushButton("Reintentar")
        self.btn_tmdb_retry.setToolTip(
            "Vuelve a consultar si hay clave TMDB en la bóveda."
        )
        self.btn_tmdb_retry.clicked.connect(self.refresh_tmdb_status)
        row.addWidget(self.btn_tmdb_retry)
        glayout.addLayout(row)

        self.tmdb_locked_note = self._make_info_label(
            "Desbloquea la bóveda (pestaña Bóveda) para configurar "
            "o eliminar la clave TMDB."
        )
        glayout.addWidget(self.tmdb_locked_note)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.btn_tmdb_save = QPushButton("Configurar clave")
        self.btn_tmdb_save.setObjectName("primaryButton")
        self.btn_tmdb_save.setToolTip(
            "Guarda una clave TMDB solo en la bóveda cifrada."
        )
        self.btn_tmdb_save.clicked.connect(self._on_tmdb_save)
        actions.addWidget(self.btn_tmdb_save)

        self.btn_tmdb_delete = QPushButton("Eliminar clave")
        self.btn_tmdb_delete.setObjectName("dangerButton")
        self.btn_tmdb_delete.setToolTip(
            "Elimina la clave TMDB de la bóveda (no toca las credenciales)."
        )
        self.btn_tmdb_delete.clicked.connect(self._on_tmdb_delete)
        actions.addWidget(self.btn_tmdb_delete)
        actions.addStretch(1)
        glayout.addLayout(actions)

        compat = self._make_info_label(TMDB_COMPAT_WARNING)
        glayout.addWidget(compat)

        self.migration_label = QLabel("")
        self.migration_label.setObjectName("muted")
        self.migration_label.setWordWrap(True)
        self.migration_label.setVisible(False)
        glayout.addWidget(self.migration_label)

        mig_row = QHBoxLayout()
        mig_row.setSpacing(8)
        self.btn_migrate = QPushButton("Migrar a la bóveda")
        self.btn_migrate.setToolTip(
            "Mueve la clave antigua de config.json a la bóveda cifrada."
        )
        self.btn_migrate.clicked.connect(self._on_migrate_legacy_key)
        self.btn_migrate.setVisible(False)
        self.btn_migrate.setEnabled(False)
        mig_row.addWidget(self.btn_migrate)
        mig_row.addStretch(1)
        glayout.addLayout(mig_row)

        return group

    # -- clave TMDB: helpers del anfitrión (Ajustes) -------------------
    def _tmdb_is_unlocked(self) -> bool:
        try:
            return bool(self._vault is not None and self._vault.is_unlocked)
        except Exception:
            return False

    def _tmdb_flash(self, message: str, color: str | None = None) -> None:
        label = getattr(self, "media_status", None) or getattr(
            self, "tmdb_status_label", None
        )
        if label is not None:
            try:
                label.setText(message)
            except RuntimeError:
                pass

    def _notify_vault_activity(self) -> None:
        """Reinicia el autolock de la Bóveda tras actividad TMDB."""
        for owner in (self.window(), getattr(self, "_ocio", None)):
            try:
                tab = getattr(owner, "vault_tab", None)
                fn = getattr(tab, "_restart_autolock", None)
                if callable(fn):
                    fn()
                    return
            except Exception:
                continue

    def _emit_tmdb_key_state(self, has_key: bool) -> None:
        self._tmdb_key_state_emitted = has_key
        self.tmdbKeyStateChanged.emit(has_key)

    def _update_tmdb_buttons(
        self, state: str, has_key: bool | None = None
    ) -> None:
        """Habilita los botones TMDB según el estado (sin revelar la clave).

        ``state``: "locked" | "ok" | "missing" | "error".
        """
        save_btn = getattr(self, "btn_tmdb_save", None)
        del_btn = getattr(self, "btn_tmdb_delete", None)
        if save_btn is None or del_btn is None:
            return
        if state == "ok":
            save_btn.setEnabled(True)
            save_btn.setText("Sustituir clave")
            del_btn.setEnabled(True)
        elif state == "missing":
            save_btn.setEnabled(True)
            save_btn.setText("Configurar clave")
            del_btn.setEnabled(False)
        else:
            if state == "locked":
                save_btn.setText("Configurar clave")
            del_btn.setEnabled(False)
            save_btn.setEnabled(False)
        _note = getattr(self, "tmdb_locked_note", None)
        if _note is not None:
            _note.setVisible(state == "locked")

    def refresh_tmdb_status(self) -> None:
        """Actualiza la etiqueta TMDB usando solo ``has_key()`` (sin red).

        Nunca llama a ``get_key()`` ni a ``acquire_snapshot()`` ni crea
        clientes/workers: solo consulta booleana de presencia. Ante
        bóveda bloqueada muestra el estado bloqueado sin consultar; ante
        cualquier otro error muestra el estado de error seguro.
        """
        label = getattr(self, "tmdb_status_label", None)
        if label is None:
            return
        store = self._tmdb_store
        if store is None or not self._tmdb_is_unlocked():
            label.setText(TMDB_STATUS_LOCKED)
            label.setToolTip("")
            self._update_tmdb_buttons("locked")
            try:
                self.refresh_migration_state(has_key=False)
            except Exception:
                pass
            # refresh_migration_state oculta por desbloqueo; forzar oculto
            try:
                self.migration_label.setVisible(False)
                self.btn_migrate.setVisible(False)
                self.btn_migrate.setEnabled(False)
            except Exception:
                pass
            return
        try:
            has_key = store.has_key()  # noqa: SLF001 - única consulta permitida
        except VaultLockedError:
            label.setText(TMDB_STATUS_LOCKED)
            label.setToolTip("")
            self._update_tmdb_buttons("locked")
            try:
                self.migration_label.setVisible(False)
                self.btn_migrate.setVisible(False)
                self.btn_migrate.setEnabled(False)
            except Exception:
                pass
            return
        except Exception:
            label.setText(TMDB_STATUS_ERROR)
            label.setToolTip("")
            self._update_tmdb_buttons("error")
            try:
                self.refresh_migration_state(has_key=None)
            except Exception:
                pass
            return
        if has_key:
            label.setText(TMDB_STATUS_OK)
            self._update_tmdb_buttons("ok", True)
        else:
            label.setText(TMDB_STATUS_MISSING)
            self._update_tmdb_buttons("missing", False)
        label.setToolTip("")
        try:
            self.refresh_migration_state(has_key=has_key)
        except Exception:
            pass

    def refresh_migration_state(self, has_key: bool | None = None) -> None:
        """2E.3.7: oferta voluntaria según desbloqueo + detección + bóveda.

        Solo booleanos: ``detect_legacy_key`` + ``has_key``. Nunca
        ``get_key``/``acquire_snapshot``, nunca red, nunca auto-migra.
        """
        mig_label = getattr(self, "migration_label", None)
        mig_btn = getattr(self, "btn_migrate", None)
        if mig_label is None or mig_btn is None:
            return
        store = self._tmdb_store
        if store is None or not self._tmdb_is_unlocked():
            mig_label.setVisible(False)
            mig_btn.setVisible(False)
            mig_btn.setEnabled(False)
            return
        if has_key is None:
            try:
                has_key = bool(store.has_key())
            except Exception:
                mig_label.setText(TMDB_STATUS_ERROR)
                mig_label.setVisible(True)
                mig_btn.setVisible(False)
                mig_btn.setEnabled(False)
                return
        try:
            from core.config import CONFIG_FILE
            from core.tmdb_legacy_migration import (
                DetectionStatus,
                detect_legacy_key,
            )

            detection = detect_legacy_key(CONFIG_FILE)
        except Exception:
            mig_label.setText(TMDB_STATUS_ERROR)
            mig_label.setVisible(True)
            mig_btn.setVisible(False)
            mig_btn.setEnabled(False)
            return
        if detection.status is DetectionStatus.FOUND and not has_key:
            mig_label.setText(MIGRATION_AVAILABLE)
            mig_label.setVisible(True)
            mig_btn.setVisible(True)
            mig_btn.setEnabled(True)
            mig_btn.setText("Migrar a la bóveda")
        elif detection.status is DetectionStatus.FOUND and has_key:
            mig_label.setText(MIGRATION_CONFLICT)
            mig_label.setVisible(True)
            mig_btn.setVisible(True)
            mig_btn.setEnabled(False)
            mig_btn.setText("Migrar a la bóveda")
        elif has_key:
            mig_label.setText(MIGRATION_DONE)
            mig_label.setVisible(True)
            mig_btn.setVisible(False)
            mig_btn.setEnabled(False)
        else:
            mig_label.setText(MIGRATION_NONE)
            mig_label.setVisible(True)
            mig_btn.setVisible(False)
            mig_btn.setEnabled(False)

    def _purge_shared_config_memory(self) -> None:
        """L2 best-effort: purga window/ocio/tasks si son accesibles."""
        try:
            from core.config import purge_legacy_key_from_memory
        except Exception:
            return
        try:
            win = self.window()
            targets: list = []
            if win is not None:
                for attr in ("config",):
                    try:
                        targets.append(getattr(win, attr))
                    except Exception:
                        pass
                for tab in ("ocio_tab", "tasks_tab"):
                    try:
                        tab_obj = getattr(win, tab, None)
                        if tab_obj is not None:
                            targets.append(getattr(tab_obj, "config", None))
                    except Exception:
                        pass
            purge_legacy_key_from_memory(*targets)
        except Exception:
            pass

    def _offer_delete_plaintext_backups(self, backup_path) -> None:
        """Ofrece borrar TODAS las copias pre-migración en claro (M3).

        La copia ``config.json.pre-migration-*.bak`` conserva la clave
        TMDB antigua en texto claro; quedarse con ella tras migrar
        anula el propósito de la migración. Se ofrecen también las
        hermanas anteriores (mismo prefijo en el mismo directorio),
        con «Sí» como botón por defecto (recomendado).
        """
        try:
            candidates = sorted(
                {backup_path,
                 *backup_path.parent.glob("config.json.pre-migration-*.bak")}
            )
        except Exception:
            candidates = [backup_path]
        names = "\n".join(f"• {c.name}" for c in candidates)
        answer = QMessageBox.question(
            self,
            "Copia en texto claro",
            "Hay copias de seguridad con tu clave TMDB antigua "
            "EN TEXTO CLARO:\n\n"
            f"{names}\n\n"
            "¿Borrarlas ahora? (recomendado)",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        failed: list[str] = []
        for candidate in candidates:
            try:
                candidate.unlink(missing_ok=True)
            except Exception:
                failed.append(str(candidate))
        if failed:
            QMessageBox.warning(
                self,
                "Migración TMDB",
                "No se pudo borrar alguna copia en claro. "
                "Bórrala(s) manualmente:\n" + "\n".join(failed),
            )

    def _on_migrate_legacy_key(self) -> None:
        """2E.3.7: migración voluntaria con confirmación explícita."""
        store = self._tmdb_store
        if store is None or not self._tmdb_is_unlocked():
            self.refresh_tmdb_status()
            return
        try:
            from core.config import CONFIG_FILE
            from core.tmdb_legacy_migration import MigrationStatus
        except Exception:
            return
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Migrar clave TMDB a la bóveda")
        box.setText("¿Migrar la clave antigua a la bóveda cifrada?")
        box.setInformativeText(
            "Origen: config.json (texto en claro). Destino: vault.enc cifrado. "
            "La clave dejará de guardarse en la configuración. "
            "Se creará una copia de seguridad protegida que conserva la clave "
            "en texto claro. Las versiones antiguas de DevHub pueden descartar "
            "los datos TMDB al guardar la bóveda: usa una versión actualizada."
        )
        migrate_btn = box.addButton("Migrar", QMessageBox.ButtonRole.DestructiveRole)
        cancel_btn = box.addButton("Cancelar", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel_btn)
        box.exec()
        if box.clickedButton() is not migrate_btn:
            self.refresh_migration_state()
            return
        try:
            from core.tmdb_legacy_migration import migrate_legacy_key
        except Exception:
            QMessageBox.critical(self, "Migración", "No se pudo iniciar.")
            return
        try:
            result = migrate_legacy_key(self._vault, store, CONFIG_FILE)
        except Exception:
            QMessageBox.critical(
                self, "Migración", "No se pudo completar. No se ha modificado nada."
            )
            self.refresh_tmdb_status()
            return
        if result.status is MigrationStatus.COMPLETED:
            self._purge_shared_config_memory()
            self.refresh_tmdb_status()
            try:
                self._emit_tmdb_key_state(True)
            except Exception:
                pass
            detail = ""
            try:
                if result.backup_path is not None:
                    detail = f"\nCopia: {result.backup_path.name}"
            except Exception:
                pass
            warn = ""
            try:
                if result.durability_warning:
                    warn = f"\n{result.durability_warning}"
                elif result.protection_warning:
                    warn = f"\n{result.protection_warning}"
            except Exception:
                pass
            resumed = ""
            try:
                if result.resumed:
                    resumed = " (recuperación: la bóveda ya la contenía)"
            except Exception:
                pass
            self._tmdb_flash(f"Clave migrada a la bóveda.{resumed}")
            # La copia pre-migración conserva la clave antigua en claro:
            # se avisa expresamente y se ofrece borrarla ahora (si el
            # usuario la conserva, queda dicho que debe eliminarla a mano).
            backup_path = None
            try:
                backup_path = result.backup_path
            except Exception:
                backup_path = None
            if backup_path is not None:
                QMessageBox.information(
                    self,
                    "Migración completada",
                    f"Clave migrada a la bóveda.{resumed}{detail}{warn}",
                )
                self._offer_delete_plaintext_backups(backup_path)
            else:
                QMessageBox.information(
                    self,
                    "Migración completada",
                    f"Clave migrada a la bóveda.{resumed}{detail}{warn}",
                )
            self._notify_vault_activity()
            return
        # Errores tipados sin secretos.
        self.refresh_tmdb_status()
        if result.status is MigrationStatus.ALREADY_IN_VAULT:
            QMessageBox.warning(
                self,
                "Migración",
                "Ya existe una clave TMDB diferente en la bóveda. "
                "No se ha modificado nada.",
            )
        elif result.status is MigrationStatus.VAULT_LOCKED:
            QMessageBox.critical(self, "Migración", "La bóveda está bloqueada.")
        elif result.status is MigrationStatus.NO_LEGACY:
            QMessageBox.information(
                self, "Migración", "No existe clave antigua en la configuración."
            )
        elif result.status is MigrationStatus.CONCURRENCY_CONFLICT:
            QMessageBox.warning(
                self,
                "Migración",
                "Hay otra operación en curso o la configuración cambió. "
                "No se ha modificado nada irreversible.",
            )
        else:
            extra = ""
            failed_backup = None
            try:
                if result.backup_path is not None:
                    extra = f"\nCopia: {result.backup_path.name}"
                    failed_backup = result.backup_path
            except Exception:
                pass
            QMessageBox.critical(
                self, "Migración", f"No se pudo completar.{extra}"
            )
            if failed_backup is not None:
                # La copia conserva la clave en claro también si la
                # migración falló: ofrecer borrarla igualmente (M3).
                self._offer_delete_plaintext_backups(failed_backup)
        try:
            self._tmdb_flash("Migración no completada.", DANGER)
        except Exception:
            pass

    def _prompt_tmdb_key(self, is_replace: bool = False) -> str | None:
        """Pide la clave con entrada oculta. ``None`` si el usuario cancela."""
        dialog = TmdbKeyInputDialog(
            self,
            title="Sustituir clave TMDB" if is_replace else "Configurar clave TMDB",
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return None
        return dialog.key()

    def _on_tmdb_save(self) -> None:
        """Configura o sustituye la clave TMDB (solo bóveda cifrada)."""
        store = self._tmdb_store
        if store is None or not self._tmdb_is_unlocked():
            self.refresh_tmdb_status()
            return
        try:
            already = store.has_key()
        except VaultLockedError:
            self.refresh_tmdb_status()
            return
        except Exception:
            self.refresh_tmdb_status()
            QMessageBox.critical(
                self,
                "Clave TMDB",
                "No se pudo consultar el estado de la bóveda.",
            )
            return
        if already:
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Icon.Warning)
            box.setWindowTitle("Sustituir clave TMDB")
            box.setText("¿Sustituir la clave TMDB almacenada?")
            box.setInformativeText(
                "La clave actual se reemplazará. Esta acción no se puede deshacer."
            )
            replace_button = box.addButton(
                "Sustituir", QMessageBox.ButtonRole.DestructiveRole
            )
            cancel_button = box.addButton(
                "Cancelar", QMessageBox.ButtonRole.RejectRole
            )
            box.setDefaultButton(cancel_button)
            box.exec()
            if box.clickedButton() is not replace_button:
                self.refresh_tmdb_status()
                return
        new_key = self._prompt_tmdb_key(is_replace=already)
        if new_key is None:
            self.refresh_tmdb_status()
            return
        try:
            store.set_key(new_key)
        except VaultLockedError:
            self.refresh_tmdb_status()
            QMessageBox.critical(
                self, "Clave TMDB", "La bóveda está bloqueada."
            )
            return
        except Exception:
            self.refresh_tmdb_status()
            QMessageBox.critical(
                self,
                "Clave TMDB",
                "No se pudo guardar la clave en la bóveda. "
                "Se conserva la clave anterior.",
            )
            return
        self.refresh_tmdb_status()
        self._emit_tmdb_key_state(True)
        self._tmdb_flash("Clave TMDB guardada en la bóveda.")
        self._notify_vault_activity()

    def _on_tmdb_delete(self) -> None:
        """Elimina la clave TMDB tras confirmación explícita."""
        store = self._tmdb_store
        if store is None or not self._tmdb_is_unlocked():
            self.refresh_tmdb_status()
            return
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Eliminar clave TMDB")
        box.setText("¿Eliminar la clave TMDB de la bóveda?")
        box.setInformativeText(
            "Se desactivarán las funciones online de Ocio. "
            "No se elimina la bóveda ni las credenciales."
        )
        delete_button = box.addButton(
            "Eliminar", QMessageBox.ButtonRole.DestructiveRole
        )
        cancel_button = box.addButton(
            "Cancelar", QMessageBox.ButtonRole.RejectRole
        )
        box.setDefaultButton(cancel_button)
        box.exec()
        if box.clickedButton() is not delete_button:
            self.refresh_tmdb_status()
            return
        try:
            deleted = store.delete_key()
        except VaultLockedError:
            self.refresh_tmdb_status()
            QMessageBox.critical(
                self, "Clave TMDB", "La bóveda está bloqueada."
            )
            return
        except Exception:
            self.refresh_tmdb_status()
            QMessageBox.critical(
                self,
                "Clave TMDB",
                "No se pudo eliminar la clave de la bóveda.",
            )
            return
        self.refresh_tmdb_status()
        self._emit_tmdb_key_state(False)
        if deleted:
            self._tmdb_flash(
                "Clave TMDB eliminada. Ocio funciona en modo local."
            )
        else:
            self._tmdb_flash("La clave ya no existía.", DANGER)
        self._notify_vault_activity()

    # ------------------------------------------------------------------
    # Tab Reproducción (autoplay, historial y salida de audio)
    # ------------------------------------------------------------------
    def _build_playback_tab(self) -> None:
        self._playback_tab = QWidget()
        layout = self._scrollable_content(self._playback_tab)
        layout.setSpacing(10)

        layout.addWidget(
            self._make_info_label(
                "Preferencias del reproductor integrado de Ocio. "
                "Los cambios se aplican y guardan al momento."
            )
        )

        self.chk_autoplay_next = QCheckBox(
            "Reproducir automáticamente el siguiente episodio"
        )
        self.chk_autoplay_next.setToolTip(
            "Al terminar un capítulo de una serie, cuenta atrás de 8 s "
            "y reproduce el siguiente. Se puede cancelar."
        )
        self.chk_autoplay_next.toggled.connect(self._on_autoplay_next_toggled)
        layout.addWidget(self.chk_autoplay_next)

        hist_row = QHBoxLayout()
        hist_row.addWidget(QLabel("Historial conservado:"))
        self.spin_history = QSpinBox()
        self.spin_history.setMinimum(10)
        self.spin_history.setMaximum(5000)
        self.spin_history.setSingleStep(10)
        self.spin_history.setToolTip(
            "Entradas del historial que se conservan (máx. 5000). "
            "La pestaña Historial las pagina de 50 en 50: este valor "
            "ya no recorta la vista en silencio."
        )
        self.spin_history.valueChanged.connect(self._on_history_limit_changed)
        hist_row.addWidget(self.spin_history)
        hist_row.addStretch(1)
        hist_wrap = QWidget()
        hist_wrap.setLayout(hist_row)
        layout.addWidget(hist_wrap)

        audio_row = QHBoxLayout()
        audio_row.setSpacing(8)
        audio_row.addWidget(QLabel("Salida de audio:"))
        self.combo_audio_output = QComboBox()
        self.combo_audio_output.setAccessibleName("Salida de audio del reproductor")
        self.combo_audio_output.setToolTip(
            "Salida predeterminada del sistema o un dispositivo concreto"
        )
        try:
            self.combo_audio_output.currentIndexChanged.connect(
                self._on_audio_output_changed
            )
        except Exception:
            pass
        audio_row.addWidget(self.combo_audio_output, 1)
        self.btn_audio_refresh = QPushButton("Actualizar")
        self.btn_audio_refresh.setToolTip(
            "Vuelve a detectar los dispositivos de audio conectados"
        )
        self.btn_audio_refresh.clicked.connect(self._refresh_audio_outputs)
        audio_row.addWidget(self.btn_audio_refresh)
        audio_wrap = QWidget()
        audio_wrap.setLayout(audio_row)
        layout.addWidget(audio_wrap)

        layout.addWidget(
            self._make_info_label(
                "La salida de audio también puede cambiarse desde el menú "
                "de controles del reproductor. «Sistema» sigue la salida "
                "predeterminada del equipo."
            )
        )

        self.playback_status = self._make_status_label()
        layout.addWidget(self.playback_status)
        layout.addStretch(1)

    # ------------------------------------------------------------------
    # Tab General
    # ------------------------------------------------------------------
    def _build_general_tab(self) -> None:
        self._general_tab = QWidget()
        layout = self._scrollable_content(self._general_tab)
        layout.setSpacing(10)

        layout.addWidget(
            self._make_info_label(
                "Comportamiento general de la aplicación y opciones avanzadas."
            )
        )

        self.chk_close_to_tray = QCheckBox("Minimizar a la bandeja al cerrar")
        self.chk_close_to_tray.setToolTip("Cerrar la ventana deja DevHub en segundo plano")
        self.chk_close_to_tray.toggled.connect(self._on_close_to_tray_toggled)
        layout.addWidget(self.chk_close_to_tray)

        self.chk_autostart = QCheckBox("Iniciar con el sistema")
        self.chk_autostart.setToolTip("Arrancar DevHub al iniciar sesión")
        self.chk_autostart.toggled.connect(self._on_autostart_toggled)
        layout.addWidget(self.chk_autostart)

        self.chk_notifications = QCheckBox("Mostrar notificaciones")
        self.chk_notifications.setToolTip("Avisos de la aplicación (bandeja/sistema)")
        self.chk_notifications.toggled.connect(self._on_notifications_toggled)
        layout.addWidget(self.chk_notifications)

        notif_row = QHBoxLayout()
        notif_row.setSpacing(8)
        notif_row.addWidget(QLabel("Duración del aviso:"))
        self.spin_notif_expire = QSpinBox()
        self.spin_notif_expire.setMinimum(1)
        self.spin_notif_expire.setMaximum(60)
        self.spin_notif_expire.setSuffix(" s")
        self.spin_notif_expire.setToolTip("De 1 a 60 segundos")
        self.spin_notif_expire.setAccessibleName(
            "Duración de las notificaciones en segundos"
        )
        self.spin_notif_expire.valueChanged.connect(
            self._on_notif_expire_changed
        )
        notif_row.addWidget(self.spin_notif_expire)
        notif_row.addStretch(1)
        notif_wrap = QWidget()
        notif_wrap.setLayout(notif_row)
        layout.addWidget(notif_wrap)

        self.chk_headset_low = QCheckBox("Avisar batería baja de auriculares")
        self.chk_headset_low.setToolTip(
            "Aviso del Panel (Arctis Nova 5) al bajar del 20%, "
            "solo con los auriculares conectados"
        )
        self.chk_headset_low.toggled.connect(self._on_headset_low_toggled)
        layout.addWidget(self.chk_headset_low)

        # Fase 2: ayuda de atajos (solo lectura, sin estado).
        self.btn_shortcuts = QPushButton("⌨ Ver atajos de teclado (F1)")
        self.btn_shortcuts.setToolTip("Muestra la lista de atajos de teclado (F1)")
        self.btn_shortcuts.setAccessibleName("Ver atajos de teclado")
        self.btn_shortcuts.clicked.connect(self._show_shortcuts_help)
        layout.addWidget(self.btn_shortcuts)

        # Todo lo de actualizaciones (versión, última comprobación,
        # chequeo manual y opciones automáticas) vive únicamente en la
        # pestaña Actualizaciones.

        # Opciones avanzadas: intervalos y límites internos.
        advanced = QGroupBox("Avanzado")
        adv_layout = QVBoxLayout(advanced)
        adv_layout.setSpacing(8)
        adv_layout.addWidget(
            self._make_info_label(
                "Ajustes internos de Actividad (sondeo e historial de "
                "tareas). Se aplican al reiniciar. El intervalo del "
                "monitor del Dashboard vive en Panel."
            )
        )
        adv_form = QFormLayout()
        adv_form.setSpacing(8)

        self.spin_task_poll = QSpinBox()
        self.spin_task_poll.setMinimum(250)
        self.spin_task_poll.setMaximum(10000)
        self.spin_task_poll.setSingleStep(250)
        self.spin_task_poll.setSuffix(" ms")
        self.spin_task_poll.setToolTip(
            "Intervalo de sondeo de tareas (250-10000 ms). Requiere reinicio"
        )
        self.spin_task_poll.valueChanged.connect(self._on_advanced_changed)
        adv_form.addRow("Sondeo de tareas:", self.spin_task_poll)

        self.spin_task_history_limit = QSpinBox()
        self.spin_task_history_limit.setMinimum(50)
        self.spin_task_history_limit.setMaximum(5000)
        self.spin_task_history_limit.setSingleStep(50)
        self.spin_task_history_limit.setToolTip(
            "Máximo de tareas conservadas en el historial (50-5000)"
        )
        self.spin_task_history_limit.valueChanged.connect(
            self._on_advanced_changed
        )
        adv_form.addRow("Límite de tareas:", self.spin_task_history_limit)

        adv_layout.addLayout(adv_form)
        layout.addWidget(advanced)

        # Restablecer valores por defecto (con confirmación previa).
        reset_group = QGroupBox("Restablecer")
        reset_layout = QVBoxLayout(reset_group)
        reset_layout.setSpacing(8)
        reset_layout.addWidget(
            self._make_info_label(
                "Vuelve todas las preferencias a sus valores por "
                "defecto. No borra la bóveda, el historial ni ningún "
                "archivo."
            )
        )
        self.btn_reset_defaults = QPushButton(
            "Restablecer valores por defecto…"
        )
        self.btn_reset_defaults.setToolTip(
            "Restaura los valores de fábrica de todos los ajustes "
            "(pide confirmación antes)"
        )
        self.btn_reset_defaults.setAccessibleName(
            "Restablecer valores por defecto"
        )
        self.btn_reset_defaults.clicked.connect(self._on_reset_defaults)
        reset_layout.addWidget(self.btn_reset_defaults)
        layout.addWidget(reset_group)

        self.general_status = self._make_status_label()
        layout.addWidget(self.general_status)
        layout.addStretch(1)

    # ------------------------------------------------------------------
    # Tab Apariencia (Fase 4: solo oscuro / alto contraste + densidad)
    # ------------------------------------------------------------------
    def _build_appearance_tab(self) -> None:
        self._appearance_tab = QWidget()
        layout = QVBoxLayout(self._appearance_tab)
        layout.setSpacing(10)

        info = QLabel(
            "Tema oscuro y densidad de la interfaz. "
            "Se aplica al momento y se guarda en la configuración."
        )
        info.setWordWrap(True)
        info.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
        layout.addWidget(info)

        form = QFormLayout()
        form.setSpacing(8)

        self.theme_combo = QComboBox()
        self.theme_combo.setAccessibleName("Tema visual")
        for label, value in self._THEME_LABELS:
            self.theme_combo.addItem(label, value)
        self.theme_combo.setToolTip("Oscuro u oscuro de alto contraste")
        self.theme_combo.currentIndexChanged.connect(self._on_appearance_changed)
        form.addRow("Tema:", self.theme_combo)

        self.density_combo = QComboBox()
        self.density_combo.setAccessibleName("Densidad de interfaz")
        for label, value in self._DENSITY_LABELS:
            self.density_combo.addItem(label, value)
        self.density_combo.setToolTip("Cómoda o compacta")
        self.density_combo.currentIndexChanged.connect(self._on_appearance_changed)
        form.addRow("Densidad:", self.density_combo)

        layout.addLayout(form)

        self.appearance_status = QLabel("")
        self.appearance_status.setWordWrap(True)
        self.appearance_status.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
        layout.addWidget(self.appearance_status)
        layout.addStretch(1)

    # ------------------------------------------------------------------
    # Tab Bóveda (autobloqueo + copias automáticas)
    # ------------------------------------------------------------------
    def _build_vault_tab(self) -> None:
        self._vault_tab = QWidget()
        layout = self._scrollable_content(self._vault_tab)
        layout.setSpacing(10)

        layout.addWidget(
            self._make_info_label(
                "Seguridad y copias de la bóveda. La clave TMDB se "
                "gestiona en Biblioteca → Clave TMDB."
            )
        )

        # Fase 1 (F3): bloqueo automático por inactividad (off por defecto).
        self.chk_autolock = QCheckBox("Bloquear la bóveda automáticamente")
        self.chk_autolock.setToolTip(
            "Bloquea la bóveda tras un periodo sin actividad en ella"
        )
        self.chk_autolock.toggled.connect(self._on_autolock_toggled)
        layout.addWidget(self.chk_autolock)

        autolock_row = QHBoxLayout()
        autolock_row.setSpacing(8)
        self.autolock_label = QLabel("Inactividad para bloquear:")
        autolock_row.addWidget(self.autolock_label)
        self.spin_autolock = QSpinBox()
        self.spin_autolock.setMinimum(1)
        self.spin_autolock.setMaximum(120)
        self.spin_autolock.setSingleStep(1)
        self.spin_autolock.setSuffix(" min")
        self.spin_autolock.setToolTip("De 1 a 120 minutos sin actividad")
        self.spin_autolock.valueChanged.connect(self._on_autolock_minutes_changed)
        autolock_row.addWidget(self.spin_autolock)
        autolock_row.addStretch(1)
        autolock_wrap = QWidget()
        autolock_wrap.setLayout(autolock_row)
        layout.addWidget(autolock_wrap)

        backups = QGroupBox("Copias automáticas de la bóveda")
        backup_layout = QVBoxLayout(backups)
        backup_layout.setSpacing(8)
        backup_layout.addWidget(
            self._make_info_label(
                "Se crean copias locales al modificar la bóveda. Se conservan "
                "las últimas copias indicadas (1-20) en la carpeta de datos."
            )
        )
        self.chk_backup = QCheckBox("Activar copias automáticas")
        self.chk_backup.setToolTip(
            "Crea una copia de seguridad tras guardar cambios en la bóveda"
        )
        self.chk_backup.toggled.connect(self._on_backup_enabled_toggled)
        backup_layout.addWidget(self.chk_backup)

        backup_row = QHBoxLayout()
        backup_row.setSpacing(8)
        backup_row.addWidget(QLabel("Copias a conservar:"))
        self.spin_backup_count = QSpinBox()
        self.spin_backup_count.setMinimum(1)
        self.spin_backup_count.setMaximum(20)
        self.spin_backup_count.setSingleStep(1)
        self.spin_backup_count.setToolTip("De 1 a 20 copias")
        self.spin_backup_count.valueChanged.connect(
            self._on_backup_count_changed
        )
        backup_row.addWidget(self.spin_backup_count)
        backup_row.addStretch(1)
        backup_wrap = QWidget()
        backup_wrap.setLayout(backup_row)
        backup_layout.addWidget(backup_wrap)

        self.btn_verify_backups = QPushButton("Verificar copias")
        self.btn_verify_backups.setToolTip(
            "Comprueba la integridad de las copias de la bóveda"
        )
        self.btn_verify_backups.clicked.connect(self._verify_backups)
        backup_layout.addWidget(self.btn_verify_backups)

        self.vault_status = self._make_status_label()
        backup_layout.addWidget(self.vault_status)
        layout.addWidget(backups)
        layout.addStretch(1)

    # ------------------------------------------------------------------
    # Tab Panel (Meteorología + Monitor + Red: widgets del Dashboard)
    # ------------------------------------------------------------------
    def _build_panel_tab(self) -> None:
        self._panel_tab = QWidget()
        layout = self._scrollable_content(self._panel_tab)
        layout.setSpacing(12)
        layout.addWidget(self._build_weather_tab())
        layout.addWidget(self._build_monitor_tab())
        layout.addWidget(self._build_network_tab())
        layout.addStretch(1)

    # ------------------------------------------------------------------
    # Sección Monitor del sistema (intervalo del Dashboard, en caliente)
    # ------------------------------------------------------------------
    def _build_monitor_tab(self) -> QWidget:
        box = QGroupBox("Monitor del sistema")
        layout = QVBoxLayout(box)
        layout.setSpacing(10)

        layout.addWidget(
            self._make_info_label(
                "Frecuencia con la que el Dashboard refresca CPU, "
                "memoria y procesos. Se aplica en caliente."
            )
        )

        form = QFormLayout()
        form.setSpacing(8)
        self.spin_monitor_interval = QSpinBox()
        self.spin_monitor_interval.setMinimum(250)
        self.spin_monitor_interval.setMaximum(10000)
        self.spin_monitor_interval.setSingleStep(250)
        self.spin_monitor_interval.setSuffix(" ms")
        self.spin_monitor_interval.setToolTip(
            "Intervalo de actualización del monitor (250-10000 ms)"
        )
        self.spin_monitor_interval.setAccessibleName(
            "Intervalo de actualización del monitor"
        )
        self.spin_monitor_interval.valueChanged.connect(
            self._on_monitor_interval_changed
        )
        form.addRow("Intervalo:", self.spin_monitor_interval)
        layout.addLayout(form)

        self.monitor_status = self._make_status_label()
        layout.addWidget(self.monitor_status)
        return box

    # ------------------------------------------------------------------
    # Sección Meteorología (Open-Meteo, sin API key ni bóveda)
    # ------------------------------------------------------------------
    def _build_weather_tab(self) -> QWidget:
        box = QGroupBox("Meteorología")
        layout = QVBoxLayout(box)
        layout.setSpacing(10)

        layout.addWidget(
            self._make_info_label(
                "Tarjeta meteorológica del Dashboard con datos de Open-Meteo "
                "(sin API key). Solo se envían latitud y longitud al consultar "
                "el pronóstico. Sin geolocalización automática."
            )
        )

        self.chk_weather = QCheckBox("Mostrar tarjeta meteorológica en el Dashboard")
        self.chk_weather.setToolTip("Si está inactiva no se consulta nada")
        self.chk_weather.setAccessibleName("Mostrar tarjeta meteorológica")
        self.chk_weather.toggled.connect(self._on_weather_enabled_toggled)
        layout.addWidget(self.chk_weather)

        search_row = QHBoxLayout()
        search_row.setSpacing(8)
        self.weather_search_edit = QLineEdit()
        self.weather_search_edit.setPlaceholderText("Localidad (p. ej. Sevilla)")
        self.weather_search_edit.setAccessibleName("Buscar localidad")
        self.weather_search_edit.returnPressed.connect(self._on_weather_search)
        search_row.addWidget(self.weather_search_edit, 1)
        self.btn_weather_search = QPushButton("Buscar")
        self.btn_weather_search.setToolTip("Busca la localidad en Open-Meteo")
        self.btn_weather_search.clicked.connect(self._on_weather_search)
        search_row.addWidget(self.btn_weather_search)
        search_wrap = QWidget()
        search_wrap.setLayout(search_row)
        layout.addWidget(search_wrap)

        self.weather_results = QListWidget()
        self.weather_results.setAccessibleName("Localidades encontradas")
        self.weather_results.itemDoubleClicked.connect(self._on_weather_pick)
        self.weather_results.setMinimumHeight(90)
        self.weather_results.setMaximumHeight(150)
        layout.addWidget(self.weather_results)

        pick_row = QHBoxLayout()
        pick_row.setSpacing(8)
        self.btn_weather_pick = QPushButton("Usar esta localidad")
        self.btn_weather_pick.setToolTip("Guarda la localidad seleccionada")
        self.btn_weather_pick.clicked.connect(self._on_weather_pick)
        pick_row.addWidget(self.btn_weather_pick)
        pick_row.addStretch(1)
        pick_wrap = QWidget()
        pick_wrap.setLayout(pick_row)
        layout.addWidget(pick_wrap)

        self.weather_selected_label = QLabel("Sin localidad seleccionada")
        self.weather_selected_label.setObjectName("muted")
        self.weather_selected_label.setWordWrap(True)
        layout.addWidget(self.weather_selected_label)

        self.chk_weather_update_open = QCheckBox("Actualizar al abrir el Dashboard")
        self.chk_weather_update_open.setToolTip(
            "Si está inactivo, entrar al Dashboard no consulta nada"
        )
        self.chk_weather_update_open.setAccessibleName(
            "Actualizar al abrir el Dashboard"
        )
        self.chk_weather_update_open.toggled.connect(
            self._on_weather_update_open_toggled
        )
        layout.addWidget(self.chk_weather_update_open)

        self.chk_weather_show_precip = QCheckBox("Mostrar probabilidad de lluvia")
        self.chk_weather_show_precip.setToolTip("Solo cambia la presentación")
        self.chk_weather_show_precip.setAccessibleName("Mostrar probabilidad de lluvia")
        self.chk_weather_show_precip.toggled.connect(
            self._on_weather_show_precip_toggled
        )
        layout.addWidget(self.chk_weather_show_precip)

        self.chk_weather_show_humidity = QCheckBox("Mostrar humedad")
        self.chk_weather_show_humidity.setToolTip("Solo cambia la presentación")
        self.chk_weather_show_humidity.setAccessibleName("Mostrar humedad")
        self.chk_weather_show_humidity.toggled.connect(
            self._on_weather_show_humidity_toggled
        )
        layout.addWidget(self.chk_weather_show_humidity)

        self.chk_weather_show_wind = QCheckBox("Mostrar viento")
        self.chk_weather_show_wind.setToolTip("Solo cambia la presentación")
        self.chk_weather_show_wind.setAccessibleName("Mostrar viento")
        self.chk_weather_show_wind.toggled.connect(
            self._on_weather_show_wind_toggled
        )
        layout.addWidget(self.chk_weather_show_wind)

        interval_row = QHBoxLayout()
        interval_row.setSpacing(8)
        interval_row.addWidget(QLabel("Actualizar cada:"))
        self.spin_weather_minutes = QSpinBox()
        self.spin_weather_minutes.setMinimum(10)
        self.spin_weather_minutes.setMaximum(180)
        self.spin_weather_minutes.setSingleStep(5)
        self.spin_weather_minutes.setSuffix(" min")
        self.spin_weather_minutes.setToolTip(
            "De 10 a 180 minutos (también es el TTL de la caché)"
        )
        self.spin_weather_minutes.setAccessibleName("Intervalo de actualización")
        self.spin_weather_minutes.valueChanged.connect(
            self._on_weather_minutes_changed
        )
        interval_row.addWidget(self.spin_weather_minutes)
        interval_row.addStretch(1)
        interval_wrap = QWidget()
        interval_wrap.setLayout(interval_row)
        layout.addWidget(interval_wrap)

        self.weather_status = self._make_status_label()
        layout.addWidget(self.weather_status)

        self._weather_results_data: list[dict] = []
        self._weather_search_thread: _PlaceSearchThread | None = None
        self._storage_thread: _StorageInfoThread | None = None
        return box

    # ------------------------------------------------------------------
    # Sección Red (Fase C: velocidades locales + latencia TCP opt-in)
    # ------------------------------------------------------------------
    def _build_network_tab(self) -> QWidget:
        box = QGroupBox("Red y latencia")
        layout = QVBoxLayout(box)
        layout.setSpacing(10)

        layout.addWidget(
            self._make_info_label(
                "Las velocidades de subida/bajada se calculan en este equipo "
                "y siempre están visibles en el Dashboard."
            )
        )

        self.chk_ping = QCheckBox("Medir latencia en el Dashboard")
        self.chk_ping.setToolTip("Opt-in: desactivado no abre ninguna conexión")
        self.chk_ping.setAccessibleName("Medir latencia en el Dashboard")
        self.chk_ping.toggled.connect(self._on_ping_enabled_toggled)
        layout.addWidget(self.chk_ping)

        layout.addWidget(
            self._make_info_label(
                "Cuando está activada, DevHub abre una conexión TCP vacía "
                "(sin enviar datos) al host y puerto indicados, cada ~5 s, "
                "solo para medir el tiempo de respuesta. Desactivada por "
                "defecto: cero conexiones."
            )
        )

        form = QFormLayout()
        form.setSpacing(8)
        self.ping_host_edit = QLineEdit()
        self.ping_host_edit.setPlaceholderText("p. ej. 192.168.1.1")
        self.ping_host_edit.setAccessibleName("Host para medir latencia")
        self.ping_host_edit.editingFinished.connect(self._on_ping_target_changed)
        host_wrap = QWidget()
        host_row = QHBoxLayout(host_wrap)
        host_row.setContentsMargins(0, 0, 0, 0)
        host_row.addWidget(self.ping_host_edit, 1)
        form.addRow("Host:", host_wrap)

        self.spin_ping_port = QSpinBox()
        self.spin_ping_port.setMinimum(1)
        self.spin_ping_port.setMaximum(65535)
        self.spin_ping_port.setValue(443)
        self.spin_ping_port.setAccessibleName("Puerto para medir latencia")
        self.spin_ping_port.valueChanged.connect(self._on_ping_target_changed)
        port_wrap = QWidget()
        port_row = QHBoxLayout(port_wrap)
        port_row.setContentsMargins(0, 0, 0, 0)
        port_row.addWidget(self.spin_ping_port)
        port_row.addStretch(1)
        form.addRow("Puerto:", port_wrap)
        layout.addLayout(form)

        self.network_status = self._make_status_label()
        layout.addWidget(self.network_status)
        return box

    # ------------------------------------------------------------------
    # Tab Mantenimiento (Fase 4: informar + limpiar solo regenerable)
    # ------------------------------------------------------------------
    def _build_maintenance_tab(self) -> None:
        self._maintenance_tab = QWidget()
        layout = QVBoxLayout(self._maintenance_tab)
        layout.setSpacing(10)

        info = QLabel(
            "Uso de almacenamiento y herramientas seguras. "
            "Las limpiezas solo tocan cachés regenerables o pósters "
            "huérfanos, siempre con listado previo y confirmación. "
            "La bóveda, el historial y las tareas nunca se borran aquí. "
            "Los archivos «.corrupt-*» se conservan como recuperación."
        )
        info.setWordWrap(True)
        info.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
        layout.addWidget(info)

        self.storage_table = QTableWidget()
        self.storage_table.setColumnCount(2)
        self.storage_table.setHorizontalHeaderLabels(["Elemento", "Tamaño"])
        self.storage_table.verticalHeader().setVisible(False)
        self.storage_table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )
        self.storage_table.setSelectionMode(
            QAbstractItemView.SelectionMode.NoSelection
        )
        self.storage_table.setShowGrid(False)
        self.storage_table.setAlternatingRowColors(True)
        header = self.storage_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self.storage_table.setColumnWidth(1, 110)
        self.storage_table.setAccessibleName("Uso de almacenamiento")
        layout.addWidget(self.storage_table, 1)

        self.storage_total_label = QLabel("Total: —")
        self.storage_total_label.setObjectName("muted")
        self.storage_total_label.setWordWrap(True)
        layout.addWidget(self.storage_total_label)

        self.corrupt_label = QLabel("")
        self.corrupt_label.setObjectName("muted")
        self.corrupt_label.setWordWrap(True)
        layout.addWidget(self.corrupt_label)

        self.maintenance_status = QLabel("")
        self.maintenance_status.setWordWrap(True)
        self.maintenance_status.setStyleSheet(
            f"color: {TEXT_MUTED}; font-size: 12px;"
        )
        layout.addWidget(self.maintenance_status)

        buttons_row = QHBoxLayout()
        buttons_row.setSpacing(8)
        self.btn_storage_refresh = QPushButton("Actualizar")
        self.btn_storage_refresh.setToolTip("Vuelve a medir el almacenamiento")
        self.btn_storage_refresh.clicked.connect(self._refresh_storage)
        buttons_row.addWidget(self.btn_storage_refresh)
        self.btn_open_folder = QPushButton("Abrir carpeta")
        self.btn_open_folder.setToolTip("Abre la carpeta de datos en el explorador")
        self.btn_open_folder.clicked.connect(self._open_data_folder)
        buttons_row.addWidget(self.btn_open_folder)
        buttons_row.addStretch(1)
        layout.addLayout(buttons_row)

        clean_row = QHBoxLayout()
        clean_row.setSpacing(8)
        self.btn_clean_cache = QPushButton("Limpiar caché TMDB…")
        self.btn_clean_cache.setToolTip(
            "Borra la caché de metadatos TMDB (se regenera al descargar portadas)"
        )
        self.btn_clean_cache.clicked.connect(self._clean_cache)
        clean_row.addWidget(self.btn_clean_cache)
        self.btn_clean_orphans = QPushButton("Limpiar pósters huérfanos…")
        self.btn_clean_orphans.setToolTip(
            "Borra pósters sin referencia (listado previo + confirmación)"
        )
        self.btn_clean_orphans.clicked.connect(self._clean_orphans)
        clean_row.addWidget(self.btn_clean_orphans)
        clean_row.addStretch(1)
        layout.addLayout(clean_row)

    # ------------------------------------------------------------------
    # Tab Actualizaciones
    # ------------------------------------------------------------------
    def _build_updates_tab(self) -> None:
        self._updates_tab = QWidget()
        layout = self._scrollable_content(self._updates_tab)
        layout.setSpacing(10)

        layout.addWidget(
            self._make_info_label(
                "Comprobación de actualizaciones (solo informativa: nunca "
                "descarga ni instala nada por su cuenta)."
            )
        )

        # Versión actual y última comprobación: única ubicación de estos
        # datos (fuente: core.version y update_check.last_check_iso).
        try:
            from core.version import __version__ as _app_version
        except Exception:
            _app_version = "—"
        self.lbl_app_version = QLabel(f"Versión actual: {_app_version}")
        self.lbl_app_version.setAccessibleName("Versión actual de DevHub")
        layout.addWidget(self.lbl_app_version)
        self.lbl_last_update_check = self._make_info_label(
            "Última comprobación: —"
        )
        self.lbl_last_update_check.setAccessibleName(
            "Fecha de la última comprobación de actualizaciones"
        )
        layout.addWidget(self.lbl_last_update_check)

        self.chk_auto_update_check = QCheckBox(
            "Comprobar actualizaciones automáticamente"
        )
        self.chk_auto_update_check.setToolTip(
            "Consulta al arrancar si hay una versión nueva según el intervalo"
        )
        self.chk_auto_update_check.toggled.connect(
            self._on_auto_update_check_toggled
        )
        layout.addWidget(self.chk_auto_update_check)

        interval_row = QHBoxLayout()
        interval_row.setSpacing(8)
        interval_row.addWidget(QLabel("Comprobar cada:"))
        self.spin_update_interval = QSpinBox()
        self.spin_update_interval.setMinimum(1)
        self.spin_update_interval.setMaximum(168)
        self.spin_update_interval.setSuffix(" h")
        self.spin_update_interval.setToolTip(
            "De 1 a 168 horas (24 h por defecto)"
        )
        self.spin_update_interval.valueChanged.connect(
            self._on_update_interval_changed
        )
        interval_row.addWidget(self.spin_update_interval)
        interval_row.addStretch(1)
        interval_wrap = QWidget()
        interval_wrap.setLayout(interval_row)
        layout.addWidget(interval_wrap)

        actions_row = QHBoxLayout()
        actions_row.setSpacing(8)
        self.btn_check_updates_now = QPushButton("Comprobar ahora")
        self.btn_check_updates_now.setToolTip(
            "Lanza una comprobación manual de actualizaciones"
        )
        self.btn_check_updates_now.clicked.connect(self._on_check_updates_now)
        actions_row.addWidget(self.btn_check_updates_now)
        self.btn_clear_skipped_update = QPushButton(
            "Olvidar versión omitida"
        )
        self.btn_clear_skipped_update.setToolTip(
            "Vuelve a avisar de la versión que marcaste como omitida"
        )
        self.btn_clear_skipped_update.clicked.connect(
            self._on_clear_skipped_update
        )
        actions_row.addWidget(self.btn_clear_skipped_update)
        actions_row.addStretch(1)
        actions_wrap = QWidget()
        actions_wrap.setLayout(actions_row)
        layout.addWidget(actions_wrap)

        self.updates_status = self._make_status_label()
        layout.addWidget(self.updates_status)

        self.update_skipped_label = self._make_info_label("")
        layout.addWidget(self.update_skipped_label)
        layout.addStretch(1)

    def show_maintenance(self) -> None:
        """Selecciona la pestaña de Mantenimiento (best-effort)."""
        try:
            self.tabs.setCurrentWidget(self._maintenance_tab)
            self._refresh_storage()
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Carga / refresco
    # ------------------------------------------------------------------
    def refresh(self, config: dict[str, Any] | None = None) -> None:
        """Recarga los controles desde ``config`` (o la vigente de Ocio)."""
        cfg = config
        if not isinstance(cfg, dict) and self._ocio is not None:
            try:
                cfg = self._ocio.config
            except Exception:
                cfg = None
        if not isinstance(cfg, dict):
            cfg = self._config
        if isinstance(cfg, dict):
            self._config = cfg
            self._refresh_from_config(cfg)

    def _refresh_from_config(self, cfg: dict[str, Any]) -> None:
        media = cfg.get("media")
        if not isinstance(media, dict):
            media = {}
        self._block_signals(True)
        try:
            self.movies_edit.setText(str(media.get("movies_folder") or ""))
            self.series_edit.setText(str(media.get("series_folder") or ""))
            try:
                self.music_edit.setText(str(media.get("music_folder") or ""))
            except Exception:
                pass
            try:
                self._sync_downloads_list(media.get("download_folders", []))
            except Exception:
                pass
            self.chk_scan_startup.setChecked(bool(media.get("scan_on_startup", True)))
            self.chk_download_posters.setChecked(
                bool(media.get("download_posters", True))
            )
            try:
                from core.config import sanitize_audio_output

                audio_pref = sanitize_audio_output(media.get("audio_output"))
            except Exception:
                audio_pref = "default"
            self._populate_audio_outputs(audio_pref)
            try:
                from core.config import sanitize_autoplay_next

                autoplay = sanitize_autoplay_next(media.get("autoplay_next"))
            except Exception:
                autoplay = True
            self.chk_autoplay_next.setChecked(bool(autoplay))
            try:
                self.spin_history.setValue(int(media.get("history_limit", 200)))
            except (TypeError, ValueError):
                self.spin_history.setValue(200)
            # Fase 1 (F3): saneado seguro, desactivado por defecto.
            try:
                from core.config import sanitize_vault_autolock_settings

                auto_enabled, auto_minutes = sanitize_vault_autolock_settings(
                    cfg.get("vault_autolock")
                )
            except Exception:
                auto_enabled, auto_minutes = False, 10
            self.chk_autolock.setChecked(bool(auto_enabled))
            try:
                self.spin_autolock.setValue(int(auto_minutes))
            except (TypeError, ValueError):
                self.spin_autolock.setValue(10)
            self.spin_autolock.setEnabled(bool(auto_enabled))
            # Copias automáticas de la bóveda.
            try:
                from core.config import sanitize_vault_backup_settings

                backup_enabled, backup_count = sanitize_vault_backup_settings(
                    cfg.get("vault_backup")
                )
            except Exception:
                backup_enabled, backup_count = True, 5
            self.chk_backup.setChecked(bool(backup_enabled))
            try:
                self.spin_backup_count.setValue(int(backup_count))
            except (TypeError, ValueError):
                self.spin_backup_count.setValue(5)
            self.spin_backup_count.setEnabled(bool(backup_enabled))
            self.chk_close_to_tray.setChecked(bool(cfg.get("close_to_tray", True)))
            # Fase 4: apariencia saneada (tema oscuro / densidad).
            try:
                from core.config import sanitize_ui_settings

                theme, density = sanitize_ui_settings(cfg.get("ui"))
            except Exception:
                theme, density = "dark", "comfortable"
            self._select_combo_value(self.theme_combo, theme)
            self._select_combo_value(self.density_combo, density)
            notif = cfg.get("notifications")
            enabled = True
            if isinstance(notif, dict):
                enabled = bool(notif.get("enabled", True))
            self.chk_notifications.setChecked(enabled)
            try:
                from core.config import sanitize_headset_low_setting

                self.chk_headset_low.setChecked(sanitize_headset_low_setting(notif))
            except Exception:
                self.chk_headset_low.setChecked(True)
            self.chk_headset_low.setEnabled(enabled)
            try:
                from core.config import sanitize_notifications_settings

                _notif_on, notif_expire_ms = sanitize_notifications_settings(notif)
            except Exception:
                notif_expire_ms = 8000
            try:
                self.spin_notif_expire.setValue(
                    max(1, min(60, int(round(notif_expire_ms / 1000.0))))
                )
            except (TypeError, ValueError):
                self.spin_notif_expire.setValue(8)
            self.spin_notif_expire.setEnabled(enabled)
            # Avanzado: intervalos y límites internos.
            try:
                from core.config import (
                    MONITOR_INTERVAL_MAX_MS,
                    MONITOR_INTERVAL_MIN_MS,
                    TASK_HISTORY_LIMIT_MAX,
                    TASK_HISTORY_LIMIT_MIN,
                    TASK_POLL_INTERVAL_MAX_MS,
                    TASK_POLL_INTERVAL_MIN_MS,
                )

                monitor_ms = int(cfg.get("monitor_interval_ms", 1500))
                poll_ms = int(cfg.get("task_poll_interval_ms", 1000))
                task_limit = int(cfg.get("task_history_limit", 500))
                monitor_ms = max(
                    MONITOR_INTERVAL_MIN_MS, min(MONITOR_INTERVAL_MAX_MS, monitor_ms)
                )
                poll_ms = max(
                    TASK_POLL_INTERVAL_MIN_MS,
                    min(TASK_POLL_INTERVAL_MAX_MS, poll_ms),
                )
                task_limit = max(
                    TASK_HISTORY_LIMIT_MIN,
                    min(TASK_HISTORY_LIMIT_MAX, task_limit),
                )
            except (TypeError, ValueError):
                monitor_ms, poll_ms, task_limit = 1500, 1000, 500
            except Exception:
                monitor_ms, poll_ms, task_limit = 1500, 1000, 500
            self.spin_monitor_interval.setValue(monitor_ms)
            self.spin_task_poll.setValue(poll_ms)
            self.spin_task_history_limit.setValue(task_limit)
            # Actualizaciones automáticas.
            try:
                from core.config import sanitize_update_check_settings

                auto_update, update_hours = sanitize_update_check_settings(
                    cfg.get("update_check")
                )
            except Exception:
                auto_update, update_hours = True, 24
            self.chk_auto_update_check.setChecked(bool(auto_update))
            try:
                self.spin_update_interval.setValue(int(update_hours))
            except (TypeError, ValueError):
                self.spin_update_interval.setValue(24)
            self.spin_update_interval.setEnabled(bool(auto_update))
            skipped = ""
            update_section = cfg.get("update_check")
            if isinstance(update_section, dict):
                skipped = str(update_section.get("skipped_version") or "")
            try:
                if skipped:
                    self.update_skipped_label.setText(
                        f"Versión omitida: {skipped}"
                    )
                else:
                    self.update_skipped_label.setText("Sin versión omitida.")
            except Exception:
                pass
            # Actualizaciones: última comprobación (de last_check_iso).
            try:
                _last_raw = ""
                if isinstance(update_section, dict):
                    _last_raw = str(
                        update_section.get("last_check_iso") or ""
                    ).strip()
                if _last_raw:
                    try:
                        from datetime import datetime as _dt

                        _when = _dt.fromisoformat(_last_raw).astimezone()
                        _last_text = _when.strftime("%Y-%m-%d %H:%M")
                    except Exception:
                        _last_text = _last_raw
                    self.lbl_last_update_check.setText(
                        f"Última comprobación: {_last_text}"
                    )
                else:
                    self.lbl_last_update_check.setText(
                        "Última comprobación: nunca "
                        "(se hará tras arrancar)"
                    )
            except Exception:
                pass
            try:
                from core import autostart as _autostart

                self.chk_autostart.setChecked(bool(_autostart.is_enabled()))
            except Exception:
                pass
            # Meteorología (Open-Meteo): saneado seguro, desactivada por defecto.
            try:
                from core.config import sanitize_weather_settings

                (
                    weather_enabled,
                    weather_place,
                    weather_lat,
                    weather_lon,
                    weather_minutes,
                    weather_update_on_open,
                    weather_show_precip,
                    weather_show_humidity,
                    weather_show_wind,
                ) = sanitize_weather_settings(cfg.get("weather"))
            except Exception:
                weather_enabled, weather_place = False, ""
                weather_lat, weather_lon, weather_minutes = None, None, 30
                (
                    weather_update_on_open,
                    weather_show_precip,
                    weather_show_humidity,
                    weather_show_wind,
                ) = (True, True, True, True)
            self.chk_weather.setChecked(bool(weather_enabled))
            self.chk_weather_update_open.setChecked(bool(weather_update_on_open))
            self.chk_weather_show_precip.setChecked(bool(weather_show_precip))
            self.chk_weather_show_humidity.setChecked(bool(weather_show_humidity))
            self.chk_weather_show_wind.setChecked(bool(weather_show_wind))
            try:
                self.spin_weather_minutes.setValue(int(weather_minutes))
            except (TypeError, ValueError):
                self.spin_weather_minutes.setValue(30)
            self._update_weather_selected_label(
                weather_place, weather_lat, weather_lon
            )
            self._set_weather_controls_enabled(bool(weather_enabled))
            # Red (Fase C): latencia opt-in, desactivada y sin host por defecto.
            try:
                from core.config import sanitize_network_settings

                ping_enabled, ping_host, ping_port = sanitize_network_settings(
                    cfg.get("network")
                )
            except Exception:
                ping_enabled, ping_host, ping_port = False, "", 443
            self.chk_ping.setChecked(bool(ping_enabled))
            self.ping_host_edit.setText(str(ping_host or ""))
            try:
                self.spin_ping_port.setValue(int(ping_port))
            except (TypeError, ValueError):
                self.spin_ping_port.setValue(443)
            self.ping_host_edit.setEnabled(bool(ping_enabled))
            self.spin_ping_port.setEnabled(bool(ping_enabled))
        finally:
            self._block_signals(False)

    def _block_signals(self, block: bool) -> None:
        for w in (
            getattr(self, "chk_scan_startup", None),
            getattr(self, "chk_download_posters", None),
            getattr(self, "chk_autoplay_next", None),
            getattr(self, "spin_history", None),
            getattr(self, "combo_audio_output", None),
            getattr(self, "chk_close_to_tray", None),
            getattr(self, "chk_autostart", None),
            getattr(self, "chk_notifications", None),
            getattr(self, "spin_notif_expire", None),
            getattr(self, "chk_headset_low", None),
            getattr(self, "spin_monitor_interval", None),
            getattr(self, "spin_task_poll", None),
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
            except Exception:
                pass

    def _emit_fresh(self, fresh: dict[str, Any]) -> None:
        self._config = fresh
        cb = getattr(self, "_on_config_fresh", None)
        if cb is not None:
            try:
                cb(fresh)
            except Exception:
                pass
        # Mantener Ocio al día aunque el callback falle
        if self._ocio is not None:
            try:
                self._ocio.config = fresh
            except Exception:
                pass

    # ------------------------------------------------------------------
    # Multimedia: carpetas y preferencias
    # ------------------------------------------------------------------
    def _browse_movies(self) -> None:
        start = self.movies_edit.text().strip() or str(Path.home())
        folder = QFileDialog.getExistingDirectory(
            self,
            "Seleccionar carpeta de películas",
            start,
            QFileDialog.Option.ShowDirsOnly | QFileDialog.Option.DontResolveSymlinks,
        )
        if not folder:
            return
        if self._save_media(movies_folder=folder):
            self.movies_edit.setText(folder)
            self._trigger_scan()

    def _browse_series(self) -> None:
        start = self.series_edit.text().strip() or str(Path.home())
        folder = QFileDialog.getExistingDirectory(
            self,
            "Seleccionar carpeta de series",
            start,
            QFileDialog.Option.ShowDirsOnly | QFileDialog.Option.DontResolveSymlinks,
        )
        if not folder:
            return
        if self._save_media(series_folder=folder):
            self.series_edit.setText(folder)
            self._trigger_scan()

    def _browse_music(self) -> None:
        start = self.music_edit.text().strip() or str(Path.home())
        folder = QFileDialog.getExistingDirectory(
            self,
            "Seleccionar carpeta de música",
            start,
            QFileDialog.Option.ShowDirsOnly | QFileDialog.Option.DontResolveSymlinks,
        )
        if not folder:
            return
        if self._save_media(music_folder=folder):
            self.music_edit.setText(folder)
            self._trigger_scan()

    def _clear_media_folder(
        self, edit_attr: str, key: str, label: str
    ) -> None:
        """Quita la carpeta de películas/series/música configurada."""
        edit = getattr(self, edit_attr, None)
        if edit is not None and not str(edit.text() or "").strip():
            try:
                self.media_status.setText(
                    f"Sin carpeta de {label} configurada."
                )
            except Exception:
                pass
            return
        if self._save_media(**{key: ""}):
            if edit is not None:
                edit.setText("")
            self._trigger_scan()
        else:
            self.refresh()

    def _clear_movies(self) -> None:
        self._clear_media_folder("movies_edit", "movies_folder", "películas")

    def _clear_series(self) -> None:
        self._clear_media_folder("series_edit", "series_folder", "series")

    def _clear_music(self) -> None:
        self._clear_media_folder("music_edit", "music_folder", "música")

    def _current_downloads(self) -> list[str]:
        try:
            widget = getattr(self, "downloads_list", None)
            if widget is None:
                return []
            return [str(widget.item(i).text()) for i in range(widget.count())]
        except Exception:
            return []

    def _sync_downloads_list(self, folders: Any) -> None:
        try:
            from core.config import sanitize_download_folders

            clean = sanitize_download_folders(folders)
        except Exception:
            clean = []
        widget = getattr(self, "downloads_list", None)
        if widget is None:
            return
        try:
            widget.blockSignals(True)
            widget.clear()
            widget.addItems(clean)
        except Exception:
            pass
        finally:
            try:
                widget.blockSignals(False)
            except Exception:
                pass

    def _browse_downloads(self) -> None:
        current = self._current_downloads()
        start = current[-1] if current else str(Path.home())
        folder = QFileDialog.getExistingDirectory(
            self,
            "Añadir carpeta de descargas",
            start,
            QFileDialog.Option.ShowDirsOnly | QFileDialog.Option.DontResolveSymlinks,
        )
        if not folder:
            return
        if folder in current:
            return
        updated = current + [folder]
        if self._save_media(download_folders=updated):
            self._sync_downloads_list(updated)
            self._trigger_scan()

    def _remove_downloads_selected(self) -> None:
        widget = getattr(self, "downloads_list", None)
        if widget is None:
            return
        try:
            row = widget.currentRow()
        except Exception:
            return
        if row < 0:
            return
        current = self._current_downloads()
        try:
            del current[row]
        except IndexError:
            return
        if self._save_media(download_folders=current):
            self._sync_downloads_list(current)
            self._trigger_scan()
        else:
            self.refresh()

    def _clear_downloads(self) -> None:
        if not self._current_downloads():
            return
        if self._save_media(download_folders=[]):
            self._sync_downloads_list([])
            self._trigger_scan()
        else:
            self.refresh()

    def _save_media(self, **kwargs: Any) -> bool:
        # Endurecimiento: no permitir carpetas dentro de config/datos
        # (evita escaneos de vault.enc/config.json y bucles).
        try:
            candidates: list[str] = []
            for key in ("movies_folder", "series_folder", "music_folder"):
                if key in kwargs and kwargs[key] not in (None, ""):
                    candidates.append(str(kwargs[key]))
            raw_downloads = kwargs.get("download_folders", None)
            if isinstance(raw_downloads, (list, tuple)):
                candidates.extend(str(c) for c in raw_downloads if c not in (None, ""))
            for cand_text in candidates:
                if True:
                    from pathlib import Path as _P

                    from core.config import get_config_dir, get_data_dir

                    cand = _P(cand_text).expanduser()
                    try:
                        resolved = cand.resolve()
                    except OSError:
                        QMessageBox.warning(
                            self, "Ajustes",
                            "La carpeta indicada no es válida.",
                        )
                        return False
                    if resolved.is_symlink():
                        QMessageBox.warning(
                            self, "Ajustes",
                            "La carpeta no puede ser un enlace simbólico.",
                        )
                        return False
                    for _root_fn in (get_config_dir, get_data_dir):
                        try:
                            _root = _P(str(_root_fn())).resolve()
                        except Exception:
                            continue
                        try:
                            resolved.relative_to(_root)
                            QMessageBox.warning(
                                self, "Ajustes",
                                "La carpeta no puede estar dentro de "
                                "la configuración o los datos de DevHub.",
                            )
                            return False
                        except ValueError:
                            pass
        except Exception:
            pass
        try:
            from core.config import update_media_preferences

            fresh, _res = update_media_preferences(**kwargs)
        except Exception:
            try:
                from core.config import load_config as _load

                persisted = _load()
                if isinstance(persisted, dict):
                    self._emit_fresh(persisted)
                    self._refresh_from_config(persisted)
            except Exception:
                pass
            QMessageBox.warning(
                self,
                "Ajustes",
                "No se pudo guardar la preferencia. "
                "Se mantiene el último valor guardado.",
            )
            return False
        self._emit_fresh(fresh)
        # Refrescar Ocio solo cuando el cambio afecta a la biblioteca
        # (evita lanzar escaneos al cambiar autoplay/audio/portadas).
        if self._ocio is not None:
            try:
                if "history_limit" in kwargs:
                    self._ocio._load_history()
                elif any(
                    key in kwargs
                    for key in (
                        "movies_folder",
                        "series_folder",
                        "music_folder",
                        "download_folders",
                        "scan_on_startup",
                    )
                ):
                    self._ocio._restore_folders()
            except Exception:
                pass
            # Salida de audio: aplicarla en caliente al reproductor.
            if "audio_output" in kwargs:
                try:
                    player = getattr(self._ocio, "_player_widget", None)
                    if player is not None:
                        player.set_audio_output(kwargs["audio_output"])
                except Exception:
                    pass
        return True

    def _on_scan_startup_toggled(self, checked: bool) -> None:
        if not self._save_media(scan_on_startup=bool(checked)):
            self.refresh()
            return
        # Feedback inmediato al activar: escanear ahora (el escaneo de
        # arranque propiamente dicho lo programa MainWindow al abrir).
        if checked and self._ocio is not None:
            try:
                self._ocio._start_scan()
            except Exception:
                pass

    def _on_download_posters_toggled(self, checked: bool) -> None:
        if not self._save_media(download_posters=bool(checked)):
            self.refresh()

    def _on_autoplay_next_toggled(self, checked: bool) -> None:
        if not self._save_media(autoplay_next=bool(checked)):
            self.refresh()

    def _on_history_limit_changed(self, value: int) -> None:
        # valueChanged dispara mucho; persistencia directa (barata, con lock).
        if not self._save_media(history_limit=int(value)):
            self.refresh()

    # ------------------------------------------------------------------
    # Salida de audio (Reproducción)
    # ------------------------------------------------------------------
    def _populate_audio_outputs(self, preferred: str | None = None) -> None:
        """Rellena el combo con «Sistema» + dispositivos disponibles."""
        combo = getattr(self, "combo_audio_output", None)
        if combo is None:
            return
        try:
            from core.config import sanitize_audio_output

            wanted = sanitize_audio_output(preferred)
        except Exception:
            wanted = str(preferred or "default")
        entries: list[tuple[str, str]] = [("Sistema (predeterminado)", "default")]
        seen = {"default"}
        try:
            from PySide6.QtMultimedia import QMediaDevices
            from ui.player_helpers import audio_device_id_str, audio_device_label

            for dev in QMediaDevices.audioOutputs() or []:
                try:
                    if dev.isNull():
                        continue
                except Exception:
                    continue
                dev_id = audio_device_id_str(dev)
                if not dev_id or dev_id in seen:
                    continue
                seen.add(dev_id)
                entries.append((audio_device_label(dev) or dev_id, dev_id))
        except Exception:
            pass
        if wanted not in seen:
            entries.append((f"{wanted} (no disponible)", wanted))
        try:
            combo.blockSignals(True)
            combo.clear()
            for label, value in entries:
                combo.addItem(label, value)
            self._select_combo_value(combo, wanted)
        except Exception:
            pass
        finally:
            try:
                combo.blockSignals(False)
            except Exception:
                pass

    def _refresh_audio_outputs(self) -> None:
        """Reenumera dispositivos conservando la elección actual."""
        current = "default"
        try:
            current = self._combo_value(
                getattr(self, "combo_audio_output", None), "default"
            )
        except Exception:
            pass
        self._populate_audio_outputs(current)
        try:
            self.playback_status.setText(
                "Dispositivos de audio actualizados."
            )
        except Exception:
            pass

    def _on_audio_output_changed(self, *_args: object) -> None:
        pref = self._combo_value(
            getattr(self, "combo_audio_output", None), "default"
        )
        if not self._save_media(audio_output=pref):
            self.refresh()
            return
        try:
            label = self.combo_audio_output.currentText() or pref
            self.playback_status.setText(f"Salida de audio: {label}.")
        except Exception:
            pass

    def _trigger_scan(self) -> None:
        if self._ocio is None:
            self.media_status.setText("Ocio no disponible en este momento.")
            return
        try:
            started = self._ocio._start_scan()
        except Exception:
            return
        # Fase 1 (F2): no dejar «Escaneando…» congelado si nada se inició
        # (otro escaneo en curso o sin carpetas configuradas).
        try:
            if started:
                self.media_status.setText("Escaneando bibliotecas…")
            elif getattr(self._ocio, "_is_scanning", False):
                self.media_status.setText(
                    "Ya hay un escaneo en curso. Espera a que termine."
                )
            else:
                self.media_status.setText(
                    "Sin carpetas configuradas. Elige primero "
                    "dónde están tus películas y series."
                )
        except Exception:
            pass

    def _on_scan_now(self) -> None:
        if self._ocio is None:
            self.media_status.setText("Ocio no disponible en este momento.")
            return
        try:
            started = self._ocio._start_scan()
        except Exception as exc:
            self.media_status.setText(f"No se pudo iniciar el escaneo: {exc}")
            return
        try:
            if started:
                self.media_status.setText("Escaneando bibliotecas…")
            elif getattr(self._ocio, "_is_scanning", False):
                self.media_status.setText(
                    "Ya hay un escaneo en curso. Espera a que termine."
                )
            else:
                self.media_status.setText(
                    "Sin carpetas configuradas. Elige primero "
                    "dónde están tus películas y series."
                )
        except Exception:
            pass

    def _on_posters_now(self) -> None:
        if self._ocio is None:
            self.media_status.setText("Ocio no disponible en este momento.")
            return
        # Cerrar este diálogo antes de abrir el selector de portadas para
        # evitar modales anidados; la descarga sigue en Ocio.
        try:
            self.accept()
        except Exception:
            pass
        try:
            self._ocio._download_missing_posters()
        except Exception:
            pass

    # ------------------------------------------------------------------
    # General
    # ------------------------------------------------------------------
    def _show_shortcuts_help(self) -> None:
        """Abre la ayuda de atajos (Fase 2, solo lectura)."""
        try:
            from ui.shortcuts_help_dialog import show_shortcuts_help

            show_shortcuts_help(self)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Apariencia (Fase 4)
    # ------------------------------------------------------------------
    @staticmethod
    def _select_combo_value(combo: QComboBox, value: str) -> None:
        try:
            row = combo.findData(value)
            if row >= 0:
                combo.setCurrentIndex(row)
        except Exception:
            pass

    @staticmethod
    def _combo_value(combo: QComboBox, fallback: str) -> str:
        try:
            data = combo.currentData()
            if isinstance(data, str) and data:
                return data
        except Exception:
            pass
        return fallback

    def _on_appearance_changed(self) -> None:
        theme = self._combo_value(
            getattr(self, "theme_combo", None), "dark"
        )
        density = self._combo_value(
            getattr(self, "density_combo", None), "comfortable"
        )
        try:
            from core.config import sanitize_ui_settings, update_config

            theme, density = sanitize_ui_settings(
                {"theme": theme, "density": density}
            )
            fresh, _res = update_config(
                lambda c: (c.setdefault("ui", {}).update(
                    {"theme": theme, "density": density}
                ) if isinstance(c.get("ui"), dict)
                    else c.__setitem__("ui", {"theme": theme,
                                              "density": density}))
            )
        except Exception:
            self.appearance_status.setText(
                "No se pudo guardar la apariencia. "
                "Se mantiene el último valor guardado."
            )
            self.refresh()
            return
        self._emit_fresh(fresh)
        self._apply_appearance_live(theme, density)
        self._block_signals(True)
        try:
            self._select_combo_value(self.theme_combo, theme)
            self._select_combo_value(self.density_combo, density)
        finally:
            self._block_signals(False)
        try:
            self.appearance_status.setText(
                f"Apariencia aplicada: {theme}, {density}."
            )
        except Exception:
            pass

    @staticmethod
    def _apply_appearance_live(theme: str, density: str) -> None:
        """Aplica el tema a la app en ejecución (best-effort)."""
        try:
            from ui.theme import apply_theme

            app = QApplication.instance()
            if app is not None:
                apply_theme(app, theme, density)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Meteorología (Open-Meteo, sin API key; nada en la bóveda)
    # ------------------------------------------------------------------
    def _save_weather(
        self,
        enabled: bool | None = None,
        place_name: str | None = None,
        latitude: float | None = None,
        longitude: float | None = None,
        minutes: int | None = None,
        update_on_open: bool | None = None,
        show_precip: bool | None = None,
        show_humidity: bool | None = None,
        show_wind: bool | None = None,
    ) -> bool:
        """Persiste la sección ``weather`` (update_config). Retorna éxito."""
        try:
            from core.config import (
                WEATHER_MAX_MINUTES,
                WEATHER_MIN_MINUTES,
                update_config,
            )
            from core.weather_client import validate_coords
        except Exception:
            return False

        def _mut(c: dict[str, Any]) -> None:
            section = c.get("weather")
            if not isinstance(section, dict):
                section = {}
                c["weather"] = section
            if enabled is not None:
                section["enabled"] = bool(enabled)
            for key, value in (
                ("update_on_open", update_on_open),
                ("show_precip", show_precip),
                ("show_humidity", show_humidity),
                ("show_wind", show_wind),
            ):
                if value is not None:
                    section[key] = bool(value)
            if place_name is not None or latitude is not None or longitude is not None:
                if latitude is None or longitude is None:
                    from core.config import ConfigWriteError as _CWE

                    raise _CWE("Localidad sin coordenadas.")
                lat, lon = validate_coords(latitude, longitude)
                section["latitude"] = lat
                section["longitude"] = lon
                if place_name is not None:
                    section["place_name"] = str(place_name)[:120]
            if minutes is not None:
                try:
                    value = int(minutes)
                except (TypeError, ValueError):
                    from core.config import ConfigWriteError as _CWE2

                    raise _CWE2("Intervalo no válido.")
                if not (WEATHER_MIN_MINUTES <= value <= WEATHER_MAX_MINUTES):
                    from core.config import ConfigWriteError as _CWE3

                    raise _CWE3("Intervalo fuera de rango (10-180).")
                section["refresh_minutes"] = value

        try:
            fresh, _res = update_config(_mut)
        except Exception:
            self.refresh()
            QMessageBox.warning(
                self,
                "Ajustes",
                "No se pudo guardar la preferencia meteorológica. "
                "Se mantiene el último valor guardado.",
            )
            return False
        self._emit_fresh(fresh)
        # La ventana principal aplica visibilidad/ubicación/TTL al recibir
        # el objeto fresco (sin red extra si la caché está al día).
        return True

    def _update_weather_selected_label(
        self, place: str, latitude: Any, longitude: Any
    ) -> None:
        try:
            label = getattr(self, "weather_selected_label", None)
            if label is None:
                return
            if latitude is None or longitude is None:
                label.setText("Sin localidad seleccionada")
                return
            coords = f"({float(latitude):.2f}, {float(longitude):.2f})"
            name = str(place or "").strip() or "Localidad seleccionada"
            label.setText(f"Seleccionada: {name} {coords}")
        except Exception:
            pass

    def _set_weather_controls_enabled(self, enabled: bool) -> None:
        """Habilita/deshabilita los subcontroles de Meteorología.

        Paridad con Red/Bóveda/Notificaciones: sin la tarjeta activa no
        tiene sentido tocar localidad, intervalo ni flags de muestra.
        """
        for attr in (
            "weather_search_edit",
            "btn_weather_search",
            "weather_results",
            "btn_weather_pick",
            "chk_weather_update_open",
            "chk_weather_show_precip",
            "chk_weather_show_humidity",
            "chk_weather_show_wind",
            "spin_weather_minutes",
        ):
            widget = getattr(self, attr, None)
            try:
                if widget is not None:
                    widget.setEnabled(bool(enabled))
            except Exception:
                pass

    def _on_weather_enabled_toggled(self, checked: bool) -> None:
        if not self._save_weather(enabled=bool(checked)):
            self.refresh()
            return
        self._set_weather_controls_enabled(bool(checked))
        try:
            if bool(checked):
                self.weather_status.setText(
                    "Tarjeta activada. Busca una localidad para ver el pronóstico."
                )
            else:
                self.weather_status.setText(
                    "Tarjeta desactivada. No se realizará ninguna consulta."
                )
        except Exception:
            pass

    def _on_weather_minutes_changed(self, value: int) -> None:
        # valueChanged dispara mucho; persistencia directa (barata, con lock).
        if not self._save_weather(minutes=int(value)):
            self.refresh()

    def _on_weather_update_open_toggled(self, checked: bool) -> None:
        if not self._save_weather(update_on_open=bool(checked)):
            self.refresh()

    def _on_weather_show_precip_toggled(self, checked: bool) -> None:
        if not self._save_weather(show_precip=bool(checked)):
            self.refresh()

    def _on_weather_show_humidity_toggled(self, checked: bool) -> None:
        if not self._save_weather(show_humidity=bool(checked)):
            self.refresh()

    def _on_weather_show_wind_toggled(self, checked: bool) -> None:
        if not self._save_weather(show_wind=bool(checked)):
            self.refresh()

    # ------------------------------------------------------------------
    # Tab Red (Fase C: latencia TCP opt-in)
    # ------------------------------------------------------------------
    def _save_network(
        self,
        enabled: bool | None = None,
        host: str | None = None,
        port: int | None = None,
    ) -> bool:
        """Persiste la sección ``network`` (update_config). Retorna éxito."""
        if host is not None or port is not None:
            from core.netstats import validate_ping_target

            current_host = self.ping_host_edit.text()
            current_port = self.spin_ping_port.value()
            probe_host = host if host is not None else current_host
            probe_port = port if port is not None else current_port
            _clean, error = validate_ping_target(probe_host, probe_port)
            if error is not None:
                self.refresh()
                try:
                    self.network_status.setText(
                        f"No se pudo guardar: {error}"
                    )
                except Exception:
                    pass
                return False

        def _mut(c: dict[str, Any]) -> None:
            section = c.get("network")
            if not isinstance(section, dict):
                section = {}
                c["network"] = section
            if enabled is not None:
                section["ping_enabled"] = bool(enabled)
            if host is not None:
                section["ping_host"] = str(host).strip()
            if port is not None:
                try:
                    section["ping_port"] = int(port)
                except (TypeError, ValueError):
                    from core.config import ConfigWriteError as _CWE

                    raise _CWE("Puerto no válido.")

        try:
            from core.config import update_config

            fresh, _res = update_config(_mut)
        except Exception:
            self.refresh()
            try:
                self.network_status.setText(
                    "No se pudo guardar la preferencia de red. "
                    "Se mantiene el último valor guardado."
                )
            except Exception:
                pass
            QMessageBox.warning(
                self,
                "Ajustes",
                "No se pudo guardar la preferencia de red. "
                "Se mantiene el último valor guardado.",
            )
            return False
        self._emit_fresh(fresh)
        return True

    def _on_ping_enabled_toggled(self, checked: bool) -> None:
        if bool(checked):
            try:
                pending_host = self.ping_host_edit.text().strip()
            except Exception:
                pending_host = ""
            if not pending_host:
                self.refresh()
                try:
                    self.network_status.setText(
                        "Indica primero un host (p. ej. 192.168.1.1) para "
                        "activar la sonda."
                    )
                except Exception:
                    pass
                return
        if not self._save_network(enabled=bool(checked)):
            self.refresh()
            return
        try:
            self.ping_host_edit.setEnabled(bool(checked))
            self.spin_ping_port.setEnabled(bool(checked))
            if bool(checked):
                self.network_status.setText(
                    "Latencia activada: se abrirá una conexión TCP vacía "
                    "al host indicado cada ~5 s."
                )
            else:
                self.network_status.setText(
                    "Latencia desactivada. No se abrirá ninguna conexión."
                )
        except Exception:
            pass

    def _on_ping_target_changed(self, *_args: object) -> None:
        try:
            host = self.ping_host_edit.text().strip()
        except Exception:
            return
        try:
            port = int(self.spin_ping_port.value())
        except (TypeError, ValueError):
            return
        if not self._save_network(host=host, port=port):
            return
        try:
            self.network_status.setText(f"Sonda: {host}:{port}.")
        except Exception:
            pass

    def _on_weather_search(self) -> None:
        query = ""
        try:
            query = self.weather_search_edit.text().strip()
        except Exception:
            pass
        if not query:
            try:
                self.weather_status.setText("Escribe una localidad para buscar.")
            except Exception:
                pass
            return
        if getattr(self, "_weather_search_thread", None) is not None:
            return  # búsqueda ya en curso: sin duplicados
        try:
            self.btn_weather_search.setEnabled(False)
            self.weather_status.setText(f"Buscando «{query}»…")
        except Exception:
            pass
        thread = _PlaceSearchThread(query, self)
        try:
            thread.search_ok.connect(self._on_weather_search_ok)
            thread.search_failed.connect(self._on_weather_search_failed)
            thread.finished.connect(self._on_weather_search_finished)
        except (RuntimeError, TypeError):
            pass
        self._weather_search_thread = thread
        thread.start()

    def _on_weather_search_ok(self, results: list) -> None:
        try:
            self._weather_results_data = list(results) if isinstance(results, list) else []
            self.weather_results.clear()
            for item in self._weather_results_data:
                label = str((item or {}).get("label") or "?")
                self.weather_results.addItem(label)
            if not self._weather_results_data:
                self.weather_status.setText("Sin resultados. Prueba con otro nombre.")
            else:
                self.weather_status.setText(
                    f"{len(self._weather_results_data)} resultado(s). "
                    "Doble clic o «Usar esta localidad» para guardar."
                )
        except Exception:
            pass
        finally:
            try:
                self.btn_weather_search.setEnabled(True)
            except Exception:
                pass

    def _on_weather_search_failed(self, message: str) -> None:
        try:
            self.weather_status.setText(str(message) or "No se pudo buscar.")
        except Exception:
            pass
        try:
            self.btn_weather_search.setEnabled(True)
        except Exception:
            pass

    def _on_weather_search_finished(self) -> None:
        thread, self._weather_search_thread = self._weather_search_thread, None
        if thread is not None:
            try:
                thread.deleteLater()
            except RuntimeError:
                pass
        try:
            self.btn_weather_search.setEnabled(True)
        except Exception:
            pass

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

    def _on_weather_pick(self, *args: Any) -> None:
        try:
            row = self.weather_results.currentRow()
        except Exception:
            return
        data = getattr(self, "_weather_results_data", [])
        if row < 0 or row >= len(data):
            try:
                self.weather_status.setText("Selecciona una localidad de la lista.")
            except Exception:
                pass
            return
        item = data[row] or {}
        label = str(item.get("label") or item.get("name") or "")
        if self._save_weather(
            place_name=label,
            latitude=item.get("latitude"),
            longitude=item.get("longitude"),
        ):
            try:
                self.weather_status.setText(f"Localidad guardada: {label}.")
            except Exception:
                pass
            self._update_weather_selected_label(
                label, item.get("latitude"), item.get("longitude")
            )
            self.refresh()

    # ------------------------------------------------------------------
    # Mantenimiento (Fase 4)
    # ------------------------------------------------------------------
    def _data_dir_resolved(self) -> Path | None:
        if self._data_dir is not None:
            return self._data_dir
        try:
            from core.config import get_data_dir

            return get_data_dir()
        except Exception:
            return None

    def _vault_path_resolved(self) -> Path | None:
        if self._vault_path is not None:
            return self._vault_path
        try:
            from core.config import VAULT_FILE

            return VAULT_FILE
        except Exception:
            return None

    def _refresh_storage(self) -> None:
        """Mide el almacenamiento y actualiza tabla + etiquetas."""
        data_dir = self._data_dir_resolved()
        config_dir = None
        try:
            from core.config import get_config_dir

            config_dir = get_config_dir()
        except Exception:
            pass
        # En pruebas, la config vive junto a los datos sintéticos.
        if data_dir is not None and config_dir is None:
            config_dir = data_dir
        # La medición puede recorrer hasta 100k ficheros: en segundo
        # plano (antes bloqueaba el hilo GUI al abrir Ajustes/guardar).
        existing = getattr(self, "_storage_thread", None)
        try:
            if existing is not None and existing.isRunning():
                return
        except RuntimeError:
            pass
        thread = _StorageInfoThread(config_dir, data_dir, parent=self)
        thread.done.connect(self._apply_storage_info)
        thread.finished.connect(self._on_storage_thread_finished)
        self._storage_thread = thread
        thread.start()

    def _on_storage_thread_finished(self) -> None:
        thread, self._storage_thread = self._storage_thread, None
        if thread is not None:
            try:
                thread.deleteLater()
            except RuntimeError:
                pass

    def _apply_storage_info(self, info: Any) -> None:
        """Pinta la tabla/total medidos (hilo GUI)."""
        try:
            from core import storage_info
        except Exception:
            return
        if not isinstance(info, dict):
            info = {}
        entries = info.get("entries") or []
        try:
            self.storage_table.setRowCount(len(entries))
            for row, entry in enumerate(entries):
                label = str(entry.get("label") or entry.get("key") or "—")
                size = entry.get("bytes")
                text = storage_info.format_bytes(size)
                if not entry.get("exists", False):
                    text = "—"
                name_item = QTableWidgetItem(label)
                name_item.setToolTip(str(entry.get("path") or ""))
                self.storage_table.setItem(row, 0, name_item)
                size_item = QTableWidgetItem(text)
                size_item.setTextAlignment(
                    __import__("PySide6.QtCore", fromlist=["Qt"]).Qt.AlignmentFlag.AlignRight
                    | __import__("PySide6.QtCore", fromlist=["Qt"]).Qt.AlignmentFlag.AlignVCenter
                )
                self.storage_table.setItem(row, 1, size_item)
        except Exception:
            pass
        try:
            total = info.get("total_bytes")
            if total is None:
                self.storage_total_label.setText("Total: No disponible")
            else:
                note = " (medición parcial)" if info.get("truncated") else ""
                self.storage_total_label.setText(
                    f"Total: {storage_info.format_bytes(total)}{note}"
                )
        except Exception:
            pass
        try:
            corrupt = info.get("corrupt_files") or []
            if corrupt:
                shown = ", ".join(corrupt[:5])
                more = f" (+{len(corrupt) - 5} más)" if len(corrupt) > 5 else ""
                self.corrupt_label.setText(
                    "Archivos de recuperación (.corrupt-*): "
                    f"{len(corrupt)} [{shown}{more}]. Se conservan, no se borran."
                )
            else:
                self.corrupt_label.setText(
                    "Archivos de recuperación (.corrupt-*): ninguno."
                )
        except Exception:
            pass

    def _open_data_folder(self) -> None:
        """Abre la carpeta de datos en el explorador (best-effort)."""
        folder = self._data_dir_resolved()
        if folder is None:
            return
        try:
            opened = bool(QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))))
        except Exception:
            opened = False
        if not opened:
            try:
                self.maintenance_status.setText(
                    f"No se pudo abrir la carpeta: {folder}"
                )
            except Exception:
                pass

    def _set_backup_status(self, text: str) -> None:
        """Muestra el resultado en Bóveda y en Mantenimiento (compat)."""
        for attr in ("vault_status", "maintenance_status"):
            label = getattr(self, attr, None)
            if label is not None:
                try:
                    label.setText(text)
                except Exception:
                    pass

    def _verify_backups(self) -> None:
        """Verifica las copias de la bóveda y muestra el resultado."""
        vault_path = self._vault_path_resolved()
        if vault_path is None:
            return
        try:
            from core.vault_backup import backup_dir_for_vault, list_backups

            backup_dir = backup_dir_for_vault(vault_path)
            infos = list_backups(backup_dir, verify=True)
        except Exception:
            self._set_backup_status("No se pudieron verificar las copias.")
            return
        ok = sum(1 for i in infos if getattr(i, "status", "") == "ok")
        bad = len(infos) - ok
        if not infos:
            self._set_backup_status("Sin copias de la bóveda para verificar.")
        elif bad:
            self._set_backup_status(
                f"Copias: {ok} verificadas, {bad} con error "
                f"de {len(infos)}. Revisa la tarjeta de copias en Bóveda."
            )
        else:
            self._set_backup_status(
                f"Copias verificadas: {ok} de {len(infos)} correctas."
            )

    def _clean_cache(self) -> None:
        """Limpia la caché TMDB con listado previo y confirmación."""
        try:
            from core import storage_info
            from core.config import MEDIA_TMDB_CACHE_FILE
        except Exception:
            return
        data_dir = self._data_dir_resolved()
        cache_file = (
            Path(data_dir) / "media_tmdb_cache.json"
            if data_dir is not None
            else MEDIA_TMDB_CACHE_FILE
        )
        size: int | None = None
        try:
            if cache_file.is_file() and not cache_file.is_symlink():
                size = cache_file.stat().st_size
        except OSError:
            size = None
        if size is None:
            try:
                self.maintenance_status.setText(
                    "No hay caché TMDB que limpiar."
                )
            except Exception:
                pass
            return
        try:
            answer = QMessageBox.question(
                self,
                "Limpiar caché TMDB",
                "Se borrará:\n"
                f"· {cache_file.name} "
                f"({storage_info.format_bytes(size)})\n\n"
                "Se conserva: biblioteca, historial, pósters y bóveda.\n"
                "La caché se regenera al descargar portadas.\n\n"
                "¿Continuar?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
        except Exception:
            return
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            result = storage_info.clean_tmdb_cache(cache_file)
        except Exception:
            return
        try:
            if result.get("deleted"):
                self.maintenance_status.setText(
                    "Caché TMDB eliminada "
                    f"({storage_info.format_bytes(result.get('freed_bytes', 0))} "
                    "liberados). Se regenerará al descargar portadas."
                )
            else:
                self.maintenance_status.setText(
                    "No se pudo eliminar la caché TMDB."
                )
        except Exception:
            pass
        self._refresh_storage()

    def _maintenance_referenced_names(self) -> set[str]:
        """Nombres de póster que deben conservarse (historial+biblio+caché)."""
        try:
            from core import storage_info
        except Exception:
            return set()
        data_dir = self._data_dir_resolved()
        history: list[dict] = []
        library_paths: list[str] = []
        cache: dict = {}
        ocio = self._ocio
        try:
            manager = getattr(ocio, "_media_manager", None)
            if manager is not None:
                history = list(manager.get_history(limit=5000) or [])
        except Exception:
            history = []
        try:
            for grid_name in ("movies_grid", "series_grid"):
                grid = getattr(ocio, grid_name, None)
                items = getattr(grid, "_all_items", None) if grid else None
                for item in items or []:
                    path = (item or {}).get("path")
                    if isinstance(path, str) and path:
                        library_paths.append(path)
        except Exception:
            pass
        try:
            cache_file = (
                Path(data_dir) / "media_tmdb_cache.json"
                if data_dir is not None
                else None
            )
            cache = storage_info.read_tmdb_cache_keys(cache_file)
        except Exception:
            cache = {}
        try:
            return storage_info.referenced_poster_names(
                history, library_paths, cache
            )
        except Exception:
            return set()

    def _clean_orphans(self) -> None:
        """Limpia pósters huérfanos con listado previo y confirmación."""
        try:
            from core import storage_info
            from core.config import MEDIA_POSTERS_DIR
        except Exception:
            return
        data_dir = self._data_dir_resolved()
        poster_dir = (
            Path(data_dir) / "media_posters"
            if data_dir is not None
            else MEDIA_POSTERS_DIR
        )
        try:
            referenced = self._maintenance_referenced_names()
            orphans = storage_info.find_orphan_posters(poster_dir, referenced)
        except Exception:
            return
        if not orphans:
            try:
                self.maintenance_status.setText(
                    "Sin pósters huérfanos: todo póster está referenciado."
                )
            except Exception:
                pass
            return
        total = 0
        for candidate in orphans:
            try:
                total += candidate.stat().st_size
            except OSError:
                pass
        shown = "\n".join(f"· {p.name}" for p in orphans[:10])
        more = f"\n· …y {len(orphans) - 10} más" if len(orphans) > 10 else ""
        try:
            answer = QMessageBox.question(
                self,
                "Limpiar pósters huérfanos",
                f"Se borrarán {len(orphans)} pósters sin referencia "
                f"({storage_info.format_bytes(total)}):\n{shown}{more}\n\n"
                "Se conserva: pósters referenciados por la biblioteca, "
                "el historial o la caché; bóveda, historial y tareas; "
                "archivos «.corrupt-*» (nunca se tocan).\n\n"
                "¿Continuar?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
        except Exception:
            return
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            result = storage_info.clean_poster_files(orphans, poster_dir)
        except Exception:
            return
        try:
            self.maintenance_status.setText(
                f"Pósters eliminados: {len(result.get('deleted', []))} "
                f"({storage_info.format_bytes(result.get('freed_bytes', 0))} "
                "liberados)."
                + (
                    f" Rechazados por seguridad: "
                    f"{len(result.get('refused', []))}."
                    if result.get("refused")
                    else ""
                )
            )
        except Exception:
            pass
        self._refresh_storage()

    def _on_close_to_tray_toggled(self, checked: bool) -> None:
        try:
            from core.config import update_config

            fresh, _res = update_config(
                lambda c: c.__setitem__("close_to_tray", bool(checked))
            )
        except Exception:
            self.refresh()
            QMessageBox.warning(
                self,
                "Ajustes",
                "No se pudo guardar la preferencia. "
                "Se mantiene el último valor guardado.",
            )
            return
        self._emit_fresh(fresh)

    def _on_autostart_toggled(self, checked: bool) -> None:
        try:
            from core import autostart as _autostart

            ok = bool(_autostart.set_enabled(bool(checked)))
        except Exception:
            ok = False
        if not ok:
            self.refresh()
            QMessageBox.warning(
                self, "Ajustes", "No se pudo cambiar el inicio automático."
            )
            return
        # Espejo en config (best-effort, como la bandeja)
        try:
            window = self.parent()
            saver = getattr(window, "save_autostart_state", None)
            if callable(saver):
                if saver(bool(checked)):
                    try:
                        self._config = dict(window.config)
                    except Exception:
                        pass
                    return
            from core.config import update_config

            fresh, _res = update_config(
                lambda c: c.__setitem__("start_on_boot", bool(checked))
            )
            self._emit_fresh(fresh)
        except Exception:
            pass

    def _save_notifications(
        self,
        enabled: bool | None = None,
        expire_ms: int | None = None,
        headset_low_enabled: bool | None = None,
    ) -> bool:
        """Persiste la sección ``notifications`` (enabled + expire_ms + auriculares)."""
        try:
            from core.config import (
                NOTIF_MAX_EXPIRE_MS,
                NOTIF_MIN_EXPIRE_MS,
                update_config,
            )

            def _mut(c: dict[str, Any]) -> None:
                notif = c.get("notifications")
                if not isinstance(notif, dict):
                    notif = {}
                    c["notifications"] = notif
                if enabled is not None:
                    notif["enabled"] = bool(enabled)
                if headset_low_enabled is not None:
                    notif["headset_low_enabled"] = bool(headset_low_enabled)
                if expire_ms is not None:
                    value = int(expire_ms)
                    if not (NOTIF_MIN_EXPIRE_MS <= value <= NOTIF_MAX_EXPIRE_MS):
                        from core.config import ConfigWriteError as _CWE

                        raise _CWE("Duración de notificación fuera de rango.")
                    notif["expire_ms"] = value

            fresh, _res = update_config(_mut)
        except Exception:
            self.refresh()
            QMessageBox.warning(
                self,
                "Ajustes",
                "No se pudo guardar la preferencia. "
                "Se mantiene el último valor guardado.",
            )
            return False
        self._emit_fresh(fresh)
        return True

    def _on_notifications_toggled(self, checked: bool) -> None:
        try:
            self.spin_notif_expire.setEnabled(bool(checked))
            self.chk_headset_low.setEnabled(bool(checked))
        except Exception:
            pass
        if not self._save_notifications(enabled=bool(checked)):
            self.refresh()

    def _on_headset_low_toggled(self, checked: bool) -> None:
        if not self._save_notifications(headset_low_enabled=bool(checked)):
            self.refresh()

    def _on_notif_expire_changed(self, value: int) -> None:
        if not self._save_notifications(expire_ms=int(value) * 1000):
            self.refresh()

    # ------------------------------------------------------------------
    # Opciones avanzadas (Actividad) y monitor del Dashboard (Panel)
    # ------------------------------------------------------------------
    def _on_monitor_interval_changed(self, value: int) -> None:
        """Guarda ``monitor_interval_ms`` (Panel); aplica en caliente."""
        try:
            from core.config import (
                MONITOR_INTERVAL_MAX_MS,
                MONITOR_INTERVAL_MIN_MS,
                update_config,
            )

            monitor_ms = max(
                MONITOR_INTERVAL_MIN_MS,
                min(MONITOR_INTERVAL_MAX_MS, int(value)),
            )

            def _mut(c: dict[str, Any]) -> None:
                c["monitor_interval_ms"] = monitor_ms

            fresh, _res = update_config(_mut)
        except Exception:
            self.refresh()
            QMessageBox.warning(
                self,
                "Ajustes",
                "No se pudo guardar el intervalo del monitor. "
                "Se mantiene el último valor guardado.",
            )
            return
        self._emit_fresh(fresh)
        try:
            self.monitor_status.setText(
                f"Intervalo del monitor: cada {int(value)} ms."
            )
        except Exception:
            pass

    def _on_advanced_changed(self, *_args: object) -> None:
        try:
            from core.config import (
                TASK_HISTORY_LIMIT_MAX,
                TASK_HISTORY_LIMIT_MIN,
                TASK_POLL_INTERVAL_MAX_MS,
                TASK_POLL_INTERVAL_MIN_MS,
                update_config,
            )

            poll_ms = max(
                TASK_POLL_INTERVAL_MIN_MS,
                min(
                    TASK_POLL_INTERVAL_MAX_MS,
                    int(self.spin_task_poll.value()),
                ),
            )
            history_limit = max(
                TASK_HISTORY_LIMIT_MIN,
                min(
                    TASK_HISTORY_LIMIT_MAX,
                    int(self.spin_task_history_limit.value()),
                ),
            )

            def _mut(c: dict[str, Any]) -> None:
                c["task_poll_interval_ms"] = poll_ms
                c["task_history_limit"] = history_limit

            fresh, _res = update_config(_mut)
        except Exception:
            self.refresh()
            QMessageBox.warning(
                self,
                "Ajustes",
                "No se pudieron guardar las opciones avanzadas. "
                "Se mantiene el último valor guardado.",
            )
            return
        self._emit_fresh(fresh)
        try:
            self.general_status.setText(
                "Opciones avanzadas guardadas. El sondeo de tareas "
                "se aplica al reiniciar."
            )
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Restablecer valores por defecto
    # ------------------------------------------------------------------
    def _on_reset_defaults(self) -> None:
        """Vuelve todas las preferencias a ``DEFAULT_CONFIG``.

        Conserva lo interno (geometría de ventana, aviso de bandeja ya
        mostrado y claves desconocidas/futuras) y el estado real de
        inicio automático del sistema. Nunca toca la bóveda, el
        historial ni ningún archivo: solo ``config.json``.
        """
        try:
            answer = QMessageBox.question(
                self,
                "Restablecer valores por defecto",
                "Se restablecerán todas las preferencias:\n"
                "· Carpetas de la biblioteca y descargas\n"
                "· Tema y densidad\n"
                "· Notificaciones y bandeja\n"
                "· Comprobación de actualizaciones\n"
                "· Meteorología, red y monitor\n"
                "· Autobloqueo y copias de la bóveda\n"
                "· Opciones avanzadas de Actividad\n\n"
                "No se borra el contenido de la bóveda, el historial "
                "ni ningún archivo. La clave TMDB guardada en la "
                "bóveda no se toca.\n\n"
                "¿Continuar?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
        except Exception:
            return
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            import copy as _copy

            from core.config import DEFAULT_CONFIG, update_config

            autostart_now: Any = None
            try:
                from core import autostart as _autostart

                autostart_now = bool(_autostart.is_enabled())
            except Exception:
                autostart_now = None

            def _mut(c: dict[str, Any]) -> None:
                preserved: dict[str, Any] = {}
                for key in ("window", "tray_hint_shown"):
                    if key in c:
                        preserved[key] = c[key]
                if autostart_now is not None:
                    preserved["start_on_boot"] = autostart_now
                elif "start_on_boot" in c:
                    preserved["start_on_boot"] = c["start_on_boot"]
                for key, value in c.items():
                    if key not in DEFAULT_CONFIG:
                        preserved[key] = value
                c.clear()
                c.update(_copy.deepcopy(DEFAULT_CONFIG))
                c.update(preserved)

            fresh, _res = update_config(_mut)
        except Exception:
            self.refresh()
            QMessageBox.warning(
                self,
                "Ajustes",
                "No se pudieron restablecer los valores por defecto. "
                "Se mantiene la configuración actual.",
            )
            return
        self._emit_fresh(fresh)
        self.refresh(fresh)
        # La apariencia restablecida se aplica en caliente.
        try:
            from core.config import sanitize_ui_settings

            _theme, _density = sanitize_ui_settings(fresh.get("ui"))
            self._apply_appearance_live(_theme, _density)
        except Exception:
            pass
        self._refresh_vault_autolock()
        # El volumen restablecido se aplicará al abrir la próxima
        # reproducción (OcioTab sincroniza desde la configuración).
        try:
            self.general_status.setText(
                "Valores por defecto restablecidos. El sondeo de "
                "tareas se aplica al reiniciar."
            )
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Actualizaciones
    # ------------------------------------------------------------------
    def _save_update_check(
        self,
        auto_enabled: bool | None = None,
        interval_hours: int | None = None,
        clear_skipped: bool = False,
    ) -> bool:
        try:
            from core.config import (
                UPDATE_CHECK_MAX_INTERVAL_HOURS,
                UPDATE_CHECK_MIN_INTERVAL_HOURS,
                update_config,
            )

            def _mut(c: dict[str, Any]) -> None:
                section = c.get("update_check")
                if not isinstance(section, dict):
                    section = {}
                    c["update_check"] = section
                if auto_enabled is not None:
                    section["auto_check_enabled"] = bool(auto_enabled)
                if interval_hours is not None:
                    value = int(interval_hours)
                    if not (
                        UPDATE_CHECK_MIN_INTERVAL_HOURS
                        <= value
                        <= UPDATE_CHECK_MAX_INTERVAL_HOURS
                    ):
                        from core.config import ConfigWriteError as _CWE

                        raise _CWE("Intervalo de actualizaciones fuera de rango.")
                    section["check_interval_hours"] = value
                if clear_skipped:
                    section["skipped_version"] = ""

            fresh, _res = update_config(_mut)
        except Exception:
            self.refresh()
            QMessageBox.warning(
                self,
                "Ajustes",
                "No se pudo guardar la preferencia de actualizaciones. "
                "Se mantiene el último valor guardado.",
            )
            return False
        self._emit_fresh(fresh)
        return True

    def _on_auto_update_check_toggled(self, checked: bool) -> None:
        try:
            self.spin_update_interval.setEnabled(bool(checked))
        except Exception:
            pass
        if self._save_update_check(auto_enabled=bool(checked)):
            try:
                self.updates_status.setText(
                    "Comprobación automática activada."
                    if checked
                    else "Comprobación automática desactivada."
                )
            except Exception:
                pass
        else:
            self.refresh()

    def _on_update_interval_changed(self, value: int) -> None:
        if self._save_update_check(interval_hours=int(value)):
            try:
                self.updates_status.setText(
                    f"Intervalo de comprobación: cada {int(value)} h."
                )
            except Exception:
                pass
        else:
            self.refresh()

    def _on_clear_skipped_update(self) -> None:
        if not self._save_update_check(clear_skipped=True):
            self.refresh()
            return
        try:
            self.update_skipped_label.setText("Sin versión omitida.")
            self.updates_status.setText("Versión omitida olvidada.")
        except Exception:
            pass

    def _on_check_updates_now(self) -> None:
        parent = self.parent()
        fn = getattr(parent, "check_updates_manual", None)
        if callable(fn):
            try:
                fn()
                for _label in (
                    getattr(self, "updates_status", None),
                    getattr(self, "general_status", None),
                ):
                    try:
                        if _label is not None:
                            _label.setText("Comprobación manual lanzada…")
                    except Exception:
                        pass
                return
            except Exception:
                pass
        for _label in (
            getattr(self, "updates_status", None),
            getattr(self, "general_status", None),
        ):
            try:
                if _label is not None:
                    _label.setText(
                        "No se pudo lanzar la comprobación manual ahora."
                    )
            except Exception:
                pass

    # ------------------------------------------------------------------
    # Bloqueo automático (Fase 1, F3)
    # ------------------------------------------------------------------
    def _save_autolock(self, enabled: bool | None = None,
                       minutes: int | None = None) -> bool:
        """Persiste vault_autolock y propaga a la pestaña Bóveda."""
        try:
            from core.config import (
                AUTOLOCK_MAX_MINUTES,
                AUTOLOCK_MIN_MINUTES,
                update_config,
            )
        except Exception:
            return False

        def _mut(c: dict[str, Any]) -> None:
            section = c.get("vault_autolock")
            if not isinstance(section, dict):
                section = {}
                c["vault_autolock"] = section
            if enabled is not None:
                section["enabled"] = bool(enabled)
            if minutes is not None:
                try:
                    value = int(minutes)
                except (TypeError, ValueError):
                    from core.config import ConfigWriteError as _CWE

                    raise _CWE("Minutos no válidos.")
                if not (AUTOLOCK_MIN_MINUTES <= value <= AUTOLOCK_MAX_MINUTES):
                    from core.config import ConfigWriteError as _CWE2

                    raise _CWE2("Minutos fuera de rango (1-120).")
                section["minutes"] = value

        try:
            fresh, _res = update_config(_mut)
        except Exception:
            self.refresh()
            QMessageBox.warning(
                self,
                "Ajustes",
                "No se pudo guardar la preferencia. "
                "Se mantiene el último valor guardado.",
            )
            return False
        self._emit_fresh(fresh)
        # Refresca el temporizador de Bóveda sin reabrir la pestaña.
        self._refresh_vault_autolock()
        return True

    def _refresh_vault_autolock(self) -> None:
        """Relee los ajustes de autobloqueo en la pestaña Bóveda."""
        try:
            window = self.parent()
            vault_tab = getattr(window, "vault_tab", None)
            if vault_tab is None and self._ocio is not None:
                vault_tab = getattr(
                    getattr(self._ocio, "window", lambda: None)(), "vault_tab", None
                )
            refresher = getattr(vault_tab, "refresh_autolock_settings", None)
            if callable(refresher):
                refresher()
        except Exception:
            pass

    def _on_autolock_toggled(self, checked: bool) -> None:
        try:
            self.spin_autolock.setEnabled(bool(checked))
        except Exception:
            pass
        if not self._save_autolock(enabled=bool(checked)):
            self.refresh()

    def _on_autolock_minutes_changed(self, value: int) -> None:
        # valueChanged dispara mucho; persistencia directa (barata, con lock).
        if not self._save_autolock(minutes=int(value)):
            self.refresh()

    # ------------------------------------------------------------------
    # Copias automáticas de la bóveda
    # ------------------------------------------------------------------
    def _save_backup(
        self,
        enabled: bool | None = None,
        count: int | None = None,
    ) -> bool:
        """Persiste la sección ``vault_backup`` (enabled + count)."""
        try:
            from core.config import (
                BACKUP_MAX_COUNT,
                BACKUP_MIN_COUNT,
                update_config,
            )

            def _mut(c: dict[str, Any]) -> None:
                section = c.get("vault_backup")
                if not isinstance(section, dict):
                    section = {}
                    c["vault_backup"] = section
                if enabled is not None:
                    section["enabled"] = bool(enabled)
                if count is not None:
                    value = int(count)
                    if not (BACKUP_MIN_COUNT <= value <= BACKUP_MAX_COUNT):
                        from core.config import ConfigWriteError as _CWE

                        raise _CWE("Número de copias fuera de rango (1-20).")
                    section["count"] = value

            fresh, _res = update_config(_mut)
        except Exception:
            self.refresh()
            QMessageBox.warning(
                self,
                "Ajustes",
                "No se pudo guardar la preferencia de copias. "
                "Se mantiene el último valor guardado.",
            )
            return False
        self._emit_fresh(fresh)
        return True

    def _on_backup_enabled_toggled(self, checked: bool) -> None:
        try:
            self.spin_backup_count.setEnabled(bool(checked))
        except Exception:
            pass
        if self._save_backup(enabled=bool(checked)):
            try:
                self.vault_status.setText(
                    "Copias automáticas activadas."
                    if checked
                    else "Copias automáticas desactivadas."
                )
            except Exception:
                pass
        else:
            self.refresh()

    def _on_backup_count_changed(self, value: int) -> None:
        if self._save_backup(count=int(value)):
            try:
                self.vault_status.setText(
                    f"Se conservarán {int(value)} copia(s) de la bóveda."
                )
            except Exception:
                pass
        else:
            self.refresh()


def open_settings(
    parent: QWidget | None = None,
    config: dict[str, Any] | None = None,
    ocio_tab: Any | None = None,
    on_config_fresh: Callable[[dict[str, Any]], None] | None = None,
    vault: Any | None = None,
    tmdb_store: Any | None = None,
) -> SettingsDialog:
    """Crea, muestra (modal) y devuelve el diálogo de Ajustes."""
    dlg = SettingsDialog(
        parent=parent,
        config=config,
        ocio_tab=ocio_tab,
        on_config_fresh=on_config_fresh,
        vault=vault,
        tmdb_store=tmdb_store,
    )
    try:
        dlg.exec()
    except Exception:
        pass
    return dlg
