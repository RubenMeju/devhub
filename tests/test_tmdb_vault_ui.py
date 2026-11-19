"""Pruebas Fase 2D.2-a/2D.2-b: tarjeta TMDB en Bóveda (estado + gestión).

2D.2-b añade guardar/sustituir/eliminar solo en la bóveda cifrada.
Todo ficticio: bóvedas, contraseñas y claves en directorios temporales.
Nunca se toca la bóveda real, la config real ni la red.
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

FAKE_PASSWORD = "ficticia-2d2a-maestra-harness"
FAKE_KEY = "tmdb-ficticia-2d2a-aaaa-harness"
FAKE_KEY_B = "tmdb-ficticia-2d2b-bbbb-harness"

TEXT_LOCKED = "Gestión TMDB no disponible: desbloquea la bóveda."
TEXT_OK = (
    "Clave TMDB configurada. Las funciones online de Ocio están disponibles."
)
TEXT_MISSING = (
    "No hay una clave TMDB configurada. Ocio seguirá funcionando en modo local."
)
TEXT_ERROR = "No se pudo consultar el estado de TMDB. Inténtalo de nuevo."
TEXT_COMPAT = (
    "Importante: las versiones antiguas de DevHub pueden no conservar "
    "los datos TMDB al guardar la bóveda. Utiliza una versión actualizada."
)


def _make_vault(tmp: str | Path):
    from core.vault_manager import VaultManager

    manager = VaultManager(str(Path(tmp) / "vault.enc"))
    manager.create(FAKE_PASSWORD)
    return manager


def _make_store(tmp: str | Path):
    from core.tmdb_key_store import TmdbKeyStore

    return TmdbKeyStore(_make_vault(tmp))


def _make_tab(manager, store):
    from ui.vault_tab import VaultTab

    # Etapa 1: suprime el arranque diferido (timer hijo del tab).
    with mock.patch("ui.vault_tab.VaultTab._startup", lambda self: None):
        tab = VaultTab(vault=manager, tmdb_store=store)
    return tab


class TmdbCardStateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def tearDown(self) -> None:
        self._app.processEvents()

    def test_01_locked_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            from core.tmdb_key_store import TmdbKeyStore

            store = TmdbKeyStore(manager)
            manager.lock()
            tab = _make_tab(manager, store)
            try:
                tab.refresh_tmdb_status()
                self.assertEqual(tab.tmdb_status_label.text(), TEXT_LOCKED)
            finally:
                tab.deleteLater()

    def test_02_unlocked_without_key(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            from core.tmdb_key_store import TmdbKeyStore

            store = TmdbKeyStore(manager)
            tab = _make_tab(manager, store)
            try:
                tab.refresh_tmdb_status()
                self.assertEqual(tab.tmdb_status_label.text(), TEXT_MISSING)
            finally:
                tab.deleteLater()

    def test_03_unlocked_with_key(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            from core.tmdb_key_store import TmdbKeyStore

            store = TmdbKeyStore(manager)
            store.set_key(FAKE_KEY)
            tab = _make_tab(manager, store)
            try:
                tab.refresh_tmdb_status()
                self.assertEqual(tab.tmdb_status_label.text(), TEXT_OK)
                self.assertNotIn(FAKE_KEY, tab.tmdb_status_label.text())
                self.assertNotIn(FAKE_KEY, tab.tmdb_status_label.toolTip())
            finally:
                tab.deleteLater()

    def test_04_query_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            from core.tmdb_key_store import TmdbKeyStore

            store = TmdbKeyStore(manager)
            tab = _make_tab(manager, store)
            try:
                with mock.patch.object(
                    store, "has_key", side_effect=OSError("disco ficticio")
                ):
                    tab.refresh_tmdb_status()
                self.assertEqual(tab.tmdb_status_label.text(), TEXT_ERROR)
            finally:
                tab.deleteLater()

    def test_05_retry_updates_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            from core.tmdb_key_store import TmdbKeyStore

            store = TmdbKeyStore(manager)
            tab = _make_tab(manager, store)
            try:
                tab.refresh_tmdb_status()
                self.assertEqual(tab.tmdb_status_label.text(), TEXT_MISSING)
                store.set_key(FAKE_KEY)
                tab.btn_tmdb_retry.click()
                self._app.processEvents()
                self.assertEqual(tab.tmdb_status_label.text(), TEXT_OK)
            finally:
                tab.deleteLater()

    def test_06_lock_unlock_transitions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            from core.tmdb_key_store import TmdbKeyStore

            store = TmdbKeyStore(manager)
            store.set_key(FAKE_KEY)
            tab = _make_tab(manager, store)
            try:
                tab._show_unlocked()
                self.assertEqual(tab.tmdb_status_label.text(), TEXT_OK)
                tab.lock_vault()
                self.assertEqual(tab.tmdb_status_label.text(), TEXT_LOCKED)
                manager.unlock(FAKE_PASSWORD)
                tab._show_unlocked()
                self.assertEqual(tab.tmdb_status_label.text(), TEXT_OK)
            finally:
                tab.deleteLater()

    def test_07_repeated_open_no_duplicate_dialogs(self) -> None:
        from ui import vault_tab as vault_mod

        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            from core.tmdb_key_store import TmdbKeyStore

            store = TmdbKeyStore(manager)
            # Etapa 1: suprime el arranque diferido (timer hijo del tab).
            with mock.patch(
                "ui.vault_tab.VaultTab._startup", lambda self: None
            ):
                tab = vault_mod.VaultTab(vault=manager, tmdb_store=store)
            try:
                seen: list[bool] = []
                tab.vaultStateChanged.connect(seen.append)
                with (
                    mock.patch.object(
                        vault_mod, "MasterPasswordDialog",
                        side_effect=AssertionError("sin diálogos"),
                    ),
                    mock.patch.object(
                        vault_mod.QMessageBox, "warning",
                        side_effect=AssertionError("sin diálogos"),
                    ),
                    mock.patch.object(
                        vault_mod.QMessageBox, "critical",
                        side_effect=AssertionError("sin diálogos"),
                    ),
                ):
                    tab._show_unlocked()
                    tab._show_unlocked()
                    tab.refresh_tmdb_status()
                    from PySide6.QtGui import QShowEvent

                    tab.showEvent(QShowEvent())
                self.assertEqual(seen, [True])
            finally:
                tab.deleteLater()

    def test_08_shared_identity_mainwindow(self) -> None:
        from ui.main_window import MainWindow

        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            from core.tmdb_key_store import TmdbKeyStore

            store = TmdbKeyStore(manager)
            with (
            # Etapa 1: suprime el arranque diferido de VaultTab (el
            # timer ahora es hijo del tab; singleShot ya no lo cubre).
            mock.patch(
                "ui.vault_tab.VaultTab._startup", lambda self: None
            ),
                mock.patch(
                    "ui.main_window.MonitorThread.start", lambda self: None
                ),
                mock.patch(
                    "ui.tasks_tab.TasksTab.start", lambda self: None
                ),
            ):
                window = MainWindow(
                    config={"close_to_tray": False, "window": {}},
                    vault=manager,
                    tmdb_store=store,
                )
            try:
                self.assertIs(window.vault_tab.vault, window.vault)
                self.assertIs(window.vault_tab._tmdb_store, window.tmdb_store)
                self.assertIs(window.ocio_tab._tmdb_store, window.tmdb_store)
                self.assertIs(window.tmdb_store.vault, window.vault)
            finally:
                window.shutdown()
                window.deleteLater()
                self._app.processEvents()

    def test_09_no_get_key_call(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            from core.tmdb_key_store import TmdbKeyStore

            store = TmdbKeyStore(manager)
            store.set_key(FAKE_KEY)
            tab = _make_tab(manager, store)
            try:
                with (
                    mock.patch.object(
                        store, "get_key",
                        side_effect=AssertionError("prohibido get_key"),
                    ),
                    mock.patch.object(
                        manager, "get_tmdb_api_key",
                        side_effect=AssertionError("prohibido get_tmdb_api_key"),
                    ),
                ):
                    tab.refresh_tmdb_status()
                    tab.btn_tmdb_retry.click()
                    tab._show_unlocked()
                    tab._show_locked()
                self.assertNotIn(FAKE_KEY, tab.tmdb_status_label.text())
            finally:
                tab.deleteLater()

    def test_10_no_acquire_snapshot_call(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            from core.tmdb_key_store import TmdbKeyStore

            store = TmdbKeyStore(manager)
            store.set_key(FAKE_KEY)
            tab = _make_tab(manager, store)
            try:
                with mock.patch.object(
                    store, "acquire_snapshot",
                    side_effect=AssertionError("prohibido snapshot"),
                ):
                    tab.refresh_tmdb_status()
                    tab.btn_tmdb_retry.click()
                    tab._show_unlocked()
                # Si se hubiese llamado a acquire_snapshot, el AssertionError
                # habría propagado. El estado correcto con clave es OK.
                self.assertEqual(tab.tmdb_status_label.text(), TEXT_OK)
            finally:
                tab.deleteLater()

    def test_11_no_network(self) -> None:
        import urllib.request

        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            from core.tmdb_key_store import TmdbKeyStore

            store = TmdbKeyStore(manager)
            store.set_key(FAKE_KEY)
            tab = _make_tab(manager, store)
            try:
                with mock.patch.object(
                    urllib.request, "urlopen",
                    side_effect=AssertionError("no debe haber red"),
                ):
                    tab.refresh_tmdb_status()
                    tab.btn_tmdb_retry.click()
                    tab._show_unlocked()
                    tab._show_locked()
            finally:
                tab.deleteLater()

    def test_12_fake_key_never_leaks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            from core.tmdb_key_store import TmdbKeyStore

            store = TmdbKeyStore(manager)
            store.set_key(FAKE_KEY)
            tab = _make_tab(manager, store)
            try:
                tab.refresh_tmdb_status()
                tab.btn_tmdb_retry.click()
                texts = [
                    tab.tmdb_status_label.text(),
                    tab.tmdb_status_label.toolTip(),
                    tab.tmdb_compat_label.text(),
                    tab.tmdb_compat_label.toolTip(),
                ]
                for text in texts:
                    self.assertNotIn(FAKE_KEY, text)
                # Error seguro tampoco expone la clave.
                with mock.patch.object(
                    store, "has_key", side_effect=OSError("fallo ficticio")
                ):
                    tab.refresh_tmdb_status()
                    self.assertEqual(tab.tmdb_status_label.text(), TEXT_ERROR)
                    self.assertNotIn(FAKE_KEY, tab.tmdb_status_label.text())
            finally:
                tab.deleteLater()

    def test_13_compat_warning_visible(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            from core.tmdb_key_store import TmdbKeyStore

            store = TmdbKeyStore(manager)
            tab = _make_tab(manager, store)
            try:
                self.assertEqual(tab.tmdb_compat_label.text(), TEXT_COMPAT)
                self.assertTrue(len(tab.tmdb_compat_label.text()) > 0)
            finally:
                tab.deleteLater()

    def test_14_mismatched_store_rejected(self) -> None:
        from ui.vault_tab import VaultTab

        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            other = _make_vault(Path(tmp) / "sub")
            from core.tmdb_key_store import TmdbKeyStore

            other_store = TmdbKeyStore(other)
            # Etapa 1: suprime el arranque diferido (timer hijo del tab).
            with mock.patch(
                "ui.vault_tab.VaultTab._startup", lambda self: None
            ):
                with self.assertRaises(ValueError):
                    VaultTab(vault=manager, tmdb_store=other_store)


class _ConfirmBox:
    """Mock de QMessageBox que pulsa el primer botón (aceptar) o cancela.

    Conserva ``Icon``/``ButtonRole`` y los helpers de clase para que el
    código bajo prueba los use igual que con el QMessageBox real.
    """

    def __init__(self, accept: bool, record: list | None = None):
        from PySide6.QtWidgets import QMessageBox as _RealBox

        self.accept = accept
        self.record = record
        self._buttons: list[object] = []
        self.Icon = _RealBox.Icon
        self.ButtonRole = _RealBox.ButtonRole
        self.StandardButton = _RealBox.StandardButton
        self.critical = mock.MagicMock(return_value=None)
        self.warning = mock.MagicMock(return_value=None)
        self.information = mock.MagicMock(return_value=None)

    def __call__(self, *args, **kwargs):
        box = mock.MagicMock()
        box.addButton.side_effect = lambda *a, **k: self._new_button()
        box.clickedButton.side_effect = lambda: (
            self._buttons[0] if self.accept and self._buttons else object()
        )
        box.exec.return_value = 0
        if self.record is not None:
            self.record.append(box)
        return box

    def _new_button(self):
        sentinel = object()
        self._buttons.append(sentinel)
        return sentinel


class TmdbCardWriteTests(unittest.TestCase):
    """Fase 2D.2-b: guardar/sustituir/eliminar solo en la bóveda cifrada."""

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def tearDown(self) -> None:
        self._app.processEvents()

    def test_b1_save_new_key_ok(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            from core.tmdb_key_store import TmdbKeyStore

            store = TmdbKeyStore(manager)
            tab = _make_tab(manager, store)
            try:
                with mock.patch.object(
                    tab, "_prompt_tmdb_key", return_value=FAKE_KEY_B
                ):
                    tab._on_tmdb_save()
                self.assertEqual(store.get_key(), FAKE_KEY_B)
                self.assertEqual(tab.tmdb_status_label.text(), TEXT_OK)
                self.assertEqual(tab.btn_tmdb_save.text(), "Sustituir clave")
                self.assertTrue(tab.btn_tmdb_delete.isEnabled())
            finally:
                tab.deleteLater()

    def test_b2_reject_empty_or_blank(self) -> None:
        from ui.vault_tab import TmdbKeyInputDialog

        dlg = TmdbKeyInputDialog()
        try:
            self.assertEqual(dlg.key_edit.echoMode(), dlg.key_edit.EchoMode.Password)
            dlg.key_edit.setText("   ")
            dlg._validate()
            self.assertNotEqual(dlg.result(), dlg.DialogCode.Accepted)
            self.assertTrue(dlg.error_label.text() != "")
        finally:
            dlg.deleteLater()
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            from core.tmdb_key_store import TmdbKeyStore

            store = TmdbKeyStore(manager)
            tab = _make_tab(manager, store)
            try:
                with (
                    mock.patch.object(
                        tab, "_prompt_tmdb_key", return_value="   "
                    ),
                    mock.patch("ui.vault_tab.QMessageBox"),
                ):
                    tab._on_tmdb_save()
                self.assertFalse(store.has_key())
                self.assertEqual(tab.tmdb_status_label.text(), TEXT_MISSING)
            finally:
                tab.deleteLater()

    def test_b3_cancel_dialog_keeps(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            from core.tmdb_key_store import TmdbKeyStore

            store = TmdbKeyStore(manager)
            tab = _make_tab(manager, store)
            try:
                with mock.patch.object(tab, "_prompt_tmdb_key", return_value=None):
                    with mock.patch.object(
                        store, "set_key",
                        side_effect=AssertionError("no debe guardarse"),
                    ):
                        tab._on_tmdb_save()
                self.assertFalse(store.has_key())
                self.assertEqual(tab.tmdb_status_label.text(), TEXT_MISSING)
            finally:
                tab.deleteLater()

    def test_b4_replace_ok(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            from core.tmdb_key_store import TmdbKeyStore

            store = TmdbKeyStore(manager)
            store.set_key(FAKE_KEY)
            tab = _make_tab(manager, store)
            try:
                with (
                    mock.patch(
                        "ui.vault_tab.QMessageBox", _ConfirmBox(accept=True)
                    ),
                    mock.patch.object(
                        tab, "_prompt_tmdb_key", return_value=FAKE_KEY_B
                    ),
                ):
                    tab._on_tmdb_save()
                self.assertEqual(store.get_key(), FAKE_KEY_B)
                self.assertEqual(tab.tmdb_status_label.text(), TEXT_OK)
            finally:
                tab.deleteLater()

    def test_b5_cancel_replace_keeps_old(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            from core.tmdb_key_store import TmdbKeyStore

            store = TmdbKeyStore(manager)
            store.set_key(FAKE_KEY)
            tab = _make_tab(manager, store)
            try:
                prompt = mock.patch.object(
                    tab, "_prompt_tmdb_key",
                    side_effect=AssertionError("no debe pedirse clave"),
                )
                with (
                    mock.patch(
                        "ui.vault_tab.QMessageBox", _ConfirmBox(accept=False)
                    ),
                    prompt,
                ):
                    tab._on_tmdb_save()
                self.assertEqual(store.get_key(), FAKE_KEY)
                with (
                    mock.patch(
                        "ui.vault_tab.QMessageBox", _ConfirmBox(accept=True)
                    ),
                    mock.patch.object(tab, "_prompt_tmdb_key", return_value=None),
                ):
                    tab._on_tmdb_save()
                self.assertEqual(store.get_key(), FAKE_KEY)
                self.assertEqual(tab.tmdb_status_label.text(), TEXT_OK)
            finally:
                tab.deleteLater()

    def test_b6_delete_ok(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            from core.tmdb_key_store import TmdbKeyStore

            store = TmdbKeyStore(manager)
            store.set_key(FAKE_KEY)
            tab = _make_tab(manager, store)
            try:
                with mock.patch(
                    "ui.vault_tab.QMessageBox", _ConfirmBox(accept=True)
                ):
                    tab._on_tmdb_delete()
                self.assertFalse(store.has_key())
                self.assertEqual(tab.tmdb_status_label.text(), TEXT_MISSING)
                self.assertEqual(tab.btn_tmdb_save.text(), "Configurar clave")
                self.assertFalse(tab.btn_tmdb_delete.isEnabled())
            finally:
                tab.deleteLater()

    def test_b7_cancel_delete_keeps(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            from core.tmdb_key_store import TmdbKeyStore

            store = TmdbKeyStore(manager)
            store.set_key(FAKE_KEY)
            tab = _make_tab(manager, store)
            try:
                with mock.patch(
                    "ui.vault_tab.QMessageBox", _ConfirmBox(accept=False)
                ):
                    with mock.patch.object(
                        store, "delete_key",
                        side_effect=AssertionError("no debe eliminarse"),
                    ):
                        tab._on_tmdb_delete()
                self.assertEqual(store.get_key(), FAKE_KEY)
                self.assertEqual(tab.tmdb_status_label.text(), TEXT_OK)
            finally:
                tab.deleteLater()

    def test_b8_write_delete_errors_keep_old(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            from core.tmdb_key_store import TmdbKeyStore

            store = TmdbKeyStore(manager)
            store.set_key(FAKE_KEY)
            tab = _make_tab(manager, store)
            try:
                with (
                    mock.patch(
                        "ui.vault_tab.QMessageBox", _ConfirmBox(accept=True)
                    ),
                    mock.patch.object(tab, "_prompt_tmdb_key", return_value=FAKE_KEY_B),
                    mock.patch.object(
                        store, "set_key", side_effect=OSError("disco ficticio")
                    ),
                ):
                    tab._on_tmdb_save()
                self.assertEqual(store.get_key(), FAKE_KEY)
                self.assertEqual(tab.tmdb_status_label.text(), TEXT_OK)
                with (
                    mock.patch(
                        "ui.vault_tab.QMessageBox", _ConfirmBox(accept=True)
                    ),
                    mock.patch.object(
                        store, "delete_key", side_effect=OSError("permiso ficticio")
                    ),
                ):
                    tab._on_tmdb_delete()
                self.assertEqual(store.get_key(), FAKE_KEY)
                self.assertEqual(tab.tmdb_status_label.text(), TEXT_OK)
            finally:
                tab.deleteLater()

    def test_b9_visual_states_update(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            from core.tmdb_key_store import TmdbKeyStore

            store = TmdbKeyStore(manager)
            tab = _make_tab(manager, store)
            try:
                tab.refresh_tmdb_status()
                self.assertEqual(tab.tmdb_status_label.text(), TEXT_MISSING)
                self.assertEqual(tab.btn_tmdb_save.text(), "Configurar clave")
                self.assertTrue(tab.btn_tmdb_save.isEnabled())
                self.assertFalse(tab.btn_tmdb_delete.isEnabled())
                with mock.patch.object(
                    tab, "_prompt_tmdb_key", return_value=FAKE_KEY
                ):
                    tab._on_tmdb_save()
                self.assertEqual(tab.tmdb_status_label.text(), TEXT_OK)
                self.assertEqual(tab.btn_tmdb_save.text(), "Sustituir clave")
                self.assertTrue(tab.btn_tmdb_delete.isEnabled())
                with mock.patch(
                    "ui.vault_tab.QMessageBox", _ConfirmBox(accept=True)
                ):
                    tab._on_tmdb_delete()
                self.assertEqual(tab.tmdb_status_label.text(), TEXT_MISSING)
                manager.lock()
                tab.refresh_tmdb_status()
                self.assertEqual(tab.tmdb_status_label.text(), TEXT_LOCKED)
                self.assertFalse(tab.btn_tmdb_save.isEnabled())
                self.assertFalse(tab.btn_tmdb_delete.isEnabled())
                manager.unlock(FAKE_PASSWORD)
                with mock.patch.object(
                    store, "has_key", side_effect=OSError("fallo ficticio")
                ):
                    tab.refresh_tmdb_status()
                self.assertEqual(tab.tmdb_status_label.text(), TEXT_ERROR)
            finally:
                tab.deleteLater()

    def test_b10_never_shows_key(self) -> None:
        import urllib.request

        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            from core.tmdb_key_store import TmdbKeyStore

            store = TmdbKeyStore(manager)
            tab = _make_tab(manager, store)
            critical_texts: list[str] = []
            orig_critical = None
            try:
                with (
                    mock.patch.object(
                        tab, "_prompt_tmdb_key", return_value=FAKE_KEY_B
                    ),
                    mock.patch("ui.vault_tab.QMessageBox") as QB,
                    mock.patch.object(
                        urllib.request, "urlopen",
                        side_effect=AssertionError("no debe haber red"),
                    ),
                ):
                    QB.return_value.addButton.return_value = object()
                    QB.return_value.clickedButton.return_value = object()
                    QB.critical.side_effect = lambda *a, **k: critical_texts.append(
                        " ".join(str(x) for x in a)
                    )
                    tab._on_tmdb_save()
                    with mock.patch.object(
                        urllib.request, "urlopen",
                        side_effect=AssertionError("no debe haber red"),
                    ):
                        tab.refresh_tmdb_status()
                        tab.btn_tmdb_retry.click()
                widgets_texts = [
                    tab.tmdb_status_label.text(),
                    tab.tmdb_status_label.toolTip(),
                    tab.tmdb_compat_label.text(),
                    tab.tmdb_compat_label.toolTip(),
                    tab.btn_tmdb_save.text(),
                    tab.btn_tmdb_delete.text(),
                    tab.status_label.text(),
                    tab.count_label.text(),
                ]
                for text in widgets_texts + critical_texts:
                    self.assertNotIn(FAKE_KEY_B, text)
                    self.assertNotIn(FAKE_KEY, text)
                with mock.patch.object(
                    urllib.request, "urlopen",
                    side_effect=AssertionError("no debe haber red"),
                ):
                    with mock.patch(
                        "ui.vault_tab.QMessageBox", _ConfirmBox(accept=True)
                    ):
                        tab._on_tmdb_delete()
                for text in [
                    tab.tmdb_status_label.text(),
                    tab.status_label.text(),
                ]:
                    self.assertNotIn(FAKE_KEY_B, text)
            finally:
                tab.deleteLater()
                _ = orig_critical

    def test_b11_no_config_writes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            from core.tmdb_key_store import TmdbKeyStore

            store = TmdbKeyStore(manager)
            tab = _make_tab(manager, store)
            try:
                before = Path(tmp, "vault.enc").read_bytes()
                with (
                    mock.patch(
                        "core.config.save_config",
                        side_effect=AssertionError("no debe guardar config"),
                    ),
                    mock.patch(
                        "core.config.update_config",
                        side_effect=AssertionError("no debe guardar config"),
                    ),
                    mock.patch(
                        "core.config.update_media_preferences",
                        side_effect=AssertionError("no debe guardar config"),
                    ),
                    mock.patch.object(
                        tab, "_prompt_tmdb_key", return_value=FAKE_KEY_B
                    ),
                ):
                    tab._on_tmdb_save()
                with (
                    mock.patch(
                        "core.config.save_config",
                        side_effect=AssertionError("no debe guardar config"),
                    ),
                    mock.patch(
                        "core.config.update_config",
                        side_effect=AssertionError("no debe guardar config"),
                    ),
                    mock.patch(
                        "core.config.update_media_preferences",
                        side_effect=AssertionError("no debe guardar config"),
                    ),
                    mock.patch(
                        "ui.vault_tab.QMessageBox", _ConfirmBox(accept=True)
                    ),
                ):
                    tab._on_tmdb_delete()
                self.assertFalse(Path(tmp, "config.json").exists())
                self.assertEqual(store.has_key(), False)
                _ = before
            finally:
                tab.deleteLater()

    def test_b16_migrate_cancelled_leaves_everything(self) -> None:
        import json

        from core.tmdb_legacy_migration import detect_legacy_key

        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            from core.tmdb_key_store import TmdbKeyStore

            store = TmdbKeyStore(manager)
            cfg = Path(tmp, "config.json")
            cfg.write_text(
                json.dumps({"media": {"tmdb_api_key": FAKE_KEY}}) + "\n",
                encoding="utf-8",
            )
            before = cfg.read_bytes()
            tab = _make_tab(manager, store)
            emitted: list = []
            try:
                tab.tmdbKeyStateChanged.connect(emitted.append)
                with (
                    mock.patch("core.config.CONFIG_FILE", cfg),
                    mock.patch(
                        "ui.vault_tab.QMessageBox", _ConfirmBox(accept=False)
                    ),
                    mock.patch(
                        "core.tmdb_legacy_migration.migrate_legacy_key",
                        side_effect=AssertionError("cancelado: no debe migrar"),
                    ),
                ):
                    tab._on_migrate_legacy_key()
                self.assertEqual(cfg.read_bytes(), before)
                self.assertFalse(store.has_key())
                self.assertEqual(emitted, [])
                self.assertEqual(
                    detect_legacy_key(cfg).status.name, "FOUND"
                )
            finally:
                tab.deleteLater()

    def test_b17_migrate_confirmed_cleans_origin(self) -> None:
        import json

        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            from core.tmdb_key_store import TmdbKeyStore

            store = TmdbKeyStore(manager)
            cfg = Path(tmp, "config.json")
            cfg.write_text(
                json.dumps(
                    {"media": {"tmdb_api_key": FAKE_KEY, "movies_folder": "x"}}
                )
                + "\n",
                encoding="utf-8",
            )
            tab = _make_tab(manager, store)
            emitted: list = []
            cb = _ConfirmBox(accept=True)
            try:
                tab.tmdbKeyStateChanged.connect(emitted.append)
                with (
                    mock.patch("core.config.CONFIG_FILE", cfg),
                    mock.patch("ui.vault_tab.QMessageBox", cb),
                    mock.patch(
                        "core.config.save_config",
                        side_effect=AssertionError("migración usa su propia vía"),
                    ),
                    mock.patch(
                        "core.config.update_config",
                        side_effect=AssertionError("migración usa su propia vía"),
                    ),
                ):
                    tab._on_migrate_legacy_key()
                self.assertTrue(store.has_key())
                self.assertEqual(store.get_key(), FAKE_KEY)
                final = json.loads(cfg.read_text(encoding="utf-8"))
                self.assertNotIn("tmdb_api_key", final["media"])
                self.assertEqual(final["media"]["movies_folder"], "x")
                backups = sorted(Path(tmp).glob("config.json.pre-migration-*.bak"))
                self.assertTrue(backups)
                self.assertEqual(emitted, [True])
                texts = [
                    tab.migration_label.text(),
                    tab.tmdb_status_label.text(),
                    tab.status_label.text(),
                ]
                if cb.information.call_args:
                    texts.append(str(cb.information.call_args))
                for text in texts:
                    self.assertNotIn(FAKE_KEY, text)
            finally:
                tab.deleteLater()

    def test_b12_no_network(self) -> None:
        import urllib.request

        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            from core.tmdb_key_store import TmdbKeyStore

            store = TmdbKeyStore(manager)
            store.set_key(FAKE_KEY)
            tab = _make_tab(manager, store)
            try:
                with mock.patch.object(
                    urllib.request, "urlopen",
                    side_effect=AssertionError("no debe haber red"),
                ):
                    tab.refresh_tmdb_status()
                    tab.btn_tmdb_retry.click()
                    with mock.patch.object(
                        tab, "_prompt_tmdb_key", return_value=FAKE_KEY_B
                    ), mock.patch(
                        "ui.vault_tab.QMessageBox", _ConfirmBox(accept=True)
                    ):
                        tab._on_tmdb_save()
                    with mock.patch(
                        "ui.vault_tab.QMessageBox", _ConfirmBox(accept=True)
                    ):
                        tab._on_tmdb_delete()
            finally:
                tab.deleteLater()

    def test_b13_shared_identity_after_ops(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            from core.tmdb_key_store import TmdbKeyStore

            store = TmdbKeyStore(manager)
            tab = _make_tab(manager, store)
            try:
                with mock.patch.object(
                    tab, "_prompt_tmdb_key", return_value=FAKE_KEY_B
                ):
                    tab._on_tmdb_save()
                with mock.patch(
                    "ui.vault_tab.QMessageBox", _ConfirmBox(accept=True)
                ):
                    tab._on_tmdb_delete()
                self.assertIs(tab._tmdb_store, store)
                self.assertIs(store.vault, manager)
                self.assertIs(tab.vault, manager)
            finally:
                tab.deleteLater()

    def test_b14_preserves_other_app_data(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            from core.tmdb_key_store import TmdbKeyStore

            store = TmdbKeyStore(manager)
            entry = manager.add_entry("ficticio-svc", "ficticio-user", "ficticia-pass")
            manager._app_data["other"] = {"nota": "ficticia"}
            manager._save()
            tab = _make_tab(manager, store)
            try:
                with mock.patch.object(
                    tab, "_prompt_tmdb_key", return_value=FAKE_KEY
                ):
                    tab._on_tmdb_save()
                self.assertEqual(manager._app_data.get("other"), {"nota": "ficticia"})
                self.assertEqual(len(manager.list_entries()), 1)
                with (
                    mock.patch(
                        "ui.vault_tab.QMessageBox", _ConfirmBox(accept=True)
                    ),
                    mock.patch.object(
                        tab, "_prompt_tmdb_key", return_value=FAKE_KEY_B
                    ),
                ):
                    tab._on_tmdb_save()
                self.assertEqual(manager._app_data.get("other"), {"nota": "ficticia"})
                with mock.patch(
                    "ui.vault_tab.QMessageBox", _ConfirmBox(accept=True)
                ):
                    tab._on_tmdb_delete()
                self.assertEqual(manager._app_data.get("other"), {"nota": "ficticia"})
                self.assertEqual(len(manager.list_entries()), 1)
                self.assertEqual(
                    manager.get_entry(entry["id"])["service"], "ficticio-svc"
                )
            finally:
                tab.deleteLater()

    def test_b15_write_paths_avoid_forbidden_calls(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manager = _make_vault(tmp)
            from core.tmdb_key_store import TmdbKeyStore

            store = TmdbKeyStore(manager)
            store.set_key(FAKE_KEY)
            tab = _make_tab(manager, store)
            try:
                forbidden = mock.Mock(
                    side_effect=AssertionError("llamada prohibida")
                )
                with (
                    mock.patch(
                        "ui.vault_tab.QMessageBox", _ConfirmBox(accept=True)
                    ),
                    mock.patch.object(tab, "_prompt_tmdb_key", return_value=FAKE_KEY_B),
                    mock.patch.object(store, "get_key", forbidden),
                    mock.patch.object(store, "acquire_snapshot", forbidden),
                ):
                    tab._on_tmdb_save()
                    tab._on_tmdb_delete()
            finally:
                tab.deleteLater()


if __name__ == "__main__":
    unittest.main()
