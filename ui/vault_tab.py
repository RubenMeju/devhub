"""Password vault tab: unlock UI, credential table and actions."""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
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
    VaultManager,
    WrongMasterPasswordError,
)
from ui.theme import DANGER, SUCCESS, TEXT_MUTED
from ui.vault_dialogs import CredentialDialog, MasterPasswordDialog

MASKED_PASSWORD = "\u2022" * 10
HEADERS = ["Servicio / Sitio", "Usuario / Email", "Contraseña"]


class VaultTab(QWidget):
    """Local encrypted password manager."""

    def __init__(
        self,
        vault: VaultManager | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.vault = vault or VaultManager()
        self._entries: dict[str, dict[str, str]] = {}
        self._startup_done = False

        self._status_timer = QTimer(self)
        self._status_timer.setSingleShot(True)
        self._status_timer.timeout.connect(self._clear_status)

        self._copy_timer = QTimer(self)
        self._copy_timer.setSingleShot(True)
        self._copy_timer.timeout.connect(self._reset_copy_button)

        self._build_ui()
        QTimer.singleShot(0, self._startup)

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
        toolbar.addWidget(self.search_edit)

        self.show_check = QCheckBox("Mostrar contraseñas")
        self.show_check.toggled.connect(self._update_password_column)
        toolbar.addWidget(self.show_check)

        layout.addLayout(toolbar)

        self.protection_banner = QLabel("")
        self.protection_banner.setWordWrap(True)
        self.protection_banner.setVisible(False)
        self.protection_banner.setStyleSheet(
            "background: #3a2b00; color: #ffd479; font-size: 12px; "
            "padding: 8px 10px; border: 1px solid #7a5b00;"
        )
        layout.addWidget(self.protection_banner)

        self.empty_label = QLabel("Aún no hay credenciales guardadas.")
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_label.setStyleSheet(
            "color: #8a8a92; font-size: 14px; padding: 24px 0;"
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
    # Startup / lock state
    # ------------------------------------------------------------------
    def _startup(self) -> None:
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
                QMessageBox.warning(
                    self,
                    "Contraseña incorrecta",
                    "La contraseña maestra no es correcta. Inténtalo de nuevo.",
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

    def _show_locked(self) -> None:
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
        self.stack.setCurrentIndex(1)
        self.btn_lock.setEnabled(True)
        self._rebuild_table()
        self.refresh_protection_banner()
        self._flash_status("Bóveda desbloqueada.")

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

    def lock_vault(self) -> None:
        self.vault.lock()
        self._show_locked()

    def cleanup(self) -> None:
        """Wipe plaintext credentials from memory (called on app shutdown)."""
        self._status_timer.stop()
        self._copy_timer.stop()
        self.vault.lock()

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
