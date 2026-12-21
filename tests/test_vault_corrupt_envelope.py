"""Regresión: vault.enc ilegible/no-UTF8 o JSON patológico.

Causa raíz: ``VaultManager._read_envelope()`` capturaba ``OSError`` al
leer ``vault.enc``, pero no ``UnicodeDecodeError``. Con bytes no UTF-8
la excepción cruda atravesaba ``unlock()`` (no es ``VaultError``) y
moría silenciosamente dentro del slot Qt ``_unlock_loop``: sin diálogo,
sin desbloqueo y sin cambio de vista, tanto con contraseña correcta
como incorrecta.

Contrato fijado aquí: cualquier fallo de lectura/decodificación del
sobre se convierte en ``VaultCorruptedError`` (con encadenamiento) y la
interfaz lo comunica con el diálogo diferenciado "Bóveda dañada".

Todo ficticio: bóvedas y contraseñas en directorios temporales. Nunca
se toca la bóveda real ni la configuración real.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

FICTITIOUS_PASSWORD = "ficticia-corrupt-envelope-xyz"
FICTITIOUS_WRONG = "erronea-ficticia-12345678"
BINARY_PAYLOAD = b"\x89PNG\r\n\x1a\n\xff\xfe\x00vault\x80\x81binario"


def _write(path: Path, payload: bytes) -> None:
    path.write_bytes(payload)


class CorruptEnvelopeManagerTests(unittest.TestCase):
    def _manager(self, tmp: str, payload: bytes):
        from core.vault_manager import VaultManager

        vault_path = Path(tmp) / "vault.enc"
        _write(vault_path, payload)
        return VaultManager(str(vault_path))

    def test_binary_non_utf8_raises_corrupted_not_unicode_error(self) -> None:
        """A: bytes no UTF-8 -> VaultCorruptedError, nunca UnicodeDecodeError."""
        from core.vault_manager import VaultCorruptedError

        with tempfile.TemporaryDirectory() as tmp:
            manager = self._manager(tmp, BINARY_PAYLOAD)
            with self.assertRaises(VaultCorruptedError):
                manager.unlock(FICTITIOUS_PASSWORD)
            try:
                manager.unlock(FICTITIOUS_PASSWORD)
            except VaultCorruptedError as exc:
                self.assertIsInstance(exc.__cause__, UnicodeDecodeError)
            self.assertFalse(manager.is_unlocked)

    def test_deeply_nested_json_raises_corrupted_not_recursion_error(self) -> None:
        """JSON patológicamente anidado -> VaultCorruptedError, nunca RecursionError."""
        from core.vault_manager import VaultCorruptedError

        depth = 100_000
        payload = ("[" * depth + "]" * depth).encode("ascii")
        with tempfile.TemporaryDirectory() as tmp:
            manager = self._manager(tmp, payload)
            with self.assertRaises(VaultCorruptedError):
                manager.unlock(FICTITIOUS_PASSWORD)
            try:
                manager.unlock(FICTITIOUS_PASSWORD)
            except VaultCorruptedError as exc:
                self.assertIsInstance(exc.__cause__, RecursionError)
            self.assertFalse(manager.is_unlocked)

    def test_missing_iterations_is_corrupt_not_wrong_password(self) -> None:
        """Sin iterations no se adivina el coste KDF (600k/10k divergían).

        Parser único manager+backups: un envelope sin iterations es
        corrupto en ambos, nunca "contraseña incorrecta" en uno y
        "ok" estructural en otro.
        """
        import base64 as _b64
        import json as _json

        from core import vault_backup as vb
        from core.vault_manager import VaultCorruptedError

        envelope = {
            "version": 1,
            "kdf": "pbkdf2-hmac-sha256",
            "salt": _b64.b64encode(b"s" * 16).decode("ascii"),
            "token": "dG9rZW4=",
        }
        payload = _json.dumps(envelope).encode("utf-8")
        with tempfile.TemporaryDirectory() as tmp:
            manager = self._manager(tmp, payload)
            with self.assertRaises(VaultCorruptedError):
                manager.unlock(FICTITIOUS_PASSWORD)
            info = vb.verify_backup(Path(tmp) / "vault.enc")
            self.assertEqual(info.status, "corrupt")

    def test_future_version_is_corrupt_in_manager_incompatible_in_backup(
        self,
    ) -> None:
        import base64 as _b64
        import json as _json

        from core import vault_backup as vb
        from core.vault_manager import VaultCorruptedError

        envelope = {
            "version": 999,
            "kdf": "pbkdf2-hmac-sha256",
            "iterations": 600000,
            "salt": _b64.b64encode(b"s" * 16).decode("ascii"),
            "token": "dG9rZW4=",
        }
        payload = _json.dumps(envelope).encode("utf-8")
        with tempfile.TemporaryDirectory() as tmp:
            manager = self._manager(tmp, payload)
            with self.assertRaises(VaultCorruptedError):
                manager.unlock(FICTITIOUS_PASSWORD)
            info = vb.verify_backup(Path(tmp) / "vault.enc")
            self.assertEqual(info.status, "incompatible")

    def test_other_corrupt_shapes_still_corrupted(self) -> None:
        """Vacíos/texto/JSON sin campos siguen siendo VaultCorruptedError."""
        from core.vault_manager import VaultCorruptedError

        cases = [
            b"",
            b"esto no es una boveda",
            b"[1,2,3]",
            b"null",
            b'{"foo": 1}',
        ]
        for payload in cases:
            with self.subTest(payload=payload[:20]), tempfile.TemporaryDirectory() as tmp:
                manager = self._manager(tmp, payload)
                with self.assertRaises(VaultCorruptedError):
                    manager.unlock(FICTITIOUS_PASSWORD)
                self.assertFalse(manager.is_unlocked)


class CorruptEnvelopeUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def _make_tab(self, tmp: str, payload: bytes | None):
        from core.vault_manager import VaultManager
        from ui.vault_tab import VaultTab

        vault_path = Path(tmp) / "vault.enc"
        if payload is None:
            manager = VaultManager(str(vault_path))
            manager.create(FICTITIOUS_PASSWORD)
            manager.lock()
        else:
            _write(vault_path, payload)
            manager = VaultManager(str(vault_path))
        # Etapa 1: suprime el arranque diferido (timer hijo del tab).
        with mock.patch(
            "ui.vault_tab.VaultTab._startup", lambda self: None
        ):
            return VaultTab(vault=manager)

    def test_b_binary_file_shows_damaged_dialog_and_stays_locked(self) -> None:
        """B: fichero binario -> critical 'Bóveda dañada', sin warning, bloqueada."""
        from PySide6.QtWidgets import QDialog

        from ui import vault_tab as vault_mod

        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp, BINARY_PAYLOAD)
            try:
                with (
                    mock.patch.object(
                        vault_mod.MasterPasswordDialog,
                        "exec",
                        return_value=QDialog.DialogCode.Accepted,
                    ),
                    mock.patch.object(
                        vault_mod.MasterPasswordDialog,
                        "password",
                        return_value=FICTITIOUS_PASSWORD,
                    ),
                    mock.patch.object(
                        vault_mod.QMessageBox, "warning"
                    ) as warn_mock,
                    mock.patch.object(
                        vault_mod.QMessageBox, "critical"
                    ) as crit_mock,
                ):
                    # No debe escapar ninguna excepción del slot.
                    tab._unlock_or_create()
                self.assertEqual(warn_mock.call_count, 0)
                self.assertEqual(crit_mock.call_count, 1)
                title = crit_mock.call_args[0][1]
                self.assertEqual(title, "Bóveda dañada")
                self.assertFalse(tab.vault.is_unlocked)
                self.assertEqual(tab.stack.currentIndex(), 0)
            finally:
                tab.deleteLater()
                self._app.processEvents()

    def test_c_wrong_password_still_warns_and_retries(self) -> None:
        """C: fichero sano + incorrecta -> aviso habitual y reintento."""
        from PySide6.QtWidgets import QDialog

        from ui import vault_tab as vault_mod

        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp, None)
            try:
                passwords = [FICTITIOUS_WRONG, FICTITIOUS_PASSWORD]

                def fake_password(_self):
                    return passwords.pop(0)

                with (
                    mock.patch.object(
                        vault_mod.MasterPasswordDialog,
                        "exec",
                        return_value=QDialog.DialogCode.Accepted,
                    ),
                    mock.patch.object(
                        vault_mod.MasterPasswordDialog, "password", fake_password
                    ),
                    mock.patch.object(
                        vault_mod.QMessageBox, "warning"
                    ) as warn_mock,
                    mock.patch.object(
                        vault_mod.QMessageBox, "critical"
                    ) as crit_mock,
                ):
                    tab._unlock_or_create()
                self.assertEqual(warn_mock.call_count, 1)
                self.assertEqual(crit_mock.call_count, 0)
                self.assertTrue(tab.vault.is_unlocked)
                self.assertEqual(tab.stack.currentIndex(), 1)
            finally:
                tab.deleteLater()
                self._app.processEvents()

    def test_d_correct_password_unlocks_and_emits(self) -> None:
        """D: fichero sano + correcta -> desbloquea, vista y señal."""
        from PySide6.QtWidgets import QDialog

        from ui import vault_tab as vault_mod

        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp, None)
            seen: list[bool] = []
            tab.vaultStateChanged.connect(seen.append)
            try:
                with (
                    mock.patch.object(
                        vault_mod.MasterPasswordDialog,
                        "exec",
                        return_value=QDialog.DialogCode.Accepted,
                    ),
                    mock.patch.object(
                        vault_mod.MasterPasswordDialog,
                        "password",
                        return_value=FICTITIOUS_PASSWORD,
                    ),
                    mock.patch.object(
                        vault_mod.QMessageBox, "warning"
                    ) as warn_mock,
                    mock.patch.object(
                        vault_mod.QMessageBox, "critical"
                    ) as crit_mock,
                ):
                    tab.btn_unlock.click()
                    self._app.processEvents()
                self.assertEqual(warn_mock.call_count, 0)
                self.assertEqual(crit_mock.call_count, 0)
                self.assertTrue(tab.vault.is_unlocked)
                self.assertEqual(tab.stack.currentIndex(), 1)
                self.assertEqual(seen, [True])
                self.assertEqual(tab.status_label.text(), "Bóveda desbloqueada.")
            finally:
                tab.deleteLater()
                self._app.processEvents()


if __name__ == "__main__":
    unittest.main()
