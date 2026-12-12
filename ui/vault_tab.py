"""Password vault tab: unlock UI, credential table and actions."""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QFontDatabase
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.vault_manager import (
    VaultCorruptedError,
    VaultError,
    VaultLockedError,
    VaultManager,
    WrongMasterPasswordError,
)
from ui.theme import DANGER, SUCCESS, TEXT_FAINT, TEXT_MUTED, WARNING_BG, WARNING_BORDER
from ui.vault_dialogs import CredentialDialog, MasterPasswordDialog

try:
    from shiboken6 import isValid as _is_qt_valid
except ImportError:  # pragma: no cover - PySide siempre incluye shiboken
    _is_qt_valid = None  # type: ignore[assignment]


def _receiver_alive(widget: object) -> bool:
    """True si el objeto C++ Qt del receptor sigue vivo.

    Uso justificado y acotado a callbacks diferidos de VaultTab
    (timer de arranque y continuaciones tras diálogos modales): un
    ``exec()`` bombea un bucle anidado que puede entregar un
    ``deleteLater`` pendiente y destruir la pestaña a mitad de
    ``_startup``. Sin widgets válidos no hay nada que mostrar.
    """
    return _is_qt_valid is None or bool(_is_qt_valid(widget))

MASKED_PASSWORD = "\u2022" * 10
HEADERS = ["Servicio / Sitio", "Usuario / Email", "Contraseña"]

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


class TmdbKeyInputDialog(QDialog):
    """Diálogo de entrada oculta para la clave TMDB (Fase 2D.2-b).

    Texto siempre oculto por defecto (``QLineEdit.Password``) con opción
    de mostrar temporalmente. Valida que la entrada no esté vacía ni
    contenga solo espacios. Nunca muestra una clave preexistente.
    """

    def __init__(
        self,
        parent: QWidget | None = None,
        title: str = "Configurar clave TMDB",
    ):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self.setMinimumWidth(440)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 18)
        layout.setSpacing(12)

        heading = QLabel(title)
        heading.setObjectName("heading")
        layout.addWidget(heading)

        info = QLabel(
            "La clave se guarda solo en la bóveda cifrada. "
            "No se muestra ni se envía a ningún servicio."
        )
        info.setWordWrap(True)
        info.setObjectName("subheading")
        layout.addWidget(info)

        form = QFormLayout()
        form.setSpacing(9)
        self.key_edit = QLineEdit()
        self.key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.key_edit.setPlaceholderText("Pega aquí la clave TMDB")
        self.key_edit.setClearButtonEnabled(True)
        self.key_edit.setMaxLength(512)
        form.addRow("Clave TMDB", self.key_edit)
        layout.addLayout(form)

        self.show_check = QCheckBox("Mostrar temporalmente")
        self.show_check.toggled.connect(self._toggle_visibility)
        layout.addWidget(self.show_check)

        self.error_label = QLabel("")
        self.error_label.setWordWrap(True)
        self.error_label.setStyleSheet(f"color: {DANGER}; font-size: 12px;")
        self.error_label.setVisible(False)
        layout.addWidget(self.error_label)

        self.key_edit.textChanged.connect(self._clear_error)

        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save
            | QDialogButtonBox.StandardButton.Cancel
        )
        save_button = self.buttons.button(QDialogButtonBox.StandardButton.Save)
        save_button.setText("Guardar")
        save_button.setObjectName("primaryButton")
        save_button.setDefault(True)
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(
            "Cancelar"
        )
        self.buttons.accepted.connect(self._validate)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

        self.key_edit.setFocus()

    def _toggle_visibility(self, visible: bool) -> None:
        self.key_edit.setEchoMode(
            QLineEdit.EchoMode.Normal if visible else QLineEdit.EchoMode.Password
        )

    def _clear_error(self) -> None:
        if self.error_label.isVisible():
            self.error_label.clear()
            self.error_label.setVisible(False)

    def _show_error(self, message: str) -> None:
        self.error_label.setText(message)
        self.error_label.setVisible(True)

    def _validate(self) -> None:
        if not self.key_edit.text().strip():
            self._show_error("La clave no puede estar vacía.")
            self.key_edit.setFocus()
            return
        self.accept()

    def key(self) -> str:
        """Devuelve la entrada saneada (sin espacios extremos)."""
        return self.key_edit.text().strip()


def _format_backup_size(size: int | None) -> str:
    """Tamaño legible para la tabla de copias (sin precisión falsa)."""
    try:
        from core.storage_info import format_bytes
    except Exception:
        return "—"
    try:
        return format_bytes(size)
    except Exception:
        return "—"


def _format_backup_date(info: object) -> str:
    """Fecha UTC legible o '—' (nunca localiza ni inventa)."""
    created = getattr(info, "created_at", None)
    if created is None:
        return "—"
    try:
        return created.strftime("%Y-%m-%d %H:%M UTC")
    except Exception:
        return "—"


_BACKUP_STATUS_TEXT = {
    "ok": "Estructura correcta",
    "corrupt": "Dañada",
    "incompatible": "Incompatible",
    "unchecked": "Sin verificar",
}


class BackupRestoreDialog(QDialog):
    """Gestiona copias de seguridad: lista, verifica y restaura (F1).

    Solo lectura salvo restauración. La restauración exige bóveda
    bloqueada y se aborta en caso contrario; pide confirmación explícita
    y la contraseña DE LA COPIA (nunca se asume la actual ni se guarda).
    No muestra información sensible: solo nombre, fecha, tamaño y estado.
    """

    def __init__(self, vault: VaultManager, parent: QWidget | None = None):
        super().__init__(parent)
        self.vault = vault
        self.setWindowTitle("Copias de seguridad de la bóveda")
        self.setModal(True)
        self.setMinimumWidth(620)
        self.setMinimumHeight(420)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(10)

        title = QLabel("Copias de seguridad")
        title.setObjectName("heading")
        layout.addWidget(title)

        info = QLabel(
            "Restaurar sustituye la bóveda actual (se crea antes una copia "
            "previa automáticamente). La contraseña de la copia se comprobará "
            "antes de sustituir nada; la necesitarás después para desbloquear. "
            "Las copias dañadas o incompatibles no se pueden restaurar."
        )
        info.setWordWrap(True)
        info.setObjectName("subheading")
        layout.addWidget(info)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(
            ["Nombre", "Fecha", "Tamaño", "Estado"]
        )
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.TextElideMode.ElideRight)
        header = self.table.horizontalHeader()
        header.setHighlightSections(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.table.itemSelectionChanged.connect(self._update_buttons)
        layout.addWidget(self.table, 1)

        self.empty_label = QLabel("Aún no hay copias de seguridad.")
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_label.setObjectName("muted")
        layout.addWidget(self.empty_label)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.btn_refresh = QPushButton("Actualizar")
        self.btn_refresh.setToolTip("Vuelve a listar y verificar las copias.")
        self.btn_refresh.clicked.connect(self.refresh)
        row.addWidget(self.btn_refresh)

        self.btn_verify = QPushButton("Verificar")
        self.btn_verify.setToolTip(
            "Comprueba la copia seleccionada (estructura y formato)."
        )
        self.btn_verify.clicked.connect(self._verify_selected)
        row.addWidget(self.btn_verify)

        self.btn_folder = QPushButton("Abrir carpeta")
        self.btn_folder.setToolTip("Abre la carpeta de copias en el explorador.")
        self.btn_folder.clicked.connect(self._open_folder)
        row.addWidget(self.btn_folder)
        row.addStretch(1)
        layout.addLayout(row)

        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        self.status_label.setObjectName("muted")
        layout.addWidget(self.status_label)

        bottom = QHBoxLayout()
        bottom.addStretch(1)
        self.btn_restore = QPushButton("Restaurar copia…")
        self.btn_restore.setObjectName("dangerButton")
        self.btn_restore.setToolTip(
            "Sustituye la bóveda actual por la copia seleccionada "
            "(requiere bóveda bloqueada)."
        )
        self.btn_restore.clicked.connect(self._restore_selected)
        bottom.addWidget(self.btn_restore)

        self.btn_close = QPushButton("Cerrar")
        self.btn_close.clicked.connect(self.reject)
        self.btn_close.setDefault(True)
        bottom.addWidget(self.btn_close)
        layout.addLayout(bottom)

        self._infos: list = []
        self.refresh()

    # -- datos ---------------------------------------------------------
    def _backup_dir(self):  # type: ignore[no-untyped-def]
        from core.vault_backup import backup_dir_for_vault

        return backup_dir_for_vault(self.vault.vault_path)

    def refresh(self) -> None:
        """Re-lista y verifica estructuralmente (sin contraseña)."""
        from core.vault_backup import list_backups

        try:
            infos = list_backups(self._backup_dir(), verify=True)
        except Exception:
            infos = []
        self._infos = list(infos)
        self._rebuild()
        if not self._infos:
            self._set_status("Aún no hay copias de seguridad.")
        else:
            self._set_status(f"{len(self._infos)} copia(s).")

    def _rebuild(self) -> None:
        self.table.blockSignals(True)
        try:
            self.table.setRowCount(0)
            for info in self._infos:
                row = self.table.rowCount()
                self.table.insertRow(row)
                path = getattr(info, "path", None)
                name = path.name if path is not None else "—"
                name_item = QTableWidgetItem(name)
                name_item.setToolTip(name)
                self.table.setItem(row, 0, name_item)
                self.table.setItem(row, 1, QTableWidgetItem(_format_backup_date(info)))
                self.table.setItem(
                    row, 2, QTableWidgetItem(_format_backup_size(getattr(info, "size", None)))
                )
                status = str(getattr(info, "status", "unchecked"))
                self.table.setItem(
                    row, 3, QTableWidgetItem(_BACKUP_STATUS_TEXT.get(status, status))
                )
        finally:
            self.table.blockSignals(False)
        self.empty_label.setVisible(not self._infos)
        self.table.setVisible(bool(self._infos))
        self._update_buttons()

    def _selected_info(self):  # type: ignore[no-untyped-def]
        row = self.table.currentRow()
        if 0 <= row < len(self._infos):
            return self._infos[row]
        return None

    def _set_status(self, message: str) -> None:
        self.status_label.setText(message)

    def _update_buttons(self) -> None:
        info = self._selected_info()
        has_selection = info is not None
        self.btn_verify.setEnabled(has_selection)
        # Solo las copias correctas pueden restaurarse.
        self.btn_restore.setEnabled(
            has_selection and str(getattr(info, "status", "")) == "ok"
        )

    # -- acciones ------------------------------------------------------
    def _verify_selected(self) -> None:
        from core.vault_backup import verify_backup

        info = self._selected_info()
        if info is None:
            return
        try:
            checked = verify_backup(info.path)
        except Exception as exc:
            self._set_status(f"No se pudo verificar: {exc}")
            return
        # Refresca el estado de la fila sin re-listar todo.
        try:
            index = self._infos.index(info)
            self._infos[index] = checked
        except ValueError:
            pass
        self._rebuild()
        status = str(getattr(checked, "status", "unchecked"))
        name = getattr(getattr(checked, "path", None), "name", "—")
        if status == "ok":
            self._set_status(f"«{name}»: estructura correcta. La contraseña "
                             "se comprobará al restaurar.")
        elif status == "incompatible":
            self._set_status(f"«{name}»: versión no soportada; no restaurable.")
        else:
            self._set_status(f"«{name}»: dañada; no restaurable.")

    def _open_folder(self) -> None:
        try:
            directory = self._backup_dir()
            directory.mkdir(parents=True, exist_ok=True)
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(directory)))
        except Exception as exc:
            self._set_status(f"No se pudo abrir la carpeta: {exc}")

    def _restore_selected(self) -> None:
        info = self._selected_info()
        if info is None:
            return
        if str(getattr(info, "status", "")) != "ok":
            QMessageBox.warning(
                self,
                "No restaurable",
                "Solo se pueden restaurar copias con estructura "
                "«Estructura correcta». La contraseña se comprobará "
                "antes de sustituir nada.",
            )
            return
        if self.vault.is_unlocked:
            QMessageBox.warning(
                self,
                "Bóveda desbloqueada",
                "Bloquea la bóveda antes de restaurar una copia. "
                "La restauración solo se permite con la bóveda bloqueada.",
            )
            return
        name = getattr(getattr(info, "path", None), "name", "la copia")
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Restaurar copia de seguridad")
        box.setText(f"¿Restaurar «{name}»?")
        box.setInformativeText(
            "Esta operación sustituye la bóveda actual.\n"
            "· Se creará primero una copia previa automáticamente.\n"
            "· Necesitarás la contraseña maestra DE ESA COPIA para "
            "desbloquearla después (puede ser distinta de la actual)."
        )
        restore_button = box.addButton(
            "Restaurar", QMessageBox.ButtonRole.DestructiveRole
        )
        cancel_button = box.addButton(
            "Cancelar", QMessageBox.ButtonRole.RejectRole
        )
        box.setDefaultButton(cancel_button)
        box.exec()
        if box.clickedButton() is not restore_button:
            return
        password, ok = QInputDialog.getText(
            self,
            "Contraseña de la copia",
            "Introduce la contraseña maestra DE LA COPIA seleccionada "
            "(no se guarda):",
            QLineEdit.EchoMode.Password,
        )
        if not ok:
            return
        if not password:
            QMessageBox.warning(
                self,
                "Contraseña vacía",
                "Introduce la contraseña de la copia para continuar.",
            )
            return
        try:
            pre_path = self.vault.restore_from_backup(info.path, password)
        except WrongMasterPasswordError:
            QMessageBox.warning(
                self,
                "Contraseña incorrecta",
                "La contraseña no corresponde a esta copia. "
                "No se ha modificado nada.",
            )
            return
        except (VaultCorruptedError, VaultError) as exc:
            QMessageBox.critical(self, "No se pudo restaurar", str(exc))
            return
        finally:
            # La contraseña solo vive en este ámbito; se suelta aquí.
            try:
                del password
            except NameError:
                pass
        if pre_path is not None:
            self._set_status(
                f"Copia restaurada. Copia previa: {pre_path.name}. "
                "Desbloquea con la contraseña de la copia."
            )
        else:
            self._set_status(
                "Copia restaurada. Desbloquea con la contraseña de la copia."
            )
        QMessageBox.information(
            self,
            "Copia restaurada",
            "La bóveda se ha restaurado y sigue bloqueada.\n"
            "Desbloquéala con la contraseña maestra DE LA COPIA.",
        )
        self.accept()


class VaultTab(QWidget):
    """Local encrypted password manager."""

    vaultStateChanged = Signal(bool)
    # Fase 2D.2-c: avisa de guardar/sustituir/eliminar clave TMDB con
    # éxito. Solo comunica existencia (bool), nunca la clave ni datos
    # sensibles. No se emite al cancelar, al fallar ni en consultas.
    tmdbKeyStateChanged = Signal(bool)

    def __init__(
        self,
        vault: VaultManager | None = None,
        parent: QWidget | None = None,
        tmdb_store: object | None = None,
    ):
        super().__init__(parent)
        # Fase 2D.2-a: inyección explícita sin truthiness. No se crea
        # ningún TmdbKeyStore ni VaultManager adicional aquí.
        if vault is None:
            self.vault = VaultManager()
        else:
            self.vault = vault
        self._tmdb_store: object | None = tmdb_store
        if self._tmdb_store is not None:
            store_vault = getattr(self._tmdb_store, "vault", None)
            if store_vault is not self.vault:
                raise ValueError(
                    "El TmdbKeyStore inyectado no está asociado "
                    "al VaultManager compartido."
                )
        self._entries: dict[str, dict[str, str]] = {}
        self._startup_done = False
        # Fase 2B: último estado emitido por vaultStateChanged (None = aún
        # no emitido). Solo se emite ante transiciones reales.
        self._vault_state_emitted: bool | None = None
        # Fase 2D.2-c: último estado de clave comunicado (informativo).
        self._tmdb_key_state_emitted: bool | None = None

        self._status_timer = QTimer(self)
        self._status_timer.setSingleShot(True)
        self._status_timer.timeout.connect(self._clear_status)

        self._copy_timer = QTimer(self)
        self._copy_timer.setSingleShot(True)
        self._copy_timer.timeout.connect(self._reset_copy_button)

        # Fase 1 (F3): un único temporizador de inactividad con padre Qt.
        # Se (re)inicia solo ante actividad real con la bóveda desbloqueada
        # y se detiene al bloquear o en cleanup(). Sin vigilancia externa.
        self._autolock_timer = QTimer(self)
        self._autolock_timer.setSingleShot(True)
        self._autolock_timer.timeout.connect(self._on_autolock_timeout)
        self._autolock_enabled = False
        self._autolock_minutes = 10
        self._autolock_notice = False

        self._build_ui()
        # Estabilidad Qt (Etapa 1): arranque diferido con temporizador
        # propio. El anterior ``QTimer.singleShot(0, self._startup)``
        # estático no pertenece al árbol Qt: si la pestaña se destruía
        # antes del disparo, el callback pendiente se ejecutaba sobre el
        # C++ ya eliminado (RuntimeError en setCurrentIndex). Con padre
        # ``self``, Qt cancela el timeout al destruir la pestaña.
        self._startup_timer = QTimer(self)
        self._startup_timer.setSingleShot(True)
        self._startup_timer.timeout.connect(self._startup)
        self._startup_timer.start(0)

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)

        header = QHBoxLayout()
        header.setSpacing(12)

        titles = QVBoxLayout()
        titles.setSpacing(2)
        heading = QLabel("Gestor de contraseñas")
        heading.setObjectName("heading")
        subtitle = QLabel("Bóveda local cifrada con Fernet · PBKDF2-SHA256")
        subtitle.setObjectName("subheading")
        titles.addWidget(heading)
        titles.addWidget(subtitle)

        header.addLayout(titles)
        header.addStretch(1)

        # Fase 1 (F3): estado visible del bloqueo automático.
        self.autolock_label = QLabel("")
        self.autolock_label.setObjectName("muted")
        self.autolock_label.setToolTip(
            "Configurable en Ajustes → General → Bloqueo automático."
        )
        header.addWidget(self.autolock_label)

        self.btn_lock = QPushButton("Bloquear")
        self.btn_lock.setEnabled(False)
        self.btn_lock.clicked.connect(self.lock_vault)
        header.addWidget(self.btn_lock)

        layout.addLayout(header)

        self.stack = QStackedWidget()
        self.stack.addWidget(self._build_locked_page())
        self.stack.addWidget(self._build_unlocked_page())
        layout.addWidget(self.stack, 1)

        self._refresh_locked_state()
        self._update_buttons()

    def _build_locked_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addStretch(1)

        card = QFrame()
        card.setObjectName("panel")
        card.setMaximumWidth(560)
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(34, 30, 34, 30)
        card_layout.setSpacing(12)

        title = QLabel("Bóveda bloqueada")
        title.setObjectName("heading")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        card_layout.addWidget(title)

        description = QLabel(
            "Las credenciales están cifradas en disco. Introduce la contraseña "
            "maestra para cargarlas en memoria durante esta sesión."
        )
        description.setObjectName("subheading")
        description.setWordWrap(True)
        description.setAlignment(Qt.AlignmentFlag.AlignCenter)
        card_layout.addWidget(description)

        self.locked_info = QLabel("")
        self.locked_info.setObjectName("muted")
        self.locked_info.setWordWrap(True)
        self.locked_info.setAlignment(Qt.AlignmentFlag.AlignCenter)
        card_layout.addWidget(self.locked_info)

        button_row = QHBoxLayout()
        button_row.addStretch(1)
        self.btn_unlock = QPushButton("Desbloquear bóveda")
        self.btn_unlock.setObjectName("primaryButton")
        self.btn_unlock.setMinimumWidth(210)
        self.btn_unlock.clicked.connect(self._unlock_or_create)
        button_row.addWidget(self.btn_unlock)
        button_row.addStretch(1)
        card_layout.addLayout(button_row)

        # Fase 1 (F1): la restauración solo se permite con la bóveda
        # bloqueada, por eso vive aquí (y también en la tarjeta de copias
        # de la vista desbloqueada, que exige bloquear primero).
        restore_row = QHBoxLayout()
        restore_row.addStretch(1)
        self.btn_restore_backup = QPushButton("Restaurar copia de seguridad…")
        self.btn_restore_backup.setToolTip(
            "Restaura la bóveda desde una copia local verificada."
        )
        self.btn_restore_backup.clicked.connect(self._open_backup_manager)
        restore_row.addWidget(self.btn_restore_backup)
        restore_row.addStretch(1)
        card_layout.addLayout(restore_row)

        layout.addWidget(card, alignment=Qt.AlignmentFlag.AlignHCenter)
        layout.addStretch(1)
        return page

    def _build_unlocked_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)

        self.btn_add = QPushButton("Añadir credencial")
        self.btn_add.setObjectName("primaryButton")
        self.btn_add.clicked.connect(self._add_entry)
        toolbar.addWidget(self.btn_add)

        self.btn_copy = QPushButton("Copiar")
        self.btn_copy.clicked.connect(self._copy_password)
        toolbar.addWidget(self.btn_copy)

        self.btn_delete = QPushButton("Eliminar")
        self.btn_delete.setObjectName("dangerButton")
        self.btn_delete.clicked.connect(self._delete_entry)
        toolbar.addWidget(self.btn_delete)

        toolbar.addStretch(1)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Buscar servicio o usuario...")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setMaximumWidth(260)
        self.search_edit.textChanged.connect(self._apply_filter)
        self.search_edit.textChanged.connect(self._on_user_activity)
        toolbar.addWidget(self.search_edit)

        self.show_check = QCheckBox("Mostrar contraseñas")
        self.show_check.toggled.connect(self._update_password_column)
        self.show_check.toggled.connect(self._on_user_activity_toggled)
        toolbar.addWidget(self.show_check)

        layout.addLayout(toolbar)

        self.protection_banner = QLabel("")
        self.protection_banner.setWordWrap(True)
        self.protection_banner.setVisible(False)
        self.protection_banner.setStyleSheet(
            f"background: {WARNING_BG}; color: #ffd479; font-size: 12px; "
            f"padding: 8px 10px; border: 1px solid {WARNING_BORDER};"
        )
        layout.addWidget(self.protection_banner)

        layout.addWidget(self._build_tmdb_card())
        layout.addWidget(self._build_backup_card())

        self.empty_label = QLabel("Aún no hay credenciales guardadas.")
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_label.setStyleSheet(
            f"color: {TEXT_FAINT}; font-size: 14px; padding: 24px 0;"
        )
        layout.addWidget(self.empty_label)

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(HEADERS)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.table.itemSelectionChanged.connect(self._update_buttons)
        self.table.itemSelectionChanged.connect(self._on_user_activity_selected)

        header = self.table.horizontalHeader()
        header.setHighlightSections(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(2, 240)

        layout.addWidget(self.table, 1)

        footer = QHBoxLayout()
        self.count_label = QLabel("")
        self.count_label.setObjectName("muted")
        footer.addWidget(self.count_label)
        footer.addStretch(1)
        self.status_label = QLabel("")
        self.status_label.setObjectName("muted")
        footer.addWidget(self.status_label)
        layout.addLayout(footer)

        return page

    # ------------------------------------------------------------------
    # Tarjeta TMDB (Fase 2D.2-a: solo consulta y presentación)
    # ------------------------------------------------------------------
    def _build_tmdb_card(self) -> QWidget:
        """Construye la tarjeta compacta de estado TMDB (página desbloqueada).

        Etiqueta de estado, descripción breve, botón Reintentar, botones
        de gestión (configurar/sustituir/eliminar) con entrada oculta y
        aviso de compatibilidad. Reutiliza el estilo ``panel`` existente.
        """
        card = QFrame()
        card.setObjectName("panel")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(14, 12, 14, 12)
        card_layout.setSpacing(6)

        title = QLabel("Clave TMDB para Ocio")
        title.setObjectName("heading")
        card_layout.addWidget(title)

        description = QLabel(
            "Gestiona la disponibilidad de las funciones online "
            "de películas y series."
        )
        description.setObjectName("subheading")
        description.setWordWrap(True)
        card_layout.addWidget(description)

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
        card_layout.addLayout(row)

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
        card_layout.addLayout(actions)

        self.tmdb_compat_label = QLabel(TMDB_COMPAT_WARNING)
        self.tmdb_compat_label.setObjectName("muted")
        self.tmdb_compat_label.setWordWrap(True)
        card_layout.addWidget(self.tmdb_compat_label)

        # Fase 2E.3.7: migración voluntaria (solo oferta si desbloqueada).
        self.migration_label = QLabel("")
        self.migration_label.setObjectName("muted")
        self.migration_label.setWordWrap(True)
        self.migration_label.setVisible(False)
        card_layout.addWidget(self.migration_label)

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
        card_layout.addLayout(mig_row)

        return card

    # ------------------------------------------------------------------
    # Tarjeta de copias de seguridad (Fase 1, F1: solo consulta y acceso)
    # ------------------------------------------------------------------
    def _build_backup_card(self) -> QWidget:
        """Tarjeta compacta con el estado del backup automático (F1).

        No restaura desde aquí cuando la bóveda está desbloqueada: el
        diálogo exige bloqueo. Muestra el último resultado, permite abrir
        el gestor (listar/verificar) y la carpeta de copias.
        """
        card = QFrame()
        card.setObjectName("panel")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(14, 12, 14, 12)
        card_layout.setSpacing(6)

        title = QLabel("Copias de seguridad")
        title.setObjectName("heading")
        card_layout.addWidget(title)

        description = QLabel(
            "Copias automáticas locales cifradas tras cada guardado. "
            "La restauración requiere la bóveda bloqueada."
        )
        description.setObjectName("subheading")
        description.setWordWrap(True)
        card_layout.addWidget(description)

        self.backup_status_label = QLabel("Sin copias todavía.")
        self.backup_status_label.setObjectName("muted")
        self.backup_status_label.setWordWrap(True)
        card_layout.addWidget(self.backup_status_label)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.btn_backups = QPushButton("Gestionar copias…")
        self.btn_backups.setToolTip(
            "Lista, verifica y restaura copias (restaurar exige bloqueo)."
        )
        self.btn_backups.clicked.connect(self._open_backup_manager)
        row.addWidget(self.btn_backups)

        self.btn_backup_folder = QPushButton("Abrir carpeta")
        self.btn_backup_folder.setToolTip(
            "Abre la carpeta local de copias en el explorador."
        )
        self.btn_backup_folder.clicked.connect(self._open_backup_folder)
        row.addWidget(self.btn_backup_folder)
        row.addStretch(1)
        card_layout.addLayout(row)

        return card

    def refresh_backup_status(self) -> None:
        """Actualiza la etiqueta con el último resultado (sin secretos)."""
        label = getattr(self, "backup_status_label", None)
        if label is None:
            return
        try:
            message = self.vault.last_backup_message
        except Exception:
            message = "Sin copias todavía."
        try:
            label.setText(str(message))
            label.setToolTip("")
        except RuntimeError:
            pass

    def _open_backup_manager(self) -> None:
        """Abre el gestor de copias (lista/verifica/restaura)."""
        if not _receiver_alive(self):
            return
        try:
            dialog = BackupRestoreDialog(self.vault, self)
            dialog.exec()
        except Exception as exc:
            QMessageBox.warning(
                self, "Copias de seguridad", f"No se pudo abrir el gestor: {exc}"
            )
            return
        # Tras una restauración la vista debe reflejar el bloqueo.
        try:
            self.sync_vault_view()
            self.refresh_backup_status()
        except Exception:
            pass

    def _open_backup_folder(self) -> None:
        """Abre la carpeta local de copias (compatible Qt)."""
        try:
            from core.vault_backup import backup_dir_for_vault

            directory = backup_dir_for_vault(self.vault.vault_path)
            directory.mkdir(parents=True, exist_ok=True)
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(directory)))
        except Exception as exc:
            QMessageBox.warning(
                self, "Copias de seguridad", f"No se pudo abrir la carpeta: {exc}"
            )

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
        if store is None or not self.vault.is_unlocked:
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
        if store is None or not self.vault.is_unlocked:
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

    def _on_migrate_legacy_key(self) -> None:
        """2E.3.7: migración voluntaria con confirmación explícita."""
        store = self._tmdb_store
        if store is None or not self.vault.is_unlocked:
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
            result = migrate_legacy_key(self.vault, store, CONFIG_FILE)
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
            self._flash_status(f"Clave migrada a la bóveda.{resumed}")
            QMessageBox.information(
                self,
                "Migración completada",
                f"Clave migrada a la bóveda.{resumed}{detail}{warn}",
            )
            self._restart_autolock()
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
            try:
                if result.backup_path is not None:
                    extra = f"\nCopia: {result.backup_path.name}"
            except Exception:
                pass
            QMessageBox.critical(
                self, "Migración", f"No se pudo completar.{extra}"
            )
        try:
            self._flash_status("Migración no completada.", DANGER)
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
        if store is None or not self.vault.is_unlocked:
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
        self._flash_status("Clave TMDB guardada en la bóveda.")
        self._restart_autolock()

    def _on_tmdb_delete(self) -> None:
        """Elimina la clave TMDB tras confirmación explícita."""
        store = self._tmdb_store
        if store is None or not self.vault.is_unlocked:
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
            self._flash_status(
                "Clave TMDB eliminada. Ocio funciona en modo local."
            )
        else:
            self._flash_status("La clave ya no existía.", DANGER)
        self._restart_autolock()

    def showEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().showEvent(event)
        # Al volver a la pestaña Bóveda se sincroniza la vista con el
        # estado real del gestor (sin diálogos ni red) y se refresca
        # el estado TMDB. Corrige la vista obsoleta: un desbloqueo
        # externo tras ``_startup`` dejaba ``stack==0`` con
        # ``vault.is_unlocked==True``.
        try:
            self.sync_vault_view()
        except Exception:
            pass
        try:
            self.refresh_tmdb_status()
        except Exception:
            pass
        # Fase 1 (F3): recoge cambios de Ajustes sin reabrir la pestaña.
        try:
            self.refresh_autolock_settings()
        except Exception:
            pass

    def sync_vault_view(self) -> None:
        """Sincroniza la vista con ``vault.is_unlocked`` sin dialogar.

        Solo actúa ante desincronización real (evita parpadeos y
        señales duplicadas; ``_emit_vault_state`` ya filtra
        transiciones). Nunca abre diálogos ni toca red: es seguro
        llamarlo desde ``showEvent`` o al cambiar de pestaña.
        """
        if not _receiver_alive(self):
            return
        if self.vault.is_unlocked:
            if self.stack.currentIndex() != 1:
                self._show_unlocked()
        else:
            if self.stack.currentIndex() != 0:
                self._show_locked()

    # ------------------------------------------------------------------
    # Startup / lock state
    # ------------------------------------------------------------------
    def _startup(self) -> None:
        # Guarda de validez: el timer (o llamadas manuales en tests)
        # puede alcanzar este punto con el C++ ya destruido. Ver
        # _receiver_alive para la justificación.
        if not _receiver_alive(self):
            return
        if self._startup_done:
            # Callback programado duplicado: no re-preguntar. Solo
            # sincronizar la vista si la bóveda ya está desbloqueada.
            if self.vault.is_unlocked:
                self._show_unlocked()
            return
        self._startup_done = True
        if self.vault.is_unlocked:
            self._show_unlocked()
            return
        if self.vault.exists:
            unlocked = self._unlock_loop()
        else:
            unlocked = self._create_loop()

        if unlocked:
            self._show_unlocked()
        else:
            self._show_locked()

    def _unlock_or_create(self) -> None:
        if self.vault.is_unlocked:
            self._show_unlocked()
            return
        if self.vault.exists:
            unlocked = self._unlock_loop()
        else:
            unlocked = self._create_loop()
        if unlocked:
            self._show_unlocked()

    def _unlock_loop(self) -> bool:
        while True:
            dialog = MasterPasswordDialog(MasterPasswordDialog.MODE_UNLOCK, self)
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return False
            try:
                self.vault.unlock(dialog.password())
                return True
            except WrongMasterPasswordError:
                # Aviso explícito de reintento: tras aceptar se reabre el
                # diálogo con el campo vacío y enfocado. Sin la contraseña
                # en el texto, sin cambiar el resto de errores del flujo.
                QMessageBox.warning(
                    self,
                    "Contraseña incorrecta",
                    "La contraseña maestra no es correcta. "
                    "Pulsa Aceptar para intentarlo de nuevo.",
                )
            except VaultCorruptedError as exc:
                QMessageBox.critical(self, "Bóveda dañada", str(exc))
                return False
            except VaultError as exc:
                QMessageBox.critical(self, "No se pudo desbloquear", str(exc))
                return False

    def _create_loop(self) -> bool:
        dialog = MasterPasswordDialog(MasterPasswordDialog.MODE_CREATE, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return False
        try:
            self.vault.create(dialog.password())
            return True
        except VaultError as exc:
            QMessageBox.critical(self, "No se pudo crear la bóveda", str(exc))
            return False

    def _emit_vault_state(self, unlocked: bool) -> None:
        """Emite vaultStateChanged solo ante una transición real.

        Fase 2B: la señal comunica estado, no realiza operaciones de red.
        No ejecuta migraciones ni toca tmdb_api_key.
        """
        if self._vault_state_emitted is unlocked:
            return
        self._vault_state_emitted = unlocked
        self.vaultStateChanged.emit(unlocked)

    def _emit_tmdb_key_state(self, has_key: bool) -> None:
        """Emite tmdbKeyStateChanged tras una operación de clave con éxito.

        Fase 2D.2-c: se llama solo tras guardar/sustituir/eliminar
        correctos (nunca al cancelar, fallar o consultar). El argumento
        es solo existencia; la clave jamás viaja en señales.
        """
        self._tmdb_key_state_emitted = has_key
        self.tmdbKeyStateChanged.emit(has_key)

    def _show_locked(self) -> None:
        # Se ejecuta tras diálogos modales (bucle anidado que puede
        # haber destruido la pestaña): no tocar widgets muertos.
        if not _receiver_alive(self):
            return
        self.stack.setCurrentIndex(0)
        self.btn_lock.setEnabled(False)
        self._entries.clear()
        self.table.setRowCount(0)
        self.show_check.blockSignals(True)
        self.show_check.setChecked(False)
        self.show_check.blockSignals(False)
        self.search_edit.blockSignals(True)
        self.search_edit.clear()
        self.search_edit.blockSignals(False)
        self._reset_copy_button()
        self.count_label.setText("")
        self._set_status("")
        self._refresh_locked_state()
        self._update_buttons()
        self.refresh_tmdb_status()
        self.refresh_backup_status()
        self.refresh_autolock_settings()
        self._emit_vault_state(False)

    def refresh_protection_banner(self) -> None:
        """Muestra advertencia si la protección del fichero no está verificada.

        Nunca afirma protección: solo aparece cuando ``protection_ok`` es
        False (p. ej. ACL NTFS no aplicable en Windows).
        """
        warning = self.vault.protection_warning
        if warning:
            self.protection_banner.setText(f"⚠️ {warning}")
            self.protection_banner.setVisible(True)
        else:
            self.protection_banner.setVisible(False)

    def _show_unlocked(self) -> None:
        # Igual que _show_locked: continuación tras exec() modal.
        if not _receiver_alive(self):
            return
        self.stack.setCurrentIndex(1)
        self.btn_lock.setEnabled(True)
        self._rebuild_table()
        self.refresh_protection_banner()
        self.refresh_tmdb_status()
        self.refresh_backup_status()
        self.refresh_autolock_settings()
        self._flash_status("Bóveda desbloqueada.")
        self._emit_vault_state(True)

    def _refresh_locked_state(self) -> None:
        path = self.vault.vault_path
        if self.vault.exists:
            self.locked_info.setText(f"Archivo cifrado:\n{path}")
            self.btn_unlock.setText("Desbloquear bóveda")
        else:
            self.locked_info.setText(
                f"Todavía no existe ninguna bóveda.\nSe creará en:\n{path}"
            )
            self.btn_unlock.setText("Crear bóveda")
        # Fase 1 (F3): notificación discreta de un bloqueo automático.
        if getattr(self, "_autolock_notice", False):
            self._autolock_notice = False
            try:
                current = self.locked_info.text()
                self.locked_info.setText(
                    f"{current}\n\nSe ha bloqueado automáticamente por inactividad."
                )
            except RuntimeError:
                pass

    def lock_vault(self) -> None:
        self.vault.lock()
        self._clear_clipboard_best_effort()
        self._show_locked()

    @staticmethod
    def _clear_clipboard_best_effort() -> None:
        """Limpia el portapapeles (la contraseña copiada no queda en X11)."""
        try:
            clipboard = QApplication.clipboard()
            if clipboard is not None:
                clipboard.clear()
        except Exception:
            pass

    def cleanup(self) -> None:
        """Wipe plaintext credentials from memory (called on app shutdown)."""
        self._startup_timer.stop()
        self._status_timer.stop()
        self._copy_timer.stop()
        try:
            self._autolock_timer.stop()
        except RuntimeError:
            pass
        self.vault.lock()
        self._clear_clipboard_best_effort()
        self._emit_vault_state(False)

    # ------------------------------------------------------------------
    # Bloqueo automático por inactividad (Fase 1, F3)
    # ------------------------------------------------------------------
    def refresh_autolock_settings(self) -> None:
        """Relee la configuración y actualiza etiqueta + temporizador.

        Seguro ante config ausente o corrupta: conserva los valores
        vigentes. Llamar tras desbloquear, bloquear y guardar Ajustes.
        """
        try:
            from core.config import (
                AUTOLOCK_DEFAULT_MINUTES,
                load_config,
                sanitize_vault_autolock_settings,
            )

            try:
                config = load_config()
            except Exception:
                config = None
            raw = config.get("vault_autolock") if isinstance(config, dict) else None
            enabled, minutes = sanitize_vault_autolock_settings(raw)
        except Exception:
            return
        self._autolock_enabled = bool(enabled)
        try:
            self._autolock_minutes = int(minutes)
        except (TypeError, ValueError):
            from core.config import AUTOLOCK_DEFAULT_MINUTES as _default

            self._autolock_minutes = _default
        try:
            if self._autolock_enabled:
                self.autolock_label.setText(
                    f"Bloqueo auto: {self._autolock_minutes} min"
                )
            else:
                self.autolock_label.setText("Bloqueo auto: off")
        except RuntimeError:
            pass
        # Realinea el temporizador con la configuración vigente.
        try:
            self._restart_autolock()
        except RuntimeError:
            pass

    def _restart_autolock(self) -> None:
        """Reinicia el contador ante actividad real (Fase 1, F3).

        Solo cuenta con la bóveda desbloqueada y la opción activada.
        Nunca crea temporizadores nuevos: reutiliza el único existente.
        """
        try:
            timer = self._autolock_timer
        except (AttributeError, RuntimeError):
            return
        try:
            timer.stop()
        except RuntimeError:
            return
        if not self._autolock_enabled:
            return
        if not self.vault.is_unlocked:
            return
        try:
            minutes = int(self._autolock_minutes)
        except (TypeError, ValueError):
            return
        if minutes <= 0:
            return
        try:
            timer.start(minutes * 60 * 1000)
        except RuntimeError:
            pass

    def _on_user_activity(self, *_args: object) -> None:
        """Adaptador de señales de actividad (texto/botones/tabla)."""
        self._restart_autolock()

    def _on_user_activity_toggled(self, *_args: object) -> None:
        """Adaptador para señales toggled (muestran/ocultan datos)."""
        self._restart_autolock()

    def _on_user_activity_selected(self) -> None:
        """Adaptador para cambios de selección en la tabla."""
        self._restart_autolock()

    def _on_autolock_timeout(self) -> None:
        """Bloquea al cumplirse el intervalo usando el flujo normal."""
        if not self.vault.is_unlocked:
            return
        # No bloquear con un diálogo modal abierto ni durante una
        # operación protegida: posponer 60 s y volver a comprobar.
        try:
            if QApplication.activeModalWidget() is not None:
                self._autolock_timer.start(60 * 1000)
                return
        except RuntimeError:
            return
        # No bloquear mientras hay vídeo en pantalla completa: aunque el
        # usuario lleve inactivo más que el intervalo, está viendo algo y
        # no quiere que la bóveda le pida contraseña al salir del cine.
        # Se pospone 60 s (como con modales) y se reevalúa al salir de FS.
        try:
            if self._is_fullscreen_video_active():
                self._autolock_timer.start(60 * 1000)
                return
        except RuntimeError:
            return
        self._autolock_notice = True
        try:
            self.lock_vault()
        except RuntimeError:
            self._autolock_notice = False

    def _is_fullscreen_video_active(self) -> bool:
        """True si el reproductor está en pantalla completa.

        Best-effort y duck-typed (ventana → ocio_tab → _player_widget →
        _is_fullscreen): sin ventana o sin reproductor devuelve False y
        nunca lanza. Se considera activa con FS aunque esté en pausa,
        porque el usuario sigue en modo cine y el bloqueo encima del
        vídeo es lo que se quiere evitar.
        """
        try:
            win = self.window()
            ocio = getattr(win, "ocio_tab", None)
            player = getattr(ocio, "_player_widget", None)
            if player is None:
                return False
            return bool(getattr(player, "_is_fullscreen", False))
        except Exception:
            return False

    # ------------------------------------------------------------------
    # Table population
    # ------------------------------------------------------------------
    def _rebuild_table(self, select_id: str | None = None) -> None:
        if not self.vault.is_unlocked:
            return

        entries = self.vault.list_entries()
        self._entries = {entry["id"]: entry for entry in entries}

        self.table.blockSignals(True)
        self.table.setRowCount(0)
        for entry in entries:
            row = self.table.rowCount()
            self.table.insertRow(row)

            service_item = QTableWidgetItem(entry.get("service", ""))
            service_item.setData(Qt.ItemDataRole.UserRole, entry["id"])
            service_item.setToolTip(entry.get("service", ""))
            self.table.setItem(row, 0, service_item)

            username = entry.get("username", "") or "-"
            username_item = QTableWidgetItem(username)
            if entry.get("username"):
                username_item.setToolTip(entry["username"])
            self.table.setItem(row, 1, username_item)

            password_item = QTableWidgetItem()
            fixed_font = QFontDatabase.systemFont(
                QFontDatabase.SystemFont.FixedFont
            )
            fixed_font.setPointSize(10)
            password_item.setFont(fixed_font)
            self.table.setItem(row, 2, password_item)

        self.table.blockSignals(False)

        self._update_password_column()
        self._apply_filter()
        if select_id:
            self._select_entry(select_id)
        self._update_buttons()
        self.refresh_protection_banner()

    def _update_password_column(self) -> None:
        show = self.show_check.isChecked()
        for row in range(self.table.rowCount()):
            id_item = self.table.item(row, 0)
            password_item = self.table.item(row, 2)
            if id_item is None or password_item is None:
                continue
            entry = self._entries.get(id_item.data(Qt.ItemDataRole.UserRole))
            if entry is None:
                continue
            password_item.setText(entry["password"] if show else MASKED_PASSWORD)

    def _apply_filter(self) -> None:
        term = self.search_edit.text().strip().lower()
        visible = 0

        for row in range(self.table.rowCount()):
            service_item = self.table.item(row, 0)
            username_item = self.table.item(row, 1)
            haystack = " ".join(
                item.text().lower()
                for item in (service_item, username_item)
                if item is not None
            )
            matches = not term or term in haystack
            self.table.setRowHidden(row, not matches)
            if matches:
                visible += 1

        total = len(self._entries)
        if term:
            self.count_label.setText(f"{visible} de {total} credenciales")
        else:
            self.count_label.setText(
                f"{total} credencial{'es' if total != 1 else ''}"
            )

        if total == 0:
            self.empty_label.setText(
                "Aún no hay credenciales guardadas. Pulsa «Añadir credencial»."
            )
            self.empty_label.setVisible(True)
        elif visible == 0:
            self.empty_label.setText(
                "No hay credenciales que coincidan con la búsqueda."
            )
            self.empty_label.setVisible(True)
        else:
            self.empty_label.setVisible(False)

        self._update_buttons()

    def _select_entry(self, entry_id: str) -> None:
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item is not None and item.data(Qt.ItemDataRole.UserRole) == entry_id:
                self.table.selectRow(row)
                self.table.scrollToItem(item)
                return

    # ------------------------------------------------------------------
    # Selection / actions
    # ------------------------------------------------------------------
    def _selected_id(self) -> str | None:
        row = self.table.currentRow()
        if row < 0 or self.table.isRowHidden(row):
            return None
        item = self.table.item(row, 0)
        if item is None:
            return None
        return item.data(Qt.ItemDataRole.UserRole)

    def _selected_entry(self) -> dict[str, str] | None:
        entry_id = self._selected_id()
        return self._entries.get(entry_id) if entry_id else None

    def _update_buttons(self) -> None:
        unlocked = self.vault.is_unlocked
        has_selection = bool(unlocked and self._selected_id())
        self.btn_add.setEnabled(unlocked)
        self.btn_copy.setEnabled(has_selection)
        self.btn_delete.setEnabled(has_selection)
        self.show_check.setEnabled(unlocked)
        self.search_edit.setEnabled(unlocked)
        for button in (
            getattr(self, "btn_backups", None),
            getattr(self, "btn_backup_folder", None),
        ):
            try:
                if button is not None:
                    button.setEnabled(unlocked)
            except RuntimeError:
                pass

    def _add_entry(self) -> None:
        if not self.vault.is_unlocked:
            return
        dialog = CredentialDialog(parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        data = dialog.data()
        try:
            entry = self.vault.add_entry(
                data["service"], data["username"], data["password"]
            )
        except VaultError as exc:
            QMessageBox.critical(self, "No se pudo guardar", str(exc))
            return

        self._rebuild_table(select_id=entry["id"])
        self._flash_status(f"Credencial de {entry['service']} añadida.")
        self._restart_autolock()

    def _copy_password(self) -> None:
        entry = self._selected_entry()
        if entry is None:
            return
        QApplication.clipboard().setText(entry["password"])
        self._flash_status(
            f"Contraseña de {entry['service']} copiada al portapapeles."
        )
        self.btn_copy.setText("¡Copiado!")
        self._copy_timer.start(1600)
        self._restart_autolock()

    def _reset_copy_button(self) -> None:
        self.btn_copy.setText("Copiar")

    def _delete_entry(self) -> None:
        entry = self._selected_entry()
        if entry is None:
            return

        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Eliminar credencial")
        box.setText(f"¿Eliminar la credencial de «{entry['service']}»?")
        box.setInformativeText("Esta acción no se puede deshacer.")
        delete_button = box.addButton(
            "Eliminar", QMessageBox.ButtonRole.DestructiveRole
        )
        cancel_button = box.addButton(
            "Cancelar", QMessageBox.ButtonRole.RejectRole
        )
        box.setDefaultButton(cancel_button)
        box.exec()

        if box.clickedButton() is not delete_button:
            return

        try:
            deleted = self.vault.delete_entry(entry["id"])
        except VaultError as exc:
            QMessageBox.critical(self, "No se pudo eliminar", str(exc))
            return

        self._rebuild_table()
        if deleted:
            self._flash_status(f"Credencial de {entry['service']} eliminada.")
        else:
            self._flash_status("La credencial ya no existía.", DANGER)
        self._restart_autolock()

    # ------------------------------------------------------------------
    # Status feedback
    # ------------------------------------------------------------------
    def _flash_status(self, message: str, color: str = SUCCESS, timeout: int = 3000) -> None:
        self.status_label.setText(message)
        self.status_label.setStyleSheet(f"color: {color}; font-size: 12px;")
        self._status_timer.start(timeout)

    def _set_status(self, message: str) -> None:
        self.status_label.setText(message)
        self.status_label.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")

    def _clear_status(self) -> None:
        self.status_label.setText("")
