"""Tests de bin/devhub-task, bin/devhub-notify y el CLI temprano de main.py.

Los scripts de bin/ no tienen extensión .py (estilo Unix), así que se
cargan con importlib.util.spec_from_file_location. Sin red ni
notificaciones nativas: TaskManager y notify se sustituyen por dobles.
El entorno XDG/DEVHUB se aísla igual que en el resto de la suite.
"""

from __future__ import annotations

import contextlib
import importlib.util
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


def _load(name: str, relative: str):
    # Sin extensión .py hace falta el loader explícito.
    from importlib.machinery import SourceFileLoader

    path = PROJECT_ROOT / relative
    loader = SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _load_task():
    return _load("devhub_task_bin", "bin/devhub-task")


def _load_notify():
    return _load("devhub_notify_bin", "bin/devhub-notify")


class _FakeTaskManager:
    """Doble de TaskManager: registra llamadas y devuelve ids."""

    instances: list["_FakeTaskManager"] = []

    def __init__(self, *args, history_limit: int = 500, **kwargs) -> None:
        self.history_limit = history_limit
        self.added: list[dict] = []
        self.finished: list[dict] = []
        self.notified: list = []
        self.cleared: list = []
        _FakeTaskManager.instances.append(self)

    def add_task(self, project, **kwargs):
        task = {"id": "task-1", "project": project, **kwargs}
        self.added.append(task)
        return task

    def get_task(self, task_id):
        return {"id": task_id, "project": "api", "message": "m",
                "started_at": None}

    def finish_task(self, task_id, status, **kwargs):
        self.finished.append({"id": task_id, "status": status, **kwargs})

    def mark_notified(self, ids):
        self.notified.append(list(ids))

    def clear(self, include_running=False):
        self.cleared.append(include_running)
        return 3


class EarlyCliTests(unittest.TestCase):
    def test_version_and_help_exit_zero_without_gui(self) -> None:
        from main import _cli_early_exit

        for argv, needle in (
            (["devhub", "--version"], "devhub"),
            (["devhub", "--help"], "Uso: devhub"),
            (["devhub", "-h"], "Uso: devhub"),
        ):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = _cli_early_exit(argv)
            self.assertEqual(code, 0, argv)
            self.assertIn(needle, out.getvalue())

    def test_no_early_flags_returns_none(self) -> None:
        from main import _cli_early_exit

        self.assertIsNone(_cli_early_exit(["devhub"]))
        self.assertIsNone(_cli_early_exit(["devhub", "--minimized"]))

    def test_media_paths_from_argv_filters_flags_missing_and_dirs(self) -> None:
        from main import _media_paths_from_argv

        with tempfile.TemporaryDirectory() as tmp:
            video = Path(tmp) / "clip.mkv"
            video.write_bytes(b"\x00")
            audio = Path(tmp) / "Tema.mp3"
            audio.write_bytes(b"\x00")
            texto = Path(tmp) / "notas.txt"
            texto.write_bytes(b"\x00")
            argv = [
                "devhub",
                "--minimized",
                str(video),
                str(Path(tmp) / "fantasma.mp4"),
                tmp,
                str(texto),
                str(audio),
                "--otra-flag",
            ]
            self.assertEqual(
                _media_paths_from_argv(argv), [str(video), str(audio)]
            )
        self.assertEqual(_media_paths_from_argv(["devhub"]), [])
        self.assertEqual(_media_paths_from_argv([]), [])

    def test_packaged_desktop_declares_video_mime_types(self) -> None:
        # Sin MimeType el gestor de archivos nunca ofrece DevHub en
        # «Abrir con» para un vídeo, aunque Exec lleve %F.
        text = (PROJECT_ROOT / "packaging/linux/devhub.desktop").read_text(
            encoding="utf-8"
        )
        self.assertIn("MimeType=", text)
        for mime in (
            "video/x-matroska",
            "video/mp4",
            "video/x-msvideo",
            "video/webm",
        ):
            self.assertIn(mime, text)
        self.assertIn("%F", text)


class TaskParserTests(unittest.TestCase):
    def test_subcommands_parse(self) -> None:
        mod = _load_task()
        parser = mod.build_parser()

        args = parser.parse_args(["run", "-p", "api", "--", "echo", "hola"])
        self.assertEqual(args.action, "run")
        self.assertEqual(args.project, "api")
        self.assertEqual(args.command, ["--", "echo", "hola"])  # REMAINDER conserva --; _command_parts lo quita

        args = parser.parse_args(["start", "--command", "build", "--message", "m"])
        self.assertEqual(args.action, "start")
        self.assertEqual(args.command, "build")

        args = parser.parse_args(
            ["finish", "task-1", "--status", "success", "--exit-code", "0"]
        )
        self.assertEqual(args.action, "finish")
        self.assertEqual(args.task_id, "task-1")

        args = parser.parse_args(["clear", "--all"])
        self.assertEqual(args.action, "clear")
        self.assertTrue(args.all)

    def test_helpers(self) -> None:
        mod = _load_task()
        self.assertEqual(mod._exit_status(0), 0)
        self.assertEqual(mod._exit_status(3), 3)
        self.assertEqual(mod._exit_status(-2), 130)
        self.assertEqual(mod._exit_status(999), 1)
        self.assertEqual(mod._command_parts(["--", "echo", "x"]), ["echo", "x"])
        self.assertEqual(mod._command_parts(["echo"]), ["echo"])


class TaskRunTests(unittest.TestCase):
    def setUp(self) -> None:
        _FakeTaskManager.instances.clear()

    def test_run_success_registers_finishes_and_notifies_after_persist(
        self,
    ) -> None:
        mod = _load_task()
        order: list[str] = []

        class _OrderManager(_FakeTaskManager):
            def finish_task(self, task_id, status, **kwargs):
                order.append("finish")
                super().finish_task(task_id, status, **kwargs)

        def _notify(task, expire_ms=None):
            order.append("notify")
            return True

        with tempfile.TemporaryDirectory() as tmp:
            parser = mod.build_parser()
            args = parser.parse_args(
                [
                    "run", "-p", "api", "--cwd", tmp, "--",
                    sys.executable, "-c", "print('ok')",
                ]
            )
            with mock.patch.object(mod, "TaskManager", _OrderManager), mock.patch.object(
                mod, "notify_task_finished", side_effect=_notify
            ):
                code = mod._run(args)
        self.assertEqual(code, 0)
        manager = _FakeTaskManager.instances[-1]
        self.assertEqual(manager.added[0]["project"], "api")
        self.assertEqual(manager.finished[0]["status"], "success")
        self.assertEqual(manager.finished[0]["exit_code"], 0)
        # Persistir antes de notificar (contrato del script).
        self.assertEqual(order, ["finish", "notify"])
        self.assertEqual(manager.notified, [["task-1"]])

    def test_run_missing_command_returns_2(self) -> None:
        mod = _load_task()
        parser = mod.build_parser()
        args = parser.parse_args(["run", "--cwd", "."])
        args.command = []
        with mock.patch.object(mod, "TaskManager", _FakeTaskManager):
            self.assertEqual(mod._run(args), 2)

    def test_start_finish_clear_delegates(self) -> None:
        mod = _load_task()
        with tempfile.TemporaryDirectory() as tmp:
            parser = mod.build_parser()
            with mock.patch.object(mod, "TaskManager", _FakeTaskManager), \
                    mock.patch.object(mod, "notify_task_finished", return_value=True), \
                    contextlib.redirect_stdout(io.StringIO()):
                start = parser.parse_args(
                    ["start", "-p", "api", "--cwd", tmp, "--command", "build"]
                )
                self.assertEqual(mod._start(start), 0)
                finish = parser.parse_args(
                    ["finish", "task-1", "--status", "error", "--exit-code", "7"]
                )
                self.assertEqual(mod._finish(finish), 0)
                clear = parser.parse_args(["clear"])
                self.assertEqual(mod._clear(clear), 0)
        # start/finish/clear crean cada uno su manager: se aplana.
        added = [t for inst in _FakeTaskManager.instances for t in inst.added]
        finished = [f for inst in _FakeTaskManager.instances for f in inst.finished]
        cleared = [c for inst in _FakeTaskManager.instances for c in inst.cleared]
        self.assertEqual(added[0]["command"], "build")
        self.assertEqual(finished[0]["exit_code"], 7)
        self.assertEqual(cleared, [False])

    def test_history_limit_comes_from_config(self) -> None:
        mod = _load_task()
        with tempfile.TemporaryDirectory() as tmp:
            parser = mod.build_parser()
            start = parser.parse_args(
                ["start", "-p", "api", "--cwd", tmp, "--command", "build"]
            )
            with mock.patch("core.config.load_config",
                            return_value={"task_history_limit": 77}), \
                    mock.patch.object(mod, "TaskManager", _FakeTaskManager), \
                    contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(mod._start(start), 0)
        self.assertEqual(_FakeTaskManager.instances[-1].history_limit, 77)
        # Config corrupta/ilegible: fallback 500, el CLI no se rompe.
        with mock.patch("core.config.load_config",
                        side_effect=RuntimeError("boom")):
            self.assertEqual(mod._task_history_limit(), 500)


class NotifyCliTests(unittest.TestCase):
    def setUp(self) -> None:
        _FakeTaskManager.instances.clear()

    def test_parser_and_message_split(self) -> None:
        mod = _load_notify()
        parser = mod.build_parser()
        args = parser.parse_args(["api", "build", "terminado"])
        self.assertEqual(args.items, ["api", "build", "terminado"])
        args = parser.parse_args(["-p", "api", "hola"])
        self.assertEqual(args.project, "api")

    def test_main_registers_before_notify(self) -> None:
        mod = _load_notify()
        order: list[str] = []

        class _OrderManager(_FakeTaskManager):
            def add_task(self, project, **kwargs):
                order.append("add")
                return super().add_task(project, **kwargs)

        def _notify(task, expire_ms=None):
            order.append("notify")
            return True

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(mod, "TaskManager", _OrderManager), \
                    mock.patch.object(mod, "notify_task_finished", side_effect=_notify), \
                    contextlib.redirect_stdout(io.StringIO()):
                code = mod.main(
                    ["-p", "api", "--cwd", tmp, "Build", "terminado"]
                )
        self.assertEqual(code, 0)
        self.assertEqual(order, ["add", "notify"])
        added = [t for inst in _FakeTaskManager.instances for t in inst.added]
        self.assertEqual(added[0]["project"], "api")
        self.assertIn("Build terminado", added[0]["message"])

    def test_main_no_notify_skips_native(self) -> None:
        mod = _load_notify()
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(mod, "TaskManager", _FakeTaskManager), \
                    mock.patch.object(mod, "notify_task_finished") as notify, \
                    contextlib.redirect_stdout(io.StringIO()):
                code = mod.main(
                    ["-p", "api", "--cwd", tmp, "--no-notify", "aviso"]
                )
        self.assertEqual(code, 0)
        notify.assert_not_called()
        self.assertTrue(_FakeTaskManager.instances[-1].added[0]["notified"])

    def test_history_limit_comes_from_config(self) -> None:
        mod = _load_notify()
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch("core.config.load_config",
                            return_value={"task_history_limit": 99}), \
                    mock.patch.object(mod, "TaskManager", _FakeTaskManager), \
                    mock.patch.object(mod, "notify_task_finished",
                                      return_value=True), \
                    contextlib.redirect_stdout(io.StringIO()):
                code = mod.main(["-p", "api", "--cwd", tmp, "aviso"])
        self.assertEqual(code, 0)
        limites = [inst.history_limit for inst in _FakeTaskManager.instances]
        self.assertEqual(limites, [99, 99])


if __name__ == "__main__":
    unittest.main()
