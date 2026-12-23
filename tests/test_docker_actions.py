"""Tests Fase D: control Docker (mocks, sin demonio real)."""

from __future__ import annotations

import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.docker_actions import (  # noqa: E402
    container_logs,
    is_valid_container_name,
    restart_container,
    start_container,
    stop_container,
    strip_ansi,
)
from ui.docker_worker import DockerActionWorker  # noqa: E402


def _ok(stdout: str = "") -> mock.Mock:
    proc = mock.Mock()
    proc.returncode = 0
    proc.stdout = stdout
    proc.stderr = ""
    return proc


class _FakePopen:
    """Proceso falso con pipes reales en memoria (logs acotados)."""

    def __init__(self, stdout: bytes = b"", stderr: bytes = b"", returncode: int = 0):
        import io

        self.stdout = io.BytesIO(stdout)
        self.stderr = io.BytesIO(stderr)
        self.returncode = returncode

    def wait(self, timeout=None):
        return self.returncode

    def kill(self):
        self.returncode = -9


def _fake_popen(stdout: str = "", stderr: str = "", returncode: int = 0, seen=None):
    def _make(args, **kwargs):
        if seen is not None:
            seen.append((args, kwargs))
        return _FakePopen(
            stdout.encode("utf-8"), stderr.encode("utf-8"), returncode
        )

    return _make


def _fail(stderr: str) -> mock.Mock:
    proc = mock.Mock()
    proc.returncode = 1
    proc.stdout = ""
    proc.stderr = stderr
    return proc


class WhitelistTests(unittest.TestCase):
    def test_valid(self) -> None:
        for name in ("web", "esp32_frontend", "db-1", "a.b_c-d", "abc123"):
            self.assertTrue(is_valid_container_name(name), name)

    def test_rejects(self) -> None:
        for name in ("", "; rm -rf /", "$(x)", "a b", "../x", "-lead",
                     "x" * 129, None, "a/b"):
            self.assertFalse(is_valid_container_name(name), repr(name))


class CommandTests(unittest.TestCase):
    def test_start_exact_argv(self) -> None:
        with mock.patch("subprocess.run", return_value=_ok()) as run:
            result = start_container("web")
        run.assert_called_once_with(
            ["docker", "start", "web"], capture_output=True, text=True,
            timeout=30, check=False,
        )
        self.assertTrue(result.ok)
        self.assertIn("web", result.message)

    def test_stop_exact_argv(self) -> None:
        with mock.patch("subprocess.run", return_value=_ok()) as run:
            result = stop_container("db")
        run.assert_called_once_with(
            ["docker", "stop", "db"], capture_output=True, text=True,
            timeout=30, check=False,
        )
        self.assertTrue(result.ok)

    def test_restart_exact_argv(self) -> None:
        with mock.patch("subprocess.run", return_value=_ok()) as run:
            result = restart_container("api")
        run.assert_called_once_with(
            ["docker", "restart", "api"], capture_output=True, text=True,
            timeout=30, check=False,
        )
        self.assertTrue(result.ok)

    def test_logs_exact_argv(self) -> None:
        seen: list = []
        with mock.patch(
            "core.docker_actions.subprocess.Popen",
            side_effect=_fake_popen("line1\nline2\n", seen=seen),
        ):
            result = container_logs("web", tail=200)
        self.assertEqual(len(seen), 1)
        argv, kwargs = seen[0]
        self.assertEqual(argv, ["docker", "logs", "--tail", "200", "web"])
        self.assertNotIn("shell", kwargs)
        self.assertTrue(result.ok)
        self.assertIn("line1", result.output)

    def test_logs_timestamps_flag(self) -> None:
        seen: list = []
        with mock.patch(
            "core.docker_actions.subprocess.Popen",
            side_effect=_fake_popen("x", seen=seen),
        ):
            container_logs("web", tail=50, timestamps=True)
        argv = seen[0][0]
        self.assertEqual(argv[:4], ["docker", "logs", "--tail", "50"])
        self.assertIn("--timestamps", argv)

    def test_no_shell_ever(self) -> None:
        seen: list = []
        with mock.patch("subprocess.run", return_value=_ok()) as run, mock.patch(
            "core.docker_actions.subprocess.Popen",
            side_effect=_fake_popen("", seen=seen),
        ):
            start_container("web")
            stop_container("web")
            container_logs("web")
        for call in run.call_args_list:
            self.assertNotIn("shell", call[1])
        for _argv, kwargs in seen:
            self.assertNotIn("shell", kwargs)

    def test_invalid_name_no_subprocess(self) -> None:
        with mock.patch("subprocess.run") as run:
            result = start_container("; rm -rf /")
        run.assert_not_called()
        self.assertFalse(result.ok)

    def test_unknown_name_no_subprocess(self) -> None:
        with mock.patch("subprocess.run") as run:
            result = stop_container("ghost", known={"web", "db"})
        run.assert_not_called()
        self.assertFalse(result.ok)
        self.assertIn("ghost", result.message)

    def test_known_name_runs(self) -> None:
        with mock.patch("subprocess.run", return_value=_ok()) as run:
            result = stop_container("web", known={"web"})
        self.assertTrue(result.ok)
        run.assert_called_once()


class ErrorTests(unittest.TestCase):
    def test_not_installed(self) -> None:
        with mock.patch("subprocess.run", side_effect=FileNotFoundError()):
            result = start_container("web")
        self.assertFalse(result.ok)
        self.assertIn("no está instalado", result.message)

    def test_timeout(self) -> None:
        with mock.patch("subprocess.run",
                        side_effect=subprocess.TimeoutExpired("docker", 30)):
            result = stop_container("web")
        self.assertFalse(result.ok)
        self.assertIn("timeout", result.message.lower())

    def test_daemon_down(self) -> None:
        with mock.patch("subprocess.run",
                        return_value=_fail("Cannot connect to the Docker daemon")):
            result = start_container("web")
        self.assertFalse(result.ok)
        self.assertIn("demonio", result.message)

    def test_no_permissions(self) -> None:
        with mock.patch("subprocess.run",
                        return_value=_fail("permission denied while trying")):
            result = restart_container("web")
        self.assertFalse(result.ok)
        self.assertIn("grupo", result.message)

    def test_no_such_container(self) -> None:
        # container_logs usa subprocess.Popen (lectura acotada), NO
        # subprocess.run: mockear solo run ejecutaba el docker real
        # (en Linux CI el daemon responde «No such container» y
        # pasaba por accidente; en Windows sin daemon, fallaba).
        with mock.patch(
            "core.docker_actions.subprocess.Popen",
            side_effect=_fake_popen("", "Error: No such container: web", 1),
        ):
            result = container_logs("web")
        self.assertFalse(result.ok)
        self.assertIn("ya no existe", result.message)

    def test_generic_error(self) -> None:
        with mock.patch("subprocess.run", return_value=_fail("boom personalizado")):
            result = stop_container("web")
        self.assertFalse(result.ok)
        self.assertIn("boom personalizado", result.message)


class LogsTrimTests(unittest.TestCase):
    def test_strips_ansi(self) -> None:
        self.assertEqual(strip_ansi("\x1b[32mok\x1b[0m"), "ok")

    def test_huge_output_trimmed(self) -> None:
        big = "y\n" * 200_000  # ~400 KB
        with mock.patch(
            "core.docker_actions.subprocess.Popen",
            side_effect=_fake_popen(big),
        ):
            result = container_logs("web")
        self.assertTrue(result.ok)
        self.assertLessEqual(len(result.output), 200_000)

    def test_huge_single_line_bounded_in_memory(self) -> None:
        # Una sola línea de 5 MiB: con la captura antigua se acumulaba
        # entera antes de recortar; ahora solo vive la cola de 1 MiB.
        big = "z" * (5 * 1024 * 1024)
        with mock.patch(
            "core.docker_actions.subprocess.Popen",
            side_effect=_fake_popen(big),
        ):
            result = container_logs("web")
        self.assertTrue(result.ok)
        self.assertLessEqual(len(result.output), 200_000)


class WorkerTests(unittest.TestCase):
    def test_invalid_kind_payload(self) -> None:
        worker = DockerActionWorker("exec", "web")
        seen: list[dict] = []
        worker.action_finished.connect(seen.append)
        worker.run()
        self.assertEqual(len(seen), 1)
        self.assertFalse(seen[0]["ok"])

    def test_worker_emits_result(self) -> None:
        with mock.patch("subprocess.run", return_value=_ok()):
            worker = DockerActionWorker("start", "web", known={"web"})
            seen: list[dict] = []
            worker.action_finished.connect(seen.append)
            worker.run()
        self.assertEqual(len(seen), 1)
        self.assertTrue(seen[0]["ok"])
        self.assertEqual(seen[0]["name"], "web")
        self.assertEqual(seen[0]["kind"], "start")


class DashboardDockerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def _payload(self, state: str = "running") -> dict:
        return {
            "available": True,
            "projects": ["p"],
            "running": 1 if state == "running" else 0,
            "containers": [{
                "name": "web", "image": "img", "state": state,
                "status": "Up", "project": "p",
            }],
        }

    def test_unavailable_hides_table_no_buttons(self) -> None:
        from ui.dashboard_tab import DashboardTab

        tab = DashboardTab()
        tab.apply_metrics({"docker": {"available": False,
                                      "error": "Docker no está instalado."}})
        self.assertFalse(tab.docker_table.isVisibleTo(tab))
        self.assertEqual(tab.docker_table.columnCount(), 4)

    def test_action_buttons_present(self) -> None:
        from ui.dashboard_tab import DashboardTab

        tab = DashboardTab()
        tab.apply_metrics({"docker": self._payload("running")})
        self.assertTrue(tab.docker_table.isVisibleTo(tab))
        cell = tab.docker_table.cellWidget(0, 3)
        self.assertIsNotNone(cell)
        buttons = cell.findChildren(__import__(
            "PySide6.QtWidgets", fromlist=["QPushButton"]).QPushButton)
        # Rediseño: acción principal etiquetada + menú «Más ▾».
        self.assertEqual(len(buttons), 2)
        self.assertEqual(
            [b.text() for b in buttons], ["Parar", "Más ▾"]
        )

    def test_stop_requires_confirmation(self) -> None:
        from ui import dashboard_tab as mod
        from ui.dashboard_tab import DashboardTab

        tab = DashboardTab()
        tab.apply_metrics({"docker": self._payload("running")})
        created: list[str] = []

        class FakeWorker:
            def __init__(self, kind, name, known=None, parent=None, **kw) -> None:
                created.append(kind)

            def start(self) -> None:
                pass

        with mock.patch.object(mod.QMessageBox, "question",
                               return_value=mod.QMessageBox.StandardButton.No), \
             mock.patch("ui.docker_worker.DockerActionWorker", FakeWorker):
            tab._on_docker_action("stop", "web")
        self.assertEqual(created, [])

        with mock.patch.object(mod.QMessageBox, "question",
                               return_value=mod.QMessageBox.StandardButton.Yes), \
             mock.patch("ui.docker_worker.DockerActionWorker", FakeWorker):
            tab._on_docker_action("stop", "web")
        self.assertEqual(created, ["stop"])

    def test_start_needs_no_confirmation(self) -> None:
        from ui.dashboard_tab import DashboardTab

        tab = DashboardTab()
        tab.apply_metrics({"docker": self._payload("exited")})
        created: list[str] = []

        class FakeWorker:
            def __init__(self, kind, name, known=None, parent=None, **kw) -> None:
                created.append(kind)

            def start(self) -> None:
                pass

        with mock.patch("ui.docker_worker.DockerActionWorker", FakeWorker):
            with mock.patch("ui.dashboard_tab.QMessageBox") as box:
                tab._on_docker_action("start", "web")
                box.question.assert_not_called()
        self.assertEqual(created, ["start"])

    def test_failed_action_shows_warning(self) -> None:
        from ui import dashboard_tab as mod
        from ui.dashboard_tab import DashboardTab

        tab = DashboardTab()
        tab.apply_metrics({"docker": self._payload("running")})
        with mock.patch.object(mod.QMessageBox, "warning") as warn:
            tab._on_docker_action_finished(
                {"kind": "stop", "name": "web", "ok": False,
                 "message": "Sin permisos.", "output": ""})
        warn.assert_called_once()


class DockerRowHeightTests(unittest.TestCase):
    """Solo visual: filas de 40 px, controles etiquetados sin recortes."""

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def _tab_with_rows(self, count: int = 3):

        from ui.dashboard_tab import DashboardTab

        tab = DashboardTab()
        containers = [{
            "name": f"c{i}", "image": "img",
            "state": "running" if i % 2 == 0 else "exited",
            "status": "Up" if i % 2 == 0 else "Exited",
            "project": "p",
        } for i in range(count)]
        tab.apply_metrics({"docker": {
            "available": True, "projects": ["p"],
            "running": sum(1 for c in containers if c["state"] == "running"),
            "containers": containers,
        }})
        return tab

    def test_fixed_row_height(self) -> None:
        from PySide6.QtWidgets import QHeaderView

        tab = self._tab_with_rows()
        header = tab.docker_table.verticalHeader()
        self.assertEqual(header.defaultSectionSize(), 40)
        self.assertEqual(
            header.sectionResizeMode(0), QHeaderView.ResizeMode.Fixed
        )
        self.assertEqual(tab.docker_table.rowHeight(0), 40)

    def test_action_buttons_fit(self) -> None:
        from PySide6.QtWidgets import QHBoxLayout, QPushButton

        tab = self._tab_with_rows()
        cell = tab.docker_table.cellWidget(0, 3)
        self.assertIsNotNone(cell)
        layout = cell.layout()
        self.assertIsInstance(layout, QHBoxLayout)
        margins = layout.contentsMargins()
        self.assertGreaterEqual(margins.left(), 2)
        self.assertLessEqual(margins.left(), 6)
        self.assertGreaterEqual(layout.spacing(), 5)
        buttons = cell.findChildren(QPushButton)
        # Acción principal etiquetada + botón de menú.
        self.assertEqual(len(buttons), 2)
        for button in buttons:
            self.assertGreaterEqual(button.height(), 32)
            self.assertLessEqual(button.height(), 40)
        # Anchos preferidos + espacios + márgenes caben en la columna.
        needed = (
            sum(b.sizeHint().width() for b in buttons)
            + layout.spacing()
            + margins.left()
            + margins.right()
        )
        self.assertLessEqual(needed, tab.docker_table.columnWidth(3))

    def test_text_columns_vertically_centered(self) -> None:
        from PySide6.QtCore import Qt

        tab = self._tab_with_rows()
        for column in (0, 1, 2):
            item = tab.docker_table.item(0, column)
            self.assertIsNotNone(item)
            self.assertTrue(
                bool(item.textAlignment() & Qt.AlignmentFlag.AlignVCenter),
                f"columna {column} sin centrado vertical",
            )

    def test_many_rows_scroll(self) -> None:
        tab = self._tab_with_rows(count=30)
        self.assertEqual(tab.docker_table.rowCount(), 30)
        for row in (0, 15, 29):
            self.assertEqual(tab.docker_table.rowHeight(row), 40)
            self.assertIsNotNone(tab.docker_table.cellWidget(row, 3))
        # El scroll interno sigue disponible con muchas filas.
        self.assertIsNotNone(tab.docker_table.verticalScrollBar())


if __name__ == "__main__":
    unittest.main()
