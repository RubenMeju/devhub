"""Regresiones Fase 0 (auditoría 2026-12):

- M2: los diálogos de secretos vacían sus campos al cerrar (done()) y
  programan su destrucción; el valor solo sobrevive en el atributo
  capturado que leen los accessors existentes. Cancelar también vacía.
- P1: SyncWorker ejecuta collect()+sync+load fuera del hilo GUI y
  entrega el resultado por atributo (señales sin payload).
"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class DialogSecretPurgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def test_master_password_cleared_after_accept_but_readable(self) -> None:
        from ui.vault_dialogs import MasterPasswordDialog

        dialog = MasterPasswordDialog(MasterPasswordDialog.MODE_UNLOCK)
        dialog.password_edit.setText("secreto-maestro")
        dialog.accept()
        # El accessor conserva el valor para el caller…
        self.assertEqual(dialog.password(), "secreto-maestro")
        # …pero el campo ya no retiene la contraseña.
        self.assertEqual(dialog.password_edit.text(), "")

    def test_master_password_cleared_after_reject(self) -> None:
        from ui.vault_dialogs import MasterPasswordDialog

        dialog = MasterPasswordDialog(MasterPasswordDialog.MODE_UNLOCK)
        dialog.password_edit.setText("secreto-cancelado")
        dialog.reject()
        self.assertEqual(dialog.password_edit.text(), "")
        self.assertEqual(dialog.password(), "")

    def test_credential_dialog_cleared_after_accept(self) -> None:
        from ui.vault_dialogs import CredentialDialog

        dialog = CredentialDialog(
            entry={"service": "X", "username": "u", "password": "p1"})
        dialog.password_edit.setText("p2-nueva")
        dialog.accept()
        self.assertEqual(dialog.data()["password"], "p2-nueva")
        self.assertEqual(dialog.password_edit.text(), "")
        self.assertEqual(dialog._entry, {})

    def test_tmdb_key_dialog_cleared_after_accept(self) -> None:
        from ui.vault_dialogs import TmdbKeyInputDialog

        dialog = TmdbKeyInputDialog()
        dialog.key_edit.setText("  clave-tmdb  ")
        dialog.accept()
        self.assertEqual(dialog.key(), "clave-tmdb")
        self.assertEqual(dialog.key_edit.text(), "")


class MasterPasswordMinimumTests(unittest.TestCase):
    """Mínimo 12 solo al crear; bóvedas legacy (8–11) siguen entrando."""

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def test_unlock_dialog_accepts_legacy_short_password(self) -> None:
        from ui.vault_dialogs import MasterPasswordDialog

        dialog = MasterPasswordDialog(MasterPasswordDialog.MODE_UNLOCK)
        dialog.password_edit.setText("vieja-12345")  # 11 caracteres
        dialog._validate()
        self.assertEqual(dialog.password(), "vieja-12345")
        self.assertTrue(dialog.error_label.isHidden())

    def test_create_dialog_rejects_11_chars(self) -> None:
        from PySide6.QtWidgets import QDialog

        from ui.vault_dialogs import MasterPasswordDialog

        dialog = MasterPasswordDialog(MasterPasswordDialog.MODE_CREATE)
        dialog.password_edit.setText("once-123456")  # 11 caracteres
        dialog.confirm_edit.setText("once-123456")
        dialog._validate()
        self.assertFalse(dialog.error_label.isHidden())
        self.assertIn("12", dialog.error_label.text())
        self.assertNotEqual(dialog.result(), QDialog.DialogCode.Accepted)

    def test_create_dialog_accepts_12_chars(self) -> None:
        from ui.vault_dialogs import MasterPasswordDialog

        dialog = MasterPasswordDialog(MasterPasswordDialog.MODE_CREATE)
        dialog.password_edit.setText("doce-1234567")  # 12 caracteres
        dialog.confirm_edit.setText("doce-1234567")
        dialog._validate()
        self.assertEqual(dialog.password(), "doce-1234567")

    def test_core_create_rejects_11_and_unlocks_legacy_11(self) -> None:
        import tempfile

        from core.vault_manager import VaultError, VaultManager

        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "vault.enc")
            with self.assertRaises(VaultError):
                VaultManager(path).create("once-123456")
            self.assertFalse(Path(path).exists())
            # Simula una bóveda legacy creada con el antiguo mínimo de 8.
            with mock.patch(
                "core.vault_manager.MIN_MASTER_PASSWORD_LENGTH", 8
            ):
                VaultManager(path).create("vieja-12345")
            VaultManager(path).unlock("vieja-12345")


class _FakeCache:
    def __init__(self) -> None:
        self.synced: tuple[list, bool] | None = None

    def sync_from_source(self, sessions, prune_missing=False):  # noqa: ANN001
        self.synced = (list(sessions), bool(prune_missing))
        return {}

    def load_safe(self):
        return {"s1": {"id": "s1"}}, None


class SyncWorkerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def test_run_collects_syncs_and_delivers_result(self) -> None:
        from core import opencode_source
        from ui.opencode_tab import SyncWorker

        cache = _FakeCache()
        worker = SyncWorker(cache)
        seen: list[str] = []
        worker.succeeded.connect(lambda: seen.append("ok"))
        worker.failed.connect(lambda: seen.append("fail"))
        fake_status = {"available": True, "complete_inventory": True}
        with mock.patch.object(
            opencode_source, "collect",
            return_value=([{"id": "s1"}], fake_status),
        ):
            worker.run()  # síncrono a propósito: run() es el payload
        self.assertEqual(seen, ["ok"])
        self.assertEqual(cache.synced, ([{"id": "s1"}], True))
        self.assertEqual(worker.result["cached"], {"s1": {"id": "s1"}})
        self.assertEqual(worker.result["status"], fake_status)
        self.assertIsNone(worker.result["error"])

    def test_run_load_safe_failure_still_emits_failed(self) -> None:
        # NEW-1 (re-auditoría): load_safe() fuera de try dejaba el
        # worker sin señal y la pestaña bloqueada para siempre.
        from core import opencode_source
        from ui.opencode_tab import SyncWorker

        class _BadCache(_FakeCache):
            def load_safe(self):  # noqa: ANN202
                raise OSError("lock caído")

        worker = SyncWorker(_BadCache())
        seen: list[str] = []
        worker.succeeded.connect(lambda: seen.append("ok"))
        worker.failed.connect(lambda: seen.append("fail"))
        with mock.patch.object(
            opencode_source, "collect",
            return_value=([], {"available": True}),
        ):
            worker.run()  # no debe propagar
        self.assertEqual(seen, ["fail"])
        self.assertIn("lock caído", worker.result["error"])

    def test_run_collect_failure_delivers_failed(self) -> None:
        from core import opencode_source
        from ui.opencode_tab import SyncWorker

        worker = SyncWorker(_FakeCache())
        seen: list[str] = []
        worker.succeeded.connect(lambda: seen.append("ok"))
        worker.failed.connect(lambda: seen.append("fail"))
        with mock.patch.object(
            opencode_source, "collect", side_effect=OSError("boom")):
            worker.run()
        self.assertEqual(seen, ["fail"])
        self.assertIn("boom", worker.result["error"])
        self.assertIsNone(worker.result["cached"])


class NovedadesCacheTrailerTests(unittest.TestCase):
    def test_poisoned_cached_trailer_url_dropped(self) -> None:
        import json
        import tempfile

        from core.tmdb_novedades import load_cached_novedades

        with tempfile.TemporaryDirectory() as tmp:
            items = [
                {"id": "tmdb-1", "poster": None,
                 "trailer_url": "https://evil.example.com/phish"},
                {"id": "tmdb-2", "poster": None,
                 "trailer_url": "file:///etc/passwd"},
                {"id": "tmdb-3", "poster": None,
                 "trailer_url": "https://www.youtube.com/watch?v=abc123"},
            ]
            Path(tmp, "tmdb_novedades.json").write_text(
                json.dumps({"fetched_at": 0, "items": items}),
                encoding="utf-8",
            )
            loaded = load_cached_novedades(tmp)
        self.assertEqual(len(loaded), 3)
        self.assertIsNone(loaded[0]["trailer_url"])
        self.assertIsNone(loaded[1]["trailer_url"])
        self.assertEqual(
            loaded[2]["trailer_url"],
            "https://www.youtube.com/watch?v=abc123",
        )


if __name__ == "__main__":
    unittest.main()
