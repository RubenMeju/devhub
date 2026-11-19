"""Lifecycle tests for VaultTab startup timer (Etapa 1 estabilidad Qt).

Qt offscreen with synthetic vaults in temporary directories and mocked
dialogs. Never touches real DevHub data, the vault, config or network.

Regression: ``VaultTab.__init__`` used a static ``QTimer.singleShot``
whose callback could fire after the tab was destroyed, re-entering
``_startup()`` on deleted C++ (``RuntimeError: QStackedWidget already
deleted`` in ``setCurrentIndex``). The timer is now an instance child
of the tab (auto-cancelled on destruction) and ``_startup`` guards
against a deleted receiver.
"""

from __future__ import annotations

import contextlib
import io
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

FICTITIOUS_PASSWORD = "lifecycle-test-xyz"


class VaultLifecycleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def _make_tab(self, tmp: str):
        from core.vault_manager import VaultManager
        from ui.vault_tab import VaultTab

        return VaultTab(vault=VaultManager(str(Path(tmp) / "vault.enc")))

    @staticmethod
    @contextlib.contextmanager
    def _quiet_startup():
        """Mock modal dialogs so a pending _startup never blocks."""
        from PySide6.QtWidgets import QDialog

        from ui import vault_tab as vault_mod

        with (
            mock.patch.object(
                vault_mod.MasterPasswordDialog,
                "exec",
                return_value=QDialog.DialogCode.Rejected,
            ),
            mock.patch.object(vault_mod.QMessageBox, "critical"),
            mock.patch.object(vault_mod.QMessageBox, "warning"),
            mock.patch.object(vault_mod.QMessageBox, "information"),
        ):
            yield

    def _pump(self) -> None:
        self._app.processEvents()
        self._app.processEvents()

    def test_startup_timer_is_owned_single_shot(self) -> None:
        """El timer de arranque pertenece al tab y es single-shot."""
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            try:
                self.assertIs(tab._startup_timer.parent(), tab)
                self.assertTrue(tab._startup_timer.isSingleShot())
            finally:
                with self._quiet_startup():
                    tab.deleteLater()
                    self._pump()

    def test_destroy_after_pending_timer_runs_startup_once_silently(self) -> None:
        """Timer pendiente + destrucción: un arranque, luego silencio.

        El timeout (0 ms) está en cola antes que el deleteLater, así
        que _startup se ejecuta una vez sobre el tab vivo y después la
        pestaña se destruye sin más callbacks ni ruido en stderr.
        """
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            self.assertFalse(tab._startup_done)
            captured = io.StringIO()
            with self._quiet_startup(), contextlib.redirect_stderr(captured):
                tab.deleteLater()
                self._pump()
                self._pump()
            self.assertTrue(tab._startup_done)
            noise = captured.getvalue()
            self.assertNotIn("already deleted", noise)
            self.assertNotIn("RuntimeError", noise)

    def test_cleanup_before_callback_prevents_startup(self) -> None:
        """cleanup() detiene el arranque pendiente."""
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            try:
                with self._quiet_startup():
                    tab.cleanup()
                    self.assertFalse(tab._startup_timer.isActive())
                    self._pump()
                self.assertFalse(tab._startup_done)
            finally:
                with self._quiet_startup():
                    tab.deleteLater()
                    self._pump()

    def test_destroy_locked_tab_is_silent(self) -> None:
        """Destruir con bóveda bloqueada: sin callbacks sobre borrados."""
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            with self._quiet_startup():
                tab._startup()
            self.assertEqual(tab.stack.currentIndex(), 0)
            captured = io.StringIO()
            with self._quiet_startup(), contextlib.redirect_stderr(captured):
                tab.deleteLater()
                self._pump()
            noise = captured.getvalue()
            self.assertNotIn("already deleted", noise)
            self.assertNotIn("RuntimeError", noise)

    def test_destroy_unlocked_tab_is_silent(self) -> None:
        """Destruir con bóveda desbloqueada: sin callbacks sobre borrados."""
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            tab.vault.create(FICTITIOUS_PASSWORD)
            self.assertTrue(tab.vault.is_unlocked)
            with self._quiet_startup():
                tab._startup()
            self.assertEqual(tab.stack.currentIndex(), 1)
            captured = io.StringIO()
            with self._quiet_startup(), contextlib.redirect_stderr(captured):
                tab.deleteLater()
                self._pump()
            noise = captured.getvalue()
            self.assertNotIn("already deleted", noise)
            self.assertNotIn("RuntimeError", noise)

    def test_double_startup_runs_single_effect(self) -> None:
        """Dos _startup seguidos: el segundo es no-op (bandera done)."""
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            try:
                with self._quiet_startup():
                    tab._startup()
                    first_done = tab._startup_done
                    tab._startup()
                self.assertTrue(first_done)
                self.assertTrue(tab._startup_done)
                self.assertEqual(tab.stack.currentIndex(), 0)
            finally:
                with self._quiet_startup():
                    tab.deleteLater()
                    self._pump()


if __name__ == "__main__":
    unittest.main()
