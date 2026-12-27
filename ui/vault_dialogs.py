"""Dialogs used by the password vault tab."""

from __future__ import annotations

import string

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from core.vault_manager import MIN_MASTER_PASSWORD_LENGTH, generate_password
from ui.theme import DANGER, SUCCESS, TEXT_MUTED


def _strength_score(password: str) -> int:
    length = len(password)
    classes = sum(
        bool(any(char in group for char in password))
        for group in (
            string.ascii_lowercase,
            string.ascii_uppercase,
            string.digits,
            string.punctuation,
        )
    )
    score = 0
    if length >= 8:
        score += 1
    if length >= 12:
        score += 1
    if length >= 16:
        score += 1
    score += max(0, classes - 1)
    return score


#: Puntuación máxima de ``_strength_score`` (3 por longitud + 3 por clases).
STRENGTH_MAX_SCORE = 6


def password_strength_state(password: str) -> tuple[str, str, int]:
    """(etiqueta, estado QSS, puntuación) para etiqueta + barra de fuerza.

    ``estado`` es ``empty``/``weak``/``fair``/``strong`` y lo consume
    ``QLabel#vaultStrength`` / ``QProgressBar#vaultStrengthBar`` en
    ``ui.theme`` vía propiedad dinámica ``state``/``strength``.
    """
    if not password:
        return "Sin contraseña", "empty", 0
    score = _strength_score(password)
    if score <= 2:
        return "Débil", "weak", score
    if score <= 4:
        return "Aceptable", "fair", score
    if score <= 5:
        return "Fuerte", "strong", score
    return "Muy fuerte", "strong", score


def password_strength(password: str) -> tuple[str, str]:
    """Return a human-readable strength label and its colour."""
    label, state, _score = password_strength_state(password)
    color = {
        "empty": TEXT_MUTED,
        "weak": DANGER,
        "fair": "#ffb020",
        "strong": SUCCESS,
    }.get(state, TEXT_MUTED)
    return label, color


def _set_dyn_state(widget: QWidget, prop: str, value: str) -> None:
    """Fija una propiedad dinámica QSS y repule el widget."""
    try:
        widget.setProperty(prop, value)
        widget.style().unpolish(widget)
        widget.style().polish(widget)
        widget.update()
    except RuntimeError:
        pass


class MasterPasswordDialog(QDialog):
    """Ask for the master password (create or unlock mode)."""

    MODE_CREATE = "create"
    MODE_UNLOCK = "unlock"

    def __init__(self, mode: str, parent: QWidget | None = None):
        super().__init__(parent)
        self._mode = mode
        # Secreto capturado al aceptar (ver done()): los QLineEdit se
        # vacían al cerrar para que la contraseña maestra no quede viva
        # en un diálogo oculto hijo de la pestaña durante toda la sesión.
        self._captured_password: str | None = None
        is_create = mode == self.MODE_CREATE

        self.setWindowTitle("Crear bóveda" if is_create else "Desbloquear bóveda")
        self.setModal(True)
        self.setMinimumWidth(460)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 18)
        layout.setSpacing(12)

        title = QLabel("Crea tu bóveda cifrada" if is_create else "Bóveda bloqueada")
        title.setObjectName("heading")
        layout.addWidget(title)

        description = QLabel(
            "Define una contraseña maestra. Se usa para derivar la clave de "
            "cifrado y no se guarda en disco: si la pierdes, no podrás "
            "recuperar las credenciales."
            if is_create
            else "Introduce tu contraseña maestra para descifrar las "
            "credenciales de esta sesión."
        )
        description.setWordWrap(True)
        description.setObjectName("subheading")
        layout.addWidget(description)

        form = QFormLayout()
        form.setSpacing(9)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)

        self.password_edit = QLineEdit()
        self.password_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.password_edit.setPlaceholderText(
            f"Mínimo {MIN_MASTER_PASSWORD_LENGTH} caracteres"
            if is_create
            else "Contraseña maestra"
        )
        form.addRow("Contraseña maestra", self.password_edit)

        self.confirm_edit: QLineEdit | None = None
        if is_create:
            self.confirm_edit = QLineEdit()
            self.confirm_edit.setEchoMode(QLineEdit.EchoMode.Password)
            self.confirm_edit.setPlaceholderText("Repite la contraseña")
            form.addRow("Confirmar", self.confirm_edit)

        layout.addLayout(form)

        self.show_check = QCheckBox("Mostrar contraseña")
        self.show_check.toggled.connect(self._toggle_visibility)
        layout.addWidget(self.show_check)

        self.strength_label: QLabel | None = None
        self.strength_bar: QProgressBar | None = None
        if is_create:
            self.strength_label = QLabel("Sin contraseña")
            self.strength_label.setObjectName("vaultStrength")
            _set_dyn_state(self.strength_label, "state", "empty")
            layout.addWidget(self.strength_label)
            self.strength_bar = QProgressBar()
            self.strength_bar.setObjectName("vaultStrengthBar")
            self.strength_bar.setRange(0, STRENGTH_MAX_SCORE)
            self.strength_bar.setValue(0)
            self.strength_bar.setTextVisible(False)
            _set_dyn_state(self.strength_bar, "strength", "empty")
            layout.addWidget(self.strength_bar)
            self.password_edit.textChanged.connect(self._update_strength)

        self.error_label = QLabel("")
        self.error_label.setWordWrap(True)
        self.error_label.setObjectName("vaultDialogError")
        self.error_label.setVisible(False)
        layout.addWidget(self.error_label)

        self.password_edit.textChanged.connect(self._clear_error)
        if self.confirm_edit is not None:
            self.confirm_edit.textChanged.connect(self._clear_error)

        # Envío explícito con Enter: funciona con la contraseña oculta y
        # visible. El botón por defecto también emite ``accepted`` con Enter
        # (ver sonda Fase 2: returnPressed + accepted + clicked en la misma
        # pulsación, en ese orden), así que ``_validate`` se autodeduplica
        # dentro del mismo giro del bucle de eventos.
        self._validating = False
        self.password_edit.returnPressed.connect(self._validate)
        if self.confirm_edit is not None:
            self.confirm_edit.returnPressed.connect(self._validate)

        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
        )
        ok_button = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        ok_button.setText("Crear bóveda" if is_create else "Desbloquear")
        ok_button.setObjectName("primaryButton")
        ok_button.setDefault(True)
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Cancelar")
        self.buttons.accepted.connect(self._validate)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

        self.password_edit.setFocus()

    def _toggle_visibility(self, visible: bool) -> None:
        mode = (
            QLineEdit.EchoMode.Normal if visible else QLineEdit.EchoMode.Password
        )
        self.password_edit.setEchoMode(mode)
        if self.confirm_edit is not None:
            self.confirm_edit.setEchoMode(mode)

    def _update_strength(self, text: str) -> None:
        if self.strength_label is None:
            return
        label, state, score = password_strength_state(text)
        self.strength_label.setText(f"Seguridad: {label}")
        _set_dyn_state(self.strength_label, "state", state)
        if self.strength_bar is not None:
            self.strength_bar.setValue(score)
            _set_dyn_state(self.strength_bar, "strength", state)

    def _show_error(self, message: str) -> None:
        self.error_label.setText(message)
        self.error_label.setVisible(True)

    def _clear_error(self) -> None:
        if self.error_label.isVisible():
            self.error_label.clear()
            self.error_label.setVisible(False)

    def _reset_validating(self) -> None:
        try:
            self._validating = False
        except RuntimeError:
            pass  # diálogo ya destruido: nada que liberar

    def _validate(self) -> None:
        # Deduplicación: una sola pulsación de Enter puede activar
        # ``returnPressed`` y justo después ``accepted`` del botón por
        # defecto, de forma síncrona. La segunda llamada del mismo giro se
        # ignora; la bandera se libera en el siguiente giro para no
        # bloquear reintentos posteriores.
        if self._validating:
            return
        self._validating = True
        QTimer.singleShot(0, self._reset_validating)
        password = self.password_edit.text()
        # El mínimo solo aplica al CREAR: en desbloqueo se acepta
        # cualquier contraseña no vacía (las bóvedas legacy abiertas
        # con contraseñas de 8–11 caracteres —anterior mínimo— siguen
        # entrando; core decide si es la correcta).
        if self._mode == self.MODE_CREATE:
            if len(password) < MIN_MASTER_PASSWORD_LENGTH:
                self._show_error(
                    f"La contraseña debe tener al menos "
                    f"{MIN_MASTER_PASSWORD_LENGTH} caracteres."
                )
                # Hacer el error perceptible sin borrar nada: foco + texto
                # seleccionado para corregir de inmediato.
                self.password_edit.setFocus()
                self.password_edit.selectAll()
                return
        elif not password:
            self._show_error("Introduce la contraseña maestra.")
            self.password_edit.setFocus()
            return
        if self._mode == self.MODE_CREATE and self.confirm_edit is not None:
            if password != self.confirm_edit.text():
                self._show_error("Las contraseñas no coinciden.")
                self.confirm_edit.setFocus()
                self.confirm_edit.selectAll()
                return
        self.accept()

    def done(self, result: int) -> None:
        # Captura ANTES de cerrar (el caller lee password() tras exec());
        # luego vacía los edits y programa la destrucción: sin esto el
        # diálogo padreado sobrevivía oculto con la contraseña en memoria
        # pese a VaultManager.lock().
        if result == QDialog.DialogCode.Accepted:
            self._captured_password = self.password_edit.text()
        super().done(result)
        self.password_edit.clear()
        if self.confirm_edit is not None:
            self.confirm_edit.clear()
        QTimer.singleShot(0, self._delete_later_quietly)

    def _delete_later_quietly(self) -> None:
        try:
            self.deleteLater()
        except RuntimeError:
            pass

    def password(self) -> str:
        if self._captured_password is not None:
            return self._captured_password
        return self.password_edit.text()


class CredentialDialog(QDialog):
    """Create or edit a single credential, with a secure password generator."""

    def __init__(
        self,
        entry: dict[str, str] | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self._entry = entry or {}
        # Igual que MasterPasswordDialog: captura al aceptar + vaciado +
        # destrucción programada (done()). _entry también guarda la
        # contraseña en claro y se descarta al cerrar.
        self._captured_data: dict[str, str] | None = None
        is_edit = bool(entry)

        self.setWindowTitle("Editar credencial" if is_edit else "Nueva credencial")
        self.setModal(True)
        self.setMinimumWidth(480)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 18)
        layout.setSpacing(12)

        title = QLabel("Editar credencial" if is_edit else "Añadir credencial")
        title.setObjectName("heading")
        layout.addWidget(title)

        form = QFormLayout()
        form.setSpacing(9)

        self.service_edit = QLineEdit(self._entry.get("service", ""))
        self.service_edit.setPlaceholderText("Ej. GitHub, correo, banco...")
        form.addRow("Servicio / Sitio", self.service_edit)

        self.username_edit = QLineEdit(self._entry.get("username", ""))
        self.username_edit.setPlaceholderText("Usuario o email")
        form.addRow("Usuario / Email", self.username_edit)

        self.password_edit = QLineEdit(self._entry.get("password", ""))
        self.password_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.password_edit.setPlaceholderText("Contraseña")
        form.addRow("Contraseña", self.password_edit)

        layout.addLayout(form)

        self.show_check = QCheckBox("Mostrar contraseña")
        self.show_check.toggled.connect(self._toggle_visibility)
        layout.addWidget(self.show_check)

        self.strength_label = QLabel("Sin contraseña")
        self.strength_label.setObjectName("vaultStrength")
        _set_dyn_state(self.strength_label, "state", "empty")
        layout.addWidget(self.strength_label)
        self.strength_bar = QProgressBar()
        self.strength_bar.setObjectName("vaultStrengthBar")
        self.strength_bar.setRange(0, STRENGTH_MAX_SCORE)
        self.strength_bar.setValue(0)
        self.strength_bar.setTextVisible(False)
        _set_dyn_state(self.strength_bar, "strength", "empty")
        layout.addWidget(self.strength_bar)
        self.password_edit.textChanged.connect(self._update_strength)

        generator = QFrame()
        generator.setObjectName("panel")
        generator_layout = QHBoxLayout(generator)
        generator_layout.setContentsMargins(12, 10, 12, 10)
        generator_layout.setSpacing(8)

        generator_layout.addWidget(QLabel("Generador:"))
        self.length_spin = QSpinBox()
        self.length_spin.setRange(12, 64)
        self.length_spin.setValue(20)
        self.length_spin.setSuffix(" car.")
        generator_layout.addWidget(self.length_spin)

        self.symbols_check = QCheckBox("Símbolos")
        self.symbols_check.setChecked(True)
        generator_layout.addWidget(self.symbols_check)
        generator_layout.addStretch(1)

        self.generate_button = QPushButton("Generar")
        self.generate_button.clicked.connect(self._generate_password)
        generator_layout.addWidget(self.generate_button)

        layout.addWidget(generator)

        self.error_label = QLabel("")
        self.error_label.setWordWrap(True)
        self.error_label.setObjectName("vaultDialogError")
        self.error_label.setVisible(False)
        layout.addWidget(self.error_label)

        self.service_edit.textChanged.connect(self._clear_error)
        self.password_edit.textChanged.connect(self._clear_error)
        self._update_strength(self._entry.get("password", ""))

        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save
            | QDialogButtonBox.StandardButton.Cancel
        )
        save_button = self.buttons.button(QDialogButtonBox.StandardButton.Save)
        save_button.setText("Guardar")
        save_button.setObjectName("primaryButton")
        save_button.setDefault(True)
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Cancelar")
        self.buttons.accepted.connect(self._validate)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

        self.service_edit.setFocus()

    def _toggle_visibility(self, visible: bool) -> None:
        self.password_edit.setEchoMode(
            QLineEdit.EchoMode.Normal if visible else QLineEdit.EchoMode.Password
        )

    def _update_strength(self, text: str) -> None:
        label, state, score = password_strength_state(text)
        self.strength_label.setText(f"Seguridad: {label}")
        _set_dyn_state(self.strength_label, "state", state)
        self.strength_bar.setValue(score)
        _set_dyn_state(self.strength_bar, "strength", state)

    def _generate_password(self) -> None:
        password = generate_password(
            self.length_spin.value(), self.symbols_check.isChecked()
        )
        self.password_edit.setText(password)
        self.show_check.setChecked(True)
        self._clear_error()

    def _clear_error(self) -> None:
        if self.error_label.isVisible():
            self.error_label.clear()
            self.error_label.setVisible(False)

    def _validate(self) -> None:
        if not self.service_edit.text().strip():
            self.error_label.setText("El nombre del servicio es obligatorio.")
            self.error_label.setVisible(True)
            self.service_edit.setFocus()
            return
        if not self.password_edit.text():
            self.error_label.setText("La contraseña es obligatoria.")
            self.error_label.setVisible(True)
            self.password_edit.setFocus()
            return
        self.accept()

    def done(self, result: int) -> None:
        if result == QDialog.DialogCode.Accepted:
            self._captured_data = {
                "service": self.service_edit.text().strip(),
                "username": self.username_edit.text().strip(),
                "password": self.password_edit.text(),
            }
        super().done(result)
        self.service_edit.clear()
        self.username_edit.clear()
        self.password_edit.clear()
        self._entry = {}
        QTimer.singleShot(0, self._delete_later_quietly)

    def _delete_later_quietly(self) -> None:
        try:
            self.deleteLater()
        except RuntimeError:
            pass

    def data(self) -> dict[str, str]:
        if self._captured_data is not None:
            return dict(self._captured_data)
        return {
            "service": self.service_edit.text().strip(),
            "username": self.username_edit.text().strip(),
            "password": self.password_edit.text(),
        }


class TmdbKeyInputDialog(QDialog):
    """Diálogo de entrada oculta para la clave TMDB (Fase 2D.2-b).

    Texto siempre oculto por defecto (``QLineEdit.Password``) con opción
    de mostrar temporalmente. Valida que la entrada no esté vacía ni
    contenga solo espacios. Nunca muestra una clave preexistente.
    Vive aquí (antes en ``ui.vault_tab``) para poder abrirse desde
    Ajustes sin arrastrar la pestaña Bóveda.
    """

    def __init__(
        self,
        parent: QWidget | None = None,
        title: str = "Configurar clave TMDB",
        field_label: str = "Clave TMDB",
        placeholder: str = "Pega aquí la clave TMDB",
        info_text: str | None = None,
    ):
        super().__init__(parent)
        self._captured_key: str | None = None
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
            info_text
            or "La clave se guarda solo en la bóveda cifrada. "
            "No se muestra ni se envía a ningún servicio."
        )
        info.setWordWrap(True)
        info.setObjectName("subheading")
        layout.addWidget(info)

        form = QFormLayout()
        form.setSpacing(9)
        self.key_edit = QLineEdit()
        self.key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.key_edit.setPlaceholderText(placeholder)
        self.key_edit.setClearButtonEnabled(True)
        self.key_edit.setMaxLength(512)
        form.addRow(field_label, self.key_edit)
        layout.addLayout(form)

        self.show_check = QCheckBox("Mostrar temporalmente")
        self.show_check.toggled.connect(self._toggle_visibility)
        layout.addWidget(self.show_check)

        self.error_label = QLabel("")
        self.error_label.setWordWrap(True)
        self.error_label.setObjectName("vaultDialogError")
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

    def done(self, result: int) -> None:
        if result == QDialog.DialogCode.Accepted:
            self._captured_key = self.key_edit.text().strip()
        super().done(result)
        self.key_edit.clear()
        QTimer.singleShot(0, self._delete_later_quietly)

    def _delete_later_quietly(self) -> None:
        try:
            self.deleteLater()
        except RuntimeError:
            pass

    def key(self) -> str:
        """Devuelve la entrada saneada (sin espacios extremos)."""
        if self._captured_key is not None:
            return self._captured_key
        return self.key_edit.text().strip()
