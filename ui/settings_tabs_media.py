"""Pestaña Biblioteca (+ grupo TMDB) de Ajustes.

Extraido tal cual de ``ui.settings_dialog`` (Fase C, troceo de dioses):
mismos metodos/nombres; ``SettingsDialog`` compone este mixin y los
tests/callers siguen usando la API del dialogo sin cambios.
"""

from __future__ import annotations

from ui.settings_host import SettingsHostAttrs

from pathlib import Path
from typing import Any

from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core.vault_manager import VaultLockedError
from ui.theme import DANGER, TEXT_MUTED
from ui.vault_dialogs import TmdbKeyInputDialog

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


import logging

logger = logging.getLogger("ui.settings_dialog")

class MediaTabMixin(SettingsHostAttrs):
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

        layout.addWidget(self._build_tmdb_group())

        # Acciones (antes en la cabecera de Ocio)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.btn_scan_now = QPushButton("🔄 Escanear bibliotecas ahora")
        self.btn_scan_now.setToolTip("Vuelve a escanear las carpetas configuradas")
        self.btn_scan_now.clicked.connect(self._on_scan_now)
        actions.addWidget(self.btn_scan_now)

        self.btn_posters_now = QPushButton("🖼️ Descargar portadas…")
        self.btn_posters_now.setToolTip("Descarga portadas de películas, series, descargadas y música")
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

    def _tmdb_is_unlocked(self) -> bool:
        try:
            return bool(self._vault is not None and self._vault.is_unlocked)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_media.py:_tmdb_is_unlocked fallo ignorado: %r", exc)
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
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/settings_tabs_media.py:_notify_vault_activity fallo ignorado: %r", exc)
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
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/settings_tabs_media.py:refresh_tmdb_status fallo ignorado: %r", exc)
            # refresh_migration_state oculta por desbloqueo; forzar oculto
            try:
                self.migration_label.setVisible(False)
                self.btn_migrate.setVisible(False)
                self.btn_migrate.setEnabled(False)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/settings_tabs_media.py:refresh_tmdb_status fallo ignorado: %r", exc)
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
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/settings_tabs_media.py:refresh_tmdb_status fallo ignorado: %r", exc)
            return
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_media.py:refresh_tmdb_status fallo ignorado: %r", exc)
            label.setText(TMDB_STATUS_ERROR)
            label.setToolTip("")
            self._update_tmdb_buttons("error")
            try:
                self.refresh_migration_state(has_key=None)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/settings_tabs_media.py:refresh_tmdb_status fallo ignorado: %r", exc)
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
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_media.py:refresh_tmdb_status fallo ignorado: %r", exc)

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
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/settings_tabs_media.py:refresh_migration_state fallo ignorado: %r", exc)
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
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_media.py:refresh_migration_state fallo ignorado: %r", exc)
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
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_media.py:_purge_shared_config_memory fallo ignorado: %r", exc)
            return
        try:
            win = self.window()
            targets: list = []
            if win is not None:
                for attr in ("config",):
                    try:
                        targets.append(getattr(win, attr))
                    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                        logger.debug("ui/settings_tabs_media.py:_purge_shared_config_memory fallo ignorado: %r", exc)
                for tab in ("ocio_tab", "tasks_tab"):
                    try:
                        tab_obj = getattr(win, tab, None)
                        if tab_obj is not None:
                            targets.append(getattr(tab_obj, "config", None))
                    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                        logger.debug("ui/settings_tabs_media.py:_purge_shared_config_memory fallo ignorado: %r", exc)
            purge_legacy_key_from_memory(*targets)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_media.py:_purge_shared_config_memory fallo ignorado: %r", exc)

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
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_media.py:_offer_delete_plaintext_backups fallo ignorado: %r", exc)
            candidates = [backup_path]
        names = "\n".join(f"• {c.name}" for c in candidates)
        answer = QMessageBox.question(
            self._qwidget(),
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
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/settings_tabs_media.py:_offer_delete_plaintext_backups fallo ignorado: %r", exc)
                failed.append(str(candidate))
        if failed:
            QMessageBox.warning(
                self._qwidget(),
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
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_media.py:_on_migrate_legacy_key fallo ignorado: %r", exc)
            return
        box = QMessageBox(self._qwidget())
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
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_media.py:_on_migrate_legacy_key fallo ignorado: %r", exc)
            QMessageBox.critical(self._qwidget(), "Migración", "No se pudo iniciar.")
            return
        try:
            result = migrate_legacy_key(self._vault, store, CONFIG_FILE)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_media.py:_on_migrate_legacy_key fallo ignorado: %r", exc)
            QMessageBox.critical(
                self._qwidget(), "Migración", "No se pudo completar. No se ha modificado nada."
            )
            self.refresh_tmdb_status()
            return
        if result.status is MigrationStatus.COMPLETED:
            self._purge_shared_config_memory()
            self.refresh_tmdb_status()
            try:
                self._emit_tmdb_key_state(True)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/settings_tabs_media.py:_on_migrate_legacy_key fallo ignorado: %r", exc)
            detail = ""
            try:
                if result.backup_path is not None:
                    detail = f"\nCopia: {result.backup_path.name}"
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/settings_tabs_media.py:_on_migrate_legacy_key fallo ignorado: %r", exc)
            warn = ""
            try:
                if result.durability_warning:
                    warn = f"\n{result.durability_warning}"
                elif result.protection_warning:
                    warn = f"\n{result.protection_warning}"
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/settings_tabs_media.py:_on_migrate_legacy_key fallo ignorado: %r", exc)
            resumed = ""
            try:
                if result.resumed:
                    resumed = " (recuperación: la bóveda ya la contenía)"
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/settings_tabs_media.py:_on_migrate_legacy_key fallo ignorado: %r", exc)
            self._tmdb_flash(f"Clave migrada a la bóveda.{resumed}")
            # La copia pre-migración conserva la clave antigua en claro:
            # se avisa expresamente y se ofrece borrarla ahora (si el
            # usuario la conserva, queda dicho que debe eliminarla a mano).
            backup_path = None
            try:
                backup_path = result.backup_path
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/settings_tabs_media.py:_on_migrate_legacy_key fallo ignorado: %r", exc)
                backup_path = None
            if backup_path is not None:
                QMessageBox.information(
                    self._qwidget(),
                    "Migración completada",
                    f"Clave migrada a la bóveda.{resumed}{detail}{warn}",
                )
                self._offer_delete_plaintext_backups(backup_path)
            else:
                QMessageBox.information(
                    self._qwidget(),
                    "Migración completada",
                    f"Clave migrada a la bóveda.{resumed}{detail}{warn}",
                )
            self._notify_vault_activity()
            return
        # Errores tipados sin secretos.
        self.refresh_tmdb_status()
        if result.status is MigrationStatus.ALREADY_IN_VAULT:
            QMessageBox.warning(
                self._qwidget(),
                "Migración",
                "Ya existe una clave TMDB diferente en la bóveda. "
                "No se ha modificado nada.",
            )
        elif result.status is MigrationStatus.VAULT_LOCKED:
            QMessageBox.critical(self._qwidget(), "Migración", "La bóveda está bloqueada.")
        elif result.status is MigrationStatus.NO_LEGACY:
            QMessageBox.information(
                self._qwidget(), "Migración", "No existe clave antigua en la configuración."
            )
        elif result.status is MigrationStatus.CONCURRENCY_CONFLICT:
            QMessageBox.warning(
                self._qwidget(),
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
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/settings_tabs_media.py:_on_migrate_legacy_key fallo ignorado: %r", exc)
            QMessageBox.critical(
                self._qwidget(), "Migración", f"No se pudo completar.{extra}"
            )
            if failed_backup is not None:
                # La copia conserva la clave en claro también si la
                # migración falló: ofrecer borrarla igualmente (M3).
                self._offer_delete_plaintext_backups(failed_backup)
        try:
            self._tmdb_flash("Migración no completada.", DANGER)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_media.py:_on_migrate_legacy_key fallo ignorado: %r", exc)

    def _prompt_tmdb_key(self, is_replace: bool = False) -> str | None:
        """Pide la clave con entrada oculta. ``None`` si el usuario cancela."""
        dialog = TmdbKeyInputDialog(
            self._qwidget(),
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
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_media.py:_on_tmdb_save fallo ignorado: %r", exc)
            self.refresh_tmdb_status()
            QMessageBox.critical(
                self._qwidget(),
                "Clave TMDB",
                "No se pudo consultar el estado de la bóveda.",
            )
            return
        if already:
            box = QMessageBox(self._qwidget())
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
                self._qwidget(), "Clave TMDB", "La bóveda está bloqueada."
            )
            return
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_media.py:_on_tmdb_save fallo ignorado: %r", exc)
            self.refresh_tmdb_status()
            QMessageBox.critical(
                self._qwidget(),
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
        box = QMessageBox(self._qwidget())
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
                self._qwidget(), "Clave TMDB", "La bóveda está bloqueada."
            )
            return
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_media.py:_on_tmdb_delete fallo ignorado: %r", exc)
            self.refresh_tmdb_status()
            QMessageBox.critical(
                self._qwidget(),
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

    def _browse_movies(self) -> None:
        start = self.movies_edit.text().strip() or str(Path.home())
        folder = QFileDialog.getExistingDirectory(
            self._qwidget(),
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
            self._qwidget(),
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
            self._qwidget(),
            "Seleccionar carpeta de música",
            start,
            QFileDialog.Option.ShowDirsOnly | QFileDialog.Option.DontResolveSymlinks,
        )
        if not folder:
            return
        if self._save_media(music_folder=folder):
            self.music_edit.setText(folder)
            # Música: sin escaneo automático al cambiar la carpeta; se
            # invalida la caché y escanea el usuario desde su página.
            self._notify_music_folder_changed()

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
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/settings_tabs_media.py:_clear_media_folder fallo ignorado: %r", exc)
            return
        if self._save_media(**{key: ""}):
            if edit is not None:
                edit.setText("")
            if key == "music_folder":
                self._notify_music_folder_changed()
            else:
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
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_media.py:_current_downloads fallo ignorado: %r", exc)
            return []

    def _sync_downloads_list(self, folders: Any) -> None:
        try:
            from core.config import sanitize_download_folders

            clean = sanitize_download_folders(folders)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_media.py:_sync_downloads_list fallo ignorado: %r", exc)
            clean = []
        widget = getattr(self, "downloads_list", None)
        if widget is None:
            return
        try:
            widget.blockSignals(True)
            widget.clear()
            widget.addItems(clean)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_media.py:_sync_downloads_list fallo ignorado: %r", exc)
        finally:
            try:
                widget.blockSignals(False)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/settings_tabs_media.py:_sync_downloads_list fallo ignorado: %r", exc)

    def _browse_downloads(self) -> None:
        current = self._current_downloads()
        start = current[-1] if current else str(Path.home())
        folder = QFileDialog.getExistingDirectory(
            self._qwidget(),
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
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_media.py:_remove_downloads_selected fallo ignorado: %r", exc)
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
                            self._qwidget(), "Ajustes",
                            "La carpeta indicada no es válida.",
                        )
                        return False
                    if resolved.is_symlink():
                        QMessageBox.warning(
                            self._qwidget(), "Ajustes",
                            "La carpeta no puede ser un enlace simbólico.",
                        )
                        return False
                    for _root_fn in (get_config_dir, get_data_dir):
                        try:
                            _root = _P(str(_root_fn())).resolve()
                        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                            logger.debug("ui/settings_tabs_media.py:_save_media fallo ignorado: %r", exc)
                            continue
                        try:
                            resolved.relative_to(_root)
                            QMessageBox.warning(
                                self._qwidget(), "Ajustes",
                                "La carpeta no puede estar dentro de "
                                "la configuración o los datos de DevHub.",
                            )
                            return False
                        except ValueError:
                            pass
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_media.py:_save_media fallo ignorado: %r", exc)
        try:
            from core.config import update_media_preferences

            fresh, _res = update_media_preferences(**kwargs)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_media.py:_save_media fallo ignorado: %r", exc)
            try:
                from core.config import load_config as _load

                persisted = _load()
                if isinstance(persisted, dict):
                    self._emit_fresh(persisted)
                    self._refresh_from_config(persisted)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/settings_tabs_media.py:_save_media fallo ignorado: %r", exc)
            QMessageBox.warning(
                self._qwidget(),
                "Ajustes",
                "No se pudo guardar la preferencia. "
                "Se mantiene el último valor guardado.",
            )
            return False
        self._emit_fresh(fresh)
        # Refrescar Ocio solo cuando el cambio afecta a la biblioteca
        # (evita lanzar escaneos al cambiar autoplay/audio/LED).
        if self._ocio is not None:
            try:
                if any(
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
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/settings_tabs_media.py:_save_media fallo ignorado: %r", exc)
            # LED del ratón en FS: aplicarlo en caliente (apaga/restaura
            # al momento si se está en pantalla completa).
            if "mouse_led_off_in_fullscreen" in kwargs:
                try:
                    player = getattr(self._ocio, "_player_widget", None)
                    if player is not None:
                        player.set_mouse_led_off_in_fullscreen(
                            bool(kwargs["mouse_led_off_in_fullscreen"])
                        )
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/settings_tabs_media.py:_save_media fallo ignorado: %r", exc)
            # PiP desactivada en caliente: retirar la miniatura visible.
            if "player_pip" in kwargs and not bool(kwargs["player_pip"]):
                try:
                    _exit_pip = getattr(self._ocio, "exit_pip", None)
                    if callable(_exit_pip):
                        _exit_pip()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/settings_tabs_media.py:_save_media fallo ignorado: %r", exc)
            # Salida de audio: aplicarla en caliente al reproductor.
            if "audio_output" in kwargs:
                try:
                    player = getattr(self._ocio, "_player_widget", None)
                    if player is not None:
                        player.set_audio_output(kwargs["audio_output"])
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/settings_tabs_media.py:_save_media fallo ignorado: %r", exc)
            # Cuenta atrás del siguiente episodio: en caliente.
            if "autoplay_countdown_seconds" in kwargs:
                try:
                    player = getattr(self._ocio, "_player_widget", None)
                    if player is not None:
                        player.set_autoplay_countdown(
                            kwargs["autoplay_countdown_seconds"])
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback + log
                    logger.debug("ui/settings_tabs_media.py:_save_media fallo ignorado: %r", exc)
            # Salto rápido: en caliente (embebido + FS).
            if "skip_interval_seconds" in kwargs:
                try:
                    player = getattr(self._ocio, "_player_widget", None)
                    if player is not None:
                        player.set_skip_interval_seconds(
                            kwargs["skip_interval_seconds"])
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback + log
                    logger.debug("ui/settings_tabs_media.py:_save_media fallo ignorado: %r", exc)
            # Inhibición de bloqueo/suspensión: en caliente.
            if "idle_inhibit_mode" in kwargs:
                try:
                    player = getattr(self._ocio, "_player_widget", None)
                    if player is not None:
                        player.set_idle_inhibit_mode(kwargs["idle_inhibit_mode"])
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback + log
                    logger.debug("ui/settings_tabs_media.py:_save_media fallo ignorado: %r", exc)
            # Volumen inicial: en caliente sobre el reproductor.
            if "volume" in kwargs:
                try:
                    player = getattr(self._ocio, "_player_widget", None)
                    if player is not None:
                        player.set_volume_percent(kwargs["volume"])
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback + log
                    logger.debug("ui/settings_tabs_media.py:_save_media fallo ignorado: %r", exc)
            # Idiomas preferidos de pistas: reaplicar sobre lo que suena.
            if "audio_language" in kwargs or "subtitle_preference" in kwargs:
                try:
                    player = getattr(self._ocio, "_player_widget", None)
                    if player is not None:
                        _media_cfg = self._config.get("media") if isinstance(
                            getattr(self, "_config", None), dict) else None
                        if not isinstance(_media_cfg, dict):
                            _media_cfg = {}
                        player.set_preferred_track_languages(
                            kwargs.get("audio_language", _media_cfg.get("audio_language", "")),
                            kwargs.get(
                                "subtitle_preference",
                                _media_cfg.get("subtitle_preference", "auto")),
                        )
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback + log
                    logger.debug("ui/settings_tabs_media.py:_save_media fallo ignorado: %r", exc)
            # Cola musical: aplicar modos en caliente a Ocio.
            if "music_shuffle" in kwargs:
                try:
                    setter = getattr(self._ocio, "_music_set_shuffle", None)
                    if callable(setter):
                        setter(bool(kwargs["music_shuffle"]))
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/settings_tabs_media.py:_save_media fallo ignorado: %r", exc)
            if "music_repeat" in kwargs:
                try:
                    setter = getattr(self._ocio, "_music_set_repeat", None)
                    if callable(setter):
                        setter(str(kwargs["music_repeat"]))
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/settings_tabs_media.py:_save_media fallo ignorado: %r", exc)
            if "music_ambient" in kwargs:
                try:
                    setter = getattr(self._ocio, "_music_set_ambient", None)
                    if callable(setter):
                        setter(bool(kwargs["music_ambient"]))
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/settings_tabs_media.py:_save_media fallo ignorado: %r", exc)
            if "music_mini_player" in kwargs:
                try:
                    win = self._ocio.window() if self._ocio is not None else None
                    refresh = getattr(win, "_on_music_playback_state", None)
                    if callable(refresh):
                        refresh(getattr(win, "_music_last_payload", {}) or {})
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/settings_tabs_media.py:_save_media fallo ignorado: %r", exc)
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
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/settings_tabs_media.py:_on_scan_startup_toggled fallo ignorado: %r", exc)

    def _notify_music_folder_changed(self) -> None:
        """Avisa a Ocio del cambio de carpeta de música (sin escanear)."""
        try:
            if self._ocio is not None:
                fn = getattr(self._ocio, "_music_folder_changed", None)
                if callable(fn):
                    fn()
            self.media_status.setText(
                "Carpeta de música actualizada. Pulsa «Buscar música "
                "nueva» en la página Música para escanearla.")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug(
                "ui/settings_tabs_media.py:_notify_music_folder_changed fallo ignorado: %r", exc)

    def _trigger_scan(self) -> None:
        if self._ocio is None:
            self.media_status.setText("Ocio no disponible en este momento.")
            return
        try:
            started = self._ocio._start_scan()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_media.py:_trigger_scan fallo ignorado: %r", exc)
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
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_media.py:_trigger_scan fallo ignorado: %r", exc)

    def _on_scan_now(self) -> None:
        if self._ocio is None:
            self.media_status.setText("Ocio no disponible en este momento.")
            return
        try:
            started = self._ocio._start_scan()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_media.py:_on_scan_now fallo ignorado: %r", exc)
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
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_media.py:_on_scan_now fallo ignorado: %r", exc)

    def _on_posters_now(self) -> None:
        if self._ocio is None:
            self.media_status.setText("Ocio no disponible en este momento.")
            return
        # Cerrar este diálogo antes de abrir el selector de portadas para
        # evitar modales anidados; la descarga sigue en Ocio.
        try:
            self.accept()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_media.py:_on_posters_now fallo ignorado: %r", exc)
        try:
            self._ocio._download_missing_posters()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_media.py:_on_posters_now fallo ignorado: %r", exc)

    def _refresh_media_from_config(self, cfg: dict[str, Any]) -> None:
        media = cfg.get("media")
        if not isinstance(media, dict):
            media = {}
        self.movies_edit.setText(str(media.get("movies_folder") or ""))
        self.series_edit.setText(str(media.get("series_folder") or ""))
        try:
            self.music_edit.setText(str(media.get("music_folder") or ""))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_media.py:_refresh_media_from_config fallo ignorado: %r", exc)
        try:
            self._sync_downloads_list(media.get("download_folders", []))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/settings_tabs_media.py:_refresh_media_from_config fallo ignorado: %r", exc)
        self.chk_scan_startup.setChecked(bool(media.get("scan_on_startup", True)))
