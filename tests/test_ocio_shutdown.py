"""Cierre seguro de Ocio: copias cancelables, workers y cleanup.

Datos sintéticos / temporales. Nunca toca configuración, bóveda ni
biblioteca real.
"""

from __future__ import annotations

import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _app():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def _pump(rounds: int = 10) -> None:
    app = _app()
    for _ in range(rounds):
        app.processEvents()


def _make_cancellable_thread_class():
    from PySide6.QtCore import QThread, Signal

    class _CancellableThread(QThread):
        progress = Signal(int, int)
        scan_completed = Signal(object)

        def __init__(self, parent=None):
            super().__init__(parent)
            self.cancelled = threading.Event()

        def cancel(self) -> None:
            self.cancelled.set()
            self.requestInterruption()

        def run(self) -> None:  # noqa: N802 - Qt API
            while not self.cancelled.is_set() and not self.isInterruptionRequested():
                self.msleep(5)

    return _CancellableThread


def _make_stubborn_thread_class():
    from PySide6.QtCore import QThread

    class _StubbornThread(QThread):
        def __init__(self, parent=None):
            super().__init__(parent)
            self.release = threading.Event()

        def run(self) -> None:  # noqa: N802 - Qt API
            while not self.release.is_set():
                self.msleep(5)

    return _StubbornThread


class _FakeRegistry:
    """Registro de apagado mínimo: anota ``track()`` y acepta/rechaza."""

    def __init__(self, accept: bool = True) -> None:
        self.accept = accept
        self.tracked: list = []

    def track(self, thread) -> bool:  # type: ignore[no-untyped-def]
        self.tracked.append(thread)
        return self.accept


class CopyServiceTests(unittest.TestCase):
    def test_cancelled_copy_leaves_no_destination_or_temp(self) -> None:
        from core.downloads_service import CopyCancelled, copy_to_library

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "pelicula.mkv"
            src.write_bytes(b"x" * (3 * 1024 * 1024))
            dest_dir = root / "destino"
            dest_dir.mkdir()
            state = {"cancel": False}

            def on_progress(_done: int, _total: int) -> None:
                state["cancel"] = True

            with self.assertRaises(CopyCancelled):
                copy_to_library(
                    src,
                    dest_dir,
                    is_cancelled=lambda: state["cancel"],
                    on_progress=on_progress,
                )
            self.assertEqual(list(dest_dir.iterdir()), [])
            self.assertEqual(src.stat().st_size, 3 * 1024 * 1024)

    def test_successful_copy_is_atomic_and_collision_safe(self) -> None:
        from core.downloads_service import copy_to_library

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "peli.mp4"
            src.write_bytes(b"contenido")
            dest_dir = root / "destino"
            first = copy_to_library(src, dest_dir)
            second = copy_to_library(src, dest_dir)
            self.assertEqual(first.name, "peli.mp4")
            self.assertEqual(second.name, "peli (1).mp4")
            self.assertEqual(first.read_bytes(), b"contenido")
            self.assertEqual(second.read_bytes(), b"contenido")
            if os.name != "nt":  # el modo 0o644 es semántica POSIX
                self.assertEqual(first.stat().st_mode & 0o777, 0o644)
            self.assertEqual(
                [p.name for p in dest_dir.iterdir() if p.name.endswith(".part")],
                [],
            )

    def test_series_cancel_keeps_only_completed_episodes(self) -> None:
        from core.downloads_service import copy_series_to_library

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            downloads = root / "descargas"
            downloads.mkdir()
            ep1 = downloads / "Serie S01E01.mp4"
            ep2 = downloads / "Serie S01E02.mp4"
            ep1.write_bytes(b"uno")
            ep2.write_bytes(b"dos")
            series_root = root / "series"
            episodes = [
                {"path": str(ep1), "season": 1},
                {"path": str(ep2), "season": 1},
            ]

            def cancel_after_first() -> bool:
                return bool(list(series_root.glob("Serie/T1/*.mp4")))

            payload = copy_series_to_library(
                "Serie",
                episodes,
                series_root,
                is_cancelled=cancel_after_first,
            )
            self.assertTrue(payload["cancelled"])
            self.assertEqual(len(payload["copied"]), 1)
            copied_files = list(series_root.glob("Serie/T1/*"))
            self.assertEqual([p.name for p in copied_files], ["Serie S01E01.mp4"])
            self.assertEqual(
                list(root.rglob("*.part")),
                [],
            )


class OcioShutdownTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = _app()

    def _make_tab(self, tmp: str, registry=None):
        from core.media_manager import MediaManager
        from ui.ocio_tab import OcioTab

        # Aislar de QSettings del equipo: si la última sección real fue
        # "stats", el constructor lanza un StatsLoader y el registro
        # nace con 1 worker (además, conftest ya lo aísla bajo pytest;
        # esto cubre `python -m unittest discover`, que ignora conftest).
        # Se guarda el valor previo y se restaura al salir: sin
        # conftest, escribir sin restaurar pisaba las preferencias del
        # desarrollador (3 fallos locales documentados en conftest).
        settings = None
        previous = None
        try:
            from PySide6.QtCore import QSettings

            settings = QSettings("DevHub", "DevHub")
            previous = settings.value("ocio/last_section")
            settings.setValue("ocio/last_section", "home")
        except Exception:
            settings = None

        def _manager():
            return MediaManager(str(Path(tmp) / "history.json"))

        try:
            with mock.patch("ui.ocio_tab.MediaManager", side_effect=_manager):
                return OcioTab(
                    config={"media": {"scan_on_startup": False}},
                    worker_registry=registry,
                )
        finally:
            if settings is not None:
                try:
                    if previous is None:
                        settings.remove("ocio/last_section")
                    else:
                        settings.setValue("ocio/last_section", previous)
                except Exception:
                    pass

    def _close_tab(self, tab) -> None:
        try:
            tab.cleanup()
        finally:
            try:
                tab.deleteLater()
            except RuntimeError:
                pass
            _pump(20)

    def test_cleanup_cancels_all_worker_types(self) -> None:
        _Worker = _make_cancellable_thread_class()

        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            workers = []
            attrs = (
                "_scan_thread",
                "_music_thread",
                "_copy_thread",
                "_copy_series_thread",
                "_move_thread",
                "_stats_loader",
                "_poster_thread",
                "_redownload_thread",
                "_novedades_thread",
                "_drop_expand_worker",
            )
            try:
                tab._move_src_path = "/tmp/viejo.mkv"
                tab._move_prev_record = {"progress_ms": 1}
                tab._move_item_snapshot = {"path": "/tmp/viejo.mkv"}
                for attr in attrs:
                    worker = _Worker(parent=tab)
                    setattr(tab, attr, worker)
                    worker.start()
                    workers.append(worker)
                retired = _Worker(parent=tab)
                retired.start()
                tab._retired_scan_threads = [retired]
                workers.append(retired)
                for worker in workers:
                    self.assertTrue(worker.wait(1000) is False)
                tab.cleanup()
                for worker in workers:
                    self.assertFalse(worker.isRunning())
                    self.assertTrue(worker.cancelled.is_set())
                for attr in attrs:
                    self.assertIsNone(getattr(tab, attr))
                self.assertIsNone(tab._move_src_path)
                self.assertIsNone(tab._move_prev_record)
                self.assertIsNone(tab._move_item_snapshot)
                self.assertEqual(getattr(tab, "_retired_scan_threads", []), [])
            finally:
                for worker in workers:
                    worker.cancel()
                    worker.wait(1000)
                self._close_tab(tab)

    def test_drop_expand_worker_registered_with_registry(self) -> None:
        # El worker de expansión de drops se registra en el registro
        # global de apagado: cerrar la app con una carpeta enorme en
        # marcha no debe destruir un QThread corriendo.
        with tempfile.TemporaryDirectory() as tmp:
            registry = _FakeRegistry(accept=True)
            tab = self._make_tab(tmp, registry=registry)
            try:
                clip = Path(tmp) / "tema.mp3"
                clip.write_bytes(b"fake")
                tab.enqueue_media_paths([str(clip)])
                self.assertEqual(len(registry.tracked), 1)
                self.assertIsNotNone(tab._drop_expand_worker)
                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline and not tab._music_queue:
                    _pump(2)
                    time.sleep(0.01)
                for _ in range(100):
                    worker = tab._drop_expand_worker
                    if worker is None or not worker.isRunning():
                        break
                    _pump(2)
                self.assertEqual([t["path"] for t in tab._music_queue], [str(clip)])
            finally:
                self._close_tab(tab)

    def test_drop_expand_worker_rejected_when_draining(self) -> None:
        # Si el registro está drenando (apagado), el drop no arranca.
        with tempfile.TemporaryDirectory() as tmp:
            registry = _FakeRegistry(accept=False)
            tab = self._make_tab(tmp, registry=registry)
            try:
                clip = Path(tmp) / "tema.mp3"
                clip.write_bytes(b"fake")
                tab.enqueue_media_paths([str(clip)])
                self.assertIsNone(tab._drop_expand_worker)
                self.assertEqual(tab._music_queue, [])
            finally:
                self._close_tab(tab)

    def test_stubborn_worker_is_detached_and_released_on_finish(self) -> None:
        import ui.ocio_tab as mod

        _Worker = _make_stubborn_thread_class()

        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            worker = _Worker(parent=tab)
            tab._music_thread = worker
            worker.start()
            try:
                with mock.patch.object(mod, "_CLEANUP_WAIT_S", 0.05):
                    started = time.monotonic()
                    tab.cleanup()
                    elapsed = time.monotonic() - started
                self.assertLess(elapsed, 1.0)
                self.assertTrue(worker.isRunning())
                self.assertIn(worker, mod._DETACHED_WORKERS)
                self.assertIsNone(tab._music_thread)
            finally:
                worker.release.set()
                self.assertTrue(worker.wait(2000))
                for _ in range(50):
                    _pump(1)
                    if worker not in mod._DETACHED_WORKERS:
                        break
                self.assertNotIn(worker, mod._DETACHED_WORKERS)
                self._close_tab(tab)

    def test_callbacks_are_silent_when_closing_or_draining(self) -> None:
        from PySide6.QtWidgets import QMessageBox

        from ui.tmdb_worker_registry import TmdbWorkerRegistry
        from ui.ocio_tab import OcioTab

        with tempfile.TemporaryDirectory() as tmp:
            registry = TmdbWorkerRegistry()
            tab = self._make_tab(tmp, registry=registry)
            try:
                with (
                    mock.patch.object(QMessageBox, "information") as info,
                    mock.patch.object(QMessageBox, "warning") as warn,
                    mock.patch.object(OcioTab, "_start_scan") as start_scan,
                ):
                    tab._closing = True
                    tab._on_send_download_done(str(Path(tmp) / "x.mp4"), "películas")
                    tab._on_send_download_failed("error")
                    tab._on_send_show_failed("error")
                    tab._on_send_show_done(
                        {"copied": [], "errors": [], "cancelled": True, "show_title": "S"}
                    )
                    info.assert_not_called()
                    warn.assert_not_called()
                    start_scan.assert_not_called()

                    tab._closing = False
                    self.assertTrue(registry.begin_drain())
                    self.assertTrue(tab._is_closing())
                    tab._on_send_show_done(
                        {"copied": [], "errors": [], "cancelled": True, "show_title": "S"}
                    )
                    info.assert_not_called()
            finally:
                self._close_tab(tab)

    def test_tracked_music_worker_drains_with_registry(self) -> None:

        from ui.tmdb_worker_registry import TmdbWorkerRegistry

        _Worker = _make_cancellable_thread_class()

        with tempfile.TemporaryDirectory() as tmp:
            registry = TmdbWorkerRegistry()
            tab = self._make_tab(tmp, registry=registry)
            fake_thread = _Worker()
            try:
                with mock.patch("core.music_manager.MusicScanThread", return_value=fake_thread):
                    self.assertTrue(tab._start_music_scan(tmp))
                self.assertEqual(registry.active_count, 1)
                self.assertFalse(registry.begin_drain())
                self.assertTrue(fake_thread.cancelled.is_set())
                self.assertTrue(fake_thread.wait(2000))
                for _ in range(50):
                    _pump(1)
                    if registry.is_empty:
                        break
                self.assertTrue(registry.is_empty)
                # En drenaje no se arranca otro worker.
                with mock.patch("core.music_manager.MusicScanThread") as cls:
                    self.assertFalse(tab._start_music_scan(tmp))
                    cls.assert_not_called()
            finally:
                if fake_thread.isRunning():
                    fake_thread.cancel()
                    fake_thread.wait(2000)
                self._close_tab(tab)

    def test_copy_worker_is_tracked_and_cancelled_by_drain(self) -> None:
        from PySide6.QtWidgets import QMessageBox

        from core.downloads_service import CopyCancelled
        from ui.tmdb_worker_registry import TmdbWorkerRegistry

        started = threading.Event()

        def slow_copy(_src, _dest, *, is_cancelled=None, on_progress=None):
            started.set()
            while not (callable(is_cancelled) and is_cancelled()):
                time.sleep(0.005)
            raise CopyCancelled("Copia cancelada.")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "descarga.mp4"
            src.write_bytes(b"video")
            movies = root / "pelis"
            movies.mkdir()
            registry = TmdbWorkerRegistry()
            tab = self._make_tab(tmp, registry=registry)
            tab.config = {
                "media": {
                    "movies_folder": str(movies),
                    "series_folder": "",
                    "scan_on_startup": False,
                }
            }
            try:
                with (
                    mock.patch(
                        "core.downloads_service.copy_to_library",
                        side_effect=slow_copy,
                    ),
                    mock.patch.object(QMessageBox, "information") as info,
                    mock.patch.object(QMessageBox, "warning") as warn,
                ):
                    tab._on_send_download({"path": str(src)}, "movies")
                    self.assertTrue(started.wait(2000))
                    self.assertEqual(registry.active_count, 1)
                    self.assertFalse(registry.begin_drain())
                    # Esperar con deadline real (no solo rondas de
                    # processEvents): el worker sondea la cancelación
                    # cada ~5 ms y, sin eventos diferidos que alarguen
                    # cada pump, 100 rondas pueden pasar en <1 ms.
                    deadline = time.monotonic() + 2.0
                    while time.monotonic() < deadline:
                        _pump(1)
                        if registry.is_empty:
                            break
                        time.sleep(0.005)
                    self.assertTrue(registry.is_empty)
                    info.assert_not_called()
                    warn.assert_not_called()
            finally:
                worker = getattr(tab, "_copy_thread", None)
                if worker is not None and worker.isRunning():
                    worker.cancel()
                    worker.wait(2000)
                self._close_tab(tab)


if __name__ == "__main__":
    unittest.main()
