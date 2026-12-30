"""Integración «Abrir con»: continuar viendo externo + mover a biblioteca.

Un archivo abierto desde el explorador (fuera de la biblioteca) debe:
1. aparecer en «Continuar viendo» del Inicio si quedó a medias, y
2. poder moverse a la carpeta de películas desde el reproductor,
   migrando su historial a la nueva ruta y reescaneando.
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
_TESTS_DIR = Path(__file__).resolve().parent
if str(_TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(_TESTS_DIR))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class ExternalFileFlowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def _make_tab(self, tmp: str, series_dir: Path | None = None):
        from core.media_manager import MediaManager
        from ui.ocio_tab import OcioTab

        movies_dir = Path(tmp) / "Peliculas"
        movies_dir.mkdir(parents=True, exist_ok=True)
        config = {
            "media": {
                "movies_folder": str(movies_dir),
                "series_folder": str(series_dir) if series_dir is not None else "",
                "scan_on_startup": False,
            }
        }
        tab = OcioTab(config=config)
        tab._media_manager = MediaManager(str(Path(tmp) / "history.json"))
        return tab, movies_dir

    @staticmethod
    def _dialog_class(data: dict):
        class _FakeDialog:
            calls: list[tuple] = []

            def __init__(self, *args, **kwargs):  # type: ignore[no-untyped-def]
                type(self).calls.append((args, kwargs))

            def exec(self):  # type: ignore[no-untyped-def]
                from PySide6.QtWidgets import QDialog

                return QDialog.DialogCode.Accepted

            def selected_data(self):  # type: ignore[no-untyped-def]
                return dict(data)

            def deleteLater(self) -> None:
                pass

        return _FakeDialog

    def _pump_until(self, cond, timeout: float = 10.0) -> bool:  # type: ignore[no-untyped-def]
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            self._app.processEvents()
            if cond():
                return True
            time.sleep(0.05)
        return False

    def test_external_in_progress_appears_in_home_continue(self) -> None:
        import core.row_model as row_model

        with tempfile.TemporaryDirectory() as tmp:
            tab, _dest = self._make_tab(tmp)
            try:
                external = Path(tmp) / "Descargas" / "peli externa.mkv"
                external.parent.mkdir(parents=True)
                external.write_bytes(b"x")
                tab._media_manager.mark_watched(
                    str(external),
                    "Peli externa",
                    "movie",
                    progress_ms=600_000,
                    duration_ms=7_200_000,
                )
                captured: dict = {}
                real_build = row_model.build_rows

                def spy(*args, **kwargs):  # type: ignore[no-untyped-def]
                    captured.update(kwargs)
                    return real_build(*args, **kwargs)

                with mock.patch.object(row_model, "build_rows", spy):
                    tab._rebuild_home_rows()
                externals = captured.get("externals") or []
                paths = [str(e.get("path") or "") for e in externals]
                self.assertIn(str(external), paths)
            finally:
                tab.cleanup()
                tab.deleteLater()
                self._app.processEvents()

    def test_move_external_file_to_movies_library(self) -> None:
        import ui.ocio_send as send_mod

        with tempfile.TemporaryDirectory() as tmp:
            tab, movies_dir = self._make_tab(tmp)
            try:
                external = Path(tmp) / "Descargas" / "peli externa.mkv"
                external.parent.mkdir(parents=True)
                external.write_bytes(b"datos")
                tab._media_manager.mark_watched(
                    str(external),
                    "Peli externa",
                    "movie",
                    progress_ms=600_000,
                    duration_ms=7_200_000,
                    year=2024,
                )
                player = tab._ensure_player_widget()
                self.assertIsNotNone(player)
                player._item = {
                    "path": str(external),
                    "kind": "movie",
                    "title": "Peli externa",
                    "year": 2024,
                }
                player.set_library_folders(movies_folder=str(movies_dir), series_folder="")
                self.assertFalse(player.btn_move_library.isHidden())

                dialog_cls = self._dialog_class(
                    {
                        "category": "movie",
                        "kind": "movie",
                        "title": "Peli externa",
                        "movie_title": "Peli externa",
                        "show": "",
                        "season": 0,
                        "episode": None,
                        "episode_title": "",
                        "episode_label": "",
                        "year": 2024,
                        "dest_dir": str(movies_dir),
                        "filename": "peli externa.mkv",
                    }
                )
                with (
                    mock.patch.object(send_mod, "MoveLibraryDialog", dialog_cls),
                    mock.patch.object(
                        send_mod.QMessageBox,
                        "information",
                        return_value=send_mod.QMessageBox.StandardButton.Ok,
                    ),
                ):
                    tab._on_player_move_to_library()
                    moved = movies_dir / "peli externa.mkv"
                    done = self._pump_until(
                        lambda: (
                            moved.is_file()
                            and not external.exists()
                            and getattr(tab, "_move_thread", None) is None
                        )
                    )
                self.assertTrue(done, "el movimiento no terminó")
                self.assertTrue(dialog_cls.calls)
                # Historial migrado: ruta nueva con el mismo progreso.
                tab._flush_pending_saves()
                records = {
                    str(r.get("path") or ""): r for r in tab._media_manager.get_history(limit=10)
                }
                self.assertNotIn(str(external), records)
                self.assertIn(str(moved), records)
                self.assertEqual(int(records[str(moved)].get("progress_ms") or 0), 600_000)
                # El reproductor quedó reapuntado; el botón sigue disponible.
                self.assertEqual(player._item["path"], str(moved))
                self.assertFalse(player.btn_move_library.isHidden())
            finally:
                tab.cleanup()
                tab.deleteLater()
                self._app.processEvents()

    def test_detail_dialog_move_signal_moves_local_file(self) -> None:
        import ui.media_detail_dialog as detail_mod
        import ui.ocio_send as send_mod

        class _Signal:
            def __init__(self) -> None:
                self.slots: list = []

            def connect(self, slot) -> None:  # type: ignore[no-untyped-def]
                self.slots.append(slot)

            def emit(self, item) -> None:  # type: ignore[no-untyped-def]
                for slot in list(self.slots):
                    slot(item)

        with tempfile.TemporaryDirectory() as tmp:
            series_dir = Path(tmp) / "Series"
            series_dir.mkdir()
            tab, movies_dir = self._make_tab(tmp, series_dir=series_dir)
            try:
                external = Path(tmp) / "Descargas" / "Peli externa 2024.mkv"
                external.parent.mkdir(parents=True)
                external.write_bytes(b"datos")
                tab._media_manager.mark_watched(
                    str(external),
                    "Peli externa 2024",
                    "movie",
                    progress_ms=600_000,
                    duration_ms=7_200_000,
                )
                item = {
                    "path": str(external),
                    "title": "Peli externa 2024",
                    "kind": "movie",
                    "year": 2024,
                }

                class _FakeDetailDialog:
                    def __init__(self, **kwargs) -> None:  # type: ignore[no-untyped-def]
                        self._item = kwargs.get("item") or item
                        self.play_requested = _Signal()
                        self.poster_redownload_requested = _Signal()
                        self.send_to_movies_requested = _Signal()
                        self.send_to_series_requested = _Signal()
                        self.move_to_library_requested = _Signal()

                    def setAttribute(self, *_a, **_k) -> None:  # type: ignore[no-untyped-def]
                        pass

                    def exec(self) -> int:  # type: ignore[no-untyped-def]
                        from PySide6.QtWidgets import QDialog

                        self.move_to_library_requested.emit(self._item)
                        return QDialog.DialogCode.Accepted

                dialog_cls = self._dialog_class(
                    {
                        "category": "movie",
                        "kind": "movie",
                        "title": "Peli externa 2024",
                        "movie_title": "Peli externa 2024",
                        "show": "",
                        "season": 0,
                        "episode": None,
                        "episode_title": "",
                        "episode_label": "",
                        "year": 2024,
                        "dest_dir": str(movies_dir),
                        "filename": external.name,
                    }
                )
                with (
                    mock.patch.object(detail_mod, "MediaDetailDialog", _FakeDetailDialog),
                    mock.patch.object(send_mod, "MoveLibraryDialog", dialog_cls),
                    mock.patch.object(
                        send_mod.QMessageBox,
                        "information",
                        return_value=send_mod.QMessageBox.StandardButton.Ok,
                    ),
                ):
                    tab._on_card_clicked(item)
                    moved = movies_dir / external.name
                    done = self._pump_until(
                        lambda: (
                            moved.is_file()
                            and not external.exists()
                            and getattr(tab, "_move_thread", None) is None
                        )
                    )
                self.assertTrue(done, "el movimiento desde la ficha no terminó")
                tab._flush_pending_saves()
                records = {
                    str(r.get("path") or ""): r for r in tab._media_manager.get_history(limit=10)
                }
                self.assertNotIn(str(external), records)
                self.assertIn(str(moved), records)
                self.assertEqual(int(records[str(moved)].get("progress_ms") or 0), 600_000)
            finally:
                tab.cleanup()
                tab.deleteLater()
                self._app.processEvents()

    def test_config_refresh_updates_player_library_folders(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab, _movies = self._make_tab(tmp)
            try:
                player = tab._ensure_player_widget()
                self.assertIsNotNone(player)
                fresh = {
                    "media": {
                        "movies_folder": str(Path(tmp) / "NuevasPelis"),
                        "series_folder": str(Path(tmp) / "NuevasSeries"),
                    }
                }
                with mock.patch.object(player, "set_library_folders") as setter:
                    tab._notify_config_fresh(fresh)
                setter.assert_called_once()
                self.assertEqual(
                    setter.call_args.kwargs.get("movies_folder"),
                    str(Path(tmp) / "NuevasPelis"),
                )
                self.assertEqual(
                    setter.call_args.kwargs.get("series_folder"),
                    str(Path(tmp) / "NuevasSeries"),
                )
            finally:
                tab.cleanup()
                tab.deleteLater()
                self._app.processEvents()

    def test_move_opened_as_movie_to_series_show_and_season(self) -> None:
        import ui.ocio_send as send_mod

        with tempfile.TemporaryDirectory() as tmp:
            series_dir = Path(tmp) / "Series"
            series_dir.mkdir()
            (series_dir / "Friends").mkdir()
            tab, movies_dir = self._make_tab(tmp, series_dir=series_dir)
            try:
                external = Path(tmp) / "Descargas" / "Friends.S01E02.720p.mkv"
                external.parent.mkdir(parents=True)
                external.write_bytes(b"datos")
                tab._media_manager.mark_watched(
                    str(external),
                    "Friends",
                    "movie",
                    progress_ms=600_000,
                    duration_ms=7_200_000,
                    year=2000,
                )
                player = tab._ensure_player_widget()
                self.assertIsNotNone(player)
                player._item = {
                    "path": str(external),
                    "kind": "movie",
                    "title": "Friends",
                    "year": 2000,
                }
                player.set_library_folders(
                    movies_folder=str(movies_dir), series_folder=str(series_dir)
                )
                dest_dir = series_dir / "Friends" / "T2"
                dialog_cls = self._dialog_class(
                    {
                        "category": "series",
                        "kind": "series",
                        "title": "Friends",
                        "movie_title": "Friends",
                        "show": "Friends",
                        "season": 2,
                        "episode": 2,
                        "episode_title": "",
                        "episode_label": "S02E02",
                        "year": 2000,
                        "dest_dir": str(dest_dir),
                        "filename": external.name,
                    }
                )
                with (
                    mock.patch.object(send_mod, "MoveLibraryDialog", dialog_cls),
                    mock.patch.object(
                        send_mod.QMessageBox,
                        "information",
                        return_value=send_mod.QMessageBox.StandardButton.Ok,
                    ),
                ):
                    tab._on_player_move_to_library()
                    moved = dest_dir / external.name
                    done = self._pump_until(
                        lambda: (
                            moved.is_file()
                            and not external.exists()
                            and getattr(tab, "_move_thread", None) is None
                        )
                    )
                self.assertTrue(done, "el movimiento a serie no terminó")
                self.assertTrue(dialog_cls.calls)
                tab._flush_pending_saves()
                records = {
                    str(r.get("path") or ""): r for r in tab._media_manager.get_history(limit=10)
                }
                self.assertNotIn(str(external), records)
                rec = records[str(moved)]
                self.assertEqual(rec.get("kind"), "series")
                self.assertEqual(rec.get("title"), "Friends")
                self.assertEqual(rec.get("subtitle"), "S02E02")
                self.assertEqual(int(rec.get("progress_ms") or 0), 600_000)
                self.assertEqual(player._item["path"], str(moved))
                self.assertEqual(player._item["kind"], "series")
                self.assertEqual(player._item["title"], "Friends")
                self.assertEqual(player._item["season"], 2)
                self.assertEqual(player._item["episode_label"], "S02E02")
                self.assertEqual(player._item["subtitle"], "S02E02")
            finally:
                tab.cleanup()
                tab.deleteLater()
                self._app.processEvents()


if __name__ == "__main__":
    unittest.main()
