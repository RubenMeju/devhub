"""Visibilidad del diálogo de desbloqueo: oculto vs visible (Fase 2).

Investiga con el diálogo REAL ``MasterPasswordDialog`` y bóvedas temporales
por qué el desbloqueo "parece no funcionar" con la contraseña enmascarada.

Seguridad estricta (solo sintético):
* Contraseñas inventadas, bóvedas solo en ``tempfile.TemporaryDirectory``.
* Nunca se toca la bóveda real, ``auth.json`` ni la configuración real:
  el gestor siempre recibe una ruta explícita temporal y ningún test llama
  a ``load_config``/migraciones.
* Nunca se imprime ni se registra la contraseña: todas las aserciones usan
  mensajes estáticos y comparaciones booleanas; ni siquiera los mensajes de
  fallo de ``unittest`` reciben el valor (se usa ``assertTrue(x == y)`` en
  lugar de ``assertEqual`` para no volcar operandos).

Limitación conocida offscreen: ``QWidget.isVisible()`` devuelve False si el
diálogo nunca se mostró, aunque el error esté activo; por eso los tests que
verifican el error inline hacen ``show()`` primero y además comprueban el
texto no vacío.

Fase 3 (tests 11-16): envío explícito con Enter sin doble validación, error
de longitud con foco+selección, cancelación intacta y reintento tras
contraseña incorrecta con aviso claro y sin filtraciones.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

FICTITIOUS_PASSWORD = "ficticia-visibilidad-xyz-123"
FICTITIOUS_WRONG = "ficticia-erronea-xyz-456"
FICTITIOUS_SHORT = "abc"


class VaultDialogVisibilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def _pump(self) -> None:
        self._app.processEvents()
        self._app.processEvents()

    def _make_locked_manager(self, tmp: str):
        from core.vault_manager import VaultManager

        manager = VaultManager(str(Path(tmp) / "vault.enc"))
        manager.create(FICTITIOUS_PASSWORD)
        manager.lock()
        return manager

    def _make_dialog(self, visible: bool = False):
        from ui.vault_dialogs import MasterPasswordDialog

        dialog = MasterPasswordDialog(MasterPasswordDialog.MODE_UNLOCK)
        dialog.password_edit.setText(FICTITIOUS_PASSWORD)
        if visible:
            dialog.show_check.setChecked(True)
        return dialog

    def _destroy(self, dialog) -> None:
        dialog.deleteLater()
        self._pump()

    # 1. Modo oculto: echo inicial Password y contenido conservado.
    def test_1_hidden_keeps_content(self) -> None:
        from PySide6.QtWidgets import QLineEdit

        dialog = self._make_dialog(visible=False)
        try:
            self.assertTrue(
                dialog.password_edit.echoMode() == QLineEdit.EchoMode.Password,
                "el modo inicial debe ser Password",
            )
            self.assertEqual(
                len(dialog.password_edit.text()), len(FICTITIOUS_PASSWORD),
                "longitud conservada en modo oculto",
            )
            self.assertTrue(
                dialog.password_edit.text() == FICTITIOUS_PASSWORD,
                "contenido conservado en modo oculto",
            )
            self.assertTrue(
                dialog.password() == FICTITIOUS_PASSWORD,
                "password() coincide en modo oculto",
            )
        finally:
            self._destroy(dialog)

    # 2. Modo visible: mismo contenido que en oculto.
    def test_2_visible_keeps_same_content(self) -> None:
        from PySide6.QtWidgets import QLineEdit

        dialog = self._make_dialog(visible=True)
        try:
            self.assertTrue(
                dialog.password_edit.echoMode() == QLineEdit.EchoMode.Normal,
                "tras mostrar debe ser Normal",
            )
            self.assertEqual(
                len(dialog.password_edit.text()), len(FICTITIOUS_PASSWORD),
                "longitud conservada en modo visible",
            )
            self.assertTrue(
                dialog.password() == FICTITIOUS_PASSWORD,
                "password() coincide en modo visible",
            )
        finally:
            self._destroy(dialog)

    # 3. Alternar visibilidad no pierde ni altera el contenido.
    def test_3_toggle_preserves_exact_content(self) -> None:
        from PySide6.QtWidgets import QLineEdit

        dialog = self._make_dialog(visible=False)
        try:
            before = dialog.password_edit.text()
            dialog.show_check.setChecked(True)
            shown = dialog.password_edit.text()
            dialog.show_check.setChecked(False)
            hidden_again = dialog.password_edit.text()
            self.assertTrue(
                dialog.password_edit.echoMode() == QLineEdit.EchoMode.Password,
                "tras ocultar vuelve a Password",
            )
            self.assertTrue(
                before == shown == hidden_again == FICTITIOUS_PASSWORD,
                "el contenido sobrevive al alternar visibilidad",
            )
            self.assertEqual(
                len(shown), len(FICTITIOUS_PASSWORD),
                "longitud intacta tras alternar",
            )
        finally:
            self._destroy(dialog)

    # 4. Envío por botón en MODO OCULTO: _validate + Accepted + unlock real.
    def test_4_hidden_button_submit_unlocks(self) -> None:
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QDialog, QDialogButtonBox

        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_locked_manager(tmp)
            dialog = self._make_dialog(visible=False)
            try:
                ok_button = dialog.buttons.button(
                    QDialogButtonBox.StandardButton.Ok
                )
                calls = {"validate": 0}
                original = dialog._validate

                def counting() -> None:
                    calls["validate"] += 1
                    original()

                dialog.buttons.accepted.disconnect()
                dialog.buttons.accepted.connect(counting)
                QTimer.singleShot(0, ok_button.click)
                code = dialog.exec()
                self.assertTrue(calls["validate"] >= 1, "clic ejecuta _validate")
                self.assertTrue(
                    code == QDialog.DialogCode.Accepted,
                    "el diálogo acepta en modo oculto",
                )
                seen = {"match": False}
                real_unlock = manager.unlock

                def spy(arg: str) -> None:
                    # Solo registra si coincide; el valor jamás se guarda.
                    seen["match"] = arg == FICTITIOUS_PASSWORD
                    real_unlock(arg)

                manager.unlock = spy  # type: ignore[method-assign]
                try:
                    manager.unlock(dialog.password())
                finally:
                    manager.unlock = real_unlock  # type: ignore[method-assign]
                self.assertTrue(
                    dialog.password() == FICTITIOUS_PASSWORD,
                    "lo entregado a unlock coincide en modo oculto",
                )
                self.assertTrue(
                    seen["match"], "unlock recibió lo esperado en modo oculto"
                )
                self.assertTrue(manager.is_unlocked, "la bóveda se desbloquea")
            finally:
                manager.lock()
                self._destroy(dialog)

    # 5. Envío por botón en MODO VISIBLE: idéntico al oculto.
    def test_5_visible_button_submit_unlocks(self) -> None:
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QDialog, QDialogButtonBox

        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_locked_manager(tmp)
            dialog = self._make_dialog(visible=True)
            try:
                ok_button = dialog.buttons.button(
                    QDialogButtonBox.StandardButton.Ok
                )
                calls = {"validate": 0}
                original = dialog._validate

                def counting() -> None:
                    calls["validate"] += 1
                    original()

                dialog.buttons.accepted.disconnect()
                dialog.buttons.accepted.connect(counting)
                QTimer.singleShot(0, ok_button.click)
                code = dialog.exec()
                self.assertTrue(calls["validate"] >= 1, "clic ejecuta _validate")
                self.assertTrue(
                    code == QDialog.DialogCode.Accepted,
                    "el diálogo acepta en modo visible",
                )
                manager.unlock(dialog.password())
                self.assertTrue(
                    dialog.password() == FICTITIOUS_PASSWORD,
                    "lo entregado a unlock coincide en modo visible",
                )
                self.assertTrue(manager.is_unlocked, "la bóveda se desbloquea")
            finally:
                manager.lock()
                self._destroy(dialog)

    # 6. Enter con foco en el campo, MODO OCULTO.
    def test_6_enter_submits_hidden(self) -> None:
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QDialog

        dialog = self._make_dialog(visible=False)
        try:
            calls = {"validate": 0}
            original_accept = dialog.accept

            def counting() -> None:
                calls["validate"] += 1
                original_accept()

            dialog.accept = counting  # type: ignore[method-assign]
            dialog.show()
            self._pump()
            dialog.password_edit.setFocus()
            self._pump()
            QTest.keyClick(dialog.password_edit, Qt.Key_Return)
            self._pump()
            self.assertTrue(calls["validate"] >= 1, "Enter ejecuta _validate")
            self.assertTrue(
                dialog.result() == QDialog.DialogCode.Accepted,
                "Enter acepta en modo oculto",
            )
        finally:
            self._destroy(dialog)

    # 7. Enter con foco en el campo, MODO VISIBLE.
    def test_7_enter_submits_visible(self) -> None:
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QDialog

        dialog = self._make_dialog(visible=True)
        try:
            calls = {"validate": 0}
            original_accept = dialog.accept

            def counting() -> None:
                calls["validate"] += 1
                original_accept()

            dialog.accept = counting  # type: ignore[method-assign]
            dialog.show()
            self._pump()
            dialog.password_edit.setFocus()
            self._pump()
            QTest.keyClick(dialog.password_edit, Qt.Key_Return)
            self._pump()
            self.assertTrue(calls["validate"] >= 1, "Enter ejecuta _validate")
            self.assertTrue(
                dialog.result() == QDialog.DialogCode.Accepted,
                "Enter acepta en modo visible",
            )
        finally:
            self._destroy(dialog)

    # 8. Contraseña incorrecta en ambos modos: validación local pasa,
    #    unlock lanza WrongMasterPasswordError y sigue bloqueada.
    def test_8_wrong_password_both_modes(self) -> None:
        from PySide6.QtWidgets import QDialog

        from core.vault_manager import WrongMasterPasswordError

        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_locked_manager(tmp)
            for visible in (False, True):
                dialog = self._make_dialog(visible=visible)
                dialog.password_edit.setText(FICTITIOUS_WRONG)
                try:
                    dialog._validate()
                    self.assertTrue(
                        dialog.result() == QDialog.DialogCode.Accepted,
                        "la validación local pasa con longitud suficiente",
                    )
                    with self.assertRaises(WrongMasterPasswordError):
                        manager.unlock(dialog.password())
                    self.assertFalse(
                        manager.is_unlocked, "sigue bloqueada tras el error"
                    )
                finally:
                    self._destroy(dialog)

    # 9. Contraseña corta: error de VALIDACIÓN (diálogo no acepta, sin unlock).
    def test_9_short_password_is_validation_error(self) -> None:
        from PySide6.QtWidgets import QDialog

        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_locked_manager(tmp)
            dialog = self._make_dialog(visible=False)
            dialog.password_edit.setText(FICTITIOUS_SHORT)
            try:
                dialog.show()
                self._pump()
                dialog._validate()
                self._pump()
                self.assertTrue(
                    dialog.result() != QDialog.DialogCode.Accepted,
                    "una contraseña corta no acepta el diálogo",
                )
                self.assertTrue(
                    dialog.error_label.text() != "",
                    "la validación muestra mensaje inline",
                )
                self.assertTrue(
                    dialog.error_label.isVisible(),
                    "el mensaje inline queda visible",
                )
                self.assertFalse(
                    manager.is_unlocked, "no hay intento de desbloqueo"
                )
            finally:
                self._destroy(dialog)

    # 10. Ausencia de filtración: ningún mensaje contiene la contraseña.
    def test_10_no_password_in_messages_or_logs(self) -> None:
        from core.vault_manager import WrongMasterPasswordError

        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_locked_manager(tmp)
            dialog = self._make_dialog(visible=False)
            dialog.password_edit.setText(FICTITIOUS_SHORT)
            try:
                dialog.show()
                self._pump()
                dialog._validate()
                self._pump()
                self.assertFalse(
                    FICTITIOUS_PASSWORD in dialog.error_label.text(),
                    "el error de validación no filtra la contraseña",
                )
            finally:
                self._destroy(dialog)
            try:
                manager.unlock(FICTITIOUS_WRONG)
            except WrongMasterPasswordError as exc:
                self.assertFalse(
                    FICTITIOUS_WRONG in str(exc),
                    "el error de contraseña no filtra el valor",
                )
            except Exception as exc:  # noqa: BLE001 - solo inspecciona el texto
                self.assertFalse(
                    FICTITIOUS_WRONG in str(exc),
                    "ningún error filtra el valor",
                )
            else:
                self.fail("debía lanzar WrongMasterPasswordError")


    # 11. Enter valida EXACTAMENTE una vez en MODO OCULTO (sin doble envío).
    def test_11_enter_single_validation_hidden(self) -> None:
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QDialog

        dialog = self._make_dialog(visible=False)
        try:
            accepts = {"n": 0}
            original_accept = dialog.accept

            def counting_accept() -> None:
                accepts["n"] += 1
                original_accept()

            dialog.accept = counting_accept  # type: ignore[method-assign]
            dialog.show()
            self._pump()
            dialog.password_edit.setFocus()
            self._pump()
            QTest.keyClick(dialog.password_edit, Qt.Key_Return)
            self._pump()
            self.assertTrue(
                accepts["n"] == 1,
                "una pulsación de Enter provoca una sola validación",
            )
            self.assertTrue(
                dialog.result() == QDialog.DialogCode.Accepted,
                "Enter acepta en modo oculto",
            )
        finally:
            self._destroy(dialog)

    # 12. Enter valida EXACTAMENTE una vez en MODO VISIBLE.
    def test_12_enter_single_validation_visible(self) -> None:
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QDialog

        dialog = self._make_dialog(visible=True)
        try:
            accepts = {"n": 0}
            original_accept = dialog.accept

            def counting_accept() -> None:
                accepts["n"] += 1
                original_accept()

            dialog.accept = counting_accept  # type: ignore[method-assign]
            dialog.show()
            self._pump()
            dialog.password_edit.setFocus()
            self._pump()
            QTest.keyClick(dialog.password_edit, Qt.Key_Return)
            self._pump()
            self.assertTrue(
                accepts["n"] == 1,
                "una pulsación de Enter provoca una sola validación",
            )
            self.assertTrue(
                dialog.result() == QDialog.DialogCode.Accepted,
                "Enter acepta en modo visible",
            )
        finally:
            self._destroy(dialog)

    # 13. Error corto vía Enter: un solo mensaje, con foco, selección y
    #     texto intacto (nada se borra).
    def test_13_short_enter_error_focus_selection_kept(self) -> None:
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QDialog

        from core.vault_manager import MIN_MASTER_PASSWORD_LENGTH

        dialog = self._make_dialog(visible=False)
        dialog.password_edit.setText(FICTITIOUS_SHORT)
        try:
            errors: dict = {"n": 0, "texts": []}
            original_show = dialog._show_error

            def counting_show(message: str) -> None:
                errors["n"] += 1
                errors["texts"].append(message)
                original_show(message)

            dialog._show_error = counting_show  # type: ignore[method-assign]
            dialog.show()
            self._pump()
            dialog.password_edit.setFocus()
            self._pump()
            QTest.keyClick(dialog.password_edit, Qt.Key_Return)
            self._pump()
            self.assertTrue(
                errors["n"] == 1, "el error se muestra una sola vez"
            )
            self.assertTrue(
                dialog.result() != QDialog.DialogCode.Accepted,
                "no acepta con contraseña corta",
            )
            self.assertTrue(
                dialog.error_label.isVisible(),
                "el mensaje de error queda visible",
            )
            self.assertTrue(
                str(MIN_MASTER_PASSWORD_LENGTH) in dialog.error_label.text(),
                "el mensaje indica la longitud mínima",
            )
            self.assertTrue(
                dialog.password_edit.hasFocus(),
                "el campo recupera el foco tras el error",
            )
            self.assertTrue(
                len(dialog.password_edit.selectedText())
                == len(FICTITIOUS_SHORT),
                "el contenido queda seleccionado para corregir",
            )
            self.assertTrue(
                dialog.password_edit.text() == FICTITIOUS_SHORT,
                "el error no borra la contraseña introducida",
            )
            self.assertFalse(
                FICTITIOUS_SHORT in dialog.error_label.text(),
                "el mensaje no filtra el valor introducido",
            )
        finally:
            self._destroy(dialog)

    # 14. Botón «Desbloquear»: una sola validación en ambos modos.
    def test_14_button_single_validation_both_modes(self) -> None:
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QDialog, QDialogButtonBox

        for visible in (False, True):
            dialog = self._make_dialog(visible=visible)
            try:
                accepts = {"n": 0}
                original_accept = dialog.accept

                def counting_accept() -> None:
                    accepts["n"] += 1
                    original_accept()

                dialog.accept = counting_accept  # type: ignore[method-assign]
                ok_button = dialog.buttons.button(
                    QDialogButtonBox.StandardButton.Ok
                )
                QTimer.singleShot(0, ok_button.click)
                code = dialog.exec()
                self.assertTrue(
                    accepts["n"] == 1, "un clic provoca una sola validación"
                )
                self.assertTrue(
                    code == QDialog.DialogCode.Accepted,
                    "el botón acepta en ambos modos",
                )
            finally:
                self._destroy(dialog)

    # 15. Cancelación intacta: a nivel de diálogo y de bucle de desbloqueo.
    def test_15_cancel_intact(self) -> None:
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QDialog, QDialogButtonBox
        from unittest import mock

        # 15a. Diálogo: Cancelar → Rejected, sin aceptar.
        dialog = self._make_dialog(visible=False)
        try:
            cancel_button = dialog.buttons.button(
                QDialogButtonBox.StandardButton.Cancel
            )
            QTimer.singleShot(0, cancel_button.click)
            code = dialog.exec()
            self.assertTrue(
                code == QDialog.DialogCode.Rejected,
                "Cancelar rechaza el diálogo",
            )
        finally:
            self._destroy(dialog)

        # 15b. Bucle: Cancelar → False y la bóveda sigue bloqueada.
        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_locked_manager(tmp)
            tab = self._make_tab_no_autostart(manager)
            try:
                self._click_open_dialog_later(
                    QDialogButtonBox.StandardButton.Cancel
                )
                result = tab._unlock_loop()
                self.assertFalse(result, "cancelar devuelve False")
                self.assertFalse(
                    manager.is_unlocked, "la bóveda sigue bloqueada"
                )
            finally:
                self._destroy_tab(tab)

    # 16. Reintento E2E: incorrecta → aviso claro → correcta → desbloquea.
    def test_16_retry_after_wrong_password_e2e(self) -> None:
        from PySide6.QtWidgets import QDialogButtonBox
        from unittest import mock

        from ui import vault_tab as vault_mod

        with tempfile.TemporaryDirectory() as tmp:
            manager = self._make_locked_manager(tmp)
            tab = self._make_tab_no_autostart(manager)
            try:
                unlock_calls = {"n": 0}
                real_unlock = manager.unlock

                def counting_unlock(password: str) -> None:
                    unlock_calls["n"] += 1
                    real_unlock(password)

                manager.unlock = counting_unlock  # type: ignore[method-assign]
                warnings: list = []

                def fake_warning(*args, **kwargs):  # noqa: ANN002, ANN003
                    warnings.append((args, kwargs))
                    return None

                self._drive_wrong_then_correct()
                with mock.patch.object(
                    vault_mod.QMessageBox, "warning",
                    side_effect=fake_warning,
                ):
                    result = tab._unlock_loop()
                self.assertTrue(result, "el reintento correcto desbloquea")
                self.assertTrue(
                    manager.is_unlocked, "la bóveda queda desbloqueada"
                )
                self.assertTrue(
                    unlock_calls["n"] == 2,
                    "exactamente dos intentos de desbloqueo",
                )
                self.assertTrue(
                    len(warnings) == 1, "un solo aviso de contraseña"
                )
                args, _kwargs = warnings[0]
                self.assertTrue(args[0] is tab, "el aviso tiene padre")
                self.assertTrue(
                    args[1] == "Contraseña incorrecta",
                    "el aviso mantiene su título",
                )
                self.assertFalse(
                    FICTITIOUS_WRONG in args[2]
                    and FICTITIOUS_PASSWORD in args[2],
                    "el aviso no filtra contraseñas",
                )
                self.assertTrue(
                    "intentarlo de nuevo" in args[2],
                    "el aviso explica el reintento",
                )
            finally:
                manager.unlock = real_unlock  # type: ignore[method-assign]
                self._destroy_tab(tab)

    # -- helpers para los tests 15b/16 (diálogo real, botones reales) ----
    def _make_tab_no_autostart(self, manager):
        from unittest import mock

        from ui.vault_tab import VaultTab

        with mock.patch.object(VaultTab, "_startup", lambda self: None):
            tab = VaultTab(vault=manager)
        tab._startup_timer.stop()
        self._pump()
        return tab

    def _destroy_tab(self, tab) -> None:
        from unittest import mock

        from ui import vault_tab as vault_mod

        with (
            mock.patch.object(
                vault_mod.MasterPasswordDialog,
                "exec",
                return_value=0,
            ),
            mock.patch.object(vault_mod.QMessageBox, "critical"),
            mock.patch.object(vault_mod.QMessageBox, "warning"),
            mock.patch.object(vault_mod.QMessageBox, "information"),
        ):
            tab.deleteLater()
            self._pump()

    @staticmethod
    def _open_unlock_dialogs():
        from PySide6.QtWidgets import QApplication

        from ui.vault_dialogs import MasterPasswordDialog

        return [
            widget
            for widget in QApplication.topLevelWidgets()
            if isinstance(widget, MasterPasswordDialog) and widget.isVisible()
        ]

    def _click_open_dialog_later(self, button) -> None:
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QDialogButtonBox

        attempts = {"n": 0}

        def stage() -> None:
            dialogs = self._open_unlock_dialogs()
            if not dialogs and attempts["n"] < 40:
                attempts["n"] += 1
                QTimer.singleShot(50, stage)
                return
            self.assertTrue(dialogs, "el diálogo de desbloqueo se abrió")
            dialogs[0].buttons.button(button).click()

        QTimer.singleShot(0, stage)

    def _drive_wrong_then_correct(self) -> None:
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QDialogButtonBox

        state = {"wrong_sent": False, "attempts": 0}

        def stage() -> None:
            dialogs = self._open_unlock_dialogs()
            if not dialogs:
                if state["attempts"] < 40:
                    state["attempts"] += 1
                    QTimer.singleShot(50, stage)
                return
            dialog = dialogs[0]
            ok_button = dialog.buttons.button(
                QDialogButtonBox.StandardButton.Ok
            )
            if not state["wrong_sent"]:
                dialog.password_edit.setText(FICTITIOUS_WRONG)
                state["wrong_sent"] = True
                ok_button.click()
                # Tras el aviso (mockeado, instantáneo) se reabre el
                # diálogo: volver a sondear para introducir la correcta.
                QTimer.singleShot(100, stage)
            else:
                dialog.password_edit.setText(FICTITIOUS_PASSWORD)
                ok_button.click()

        QTimer.singleShot(0, stage)


if __name__ == "__main__":
    unittest.main()
