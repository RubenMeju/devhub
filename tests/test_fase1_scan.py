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

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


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
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            self.skipTest("root ignora permisos: no se puede simular EACCES")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "media"
            good = root / "buena"
            bad = root / "mala"
            good.mkdir(parents=True)
            bad.mkdir(parents=True)
            (good / "Buena 2021.mp4").write_bytes(b"\x00")
            (bad / "Mala 2021.mp4").write_bytes(b"\x00")
            os.chmod(bad, 0o000)
            try:
                manager = self._manager(tmp)
                movies, series, report = manager.scan_folder_with_report(root)
            finally:
                os.chmod(bad, 0o700)
            # Lo válido se conserva y se comunica el parcial.
            titles = [m["path"] for m in movies]
            self.assertTrue(any("Buena" in t for t in titles))
            self.assertTrue(report["partial"])
            self.assertGreaterEqual(report["error_count"], 1)
            for message in report["errors"]:
                self.assertNotIn(str(tmp), message)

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
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            self.skipTest("root ignora permisos: no se puede simular EACCES")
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
            os.chmod(bad, 0o000)
            try:
                manager = MediaManager(str(Path(tmp) / "history.json"))
                thread = MediaScanThread(manager, root, kind="movie")
                errors: list = []
                thread.scan_completed.connect(errors.append)
                thread.start()
                self.assertTrue(thread.wait(15000))
                for _ in range(20):
                    app.processEvents()
            finally:
                os.chmod(bad, 0o700)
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
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            self.skipTest("root ignora permisos: no se puede simular EACCES")
        with tempfile.TemporaryDirectory() as tmp:
            pelis = Path(tmp) / "pelis"
            buena = pelis / "buena"
            mala = pelis / "mala"
            buena.mkdir(parents=True)
            mala.mkdir(parents=True)
            (buena / "Buena 2021.mp4").write_bytes(b"\x00")
            (mala / "Mala 2021.mp4").write_bytes(b"\x00")
            os.chmod(mala, 0o000)
            try:
                tab = self._make_tab(tmp)
                # Semilla de una película antigua que ya no está en disco:
                # el parcial debe conservarla y añadir la válida.
                seed = self._seed_movie(str(Path(tmp) / "pelis" / "vieja.mp4"))
                tab.movies_grid.set_items([seed])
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
                os.chmod(mala, 0o700)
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


if __name__ == "__main__":
    unittest.main()
