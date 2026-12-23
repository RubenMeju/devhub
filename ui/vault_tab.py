"""Password vault tab: unlock UI, credential table and actions."""

from __future__ import annotations

import logging

from typing import Any

from PySide6.QtCore import QEventLoop, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QFontDatabase
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMenu,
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
    VaultManager,
    WrongMasterPasswordError,
)
from ui.icons import set_vault_button_icon, vault_icon
from ui.tasks_components import EmptyState
from ui.theme import ACCENT, DANGER, SUCCESS, TEXT_FAINT, TEXT_MUTED, WARNING
from ui.vault_dialogs import (
    CredentialDialog,
    MasterPasswordDialog,
    _set_dyn_state,
)

try:
    from shiboken6 import isValid as _is_qt_valid
except ImportError:  # pragma: no cover - PySide siempre incluye shiboken
    _is_qt_valid = None  # type: ignore[assignment]


logger = logging.getLogger(__name__)


class _VaultKdfThread(QThread):
    """Ejecuta unlock/create de la bóveda fuera del hilo GUI.

    PBKDF2-HMAC-SHA256 con 600k iteraciones tarda una fracción de
    segundo apreciable: en el hilo UI congelaba la ventana tras
    aceptar el diálogo (sin cursor ocupado ni repintado posible).
    El worker solo ejecuta la operación criptográfica/persistente
    de ``VaultManager`` (con su propio lock de persistencia) y el
    resultado vuelve por señal; el llamante espera con un
    ``QEventLoop`` acotado a este hilo, mismo patrón de diálogo
    modal que ya usaba ``dialog.exec()``.
    """

    finished_ok = Signal()
    finished_error = Signal(object)

    def __init__(self, operation: str, password: str, vault: Any, parent=None) -> None:
        super().__init__(parent)
        self._operation = operation
        self._password = password
        self._vault = vault

    def run(self) -> None:  # noqa: D102 - Qt API
        try:
            if self._operation == "create":
                self._vault.create(self._password)
            else:
                self._vault.unlock(self._password)
        except Exception as exc:  # noqa: BLE001 - se entrega tal cual al hilo GUI
            self.finished_error.emit(exc)
            return
        self.finished_ok.emit()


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
HEADERS = ["Servicio / Sitio", "Usuario / Email", "Contraseña", ""]
#: Auto-ocado de contraseñas reveladas por fila y de la copia al portapapeles.
REVEAL_TIMEOUT_MS = 10_000
CLIPBOARD_CLEAR_MS = 20_000

def _format_backup_size(size: int | None) -> str:
    """Tamaño legible para la tabla de copias (sin precisión falsa)."""
    try:
        from core.storage_info import format_bytes
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("ui/vault_tab.py:_format_backup_size fallo ignorado: %r", exc)
        return "—"
    try:
        return format_bytes(size)
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("ui/vault_tab.py:_format_backup_size fallo ignorado: %r", exc)
        return "—"


def _format_backup_date(info: object) -> str:
    """Fecha UTC legible o '—' (nunca localiza ni inventa)."""
    created = getattr(info, "created_at", None)
    if created is None:
        return "—"
    try:
        return created.strftime("%Y-%m-%d %H:%M UTC")
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("ui/vault_tab.py:_format_backup_date fallo ignorado: %r", exc)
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
        self.table.setObjectName("vaultTable")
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
        self.status_label.setObjectName("vaultStatus")
        _set_dyn_state(self.status_label, "state", "neutral")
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
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/vault_tab.py:refresh fallo ignorado: %r", exc)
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
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/vault_tab.py:_verify_selected fallo ignorado: %r", exc)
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
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/vault_tab.py:_open_folder fallo ignorado: %r", exc)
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

    def __init__(
        self,
        vault: VaultManager | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        # La clave TMDB se gestiona en Ajustes → Biblioteca (SettingsDialog
        # recibe el mismo TmdbKeyStore desde MainWindow); esta pestaña
        # solo contiene credenciales.
        if vault is None:
            self.vault = VaultManager()
        else:
            self.vault = vault
        self._entries: dict[str, dict[str, str]] = {}
        self._startup_done = False
        # Fase 2B: último estado emitido por vaultStateChanged (None = aún
        # no emitido). Solo se emite ante transiciones reales.
        self._vault_state_emitted: bool | None = None

        self._status_timer = QTimer(self)
        self._status_timer.setSingleShot(True)
        self._status_timer.timeout.connect(self._clear_status)

        self._copy_timer = QTimer(self)
        self._copy_timer.setSingleShot(True)
        self._copy_timer.timeout.connect(self._reset_copy_button)

        # Revelado por fila: temporizador único de auto-ocultado y de
        # caducidad del portapapeles (solo limpia si sigue nuestra copia).
        self._revealed_ids: set[str] = set()
        self._row_buttons: dict[str, tuple[QPushButton, QPushButton]] = {}
        self._copied_password: str | None = None
        self._reveal_timer = QTimer(self)
        self._reveal_timer.setSingleShot(True)
        self._reveal_timer.timeout.connect(self._hide_all_revealed)
        self._clipboard_timer = QTimer(self)
        self._clipboard_timer.setSingleShot(True)
        self._clipboard_timer.timeout.connect(
            self._clear_clipboard_if_unchanged
        )

        # Fase 1 (F3): un único temporizador de inactividad con padre Qt.
        # Se (re)inicia solo ante actividad real con la bóveda desbloqueada
        # y se detiene al bloquear o en cleanup(). Sin vigilancia externa.
        self._autolock_timer = QTimer(self)
        self._autolock_timer.setSingleShot(True)
        self._autolock_timer.timeout.connect(self._on_autolock_timeout)
        self._autolock_enabled = False
        self._autolock_minutes = 10
        self._autolock_notice = False
        # Diferimientos seguidos por vídeo en pantalla completa: con
        # tope, una sesión de cine no pospone el bloqueo para siempre.
        self._autolock_fs_deferrals = 0

        self._build_ui()
        # Estabilidad Qt (Etapa 1): arranque diferido con temporizador
        # propio. El anterior ``QTimer.singleShot(0, self._startup)``
        # estático no pertenece al árbol Qt: si la pestaña se destruía
        # antes del disparo, el callback pendiente se ejecutaba sobre el
        # C++ ya eliminado (RuntimeError en setCurrentIndex). Con padre
        # ``self``, Qt cancela el timeout al destruir la pestaña.
        self._kdf_busy = False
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
        self.autolock_label.setObjectName("vaultAutolockChip")
        self.autolock_label.setToolTip(
            "Configurable en Ajustes → Bóveda → Bloqueo automático."
        )
        header.addWidget(self.autolock_label)

        self.state_pill = QLabel("Bloqueada")
        self.state_pill.setObjectName("vaultStatePill")
        _set_dyn_state(self.state_pill, "state", "closed")
        header.addWidget(self.state_pill)

        self.btn_lock = QPushButton("Bloquear")
        set_vault_button_icon(self.btn_lock, "lock", size_px=16)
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
        self._update_state_pill()

    def _update_state_pill(self) -> None:
        pill = getattr(self, "state_pill", None)
        if pill is None:
            return
        try:
            unlocked = bool(self.vault.is_unlocked)
            pill.setText("Desbloqueada" if unlocked else "Bloqueada")
            _set_dyn_state(pill, "state", "open" if unlocked else "closed")
        except RuntimeError:
            pass

    def _build_locked_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addStretch(1)

        card = QFrame()
        card.setObjectName("vaultLockedCard")
        card.setMaximumWidth(560)
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(34, 30, 34, 30)
        card_layout.setSpacing(12)

        try:
            _lock_icon = vault_icon("lock", color=ACCENT, size_px=44)
            if _lock_icon is not None and not _lock_icon.isNull():
                icon_label = QLabel()
                icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
                icon_label.setPixmap(_lock_icon.pixmap(44, 44))
                card_layout.addWidget(icon_label)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/vault_tab.py:_build_locked_page fallo ignorado: %r", exc)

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
        set_vault_button_icon(self.btn_unlock, "lock", color="#08111c", size_px=16)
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
        set_vault_button_icon(self.btn_restore_backup, "folder", size_px=16)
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
        set_vault_button_icon(self.btn_add, "plus", color="#08111c", size_px=16)
        self.btn_add.clicked.connect(self._add_entry)
        toolbar.addWidget(self.btn_add)

        self.btn_copy = QPushButton("Copiar")
        set_vault_button_icon(self.btn_copy, "copy", size_px=16)
        self.btn_copy.clicked.connect(self._copy_password)
        toolbar.addWidget(self.btn_copy)

        self.btn_edit = QPushButton("Editar")
        set_vault_button_icon(self.btn_edit, "pencil", size_px=16)
        self.btn_edit.setToolTip("Editar la credencial seleccionada (Enter)")
        self.btn_edit.clicked.connect(self._edit_entry)
        toolbar.addWidget(self.btn_edit)

        self.btn_delete = QPushButton("Eliminar")
        self.btn_delete.setObjectName("dangerButton")
        set_vault_button_icon(self.btn_delete, "trash", size_px=16)
        self.btn_delete.setToolTip("Eliminar la credencial seleccionada (Supr)")
        self.btn_delete.clicked.connect(self._delete_entry)
        toolbar.addWidget(self.btn_delete)

        toolbar.addStretch(1)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Buscar servicio o usuario...")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setMaximumWidth(320)
        self.search_edit.setMinimumWidth(180)
        try:
            _search_icon = vault_icon("search", color=TEXT_FAINT, size_px=16)
            if _search_icon is not None and not _search_icon.isNull():
                self.search_edit.addAction(
                    _search_icon, QLineEdit.ActionPosition.LeadingPosition
                )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/vault_tab.py:_build_unlocked_page fallo ignorado: %r", exc)
        self.search_edit.textChanged.connect(self._apply_filter)
        self.search_edit.textChanged.connect(self._on_user_activity)
        toolbar.addWidget(self.search_edit)

        layout.addLayout(toolbar)

        self.protection_banner = QLabel("")
        self.protection_banner.setObjectName("vaultBanner")
        self.protection_banner.setWordWrap(True)
        self.protection_banner.setVisible(False)
        layout.addWidget(self.protection_banner)

        layout.addWidget(self._build_backup_card())

        self.empty_state = EmptyState(
            "Aún no hay credenciales guardadas.",
            "Pulsa «Añadir credencial» para guardar la primera.",
            "Añadir credencial",
            page,
        )
        self.empty_state.actionRequested.connect(self._add_entry)
        self.empty_state.setVisible(False)
        layout.addWidget(self.empty_state)

        self.table = QTableWidget(0, 4)
        self.table.setObjectName("vaultTable")
        self.table.setHorizontalHeaderLabels(HEADERS)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(34)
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
        self.table.itemDoubleClicked.connect(self._on_table_double_clicked)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(
            self._show_table_context_menu
        )
        self.table.installEventFilter(self)

        header = self.table.horizontalHeader()
        header.setHighlightSections(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        header.setMinimumSectionSize(120)
        self.table.setColumnWidth(3, 84)

        layout.addWidget(self.table, 1)

        footer = QHBoxLayout()
        self.count_label = QLabel("")
        self.count_label.setObjectName("muted")
        footer.addWidget(self.count_label)
        footer.addStretch(1)
        self.status_label = QLabel("")
        self.status_label.setObjectName("vaultStatus")
        _set_dyn_state(self.status_label, "state", "neutral")
        footer.addWidget(self.status_label)
        layout.addLayout(footer)

        return page

    # ------------------------------------------------------------------
    # Tarjeta de copias de seguridad (Fase 1, F1: solo consulta y acceso)
    # ------------------------------------------------------------------
    def _build_backup_card(self) -> QWidget:
        """Fila compacta con el estado del backup automático (F1).

        No restaura desde aquí cuando la bóveda está desbloqueada: el
        diálogo exige bloqueo. Muestra el último resultado en una sola
        fila para no robar altura a la tabla de credenciales.
        """
        card = QFrame()
        card.setObjectName("vaultBackupStrip")
        card_layout = QHBoxLayout(card)
        card_layout.setContentsMargins(12, 8, 12, 8)
        card_layout.setSpacing(10)

        title = QLabel("Copias de seguridad")
        title.setObjectName("vaultBackupTitle")
        card_layout.addWidget(title)

        self.backup_status_label = QLabel("Sin copias todavía.")
        self.backup_status_label.setObjectName("muted")
        self.backup_status_label.setWordWrap(True)
        self.backup_status_label.setToolTip(
            "Se crean copias locales cifradas tras cada guardado. "
            "La restauración requiere la bóveda bloqueada."
        )
        card_layout.addWidget(self.backup_status_label, 1)

        self.btn_backups = QPushButton("Gestionar copias…")
        self.btn_backups.setObjectName("ghostButton")
        self.btn_backups.setToolTip(
            "Lista, verifica y restaura copias (restaurar exige bloqueo)."
        )
        self.btn_backups.clicked.connect(self._open_backup_manager)
        card_layout.addWidget(self.btn_backups)

        self.btn_backup_folder = QPushButton("Abrir carpeta")
        self.btn_backup_folder.setObjectName("ghostButton")
        set_vault_button_icon(self.btn_backup_folder, "folder", size_px=16)
        self.btn_backup_folder.setToolTip(
            "Abre la carpeta local de copias en el explorador."
        )
        self.btn_backup_folder.clicked.connect(self._open_backup_folder)
        card_layout.addWidget(self.btn_backup_folder)

        return card

    def refresh_backup_status(self) -> None:
        """Actualiza la etiqueta con el último resultado (sin secretos)."""
        label = getattr(self, "backup_status_label", None)
        if label is None:
            return
        try:
            message = self.vault.last_backup_message
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/vault_tab.py:refresh_backup_status fallo ignorado: %r", exc)
            message = "Sin copias todavía."
        try:
            label.setText(str(message))
        except RuntimeError:
            pass

    def _open_backup_manager(self) -> None:
        """Abre el gestor de copias (lista/verifica/restaura)."""
        if not _receiver_alive(self):
            return
        try:
            dialog = BackupRestoreDialog(self.vault, self)
            dialog.exec()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/vault_tab.py:_open_backup_manager fallo ignorado: %r", exc)
            QMessageBox.warning(
                self, "Copias de seguridad", f"No se pudo abrir el gestor: {exc}"
            )
            return
        # Tras una restauración la vista debe reflejar el bloqueo.
        try:
            self.sync_vault_view()
            self.refresh_backup_status()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/vault_tab.py:_open_backup_manager fallo ignorado: %r", exc)

    def _open_backup_folder(self) -> None:
        """Abre la carpeta local de copias (compatible Qt)."""
        try:
            from core.vault_backup import backup_dir_for_vault

            directory = backup_dir_for_vault(self.vault.vault_path)
            directory.mkdir(parents=True, exist_ok=True)
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(directory)))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/vault_tab.py:_open_backup_folder fallo ignorado: %r", exc)
            QMessageBox.warning(
                self, "Copias de seguridad", f"No se pudo abrir la carpeta: {exc}"
            )

    def showEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().showEvent(event)
        # Al volver a la pestaña Bóveda se sincroniza la vista con el
        # estado real del gestor (sin diálogos ni red). Corrige la vista
        # obsoleta: un desbloqueo externo tras ``_startup`` dejaba
        # ``stack==0`` con ``vault.is_unlocked==True``.
        try:
            self.sync_vault_view()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/vault_tab.py:showEvent fallo ignorado: %r", exc)
        # Fase 1 (F3): recoge cambios de Ajustes sin reabrir la pestaña.
        try:
            self.refresh_autolock_settings()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/vault_tab.py:showEvent fallo ignorado: %r", exc)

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
        if getattr(self, "_kdf_busy", False):
            # El loop anidado de _run_vault_kdf disparó este timer a
            # mitad de un unlock/create ya en curso: reprogramar en
            # vez de reentrar (doble diálogo/worker anidado).
            try:
                self._startup_timer.start(50)
            except (AttributeError, RuntimeError):
                pass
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

    def _run_vault_kdf(self, operation: str, password: str) -> None:
        """``vault.unlock/create`` en worker; relanza el error en GUI.

        Mantiene intacta la semántica de ``_unlock_loop/_create_loop``
        (mismos tipos de excepción en los mismos sitios) pero la
        derivación PBKDF2 no bloquea el hilo GUI: cursor de espera y
        loop de eventos anidado mientras el worker trabaja.
        """
        worker = _VaultKdfThread(operation, password, self.vault, self)
        captured: dict[str, object] = {}
        loop = QEventLoop(self)

        def _on_error(exc: object) -> None:
            captured["error"] = exc
            loop.quit()

        worker.finished_ok.connect(loop.quit)
        worker.finished_error.connect(_on_error)
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        self._kdf_busy = True
        try:
            worker.start()
            # exec() procesa la señal encolada aunque el worker haya
            # terminado antes de entrar: loop.quit() se invoca durante
            # el procesado y sale limpiamente.
            loop.exec()
            # El worker emite la señal al final de run(), pero su hilo
            # puede seguir vivo unos instantes: NO soltar el QThread
            # hasta wait() — un deleteLater procesado por otro loop
            # anidado (p. ej. el reintento tras contraseña incorrecta)
            # destruía el objeto con el hilo vivo y tumbaba el proceso
            # (crash del worker gw3 en CI Linux, dic-2026).
            if worker.wait(10000):
                worker.deleteLater()
            # Si el wait expirara (derivación colgada), el hilo queda
            # hijo de la pestaña sin soltar: fuga menor antes que crash.
        finally:
            self._kdf_busy = False
            QApplication.restoreOverrideCursor()
        error = captured.get("error")
        if error is not None:
            raise error  # type: ignore[misc]

    def _unlock_loop(self) -> bool:
        # PBKDF2 (600k) ya frena la fuerza bruta; este tope evita un
        # bucle infinito de diálogo ante errores repetidos/confusión
        # de teclado. Reabrir el diálogo reinicia el contador.
        attempts = 0
        while True:
            dialog = MasterPasswordDialog(MasterPasswordDialog.MODE_UNLOCK, self)
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return False
            try:
                self._run_vault_kdf("unlock", dialog.password())
                return True
            except WrongMasterPasswordError:
                attempts += 1
                if attempts >= 5:
                    QMessageBox.critical(
                        self,
                        "Demasiados intentos",
                        "Se han agotado los intentos de desbloqueo. "
                        "Vuelve a intentarlo cuando quieras.",
                    )
                    return False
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
            self._run_vault_kdf("create", dialog.password())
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

    def _show_locked(self) -> None:
        # Se ejecuta tras diálogos modales (bucle anidado que puede
        # haber destruido la pestaña): no tocar widgets muertos.
        if not _receiver_alive(self):
            return
        self.stack.setCurrentIndex(0)
        self.btn_lock.setEnabled(False)
        self._entries.clear()
        self.table.setRowCount(0)
        self._row_buttons = {}
        self._hide_all_revealed()
        self._copied_password = None
        self._clipboard_timer.stop()
        self._update_state_pill()
        self.search_edit.blockSignals(True)
        self.search_edit.clear()
        self.search_edit.blockSignals(False)
        self._reset_copy_button()
        self.count_label.setText("")
        self._set_status("")
        self._refresh_locked_state()
        self._update_buttons()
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
            self.protection_banner.setText(str(warning))
            self.protection_banner.setVisible(True)
        else:
            self.protection_banner.setVisible(False)

    def _show_unlocked(self) -> None:
        # Igual que _show_locked: continuación tras exec() modal.
        if not _receiver_alive(self):
            return
        self.stack.setCurrentIndex(1)
        self.btn_lock.setEnabled(True)
        self._update_state_pill()
        self._rebuild_table()
        self.refresh_protection_banner()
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

    def _clear_clipboard_best_effort(self) -> None:
        """Limpia el portapapeles solo si aún contiene nuestra copia.

        Nunca destruye contenido que el usuario copió después de la
        copia de la Bóveda (misma política que el temporizador).
        """
        copied = getattr(self, "_copied_password", None)
        if not copied:
            return
        self._copied_password = None
        try:
            clipboard = QApplication.clipboard()
            if clipboard is not None and clipboard.text() == copied:
                clipboard.clear()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/vault_tab.py:_clear_clipboard_best_effort fallo ignorado: %r", exc)

    def cleanup(self) -> None:
        """Wipe plaintext credentials from memory (called on app shutdown)."""
        self._startup_timer.stop()
        self._status_timer.stop()
        self._copy_timer.stop()
        try:
            self._reveal_timer.stop()
            self._clipboard_timer.stop()
        except RuntimeError:
            pass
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
                load_config,
                sanitize_vault_autolock_settings,
            )

            try:
                config = load_config()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/vault_tab.py:refresh_autolock_settings fallo ignorado: %r", exc)
                config = None
            raw = config.get("vault_autolock") if isinstance(config, dict) else None
            enabled, minutes = sanitize_vault_autolock_settings(raw)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/vault_tab.py:refresh_autolock_settings fallo ignorado: %r", exc)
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
        # Actividad real del usuario: el contador de diferimientos por
        # pantalla completa vuelve a cero.
        self._autolock_fs_deferrals = 0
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
        # Se pospone 60 s (como con modales) y se reevalúa al salir de FS,
        # pero con tope (10 min): tras eso se bloquea igualmente, para
        # que una sesión eterna no deje la bóveda abierta indefinidamente.
        try:
            if self._is_fullscreen_video_active():
                if self._autolock_fs_deferrals < 10:
                    self._autolock_fs_deferrals += 1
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
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/vault_tab.py:_is_fullscreen_video_active fallo ignorado: %r", exc)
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
        self._row_buttons = {}
        self._revealed_ids.intersection_update(
            {entry["id"] for entry in entries}
        )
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

            # Acciones por fila: revelar/ocultar y copiar (fantasma).
            entry_id = entry["id"]
            cell = QWidget()
            cell_layout = QHBoxLayout(cell)
            cell_layout.setContentsMargins(2, 1, 2, 1)
            cell_layout.setSpacing(2)
            btn_eye = QPushButton()
            btn_eye.setObjectName("vaultRowButton")
            btn_eye.setFixedSize(32, 26)
            btn_eye.setToolTip("Mostrar contraseña")
            btn_eye.setAccessibleName(
                f"Mostrar u ocultar la contraseña de {entry.get('service', '')}"
            )
            set_vault_button_icon(
                btn_eye, "eye", color=TEXT_MUTED, size_px=16
            )
            btn_eye.setProperty("entry_id", entry_id)
            btn_eye.clicked.connect(self._on_row_eye_clicked)
            cell_layout.addWidget(btn_eye)
            btn_row_copy = QPushButton()
            btn_row_copy.setObjectName("vaultRowButton")
            btn_row_copy.setFixedSize(32, 26)
            btn_row_copy.setToolTip("Copiar contraseña")
            btn_row_copy.setAccessibleName(
                f"Copiar la contraseña de {entry.get('service', '')}"
            )
            set_vault_button_icon(
                btn_row_copy, "copy", color=TEXT_MUTED, size_px=16
            )
            btn_row_copy.setProperty("entry_id", entry_id)
            btn_row_copy.clicked.connect(self._on_row_copy_clicked)
            cell_layout.addWidget(btn_row_copy)
            self._row_buttons[entry_id] = (btn_eye, btn_row_copy)
            self.table.setCellWidget(row, 3, cell)

        self.table.blockSignals(False)

        self._update_password_column()
        self._apply_filter()
        if select_id:
            self._select_entry(select_id)
        self._update_buttons()
        self.refresh_protection_banner()

    def _update_password_column(self) -> None:
        for row in range(self.table.rowCount()):
            id_item = self.table.item(row, 0)
            password_item = self.table.item(row, 2)
            if id_item is None or password_item is None:
                continue
            entry_id = id_item.data(Qt.ItemDataRole.UserRole)
            entry = self._entries.get(entry_id)
            if entry is None:
                continue
            revealed = entry_id in self._revealed_ids
            password_item.setText(
                entry["password"] if revealed else MASKED_PASSWORD
            )

    def _refresh_eye_icons(self, entry_id: str | None = None) -> None:
        ids = [entry_id] if entry_id else list(self._row_buttons)
        for eid in ids:
            buttons = self._row_buttons.get(eid) if eid else None
            if not buttons:
                continue
            btn_eye = buttons[0]
            if not _receiver_alive(btn_eye):
                continue
            revealed = eid in self._revealed_ids
            set_vault_button_icon(
                btn_eye,
                "eye-off" if revealed else "eye",
                color=TEXT_MUTED,
                size_px=16,
            )
            btn_eye.setToolTip(
                "Ocultar contraseña" if revealed else "Mostrar contraseña"
            )

    def _sender_entry_id(self) -> str | None:
        sender = self.sender()
        if sender is None:
            return None
        try:
            value = sender.property("entry_id")
        except RuntimeError:
            return None
        return str(value) if value else None

    def _on_row_eye_clicked(self) -> None:
        # Sin lambdas que capturen self: al destruirse las celdas con
        # DeferredDelete, una lambda conectada al botón deja un ciclo
        # Python<->Qt que segfaulta al destruir la pestaña (ver tests).
        entry_id = self._sender_entry_id()
        if entry_id:
            self._toggle_reveal(entry_id)

    def _on_row_copy_clicked(self) -> None:
        entry_id = self._sender_entry_id()
        if entry_id:
            self._copy_password(entry_id)

    def _toggle_reveal(self, entry_id: str) -> None:
        if entry_id not in self._entries:
            return
        if entry_id in self._revealed_ids:
            self._revealed_ids.discard(entry_id)
        else:
            self._revealed_ids.add(entry_id)
        self._update_password_column()
        self._refresh_eye_icons(entry_id)
        if self._revealed_ids:
            self._reveal_timer.start(REVEAL_TIMEOUT_MS)
        else:
            self._reveal_timer.stop()
        self._restart_autolock()

    def _hide_all_revealed(self) -> None:
        if not self._revealed_ids:
            return
        self._revealed_ids.clear()
        try:
            self._reveal_timer.stop()
        except RuntimeError:
            pass
        try:
            self._update_password_column()
            self._refresh_eye_icons()
        except RuntimeError:
            pass

    def _clear_clipboard_if_unchanged(self) -> None:
        """Limpia el portapapeles solo si aún es la copia de la Bóveda."""
        copied = self._copied_password
        self._copied_password = None
        if not copied:
            return
        try:
            clipboard = QApplication.clipboard()
            if clipboard is not None and clipboard.text() == copied:
                clipboard.clear()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/vault_tab.py:_clear_clipboard_if_unchanged fallo ignorado: %r", exc)

    def _apply_filter(self) -> None:
        # Cambiar la búsqueda oculta cualquier revelado por fila.
        self._hide_all_revealed()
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
            self.empty_state.title_label.setText(
                "Aún no hay credenciales guardadas."
            )
            self.empty_state.hint_label.setText(
                "Pulsa «Añadir credencial» para guardar la primera."
            )
            self.empty_state.action_button.setVisible(True)
            self.empty_state.setVisible(True)
        elif visible == 0:
            self.empty_state.title_label.setText(
                "Sin coincidencias"
            )
            self.empty_state.hint_label.setText(
                "Ninguna credencial coincide con la búsqueda."
            )
            self.empty_state.action_button.setVisible(False)
            self.empty_state.setVisible(True)
        else:
            self.empty_state.setVisible(False)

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
        btn_edit = getattr(self, "btn_edit", None)
        if btn_edit is not None:
            btn_edit.setEnabled(has_selection)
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

    def _edit_entry(self) -> None:
        if not self.vault.is_unlocked:
            return
        entry = self._selected_entry()
        if entry is None:
            return
        dialog = CredentialDialog(entry=dict(entry), parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        data = dialog.data()
        try:
            updated = self.vault.update_entry(
                entry["id"],
                service=data["service"],
                username=data["username"],
                password=data["password"],
            )
        except VaultError as exc:
            QMessageBox.critical(self, "No se pudo guardar", str(exc))
            return
        self._rebuild_table(select_id=entry["id"])
        self._flash_status(
            f"Credencial de {updated.get('service', '')} actualizada."
        )
        self._restart_autolock()

    def _on_table_double_clicked(self, item) -> None:  # noqa: ANN001 - Qt API
        try:
            row = item.row()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/vault_tab.py:_on_table_double_clicked fallo ignorado: %r", exc)
            return
        self.table.selectRow(row)
        self._edit_entry()

    def _copy_password(self, entry_id: str | None = None) -> None:
        if entry_id is not None:
            entry = self._entries.get(entry_id)
            from_toolbar = False
        else:
            entry = self._selected_entry()
            from_toolbar = True
        if entry is None:
            return
        QApplication.clipboard().setText(entry["password"])
        self._copied_password = entry["password"]
        self._clipboard_timer.start(CLIPBOARD_CLEAR_MS)
        self._flash_status(
            f"Contraseña de {entry['service']} copiada al portapapeles."
        )
        if from_toolbar:
            self.btn_copy.setText("¡Copiado!")
            self._copy_timer.start(1600)
        self._restart_autolock()

    def _show_table_context_menu(self, pos) -> None:  # noqa: ANN001 - Qt API
        index = self.table.indexAt(pos)
        if not index.isValid() or self.table.isRowHidden(index.row()):
            return
        self.table.selectRow(index.row())
        entry = self._selected_entry()
        if entry is None:
            return
        entry_id = entry["id"]
        menu = QMenu(self)
        act_edit = menu.addAction("Editar")
        _icon = vault_icon("pencil", color=TEXT_MUTED, size_px=16)
        if _icon is not None and not _icon.isNull():
            act_edit.setIcon(_icon)
        act_copy = menu.addAction("Copiar contraseña")
        _icon = vault_icon("copy", color=TEXT_MUTED, size_px=16)
        if _icon is not None and not _icon.isNull():
            act_copy.setIcon(_icon)
        revealed = entry_id in self._revealed_ids
        act_reveal = menu.addAction(
            "Ocultar contraseña" if revealed else "Mostrar contraseña"
        )
        _icon = vault_icon(
            "eye-off" if revealed else "eye", color=TEXT_MUTED, size_px=16
        )
        if _icon is not None and not _icon.isNull():
            act_reveal.setIcon(_icon)
        menu.addSeparator()
        act_delete = menu.addAction("Eliminar")
        _icon = vault_icon("trash", color=TEXT_MUTED, size_px=16)
        if _icon is not None and not _icon.isNull():
            act_delete.setIcon(_icon)
        chosen = menu.exec(
            self.table.viewport().mapToGlobal(pos)
        )
        if chosen is act_edit:
            self._edit_entry()
        elif chosen is act_copy:
            self._copy_password(entry_id)
        elif chosen is act_reveal:
            self._toggle_reveal(entry_id)
        elif chosen is act_delete:
            self._delete_entry()
        self._restart_autolock()

    def eventFilter(self, watched, event) -> bool:  # noqa: N802 - Qt API
        if watched is getattr(self, "table", None):
            try:
                from PySide6.QtCore import QEvent

                if event.type() == QEvent.Type.KeyPress:
                    key = event.key()
                    mods = event.modifiers()
                    if key == Qt.Key.Key_Delete:
                        if self._selected_entry() is not None:
                            self._delete_entry()
                        return True
                    if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_F2):
                        if self._selected_entry() is not None:
                            self._edit_entry()
                        return True
                    if (
                        key == Qt.Key.Key_C
                        and mods & Qt.KeyboardModifier.ControlModifier
                    ):
                        if self._selected_entry() is not None:
                            self._copy_password()
                        return True
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/vault_tab.py:eventFilter fallo ignorado: %r", exc)
        return super().eventFilter(watched, event)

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
        state = "ok"
        if color == DANGER:
            state = "error"
        elif color == WARNING:
            state = "warn"
        elif color not in (SUCCESS, ""):
            state = "neutral"
        _set_dyn_state(self.status_label, "state", state)
        self._status_timer.start(timeout)

    def _set_status(self, message: str) -> None:
        self.status_label.setText(message)
        _set_dyn_state(self.status_label, "state", "neutral")

    def _clear_status(self) -> None:
        self.status_label.setText("")
