"""Tests de UI del panel de procesos y del Administrador de procesos."""

from __future__ import annotations

import os
import sys
import time
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def _proc(
    pid: int,
    name: str = "demo",
    *,
    cpu: float = 0.0,
    mem: float = 0.1,
    mem_pct: float | None = None,
    user: str = "user",
    status: str = "running",
    threads: int = 1,
    gpu: float = 0.0,
    create_time: float = 100.0,
    ppid: int = 1,
) -> dict[str, Any]:
    return {
        "pid": pid,
        "ppid": ppid,
        "name": name,
        "username": user,
        "status": status,
        "cpu_percent": cpu,
        "memory_gb": mem,
        "memory_percent": (mem * 100.0 / 16.0) if mem_pct is None else mem_pct,
        "num_threads": threads,
        "create_time": create_time,
        "gpu_memory_gb": gpu,
    }


def _metrics(processes: list[dict[str, Any]], **extra: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "timestamp": time.time(),
        "cpu_percent": 25.0,
        "cpu_temp": 55.0,
        "cpu_cores": 8,
        "ram_percent": 50.0,
        "ram_used_gb": 8.0,
        "ram_total_gb": 16.0,
        "ram_available_gb": 8.0,
        "processes": processes,
    }
    payload.update(extra)
    return payload


class ProcessModelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def _proxy_with(self, processes):
        from ui.process_model import ProcessFilterProxy, ProcessTableModel

        model = ProcessTableModel()
        proxy = ProcessFilterProxy()
        proxy.setSourceModel(model)
        model.set_processes(processes)
        return model, proxy

    def test_display_values_and_tooltip(self) -> None:
        from PySide6.QtCore import Qt

        from ui.process_model import (
            COL_CPU,
            COL_GPU,
            COL_MEMORY,
            COL_MEMORY_PCT,
            COL_NAME,
            COL_PID,
            COL_STATUS,
            COL_THREADS,
            ProcessTableModel,
        )

        model = ProcessTableModel()
        model.set_processes(
            [
                _proc(
                    4242,
                    "gcc",
                    cpu=12.4,
                    mem=0.5,
                    mem_pct=3.1,
                    user="ana",
                    status="sleeping",
                    threads=6,
                )
            ]
        )
        self.assertEqual(model.rowCount(), 1)
        self.assertEqual(model.columnCount(), 9)

        def display(column: int) -> Any:
            return model.data(model.index(0, column), Qt.ItemDataRole.DisplayRole)

        self.assertEqual(display(COL_NAME), "gcc")
        self.assertEqual(display(COL_PID), "4242")
        self.assertEqual(display(COL_CPU), "12.4 %")
        self.assertEqual(display(COL_MEMORY), "512 MB")
        self.assertEqual(display(COL_MEMORY_PCT), "3.1 %")
        self.assertEqual(display(COL_STATUS), "Durmiendo")
        self.assertEqual(display(COL_THREADS), "6")
        self.assertEqual(display(COL_GPU), "—")
        tooltip = model.data(model.index(0, COL_NAME), Qt.ItemDataRole.ToolTipRole)
        self.assertIn("gcc (PID 4242", tooltip)
        self.assertEqual(
            model.headerData(COL_NAME, Qt.Orientation.Horizontal, Qt.ItemDataRole.DisplayRole),
            "Proceso",
        )
        flags = model.flags(model.index(0, COL_NAME))
        self.assertTrue(flags & Qt.ItemFlag.ItemIsSelectable)
        gpu_model = ProcessTableModel()
        gpu_model.set_processes([_proc(9, "game", gpu=1.5, mem=2.0)])
        self.assertEqual(
            gpu_model.data(gpu_model.index(0, COL_GPU), Qt.ItemDataRole.DisplayRole),
            "1.50 GB",
        )
        self.assertEqual(
            gpu_model.data(gpu_model.index(0, COL_MEMORY), Qt.ItemDataRole.DisplayRole),
            "2.00 GB",
        )

    def test_diff_updates_in_place_without_reset(self) -> None:
        from PySide6.QtCore import Qt

        from ui.process_model import COL_CPU, ProcessTableModel

        model = ProcessTableModel()
        resets: list[int] = []
        model.modelReset.connect(lambda: resets.append(1))
        model.set_processes(
            [
                _proc(1, "a", cpu=1.0, mem=0.5),
                _proc(2, "b", cpu=2.0, mem=0.2),
            ]
        )
        self.assertEqual(len(resets), 1)
        resets.clear()
        model.set_processes(
            [
                _proc(2, "b", cpu=5.0, mem=0.2),
                _proc(3, "c", cpu=0.5, mem=0.1),
            ]
        )
        self.assertEqual(resets, [])
        self.assertEqual(sorted(model.pids()), [2, 3])
        cpu_values = [
            model.data(model.index(row, COL_CPU), Qt.ItemDataRole.DisplayRole)
            for row in range(model.rowCount())
        ]
        self.assertIn("5.0 %", cpu_values)
        self.assertIsNone(model.process_at(9))
        self.assertIsNone(model.process_at(-1))
        # Entrada vacía limpia la tabla sin reset.
        model.set_processes([])
        self.assertEqual(model.rowCount(), 0)

    def test_sort_is_numeric(self) -> None:
        from PySide6.QtCore import Qt

        from ui.process_model import COL_CPU, COL_MEMORY

        model, proxy = self._proxy_with(
            [
                _proc(1, "a", cpu=9.5, mem=2.0),
                _proc(2, "b", cpu=10.2, mem=1.0),
            ]
        )

        def top_pid() -> int:
            source = proxy.mapToSource(proxy.index(0, 0))
            item = model.process_at(source.row())
            assert item is not None
            return int(item["pid"])

        proxy.sort(COL_CPU, Qt.SortOrder.DescendingOrder)
        self.assertEqual(top_pid(), 2)
        proxy.sort(COL_CPU, Qt.SortOrder.AscendingOrder)
        self.assertEqual(top_pid(), 1)
        proxy.sort(COL_MEMORY, Qt.SortOrder.DescendingOrder)
        self.assertEqual(top_pid(), 1)

    def test_filter_matches_name_pid_user_and_status(self) -> None:
        _model, proxy = self._proxy_with(
            [
                _proc(111, "firefox", user="ana", status="sleeping"),
                _proc(222, "gcc", user="root", status="running"),
                _proc(333, "code", user="ana", status="running"),
            ]
        )
        self.assertEqual(proxy.rowCount(), 3)
        proxy.set_search_text("fire")
        self.assertEqual(proxy.rowCount(), 1)
        proxy.set_search_text("222")
        self.assertEqual(proxy.rowCount(), 1)
        proxy.set_search_text("root")
        self.assertEqual(proxy.rowCount(), 1)
        proxy.set_search_text("durmiendo")
        self.assertEqual(proxy.rowCount(), 1)
        proxy.set_search_text("")
        self.assertEqual(proxy.rowCount(), 3)

    def test_selected_processes_returns_source_rows(self) -> None:
        from PySide6.QtWidgets import QAbstractItemView, QTableView

        from ui.process_model import selected_processes

        _model, proxy = self._proxy_with(
            [
                _proc(11, "uno"),
                _proc(22, "dos"),
                _proc(33, "tres"),
            ]
        )
        view = QTableView()
        view.setModel(proxy)
        view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        view.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        view.selectAll()
        picked = selected_processes(view)
        self.assertEqual(sorted(int(item["pid"]) for item in picked), [11, 22, 33])
        view.selectRow(0)
        picked_one = selected_processes(view)
        self.assertEqual(len(picked_one), 1)
        self.assertIn(int(picked_one[0]["pid"]), {11, 22, 33})


class DashboardProcessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def _tab(self):
        from ui.dashboard_tab import DashboardTab

        tab = DashboardTab()
        self.addCleanup(tab.deleteLater)
        return tab

    def _find_proxy_row(self, tab, pid: int) -> int:
        proxy = tab.process_proxy
        for row in range(proxy.rowCount()):
            source = proxy.mapToSource(proxy.index(row, 0))
            item = tab.process_model.process_at(source.row())
            if item is not None and int(item["pid"]) == pid:
                return row
        self.fail(f"PID {pid} no encontrado en la tabla")

    def test_dashboard_process_table_selection_and_protection(self) -> None:
        from PySide6.QtCore import Qt

        tab = self._tab()
        processes = [
            _proc(100, "gcc", cpu=20.0, mem=1.0),
            _proc(200, "firefox", cpu=5.0, mem=0.5),
            _proc(os.getpid(), "devhub", cpu=0.0, mem=0.1),
        ]
        tab.apply_metrics(_metrics(processes))
        self.assertEqual(tab.process_model.rowCount(), 3)
        self.assertEqual(tab.process_proxy.rowCount(), 3)
        self.assertFalse(tab.btn_terminate.isEnabled())
        # Orden por CPU descendente por defecto: gcc arriba.
        top_source = tab.process_proxy.mapToSource(tab.process_proxy.index(0, 0))
        top_item = tab.process_model.process_at(top_source.row())
        assert top_item is not None
        self.assertEqual(int(top_item["pid"]), 100)
        from ui.process_model import COL_CPU

        self.assertEqual(
            tab.process_model.data(
                tab.process_model.index(top_source.row(), COL_CPU),
                Qt.ItemDataRole.DisplayRole,
            ),
            "20.0 %",
        )
        tab.process_table.selectRow(0)
        self.assertTrue(tab.btn_terminate.isEnabled())

        self_row = self._find_proxy_row(tab, os.getpid())
        tab.process_table.clearSelection()
        tab.process_table.selectRow(self_row)
        self.assertFalse(tab.btn_terminate.isEnabled())
        self.assertIn("DevHub", tab.btn_terminate.toolTip())

        tab.process_filter.setText("fire")
        self.assertEqual(tab.process_proxy.rowCount(), 1)
        tab.process_filter.setText("")
        self.assertEqual(tab.process_proxy.rowCount(), 3)

    def test_open_process_manager_syncs_metrics(self) -> None:
        from ui.process_manager_dialog import ProcessManagerDialog

        tab = self._tab()
        processes = [
            _proc(100, "gcc", cpu=20.0, mem=1.0),
            _proc(200, "firefox", cpu=5.0, mem=0.5),
            _proc(300, "code", cpu=1.0, mem=2.0),
        ]
        tab.apply_metrics(_metrics(processes))
        tab._open_process_manager()
        dialog = tab._process_dialog
        self.assertIsInstance(dialog, ProcessManagerDialog)
        assert dialog is not None
        self.addCleanup(dialog.close)
        self.assertEqual(dialog._model.rowCount(), 3)
        self.assertIn("3 procesos", dialog.summary_label.text())
        self.assertIn("CPU total 26.0 %", dialog.summary_label.text())
        self.assertIn("RAM 8.0 / 16.0 GB", dialog.summary_label.text())

        dialog.search_edit.setText("fire")
        self.assertEqual(dialog._proxy.rowCount(), 1)
        dialog.search_edit.setText("")

        tab.apply_metrics(_metrics([_proc(100, "gcc", cpu=30.0, mem=1.0)]))
        self.assertEqual(dialog._model.rowCount(), 1)
        self.assertIn("30.0 %", dialog.summary_label.text())
        dialog.close()


def _make_fake_worker_class():
    from PySide6.QtCore import QObject, Signal

    class FakeWorker(QObject):
        action_finished = Signal(dict)
        finished = Signal()

        def __init__(self, targets, force=False, parent=None) -> None:
            super().__init__()
            self.targets = [dict(t) for t in targets]
            self.force = bool(force)
            self.started = False
            FakeWorker.instances.append(self)

        def start(self) -> None:
            self.started = True

    FakeWorker.instances = []  # type: ignore[attr-defined]
    return FakeWorker


class ProcessActionControllerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def _controller(self, refresh=None):
        from PySide6.QtWidgets import QWidget

        from ui.process_worker import ProcessActionController

        widget = QWidget()
        self.addCleanup(widget.deleteLater)
        ctrl = ProcessActionController(widget, refresh)
        self.addCleanup(ctrl.shutdown)
        return ctrl

    def test_request_confirms_and_starts_worker(self) -> None:
        from PySide6.QtWidgets import QMessageBox

        ctrl = self._controller(refresh=None)
        fake_cls = _make_fake_worker_class()
        with (
            mock.patch("ui.process_worker.ProcessActionWorker", fake_cls),
            mock.patch(
                "ui.process_worker.QMessageBox.question",
                return_value=QMessageBox.StandardButton.Yes,
            ) as question,
        ):
            started = ctrl.request([_proc(4242, "gcc", create_time=100.0)])
        self.assertTrue(started)
        question.assert_called_once()
        self.assertEqual(len(fake_cls.instances), 1)
        worker = fake_cls.instances[0]
        self.assertEqual(worker.targets[0]["pid"], 4242)
        self.assertEqual(worker.targets[0]["create_time"], 100.0)
        self.assertTrue(worker.started)
        self.assertTrue(ctrl.busy)

        finished: list[int] = []
        ctrl.finished.connect(lambda: finished.append(1))
        with mock.patch("ui.process_worker.QMessageBox.warning") as warn:
            ctrl._on_action_finished(
                {
                    "force": False,
                    "results": [
                        {
                            "pid": 4242,
                            "name": "gcc",
                            "ok": True,
                            "message": "Proceso terminado.",
                            "still_running": False,
                        }
                    ],
                }
            )
        warn.assert_not_called()
        self.assertFalse(ctrl.busy)
        self.assertEqual(finished, [1])

    def test_declined_confirmation_does_not_start(self) -> None:
        from PySide6.QtWidgets import QMessageBox

        ctrl = self._controller()
        fake_cls = _make_fake_worker_class()
        with (
            mock.patch("ui.process_worker.ProcessActionWorker", fake_cls),
            mock.patch(
                "ui.process_worker.QMessageBox.question",
                return_value=QMessageBox.StandardButton.No,
            ),
        ):
            started = ctrl.request([_proc(4242, "gcc")])
        self.assertFalse(started)
        self.assertEqual(fake_cls.instances, [])
        self.assertFalse(ctrl.busy)

    def test_protected_target_is_rejected_with_warning(self) -> None:
        ctrl = self._controller()
        with (
            mock.patch("ui.process_worker.QMessageBox.question") as question,
            mock.patch("ui.process_worker.QMessageBox.warning") as warn,
        ):
            started = ctrl.request([_proc(os.getpid(), "devhub")])
        self.assertFalse(started)
        warn.assert_called_once()
        self.assertIn("DevHub", warn.call_args.args[2])
        question.assert_not_called()
        self.assertFalse(ctrl.busy)

    def test_timeout_offers_force_and_retries(self) -> None:
        from PySide6.QtWidgets import QMessageBox

        refresh_calls: list[int] = []
        ctrl = self._controller(refresh=lambda: refresh_calls.append(1))
        fake_cls = _make_fake_worker_class()
        yes = QMessageBox.StandardButton.Yes
        with (
            mock.patch("ui.process_worker.ProcessActionWorker", fake_cls),
            mock.patch(
                "ui.process_worker.QMessageBox.question",
                side_effect=[yes, yes],
            ) as question,
            mock.patch("ui.process_worker.QMessageBox.warning") as warn,
        ):
            ctrl.request([_proc(4242, "gcc", create_time=50.0)])
            self.assertEqual(len(fake_cls.instances), 1)
            ctrl._on_action_finished(
                {
                    "force": False,
                    "results": [
                        {
                            "pid": 4242,
                            "name": "gcc",
                            "create_time": 50.0,
                            "ok": False,
                            "message": "El proceso no respondió al cierre ordenado.",
                            "still_running": True,
                        }
                    ],
                }
            )
            self.assertEqual(question.call_count, 2)
            self.assertEqual(len(fake_cls.instances), 2)
            forced = fake_cls.instances[1]
            self.assertTrue(forced.force)
            self.assertEqual(forced.targets[0]["pid"], 4242)
            self.assertTrue(ctrl.busy)
            ctrl._on_action_finished(
                {
                    "force": True,
                    "results": [
                        {
                            "pid": 4242,
                            "name": "gcc",
                            "create_time": 50.0,
                            "ok": True,
                            "message": "Proceso cerrado a la fuerza.",
                            "still_running": False,
                        }
                    ],
                }
            )
        warn.assert_not_called()
        self.assertFalse(ctrl.busy)
        self.assertTrue(refresh_calls)

    def test_failure_shows_warning(self) -> None:
        from PySide6.QtWidgets import QMessageBox

        ctrl = self._controller()
        fake_cls = _make_fake_worker_class()
        with (
            mock.patch("ui.process_worker.ProcessActionWorker", fake_cls),
            mock.patch(
                "ui.process_worker.QMessageBox.question",
                return_value=QMessageBox.StandardButton.Yes,
            ),
            mock.patch("ui.process_worker.QMessageBox.warning") as warn,
        ):
            ctrl.request([_proc(4242, "gcc")])
            ctrl._on_action_finished(
                {
                    "force": False,
                    "results": [
                        {
                            "pid": 4242,
                            "name": "gcc",
                            "ok": False,
                            "message": "Sin permisos para terminar este proceso.",
                            "still_running": False,
                        }
                    ],
                }
            )
        warn.assert_called_once()
        self.assertIn("Sin permisos", warn.call_args.args[2])
        self.assertFalse(ctrl.busy)


class ProcessWorkerTests(unittest.TestCase):
    def test_worker_emits_payload_and_passes_identity(self) -> None:
        from core.process_actions import ProcessActionResult
        from ui.process_worker import ProcessActionWorker

        payloads: list[dict[str, Any]] = []
        with mock.patch(
            "ui.process_worker.terminate_process",
            return_value=ProcessActionResult(False, "Sin permisos para terminar este proceso."),
        ) as term:
            worker = ProcessActionWorker([_proc(77, "demo", create_time=12.5)], force=True)
            worker.action_finished.connect(payloads.append)
            worker.run()
        self.assertEqual(len(payloads), 1)
        payload = payloads[0]
        self.assertTrue(payload["force"])
        self.assertFalse(payload["ok"])
        result = payload["results"][0]
        self.assertEqual(result["pid"], 77)
        self.assertEqual(result["name"], "demo")
        self.assertFalse(result["ok"])
        self.assertTrue(result["message"].startswith("Sin permisos"))
        self.assertFalse(result["still_running"])
        term.assert_called_once()
        self.assertEqual(term.call_args.args[0], 77)
        kwargs = term.call_args.kwargs
        self.assertEqual(kwargs["expected_name"], "demo")
        self.assertEqual(kwargs["expected_create_time"], 12.5)
        self.assertTrue(kwargs["force"])


if __name__ == "__main__":
    unittest.main()
