"""Tests Fase 1 (F2): errores visibles del escaneo multimedia.

Solo datos sintéticos en directorios temporales. Nunca toca la bóveda,
la configuración ni los datos reales.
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


def _simulate_unreadable_walk(bad_dir: Path):
    """`os.walk` (vía core.media_manager) invoca onerror al llegar a
    `bad_dir` y no lista su contenido, en cualquier SO.

    Sustituye al chmod 0o000 clásico, que en Windows no bloquea al
    propietario y no reproduce el EACCES.
    """
    real_walk = os.walk
    bad_abs = os.path.abspath(str(bad_dir))

    def _walk(top, topdown=True, onerror=None, **kwargs):
        for directory, dirs, files in real_walk(
                top, topdown=topdown, onerror=onerror, **kwargs):
            if os.path.abspath(directory) == bad_abs:
                if onerror is not None:
                    onerror(PermissionError(13, "Permission denied", directory))
                dirs[:] = []
                continue
            yield directory, dirs, files

    return mock.patch("core.media_manager.os.walk", side_effect=_walk)


class ScanErrorTests(unittest.TestCase):
    def _manager(self, tmp: str):
        from core.media_manager import MediaManager

        return MediaManager(str(Path(tmp) / "history.json"))

    def test_missing_folder_raises_typed_error(self) -> None:
        from core.media_manager import _ScanError

        with tempfile.TemporaryDirectory() as tmp:
            manager = self._manager(tmp)
            missing = Path(tmp) / "no-existe-xyz"
            with self.assertRaises(_ScanError) as ctx:
                manager.scan_folder(missing)
            self.assertEqual(ctx.exception.code, "missing")
            # Mensaje público: sin rutas absolutas.
            self.assertNotIn(str(tmp), ctx.exception.public_message)
            self.assertIn("no-existe-xyz", ctx.exception.public_message)

    def test_file_instead_of_folder_raises(self) -> None:
        from core.media_manager import _ScanError

        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "archivo.mp4"
            target.write_bytes(b"\x00")
            manager = self._manager(tmp)
            with self.assertRaises(_ScanError) as ctx:
                manager.scan_folder(target)
            self.assertEqual(ctx.exception.code, "not_dir")

    def test_empty_folder_is_not_an_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "vacia"
            root.mkdir()
            manager = self._manager(tmp)
            movies, series, report = manager.scan_folder_with_report(root)
            self.assertEqual((movies, series), ([], []))
            self.assertFalse(report["partial"])
            self.assertEqual(report["error_count"], 0)

    def test_success_report_not_partial(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "pelis"
            root.mkdir()
            (root / "Gran Pelicula 2020.mp4").write_bytes(b"\x00")
            (root / "Otra 2019.mkv").write_bytes(b"\x00")
            manager = self._manager(tmp)
            movies, series, report = manager.scan_folder_with_report(root)
            self.assertEqual(len(movies), 2)
            self.assertFalse(report["partial"])

    def test_unreadable_subdir_keeps_valid_results(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "media"
            good = root / "buena"
            bad = root / "mala"
            good.mkdir(parents=True)
            bad.mkdir(parents=True)
            (good / "Buena 2021.mp4").write_bytes(b"\x00")
            (bad / "Mala 2021.mp4").write_bytes(b"\x00")
            manager = self._manager(tmp)
            with _simulate_unreadable_walk(bad):
                movies, series, report = manager.scan_folder_with_report(root)
            # Lo válido se conserva y se comunica el parcial.
            titles = [m["path"] for m in movies]
            self.assertTrue(any("Buena" in t for t in titles))
            self.assertTrue(report["partial"])
            self.assertGreaterEqual(report["error_count"], 1)
            for message in report["errors"]:
                self.assertNotIn(str(tmp), message)

    def test_scan_ids_posters_and_symlink_match_legacy(self) -> None:
        """Memoización por carpeta del escáner: ids idénticos a
        _stable_id (incluido un episodio symlink) y mismo póster de
        carpeta para todos los episodios del directorio."""
        from core.media_manager import _stable_id

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "series"
            season_dir = root / "Show" / "Season 1"
            season_dir.mkdir(parents=True)
            (season_dir / "folder.jpg").write_bytes(b"\xff\xd8\xff")
            ep1 = season_dir / "Show S01E01.mkv"
            ep2 = season_dir / "Show S01E02.mkv"
            ep1.write_bytes(b"\x00")
            ep2.write_bytes(b"\x00")
            link = season_dir / "Show S01E03.mkv"
            try:
                link.symlink_to(ep1)
            except OSError:
                link = ep2  # sin symlinks: equivalencia básica
            manager = self._manager(tmp)
            _movies, series, report = manager.scan_folder_with_report(
                root, kind="series"
            )
            self.assertFalse(report["partial"])
            self.assertEqual(len(series), 3)
            by_path = {item["path"]: item for item in series}
            for path, item in by_path.items():
                self.assertEqual(item["id"], _stable_id(Path(path)))
                self.assertEqual(item["poster"], str(season_dir / "folder.jpg"))
                self.assertEqual(item["season"], 1)
            episodes = sorted(item["episode"] for item in series)
            self.assertEqual(episodes, [1, 2, 3])

    def test_thread_reports_fatal_without_lists_in_signal(self) -> None:
        from PySide6.QtWidgets import QApplication

        from core.media_manager import MediaScanThread

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            from core.media_manager import MediaManager

            manager = MediaManager(str(Path(tmp) / "history.json"))
            thread = MediaScanThread(
                manager, Path(tmp) / "inexistente-xyz", kind="movie"
            )
            errors: list = []
            thread.scan_completed.connect(errors.append)
            thread.start()
            self.assertTrue(thread.wait(10000))
            for _ in range(20):
                app.processEvents()
            self.assertEqual(len(errors), 1)
            self.assertIsInstance(errors[0], str)
            self.assertNotIn(str(tmp), errors[0])
            assert thread.results is not None
            movies, series, error = thread.results
            self.assertEqual((movies, series), ([], []))
            self.assertEqual(error, errors[0])

    def test_thread_reports_partial_with_results(self) -> None:
        from PySide6.QtWidgets import QApplication

        from core.media_manager import PARTIAL_PREFIX, MediaScanThread

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            from core.media_manager import MediaManager

            root = Path(tmp) / "media"
            good = root / "buena"
            bad = root / "mala"
            good.mkdir(parents=True)
            bad.mkdir(parents=True)
            (good / "Buena 2021.mp4").write_bytes(b"\x00")
            (bad / "Mala 2021.mp4").write_bytes(b"\x00")
            manager = MediaManager(str(Path(tmp) / "history.json"))
            thread = MediaScanThread(manager, root, kind="movie")
            errors: list = []
            thread.scan_completed.connect(errors.append)
            with _simulate_unreadable_walk(bad):
                thread.start()
                self.assertTrue(thread.wait(15000))
            for _ in range(20):
                app.processEvents()
            self.assertEqual(len(errors), 1)
            self.assertTrue(str(errors[0]).startswith(PARTIAL_PREFIX))
            assert thread.results is not None
            movies, _series, error = thread.results
            self.assertTrue(any("Buena" in m["path"] for m in movies))
            self.assertEqual(error, errors[0])


class ScanUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def _make_tab(self, tmp: str):
        from ui.ocio_tab import OcioTab

        config = {
            "media": {
                "movies_folder": str(Path(tmp) / "pelis"),
                "series_folder": "",
                "scan_on_startup": False,
            }
        }
        tab = OcioTab(config=config)
        # Aislar el historial: el manager por defecto apunta al real.
        from core.media_manager import MediaManager

        tab._media_manager = MediaManager(str(Path(tmp) / "history.json"))
        return tab

    def _pump(self) -> None:
        self._app.processEvents()
        self._app.processEvents()

    def test_duplicate_scan_is_reported_not_duplicated(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pelis = Path(tmp) / "pelis"
            pelis.mkdir()
            for i in range(30):
                (pelis / f"clip{i:04d}.mp4").write_bytes(b"\x00")
            tab = self._make_tab(tmp)
            try:
                started = tab._start_scan()
                self.assertTrue(started)
                # Segundo intento con worker activo: no duplica.
                started_again = tab._start_scan()
                self.assertFalse(started_again)
                self.assertIn("curso", tab.scan_label.text())
                self.assertTrue(tab._is_scanning)
            finally:
                tab.cleanup()
                tab.deleteLater()
                self._pump()

    def test_failed_scan_keeps_message_and_retry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            try:
                # Carpeta configurada pero inexistente -> error visible.
                self.assertFalse((Path(tmp) / "pelis").exists())
                started = tab._start_scan()
                self.assertTrue(started)
                thread = tab._scan_thread
                assert thread is not None
                self.assertTrue(thread.wait(10000))
                self._pump()
                self.assertFalse(tab._is_scanning)
                self.assertIn("No se pudo escanear", tab.scan_label.text())
                self.assertFalse(tab._btn_scan_retry.isHidden())
                self.assertIsNotNone(tab._last_scan.get("error"))
            finally:
                tab.cleanup()
                tab.deleteLater()
                self._pump()

    def test_retry_after_fix_scans_again(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            try:
                self.assertTrue(tab._start_scan())
                assert tab._scan_thread is not None
                self.assertTrue(tab._scan_thread.wait(10000))
                self._pump()
                self.assertFalse(tab._btn_scan_retry.isHidden())
                # Se corrige la causa y el reintento funciona.
                pelis = Path(tmp) / "pelis"
                pelis.mkdir()
                (pelis / "Reintentada 2022.mp4").write_bytes(b"\x00")
                tab._retry_scan()
                assert tab._scan_thread is not None
                self.assertTrue(tab._scan_thread.wait(10000))
                self._pump()
                self.assertFalse(tab._is_scanning)
                self.assertIsNone(tab._last_scan.get("error"))
                self.assertEqual(tab.scan_label.text(), "1 película · 0 series")
                self.assertTrue(tab._btn_scan_retry.isHidden())
            finally:
                tab.cleanup()
                tab.deleteLater()
                self._pump()

    def test_success_keeps_summary_with_time(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pelis = Path(tmp) / "pelis"
            pelis.mkdir()
            (pelis / "Persistente 2020.mp4").write_bytes(b"\x00")
            tab = self._make_tab(tmp)
            try:
                self.assertTrue(tab._start_scan())
                assert tab._scan_thread is not None
                self.assertTrue(tab._scan_thread.wait(10000))
                self._pump()
                self.assertIn("película", tab.scan_label.text())
                self.assertEqual(tab.scan_label.text(), "1 película · 0 series")
                self.assertEqual(tab._last_scan.get("movies"), 1)
            finally:
                tab.cleanup()
                tab.deleteLater()
                self._pump()

    def test_no_folders_points_to_settings(self) -> None:
        from ui.ocio_tab import OcioTab

        tab = OcioTab(config={"media": {}})
        try:
            started = tab._start_scan()
            self.assertFalse(started)
            self.assertIn("Ajustes", tab.scan_label.text())
        finally:
            tab.cleanup()
            tab.deleteLater()
            self._pump()

    def _seed_movie(self, path: str, title: str = "Antigua 2001") -> dict:
        return {
            "id": "semilla-antigua-0001",
            "path": path,
            "title": title,
            "kind": "movie",
            "folder": "pelis",
            "poster": None,
            "year": 2001,
            "progress_ms": None,
            "duration_ms": None,
            "watched_at": None,
        }

    def test_failed_scan_keeps_previous_library(self) -> None:
        """H6: un fallo no vacía la biblioteca anterior."""
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            try:
                old = self._seed_movie(str(Path(tmp) / "pelis" / "vieja.mp4"))
                tab.movies_grid.set_items([old])
                self.assertEqual(len(tab.movies_grid._all_items), 1)
                # La carpeta configurada no existe -> fallo fatal.
                self.assertTrue(tab._start_scan())
                assert tab._scan_thread is not None
                self.assertTrue(tab._scan_thread.wait(10000))
                self._pump()
                self.assertIsNotNone(tab._last_scan.get("error"))
                library = tab.movies_grid._all_items
                self.assertEqual(len(library), 1)
                self.assertEqual(library[0]["id"], "semilla-antigua-0001")
            finally:
                tab.cleanup()
                tab.deleteLater()
                self._pump()

    def test_second_phase_failure_keeps_first_phase(self) -> None:
        """H6: fallo en series no borra las películas ya obtenidas."""
        from ui.ocio_tab import OcioTab

        with tempfile.TemporaryDirectory() as tmp:
            pelis = Path(tmp) / "pelis"
            series = Path(tmp) / "series"
            pelis.mkdir()
            series.mkdir()
            (pelis / "Nueva 2023.mp4").write_bytes(b"\x00")
            # La carpeta de series desaparece antes de escanear.
            import shutil

            shutil.rmtree(series)
            config = {
                "media": {
                    "movies_folder": str(pelis),
                    "series_folder": str(series),
                    "scan_on_startup": False,
                }
            }
            tab = OcioTab(config=config)
            from core.media_manager import MediaManager

            tab._media_manager = MediaManager(str(Path(tmp) / "history.json"))
            try:
                self.assertTrue(tab._start_scan())
                assert tab._scan_thread is not None
                self.assertTrue(tab._scan_thread.wait(10000))
                self._pump()
                # La fase de películas encadena la de series: esperar ambas.
                assert tab._scan_thread is not None
                self.assertTrue(tab._scan_thread.wait(10000))
                self._pump()
                # La fase de series falla; las películas quedan visibles.
                self.assertIsNotNone(tab._last_scan.get("error"))
                titles = [m["path"] for m in tab.movies_grid._all_items]
                self.assertTrue(any("Nueva 2023" in t for t in titles))
                self.assertFalse(tab._btn_scan_retry.isHidden())
            finally:
                tab.cleanup()
                tab.deleteLater()
                self._pump()

    def test_partial_scan_merges_without_duplicates(self) -> None:
        """H6: parcial conserva lo anterior y no duplica lo reencontrado."""
        with tempfile.TemporaryDirectory() as tmp:
            pelis = Path(tmp) / "pelis"
            buena = pelis / "buena"
            mala = pelis / "mala"
            buena.mkdir(parents=True)
            mala.mkdir(parents=True)
            (buena / "Buena 2021.mp4").write_bytes(b"\x00")
            (mala / "Mala 2021.mp4").write_bytes(b"\x00")
            tab = self._make_tab(tmp)
            try:
                # Semilla de una película antigua que ya no está en disco:
                # el parcial debe conservarla y añadir la válida.
                seed = self._seed_movie(str(Path(tmp) / "pelis" / "vieja.mp4"))
                tab.movies_grid.set_items([seed])
                with _simulate_unreadable_walk(mala):
                    self.assertTrue(tab._start_scan())
                    assert tab._scan_thread is not None
                    self.assertTrue(tab._scan_thread.wait(15000))
                self._pump()
                self.assertTrue(tab._last_scan.get("partial"))
                paths = [m["path"] for m in tab.movies_grid._all_items]
                self.assertIn(str(buena / "Buena 2021.mp4"), paths)
                self.assertIn(str(Path(tmp) / "pelis" / "vieja.mp4"), paths)
                # Sin duplicados por ruta.
                self.assertEqual(len(paths), len(set(paths)))
            finally:
                try:
                    tab.cleanup()
                    tab.deleteLater()
                    self._pump()
                except Exception:
                    pass

    def test_success_replaces_stale_entries(self) -> None:
        """H6: un éxito completo sí actualiza la vista (sin residuos)."""
        with tempfile.TemporaryDirectory() as tmp:
            pelis = Path(tmp) / "pelis"
            pelis.mkdir()
            (pelis / "Actual 2024.mp4").write_bytes(b"\x00")
            tab = self._make_tab(tmp)
            try:
                old = self._seed_movie(str(Path(tmp) / "pelis" / "vieja.mp4"))
                tab.movies_grid.set_items([old])
                self.assertTrue(tab._start_scan())
                assert tab._scan_thread is not None
                self.assertTrue(tab._scan_thread.wait(10000))
                self._pump()
                self.assertIsNone(tab._last_scan.get("error"))
                ids = [m["id"] for m in tab.movies_grid._all_items]
                self.assertNotIn("semilla-antigua-0001", ids)
                self.assertTrue(
                    any("Actual 2024" in m["path"] for m in tab.movies_grid._all_items)
                )
            finally:
                tab.cleanup()
                tab.deleteLater()
                self._pump()


class StartupScanTests(unittest.TestCase):
    """Arranque diferido + indicador + refresh por fases + bind diferido
    (mejora de arranque de Ocio: sin auto-scan en el constructor y sin
    aparición en bloque del Inicio al terminar la última fase)."""

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def _pump(self) -> None:
        for _ in range(3):
            self._app.processEvents()

    def _make_tab(self, tmp: str, *, scan_on_startup: bool = True):
        from core.media_manager import MediaManager
        from ui.ocio_tab import OcioTab

        pelis = Path(tmp) / "pelis"
        pelis.mkdir(exist_ok=True)
        config = {
            "media": {
                "movies_folder": str(pelis),
                "series_folder": "",
                "scan_on_startup": scan_on_startup,
            }
        }
        tab = OcioTab(config=config)
        tab._media_manager = MediaManager(str(Path(tmp) / "history.json"))
        return tab

    def _close(self, tab) -> None:
        try:
            tab.cleanup()
            tab.deleteLater()
            self._pump()
        except Exception:
            pass

    def test_constructor_does_not_scan_startup_is_explicit(self) -> None:
        from unittest import mock

        from ui.ocio_tab import OcioTab

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(
                OcioTab, "_start_scan", return_value=True
            ) as start:
                tab = self._make_tab(tmp, scan_on_startup=True)
                try:
                    start.assert_not_called()
                    self.assertTrue(tab.maybe_start_scan_on_startup())
                    start.assert_called_once_with()
                    # Guardia de ocupado: segunda llamada no toca _start_scan.
                    tab._is_scanning = True
                    self.assertFalse(tab.maybe_start_scan_on_startup())
                    start.assert_called_once_with()
                finally:
                    tab._is_scanning = False
                    self._close(tab)

    def test_startup_scan_respects_disabled_flag(self) -> None:
        from unittest import mock

        from ui.ocio_tab import OcioTab

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(
                OcioTab, "_start_scan", return_value=True
            ) as start:
                tab = self._make_tab(tmp, scan_on_startup=False)
                try:
                    self.assertFalse(tab.maybe_start_scan_on_startup())
                    start.assert_not_called()
                finally:
                    self._close(tab)

    def test_scan_state_signal(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            try:
                states: list[bool] = []
                tab.scan_state_changed.connect(lambda a, _t: states.append(a))
                tab._is_scanning = True
                tab._emit_scan_state()
                tab._is_scanning = False
                tab._music_thread = None
                tab._emit_scan_state()
                self.assertEqual(states, [True, False])
            finally:
                self._close(tab)

    def test_mainwindow_tab_indicator(self) -> None:
        from ui.main_window import MainWindow

        class _FakeTabs:
            def __init__(self) -> None:
                self.texts: list[tuple[int, str]] = []

            def indexOf(self, _w) -> int:  # noqa: N802 - Qt API
                return 3

            def setTabText(self, index: int, text: str) -> None:  # noqa: N802
                self.texts.append((index, text))

        import types

        # self duck-typed: el handler solo usa tabs/ocio_tab.
        fake = types.SimpleNamespace(tabs=_FakeTabs(), ocio_tab=object())
        MainWindow._on_ocio_scan_state(fake, True)  # type: ignore[arg-type]
        MainWindow._on_ocio_scan_state(fake, False)  # type: ignore[arg-type]
        self.assertEqual(fake.tabs.texts, [(3, "Ocio ⟳"), (3, "Ocio")])

    def test_completed_phase_refreshes_home_before_chain_ends(self) -> None:
        """Al terminar películas (quedando series en cola) el Inicio ya
        muestra «Continuar viendo» con la película en progreso, sin
        esperar al final de la cadena."""

        class _StubThread:
            results = None

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pelis = root / "pelis"
            pelis.mkdir(exist_ok=True)
            series_dir = root / "series"
            series_dir.mkdir(exist_ok=True)
            movie_path = pelis / "En Curso 2020.mp4"
            movie_path.write_bytes(b"\x00")
            tab = self._make_tab(tmp)
            try:
                tab._media_manager.mark_watched(
                    str(movie_path),
                    "En Curso",
                    "movie",
                    progress_ms=1800000,
                    duration_ms=3600000,
                )
                movies, _series, _report = tab._media_manager.scan_folder_with_report(
                    pelis, kind="movie"
                )
                self.assertEqual(len(movies), 1)
                stub = _StubThread()
                stub.results = (movies, [], None)
                tab._scan_thread = stub  # type: ignore[attr-defined]
                tab._is_scanning = True
                tab._scan_queue = [(series_dir, "series")]
                tab._scan_current_mode = "movies"
                tab._on_scan_completed(None, "movies")
                # La cadena sigue (fase series en curso)…
                self.assertTrue(tab._is_scanning)
                # …pero el Inicio ya refleja la fase terminada.
                rails = tab._home_stack.home._rails
                self.assertIn("continue", rails)
                ids = [it.get("id") for it in rails["continue"]._model]
                self.assertIn(movies[0]["id"], ids)
                # Drenar la fase encadenada para cerrar limpio.
                thread = tab._scan_thread
                if thread is not None and hasattr(thread, "wait"):
                    self.assertTrue(thread.wait(10000))
                self._pump()
            finally:
                self._close(tab)

    # -- Integración MainWindow: arranque en frío y reapertura -------
    # El escaneo de arranque ya no se programa en MainWindow.__init__:
    # la fuente única es main.py tras mostrar la ventana
    # (window.start_ocio_scan()). Estos tests fijan ese contrato y la
    # re-escaneo al reabrir desde bandeja/segunda instancia.

    def _make_window(self, tmp: str, series_folder: str):
        from unittest import mock

        from core.media_manager import MediaManager
        from core.vault_manager import VaultManager
        from ui import vault_tab as vault_mod
        from ui.main_window import MainWindow
        from ui.tmdb_worker_registry import TmdbWorkerRegistry

        root = Path(tmp)
        vault = VaultManager(str(root / "vault.enc"))
        vault.create("test-arranque-ficticia")
        config = {
            "close_to_tray": False,
            "window": {},
            "media": {
                "movies_folder": "",
                "series_folder": series_folder,
                "music_folder": "",
                "download_folders": [],
                "scan_on_startup": True,
            },
        }
        with mock.patch.object(
            vault_mod.VaultTab, "_startup", lambda self: None
        ), mock.patch(
            "ui.main_window.MonitorThread.start", lambda self: None
        ), mock.patch("ui.tasks_tab.TasksTab.start", lambda self: None):
            window = MainWindow(
                config=config,
                vault=vault,
                worker_registry=TmdbWorkerRegistry(self._app),
            )
        window.ocio_tab._media_manager = MediaManager(str(root / "hist.json"))
        return window

    def _wait_scan_done(self, tab, timeout_s: float = 15.0) -> bool:
        """Espera a que un escaneo dispare y termine.

        Una carpeta diminuta puede escanearse entera dentro de un solo
        ``processEvents`` sin que se observe ``_is_scanning=True``; la
        señal fiable de fin es que ``_last_scan`` sea un dict nuevo
        (se reemplaza en éxito y en error) y que no quede escaneo en
        curso. Capturar el dict previo hace la espera robusta también
        para el segundo escaneo dentro del mismo segundo.
        """
        import time

        baseline = getattr(tab, "_last_scan", None)
        deadline = time.time() + timeout_s
        while time.time() < deadline:
            self._pump()
            finished = getattr(tab, "_last_scan", None)
            if (
                finished is not None
                and finished is not baseline
                and not getattr(tab, "_is_scanning", False)
            ):
                thread = getattr(tab, "_scan_thread", None)
                try:
                    running = thread is not None and thread.isRunning()
                except RuntimeError:
                    running = False  # deleteLater ya lo destruyó: terminó
                if not running:
                    return True
            time.sleep(0.02)
        return False

    def _close_window(self, window) -> None:
        try:
            window.shutdown()
            window.deleteLater()
            self._pump()
        except Exception:
            pass

    def test_mainwindow_startup_scan_is_explicit_not_from_constructor(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            t1 = root / "series" / "Casa Grande" / "T1"
            t1.mkdir(parents=True)
            (t1 / "Casa.Grande.1x01.mkv").write_bytes(b"\x00")
            window = self._make_window(tmp, str(root / "series"))
            try:
                window.show()
                self._pump()
                tab = window.ocio_tab
                # El constructor ya no programa el escaneo…
                self.assertFalse(tab._is_scanning)
                self.assertEqual(getattr(tab, "_series_episodes", []), [])
                # …lo programa main.py tras mostrar (start_ocio_scan).
                window.start_ocio_scan()
                self.assertTrue(self._wait_scan_done(tab))
                self.assertFalse(tab._is_scanning)
                self.assertIsNone(tab._last_scan.get("error"))
                self.assertEqual(len(tab._series_episodes), 1)
                self.assertEqual(tab._series_episodes[0]["season"], 1)
            finally:
                self._close_window(window)

    def test_mainwindow_reopen_from_tray_rescans_new_episode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            series_root = root / "series"
            t1 = series_root / "Casa Grande" / "T1"
            t1.mkdir(parents=True)
            (t1 / "Casa.Grande.1x01.mkv").write_bytes(b"\x00")
            window = self._make_window(tmp, str(series_root))
            try:
                window.show()
                window.start_ocio_scan()
                tab = window.ocio_tab
                self.assertTrue(self._wait_scan_done(tab))
                self.assertEqual(len(tab._series_episodes), 1)
                # Capítulo nuevo metido mientras la app seguía viva
                # (bandeja): al reabrir debe aparecer sin escanear a mano.
                t2 = series_root / "Casa Grande" / "T2"
                t2.mkdir(parents=True)
                (t2 / "CAG 2x01.mkv").write_bytes(b"\x00")
                window.show_from_external()
                self.assertTrue(self._wait_scan_done(tab))
                self.assertEqual(len(tab._series_episodes), 2)
                from core.media_manager import build_series_groups

                groups = build_series_groups(tab._series_episodes)
                self.assertEqual(len(groups), 1)
                self.assertEqual(sorted(groups[0]["seasons"].keys()), [1, 2])
            finally:
                self._close_window(window)

    def test_mainwindow_missing_folder_at_start_recovers_on_reopen(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            series_root = root / "series"  # aún no existe (disco sin montar)
            window = self._make_window(tmp, str(series_root))
            try:
                window.show()
                window.start_ocio_scan()
                tab = window.ocio_tab
                self.assertTrue(self._wait_scan_done(tab))
                self.assertIsNotNone(tab._last_scan.get("error"))
                self.assertEqual(getattr(tab, "_series_episodes", []), [])
                # El disco aparece después: al reabrir se rescanea.
                t1 = series_root / "Casa Grande" / "T1"
                t1.mkdir(parents=True)
                (t1 / "Casa.Grande.1x01.mkv").write_bytes(b"\x00")
                window.show_from_external()
                self.assertTrue(self._wait_scan_done(tab))
                self.assertIsNone(tab._last_scan.get("error"))
                self.assertEqual(len(tab._series_episodes), 1)
            finally:
                self._close_window(window)

    def test_open_media_path_switches_to_ocio_and_plays(self) -> None:
        # «Abrir con DevHub»: la ventana salta a Ocio y cede la ruta a
        # play_external_file (el camino de drag&drop), sin lanzar.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            series_root = root / "series"
            series_root.mkdir(parents=True)
            movie = root / "suelto.mkv"
            movie.write_bytes(b"\x00")
            window = self._make_window(tmp, str(series_root))
            try:
                window.show()
                tab = window.ocio_tab
                played: list[str] = []
                tab.play_external_file = played.append  # type: ignore[attr-defined]
                window.open_media_path(str(movie))
                self._pump()
                self.assertEqual(played, [str(movie)])
                self.assertEqual(
                    window.tabs.currentIndex(),
                    window.tabs.indexOf(tab),
                )
                self.assertTrue(window.isVisible())
            finally:
                self._close_window(window)

    def test_rail_and_grid_defer_binding_when_hidden(self) -> None:
        from ui.rail_widget import RailWidget, VirtualCardGrid

        items = [
            {"id": f"i{i}", "title": f"T{i}", "kind": "movie", "poster": None}
            for i in range(6)
        ]
        rail = RailWidget(title="Fila")
        try:
            rail.resize(900, 420)
            rail.set_model(items)
            self.assertEqual(rail.visible_count(), 0)
            self.assertEqual(len(rail._pool), 0)
            rail.show()
            self._pump()
            self.assertGreater(rail.visible_count(), 0)
        finally:
            rail.close()
            rail.deleteLater()
            self._pump()

        grid = VirtualCardGrid()
        try:
            grid.resize(900, 600)
            grid.set_model(items)
            self.assertEqual(grid.visible_count(), 0)
            grid.show()
            self._pump()
            self.assertGreater(grid.visible_count(), 0)
        finally:
            grid.close()
            grid.deleteLater()
            self._pump()


if __name__ == "__main__":
    unittest.main()
