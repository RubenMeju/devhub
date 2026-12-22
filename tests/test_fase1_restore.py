"""Tests Fase 1 (F1): restauración segura de copias de la bóveda.

Solo datos ficticios en directorios temporales (bóvedas, contraseñas y
copias sintéticas). Nunca toca el DATA_DIR real ni el vault.enc del usuario:
el sidecar de backups vive junto a la bóveda temporal.
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core import vault_backup as vb  # noqa: E402
from core.vault_manager import (  # noqa: E402
    VaultCorruptedError,
    VaultError,
    VaultManager,
    WrongMasterPasswordError,
)

OLD_PASSWORD = "original-fase1-restore-abc-123"
NEW_PASSWORD = "copia-fase1-restore-xyz-789"


def _make_vault(tmp: str, password: str = OLD_PASSWORD, entries: int = 2):
    manager = VaultManager(str(Path(tmp) / "vault.enc"))
    manager.create(password)
    for i in range(entries):
        manager.add_entry(
            f"Servicio Ficticio {i}", f"user{i}@ficticio.test",
            f"clave-ficticia-{i}",
        )
    manager.lock()
    return manager


class RestoreCoreTests(unittest.TestCase):
    def setUp(self) -> None:
        # Aislar el hook de auto-backup del config.json real.
        patcher = mock.patch(
            "core.config.load_config",
            return_value={"vault_backup": {"enabled": True, "count": 5}},
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_restore_valid_backup_and_unlock_with_copy_password(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp, password=OLD_PASSWORD)
            created = vb.create_backup(manager.vault_path)
            # El auto-backup tras create/add puede haberla creado ya.
            self.assertIn(created.status, ("created", "identical"))
            assert created.path is not None
            # La bóveda actual cambia con otra contraseña.
            manager3 = VaultManager(str(Path(tmp) / "vault.enc"))
            # manager3 está bloqueada: restaura la copia con su contraseña.
            pre = manager3.restore_from_backup(created.path, OLD_PASSWORD)
            self.assertIsNotNone(pre)
            assert pre is not None
            self.assertTrue(Path(pre).is_file())
            # Tras restaurar sigue bloqueada y abre con la contraseña.
            self.assertFalse(manager3.is_unlocked)
            manager3.unlock(OLD_PASSWORD)
            self.assertEqual(len(manager3.list_entries()), 2)
            manager3.lock()

    def test_restore_with_different_password(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            current = _make_vault(tmp, password=OLD_PASSWORD)
            other_dir = Path(tmp) / "otra"
            other_dir.mkdir()
            other = VaultManager(str(other_dir / "vault.enc"))
            other.create(NEW_PASSWORD)
            other.add_entry("Otro Servicio", "otro@x.test", "otra-clave")
            other.lock()
            other_backup = vb.create_backup(other.vault_path)
            assert other_backup.path is not None
            # Copiar la copia ajena al sidecar de la bóveda actual.
            import shutil

            dest = vb.backup_dir_for_vault(current.vault_path)
            dest.mkdir(parents=True, exist_ok=True)
            target = dest / "vault-20990101-000000-deadbeef.enc"
            shutil.copy2(other_backup.path, target)

            current2 = VaultManager(str(Path(tmp) / "vault.enc"))
            pre = current2.restore_from_backup(target, NEW_PASSWORD)
            self.assertIsNotNone(pre)
            current2.unlock(NEW_PASSWORD)
            services = [e["service"] for e in current2.list_entries()]
            self.assertIn("Otro Servicio", services)
            current2.lock()
            # La contraseña antigua ya no abre.
            with self.assertRaises(WrongMasterPasswordError):
                current2.unlock(OLD_PASSWORD)
            current2.lock()

    def test_restore_oversized_candidate_rejected_without_touching_vault(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            before = manager.vault_path.read_bytes()
            huge = Path(tmp) / "copia-gigante.enc"
            huge.write_bytes(b"x" * 4096)
            locked = VaultManager(str(Path(tmp) / "vault.enc"))
            with mock.patch("core.vault_envelope.MAX_ENVELOPE_BYTES", 1024):
                with self.assertRaises(VaultCorruptedError):
                    locked.restore_from_backup(huge, OLD_PASSWORD)
            self.assertEqual(manager.vault_path.read_bytes(), before)

    def test_restore_requires_locked_vault(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            created = vb.create_backup(manager.vault_path)
            assert created.path is not None
            manager.unlock(OLD_PASSWORD)
            with self.assertRaises(VaultError):
                manager.restore_from_backup(created.path, OLD_PASSWORD)
            manager.lock()

    def test_restore_wrong_password_changes_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            created = vb.create_backup(manager.vault_path)
            assert created.path is not None
            before = manager.vault_path.read_bytes()
            locked = VaultManager(str(Path(tmp) / "vault.enc"))
            with self.assertRaises(WrongMasterPasswordError):
                locked.restore_from_backup(created.path, "incorrecta-123456")
            self.assertEqual(manager.vault_path.read_bytes(), before)
            # La original sigue abriendo con su contraseña.
            locked.unlock(OLD_PASSWORD)
            self.assertEqual(len(locked.list_entries()), 2)
            locked.lock()

    def test_restore_corrupt_backup_aborts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            created = vb.create_backup(manager.vault_path)
            assert created.path is not None
            raw = json.loads(created.path.read_text(encoding="utf-8"))
            token = raw["token"]
            raw["token"] = token[:-4] + ("AAAA" if not token.endswith("AAAA") else "BBBB")
            created.path.write_text(json.dumps(raw), encoding="utf-8")
            before = manager.vault_path.read_bytes()
            locked = VaultManager(str(Path(tmp) / "vault.enc"))
            with self.assertRaises((VaultCorruptedError, VaultError)):
                locked.restore_from_backup(created.path, OLD_PASSWORD)
            self.assertEqual(manager.vault_path.read_bytes(), before)

    def test_restore_incompatible_backup_aborts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            created = vb.create_backup(manager.vault_path)
            assert created.path is not None
            raw = json.loads(created.path.read_text(encoding="utf-8"))
            raw["version"] = 999
            created.path.write_text(json.dumps(raw), encoding="utf-8")
            before = manager.vault_path.read_bytes()
            locked = VaultManager(str(Path(tmp) / "vault.enc"))
            with self.assertRaises(VaultError):
                locked.restore_from_backup(created.path, OLD_PASSWORD)
            self.assertEqual(manager.vault_path.read_bytes(), before)

    def test_restore_aborts_without_pre_backup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            created = vb.create_backup(manager.vault_path)
            assert created.path is not None
            before = manager.vault_path.read_bytes()
            locked = VaultManager(str(Path(tmp) / "vault.enc"))
            failed = vb.BackupResult(
                status="failed", reason="io", detail="simulado"
            )
            with mock.patch.object(
                vb, "create_backup", return_value=failed
            ):
                with self.assertRaises(VaultError):
                    locked.restore_from_backup(created.path, OLD_PASSWORD)
            self.assertEqual(manager.vault_path.read_bytes(), before)

    def test_restore_failure_rolls_back(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            created = vb.create_backup(manager.vault_path)
            assert created.path is not None
            before = manager.vault_path.read_bytes()
            locked = VaultManager(str(Path(tmp) / "vault.enc"))
            real_replace = __import__("os").replace
            calls = {"n": 0}

            def flaky_replace(src, dst):
                calls["n"] += 1
                if calls["n"] == 1:
                    raise OSError("fallo de sustitución simulado")
                return real_replace(src, dst)

            with mock.patch("os.replace", side_effect=flaky_replace):
                with self.assertRaises(VaultError):
                    locked.restore_from_backup(created.path, OLD_PASSWORD)
            # La bóveda original no se pierde ante el fallo.
            self.assertEqual(manager.vault_path.read_bytes(), before)
            locked.unlock(OLD_PASSWORD)
            self.assertEqual(len(locked.list_entries()), 2)
            locked.lock()

    def test_missing_backup_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            _make_vault(tmp)
            locked = VaultManager(str(Path(tmp) / "vault.enc"))
            with self.assertRaises(VaultError):
                locked.restore_from_backup(
                    Path(tmp) / "vault_backups" / "vault-00000000-000000-00000000.enc",
                    OLD_PASSWORD,
                )

    def test_empty_password_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            created = vb.create_backup(manager.vault_path)
            assert created.path is not None
            locked = VaultManager(str(Path(tmp) / "vault.enc"))
            with self.assertRaises(VaultError):
                locked.restore_from_backup(created.path, "")

    def test_restore_without_current_vault_needs_no_pre_backup(self) -> None:
        """H8: sin bóveda activa no hay copia previa (pre_path None)."""
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            created = vb.create_backup(manager.vault_path)
            assert created.path is not None
            backup_bytes = created.path.read_bytes()
            # Desaparece la bóveda actual antes de restaurar.
            manager.vault_path.unlink()
            self.assertFalse(manager.vault_path.is_file())
            locked = VaultManager(str(Path(tmp) / "vault.enc"))
            pre = locked.restore_from_backup(created.path, OLD_PASSWORD)
            self.assertIsNone(pre)
            self.assertFalse(locked.is_unlocked)
            locked.unlock(OLD_PASSWORD)
            self.assertEqual(len(locked.list_entries()), 2)
            locked.lock()
            self.assertEqual(locked.vault_path.read_bytes(), backup_bytes)

    def test_rollback_failure_is_reported_not_claimed(self) -> None:
        """H8+H1: si la reversión falla, el mensaje lo dice expresamente."""
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            created = vb.create_backup(manager.vault_path)
            assert created.path is not None
            before = manager.vault_path.read_bytes()
            locked = VaultManager(str(Path(tmp) / "vault.enc"))
            with mock.patch.object(
                VaultManager, "_atomic_write_bytes",
                side_effect=VaultError("fallo simulado"),
            ), mock.patch.object(
                VaultManager, "_atomic_replace_with",
                side_effect=VaultError("reversión simulada"),
            ):
                with self.assertRaises(VaultError) as ctx:
                    locked.restore_from_backup(created.path, OLD_PASSWORD)
            message = str(ctx.exception)
            # Nunca afirma una reversión no verificada.
            self.assertNotIn("verificado", message)
            self.assertIn("NO está garantizada", message)
            self.assertIn("no debe considerarse", message)
            # La causa original se conserva encadenada.
            self.assertIsNotNone(ctx.exception.__cause__)
            # La bóveda original no se sustituyó y la previa se conserva.
            self.assertEqual(manager.vault_path.read_bytes(), before)
            pre_candidates = list(
                vb.backup_dir_for_vault(manager.vault_path).glob("vault-*.enc")
            )
            self.assertTrue(pre_candidates)
            locked.unlock(OLD_PASSWORD)
            self.assertEqual(len(locked.list_entries()), 2)
            locked.lock()

    def test_verified_rollback_reports_success(self) -> None:
        """H8+H1: reversión verificada informa el estado exacto."""
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            created = vb.create_backup(manager.vault_path)
            assert created.path is not None
            before = manager.vault_path.read_bytes()
            locked = VaultManager(str(Path(tmp) / "vault.enc"))
            real_write = VaultManager._atomic_write_bytes
            calls = {"n": 0}

            def flaky_write(self, data):
                calls["n"] += 1
                if calls["n"] == 1:
                    raise VaultError("fallo de sustitución simulado")
                return real_write(self, data)

            with mock.patch.object(
                VaultManager, "_atomic_write_bytes", flaky_write
            ):
                with self.assertRaises(VaultCorruptedError) as ctx:
                    locked.restore_from_backup(created.path, OLD_PASSWORD)
            message = str(ctx.exception)
            self.assertIn("restaurado y verificado", message)
            self.assertNotIn("NO está garantizada", message)
            # La bóveda anterior sigue intacta y operativa.
            self.assertEqual(manager.vault_path.read_bytes(), before)
            locked.unlock(OLD_PASSWORD)
            self.assertEqual(len(locked.list_entries()), 2)
            locked.lock()

    def test_verified_bytes_are_the_replaced_ones(self) -> None:
        """H8+H2: el contenido sustituido es el verificado (una lectura)."""
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            created = vb.create_backup(manager.vault_path)
            assert created.path is not None
            # Cambia la bóveda tras la copia para que difieran.
            manager.unlock(OLD_PASSWORD)
            manager.add_entry("Extra", "extra@ficticio.test", "clave-extra")
            manager.lock()
            locked = VaultManager(str(Path(tmp) / "vault.enc"))
            real_read_bounded = VaultManager._read_bounded
            reads = {"candidate": 0}

            def counting_read(path):
                data = real_read_bounded(Path(path))
                if Path(path) == created.path:
                    reads["candidate"] += 1
                    if reads["candidate"] > 1:
                        # Simula un cambio concurrente del fichero.
                        return b'{"forjado": true}'
                return data

            with mock.patch.object(
                VaultManager, "_read_bounded", staticmethod(counting_read)
            ):
                pre = locked.restore_from_backup(created.path, OLD_PASSWORD)
            # La copia solo se leyó una vez: el cambio posterior no afecta.
            self.assertEqual(reads["candidate"], 1)
            self.assertIsNotNone(pre)
            locked.unlock(OLD_PASSWORD)
            self.assertEqual(len(locked.list_entries()), 2)
            locked.lock()

    def test_corrupt_current_vault_aborts_untouched(self) -> None:
        """H8: con la bóveda actual corrupta se aborta sin sustituir."""
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            created = vb.create_backup(manager.vault_path)
            assert created.path is not None
            manager.vault_path.write_bytes(b"contenido-corrupto-sintetico")
            corrupted = manager.vault_path.read_bytes()
            locked = VaultManager(str(Path(tmp) / "vault.enc"))
            with self.assertRaises(VaultError) as ctx:
                locked.restore_from_backup(created.path, OLD_PASSWORD)
            self.assertIn("copia previa", str(ctx.exception))
            # El archivo corrupto sigue intacto para rescate manual.
            self.assertEqual(manager.vault_path.read_bytes(), corrupted)
            self.assertTrue(created.path.is_file())


class BackupRestoreDialogTests(unittest.TestCase):
    """H8: diálogo de copias con QMessageBox/QInputDialog parcheados."""

    @classmethod
    def setUpClass(cls) -> None:
        import os

        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        # Aislar el hook de auto-backup del config.json real.
        patcher = mock.patch(
            "core.config.load_config",
            return_value={"vault_backup": {"enabled": True, "count": 5}},
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def _make_dialog(self, tmp: str, password: str = OLD_PASSWORD):
        from core.vault_manager import VaultManager
        from ui.vault_tab import BackupRestoreDialog

        manager = VaultManager(str(Path(tmp) / "vault.enc"))
        manager.create(password)
        manager.add_entry(
            "Servicio Ficticio", "user@ficticio.test", "clave-ficticia"
        )
        manager.lock()
        created = vb.create_backup(manager.vault_path)
        assert created.path is not None
        dialog = BackupRestoreDialog(manager, None)
        return dialog, manager, created

    def _pump(self) -> None:
        self._app.processEvents()
        self._app.processEvents()

    def _confirm_box(self):
        """QMessageBox que pulsa el primer botón destructivo (Restaurar)."""
        from PySide6.QtWidgets import QDialog

        self._accepted = QDialog.DialogCode.Accepted
        box = mock.MagicMock()
        restore_btn = mock.MagicMock()
        cancel_btn = mock.MagicMock()
        box.addButton.side_effect = [restore_btn, cancel_btn]
        box.clickedButton.return_value = restore_btn
        return box

    def test_lists_backups_with_structural_status(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dialog, _manager, _created = self._make_dialog(tmp)
            try:
                self.assertGreaterEqual(dialog.table.rowCount(), 1)
                states = {
                    dialog.table.item(r, 3).text()
                    for r in range(dialog.table.rowCount())
                }
                # H7: solo estructura, nunca «restaurable» sin contraseña.
                self.assertIn("Estructura correcta", states)
                self.assertNotIn("restaurable", " ".join(states).lower())
            finally:
                dialog.deleteLater()
                self._pump()

    def test_verify_selected_reports_structure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dialog, _manager, _created = self._make_dialog(tmp)
            try:
                dialog.table.selectRow(0)
                dialog._verify_selected()
                self._pump()
                self.assertIn("estructura correcta", dialog.status_label.text())
            finally:
                dialog.deleteLater()
                self._pump()

    def test_cancel_restore_changes_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dialog, manager, created = self._make_dialog(tmp)
            try:
                before = manager.vault_path.read_bytes()
                dialog.table.selectRow(0)
                cancelled = self._confirm_box()
                cancelled.clickedButton.return_value = mock.MagicMock()
                with mock.patch(
                    "ui.vault_tab.QMessageBox", return_value=cancelled
                ):
                    dialog._restore_selected()
                self.assertEqual(manager.vault_path.read_bytes(), before)
                self.assertNotEqual(dialog.result(), self._accepted)
            finally:
                dialog.deleteLater()
                self._pump()

    def test_wrong_password_keeps_vault(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dialog, manager, created = self._make_dialog(tmp)
            try:
                before = manager.vault_path.read_bytes()
                dialog.table.selectRow(0)
                with mock.patch(
                    "ui.vault_tab.QMessageBox", return_value=self._confirm_box()
                ), mock.patch(
                    "ui.vault_tab.QInputDialog.getText",
                    return_value=("incorrecta-123456", True),
                ):
                    dialog._restore_selected()
                self.assertEqual(manager.vault_path.read_bytes(), before)
                manager.unlock(OLD_PASSWORD)
                self.assertEqual(len(manager.list_entries()), 1)
                manager.lock()
            finally:
                dialog.deleteLater()
                self._pump()

    def _select_backup_row(self, dialog, backup_path) -> int:
        """Localiza la fila de ``backup_path`` sin asumir ningún orden.

        La corrección del defecto de lotería de fila 0: varias copias
        pueden compartir el mismo segundo en el nombre y ordenarse por
        un sufijo aleatorio. Seleccionar por identidad (ruta) es estable.
        """
        assert backup_path is not None
        wanted = str(backup_path)
        for row, info in enumerate(list(dialog._infos)):
            if str(getattr(info, "path", "") or "") == wanted:
                return row
        raise AssertionError(
            f"copia {Path(wanted).name} no listada en el diálogo"
        )

    def test_correct_password_restores(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dialog, manager, created = self._make_dialog(tmp)
            try:
                # Cambia la bóveda actual para probar la sustitución real.
                manager.unlock(OLD_PASSWORD)
                manager.add_entry("Temporal", "t@t.test", "clave-temporal")
                manager.lock()
                # Re-listar: ahora hay varias copias del mismo segundo y
                # su orden depende del sufijo aleatorio del nombre.
                dialog.refresh()
                self._pump()
                # Seleccionar POR IDENTIDAD la copia con «Servicio
                # Ficticio» (sin «Temporal»), nunca por fila 0.
                row = self._select_backup_row(dialog, created.path)
                dialog.table.selectRow(row)
                self._pump()
                with mock.patch(
                    "ui.vault_tab.QMessageBox", return_value=self._confirm_box()
                ), mock.patch(
                    "ui.vault_tab.QInputDialog.getText",
                    return_value=(OLD_PASSWORD, True),
                ):
                    dialog._restore_selected()
                self.assertEqual(dialog.result(), self._accepted)
                manager.unlock(OLD_PASSWORD)
                services = [e["service"] for e in manager.list_entries()]
                # La copia (sin "Temporal") es la vigente.
                self.assertIn("Servicio Ficticio", services)
                self.assertNotIn("Temporal", services)
                manager.lock()
            finally:
                dialog.deleteLater()
                self._pump()

    def test_restore_result_independent_of_backup_order(self) -> None:
        """El resultado depende de la copia elegida, no de su posición.

        Con varias copias del mismo segundo (orden por sufijo aleatorio),
        restaurar la copia seleccionada por identidad devuelve siempre
        su contenido, sea cual sea la fila que ocupe.
        """
        with tempfile.TemporaryDirectory() as tmp:
            dialog, manager, created = self._make_dialog(tmp)
            try:
                # Segunda entrada -> auto-backup con contenido distinto.
                manager.unlock(OLD_PASSWORD)
                manager.add_entry("Segunda", "s@s.test", "clave-segunda")
                manager.lock()
                second = vb.create_backup(manager.vault_path)
                assert second.path is not None
                self.assertNotEqual(
                    str(second.path), str(created.path))
                dialog.refresh()
                self._pump()
                self.assertGreaterEqual(dialog.table.rowCount(), 2)
                # Restaurar la copia antigua (1 entrada) por identidad.
                row = self._select_backup_row(dialog, created.path)
                dialog.table.selectRow(row)
                self._pump()
                with mock.patch(
                    "ui.vault_tab.QMessageBox", return_value=self._confirm_box()
                ), mock.patch(
                    "ui.vault_tab.QInputDialog.getText",
                    return_value=(OLD_PASSWORD, True),
                ):
                    dialog._restore_selected()
                self.assertEqual(dialog.result(), self._accepted)
                manager.unlock(OLD_PASSWORD)
                services = [e["service"] for e in manager.list_entries()]
                self.assertIn("Servicio Ficticio", services)
                self.assertNotIn("Segunda", services)
                manager.lock()
            finally:
                dialog.deleteLater()
                self._pump()

    def test_invalid_backup_cannot_restore(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dialog, manager, created = self._make_dialog(tmp)
            try:
                # Daño estructural (no JSON): estado «Dañada».
                created.path.write_bytes(b"contenido-no-json-sintetico")
                dialog.refresh()
                self._pump()
                # Localiza la fila dañada.
                row = next(
                    r
                    for r in range(dialog.table.rowCount())
                    if dialog.table.item(r, 3).text() == "Dañada"
                )
                dialog.table.selectRow(row)
                self.assertFalse(dialog.btn_restore.isEnabled())
                before = manager.vault_path.read_bytes()
                with mock.patch("ui.vault_tab.QMessageBox") as _mb:
                    dialog._restore_selected()
                    self.assertTrue(_mb.warning.called)
                self.assertEqual(manager.vault_path.read_bytes(), before)
            finally:
                dialog.deleteLater()
                self._pump()


if __name__ == "__main__":
    unittest.main()
