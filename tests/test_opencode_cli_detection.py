"""Tests for OpenCode CLI detection and local-data degraded mode.

All fixtures are synthetic (fake executables, synthetic SQLite databases,
temporary homes). These tests never touch the real OpenCode database,
auth.json, the vault, the network or the user's real home.
"""

from __future__ import annotations

import json
import os
import sqlite3
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core import opencode_source as src  # noqa: E402


def _make_fake_cli(directory: Path, name: str = "opencode",
                    exit_code: int = 0) -> Path:
    script = directory / name
    script.write_text(
        "#!/usr/bin/env python3\n"
        "import json, sys\n"
        "sys.stdout.write(json.dumps([]))\n"
        f"sys.exit({exit_code})\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return script


def _make_test_db(path: Path, with_sessions: bool = True) -> None:
    connection = sqlite3.connect(str(path))
    try:
        connection.execute(
            "CREATE TABLE project (id TEXT PRIMARY KEY, worktree TEXT,"
            " name TEXT)"
        )
        connection.execute(
            "CREATE TABLE session (id TEXT PRIMARY KEY,"
            " project_id TEXT, directory TEXT, title TEXT, agent TEXT,"
            " model TEXT, cost REAL, tokens_input INTEGER,"
            " tokens_output INTEGER, tokens_reasoning INTEGER,"
            " tokens_cache_read INTEGER, tokens_cache_write INTEGER,"
            " time_created INTEGER, time_updated INTEGER, parent_id TEXT)"
        )
        if with_sessions:
            connection.execute(
                "INSERT INTO session VALUES ('ses_local1', NULL,"
                " '/tmp/synthetic', 'Local work', 'build', NULL, NULL,"
                " 10, 2, NULL, NULL, NULL,"
                " 1795076300000, 1795076400000, NULL)"
            )
        connection.commit()
    finally:
        connection.close()


def _minimal_path_env() -> dict[str, str]:
    """PATH without any directory that could hold a real opencode binary."""
    return {"PATH": "/usr/bin:/bin"}


class FindExecutableTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.directory = Path(self._temporary.name)

    def tearDown(self) -> None:
        self._temporary.cleanup()

    def test_no_executable_anywhere_returns_none(self) -> None:
        """1. PATH mínimo, sin variable ni candidatos: no encuentra nada."""
        empty_home = self.directory / "empty-home"
        empty_home.mkdir()
        env = _minimal_path_env()
        env.pop("OPENCODE_BIN", None)
        env["HOME"] = str(empty_home)
        with mock.patch.dict(os.environ, env, clear=False), \
                mock.patch("pathlib.Path.home", return_value=empty_home):
            # Neutralise conventional locations pointing at the real home.
            with mock.patch.object(src, "CONVENTIONAL_CLI_PATHS", ()):
                self.assertIsNone(src.find_executable())

    def test_openocode_bin_env_detected(self) -> None:
        """2. OPENCODE_BIN a un ejecutable falso válido: lo detecta."""
        exe = _make_fake_cli(self.directory)
        env = _minimal_path_env()
        env["OPENCODE_BIN"] = str(exe)
        with mock.patch.dict(os.environ, env, clear=False):
            with mock.patch.object(src, "CONVENTIONAL_CLI_PATHS", ()):
                self.assertEqual(src.find_executable(), exe)

    def test_openocode_bin_invalid_is_ignored(self) -> None:
        """OPENCODE_BIN inválida se ignora en silencio (sigue None)."""
        env = _minimal_path_env()
        env["OPENCODE_BIN"] = str(self.directory / "does-not-exist")
        with mock.patch.dict(os.environ, env, clear=False):
            with mock.patch.object(src, "CONVENTIONAL_CLI_PATHS", ()):
                with mock.patch.object(src.shutil, "which", return_value=None):
                    self.assertIsNone(src.find_executable())

    @unittest.skipIf(os.name == "nt", "rutas convencionales POSIX; en Windows manda el PATH")
    def test_conventional_opencode_bin_detected(self) -> None:
        """3. ~/.opencode/bin/opencode con PATH mínimo: lo detecta."""
        fake_home = self.directory / "home"
        bindir = fake_home / ".opencode" / "bin"
        bindir.mkdir(parents=True)
        exe = _make_fake_cli(bindir)
        env = _minimal_path_env()
        env.pop("OPENCODE_BIN", None)
        env["HOME"] = str(fake_home)
        with mock.patch.dict(os.environ, env, clear=False), \
                mock.patch("pathlib.Path.home", return_value=fake_home):
            with mock.patch.object(src.shutil, "which", return_value=None):
                self.assertEqual(src.find_executable(), exe)

    @unittest.skipIf(os.name == "nt", "el bit de ejecución es semántica POSIX")
    def test_broken_symlink_rejected(self) -> None:
        """Symlinks rotos y destinos no ejecutables se rechazan."""
        fake_home = self.directory / "home2"
        bindir = fake_home / ".opencode" / "bin"
        bindir.mkdir(parents=True)
        (bindir / "opencode").symlink_to(self.directory / "missing-target")
        plain = self.directory / "plain"
        plain.write_text("not executable", encoding="utf-8")
        plain.chmod(0o644)
        self.assertFalse(src._is_valid_executable(bindir / "opencode"))
        self.assertFalse(src._is_valid_executable(plain))
        exe = _make_fake_cli(self.directory, name="real-exe")
        self.assertTrue(src._is_valid_executable(exe))
        link = self.directory / "link-exe"
        link.symlink_to(exe)
        self.assertTrue(src._is_valid_executable(link))

    def test_which_takes_precedence(self) -> None:
        """shutil.which sigue siendo la primera opción."""
        first = _make_fake_cli(self.directory, name="first-opencode")
        env = _minimal_path_env()
        env["OPENCODE_BIN"] = str(self.directory / "ignored")
        with mock.patch.dict(os.environ, env, clear=False):
            with mock.patch.object(src.shutil, "which",
                                   return_value=str(first)):
                self.assertEqual(src.find_executable(), first)


class CollectDegradedTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.directory = Path(self._temporary.name)

    def tearDown(self) -> None:
        self._temporary.cleanup()

    def _no_cli(self) -> mock._patch:
        return mock.patch.object(src, "find_executable", return_value=None)

    def test_degraded_mode_with_valid_db(self) -> None:
        """4. Sin CLI y BD válida: sesiones + estado degradado explícito."""
        db = self.directory / "opencode.db"
        _make_test_db(db)
        env = _minimal_path_env()
        with mock.patch.dict(os.environ, env, clear=False):
            with self._no_cli():
                sessions, status = src.collect(db_path=db)
        self.assertTrue(status["available"])
        self.assertEqual(status["reason"], "cli_missing_db_only")
        self.assertEqual(status["method"], "sqlite")
        self.assertIsNone(status["version"])
        self.assertTrue(status["warning"])
        self.assertEqual(status["db_path"], str(db))
        self.assertEqual([s["id"] for s in sessions], ["ses_local1"])
        self.assertNotIn(str(Path.home()), status["warning"])

    def test_missing_cli_and_db_is_not_installed(self) -> None:
        """5. Sin CLI ni BD: ausencia real (not_installed)."""
        missing = self.directory / "absent.db"
        with self._no_cli():
            sessions, status = src.collect(db_path=missing)
        self.assertEqual(sessions, [])
        self.assertFalse(status["available"])
        self.assertEqual(status["reason"], "not_installed")

    def test_unreadable_db_is_error_not_absence(self) -> None:
        """6a. BD ilegible (permiso): error específico, nunca not_installed."""
        db = self.directory / "locked.db"
        _make_test_db(db)
        # chmod(0) no bloquea al propietario en Windows: se simula el
        # fallo de apertura de forma portable.
        with self._no_cli(), mock.patch.object(
                src.sqlite3, "connect",
                side_effect=sqlite3.OperationalError("unable to open")):
            sessions, status = src.collect(db_path=db)
        self.assertEqual(sessions, [])
        self.assertFalse(status["available"])
        self.assertIn(status["reason"], ("db_unreadable", "db_error"))
        self.assertNotEqual(status["reason"], "not_installed")
        self.assertTrue(status["warning"])

    def test_invalid_schema_is_error_not_absence(self) -> None:
        """6b. BD con esquema inválido: db_error, nunca not_installed."""
        db = self.directory / "bad.db"
        connection = sqlite3.connect(str(db))
        try:
            connection.execute("CREATE TABLE other (id TEXT PRIMARY KEY)")
            connection.commit()
        finally:
            connection.close()
        with self._no_cli():
            sessions, status = src.collect(db_path=db)
        self.assertEqual(sessions, [])
        self.assertFalse(status["available"])
        self.assertEqual(status["reason"], "db_error")
        self.assertTrue(status["warning"])

    def test_cli_failure_keeps_cli_failed(self) -> None:
        """7. CLI presente pero consulta fallida: conserva cli_failed."""
        exe = _make_fake_cli(self.directory, exit_code=1)
        sessions, status = src.collect(executable=exe,
                                       db_path=self.directory / "absent.db")
        self.assertTrue(status["available"])
        self.assertEqual(status["reason"], "cli_failed")
        self.assertTrue(status["warning"])

    def test_empty_db_is_not_absence(self) -> None:
        """9. BD válida pero vacía: degradado, no ausente, sin inventar."""
        db = self.directory / "empty.db"
        _make_test_db(db, with_sessions=False)
        with self._no_cli():
            sessions, status = src.collect(db_path=db)
        self.assertEqual(sessions, [])
        self.assertTrue(status["available"])
        self.assertEqual(status["reason"], "cli_missing_db_only")
        self.assertEqual(status["method"], "sqlite")
        # Honestidad: vacía y completa a la vez es posible (0 == 0).
        self.assertTrue(status["complete_inventory"])

    def test_incomplete_inventory_stays_false(self) -> None:
        """10. Inventario incompleto: conserva False (sin pruning)."""
        db = self.directory / "opencode.db"
        _make_test_db(db)
        with self._no_cli():
            with mock.patch.object(src, "sqlite_inventory",
                                   return_value=([{"id": "x",
                                                   "source": "opencode"}],
                                                 False)):
                sessions, status = src.collect(db_path=db)
        self.assertFalse(status["complete_inventory"])
        self.assertEqual(status["reason"], "cli_missing_db_only")


class DegradedUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.directory = Path(self._temporary.name)
        from core.opencode_cache import OpencodeCache
        from core.task_manager import TaskManager

        cache_file = self.directory / "opencode_sessions.json"
        self._cache_patch = mock.patch(
            "ui.opencode_tab.OpencodeCache",
            lambda *args, **kwargs: OpencodeCache(cache_file),
        )
        self._cache_patch.start()
        from ui.tasks_tab import TasksTab

        self.manager = TaskManager(self.directory / "tasks.json")
        self.tab = TasksTab(
            config={"task_history_limit": 50,
                    "notifications": {"enabled": False}},
            manager=self.manager,
        )
        import time as _time

        self.tab._opencode_last_sync_attempt = _time.monotonic()

    def tearDown(self) -> None:
        try:
            self._cache_patch.stop()
        except Exception:
            pass
        tab = getattr(self, "tab", None)
        try:
            if tab is not None:
                tab.cleanup()
        except Exception:
            pass
        try:
            if tab is not None:
                tab.deleteLater()
        except Exception:
            pass
        self._temporary.cleanup()

    def test_degraded_warning_and_state(self) -> None:
        """8. UI: aviso degradado inequívoco + estado visual de advertencia."""
        self.tab._opencode_status = {
            "available": True,
            "reason": "cli_missing_db_only",
            "method": "sqlite",
            "warning": "CLI no encontrado; datos locales.",
            "version": None,
            "db_path": "/tmp/synthetic/opencode.db",
            "complete_inventory": True,
        }
        self.tab._opencode_error = "CLI no encontrado; datos locales."
        self.tab._opencode_sessions = {}
        self.tab._render_sessions()
        text = self.tab.status_label.text()
        self.assertIn("datos locales", text)
        self.assertIn("CLI no encontrado", text)
        self.assertEqual(
            self.tab.status_label.property("state"), "warn")
        # El mensaje de ausencia real no debe aparecer.
        self.assertNotIn("no detectado", text)


if __name__ == "__main__":
    unittest.main()
