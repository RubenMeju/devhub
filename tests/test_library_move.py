"""Tests puros y de diálogo para mover un vídeo a Películas/Series."""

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

from core.library_move import (  # noqa: E402
    format_episode_label,
    infer_move_defaults,
    list_existing_series,
    resolve_move_destination,
)


class InferMoveDefaultsTests(unittest.TestCase):
    def test_movie_filename_defaults_to_movie(self) -> None:
        d = infer_move_defaults(
            "/tmp/Descargas/Mi Pelicula 2024.mkv",
            {"kind": "movie", "title": "Mi Pelicula 2024", "year": 2024},
        )
        self.assertEqual(d.category, "movie")
        self.assertEqual(d.movie_title, "Mi Pelicula 2024")
        self.assertEqual(d.year, 2024)
        self.assertEqual(d.season, 1)
        self.assertIsNone(d.episode)

    def test_episode_filename_infers_show_and_season(self) -> None:
        d = infer_move_defaults("/tmp/Descargas/Friends.S01E02.720p.mkv")
        self.assertEqual(d.category, "series")
        self.assertEqual(d.show, "Friends")
        self.assertEqual(d.season, 1)
        self.assertEqual(d.episode, 2)
        self.assertEqual(d.episode_label, "S01E02")

    def test_dash_episode_infers_season_episode_and_title(self) -> None:
        d = infer_move_defaults(
            "/tmp/Descargas/Aida - 2x03 - La cena.mkv",
            {"kind": "movie", "title": "Aida"},
        )
        self.assertEqual(d.category, "series")
        self.assertEqual(d.show, "Aida")
        self.assertEqual(d.season, 2)
        self.assertEqual(d.episode, 3)
        self.assertEqual(d.episode_label, "S02E03 · La cena")

    def test_kind_series_without_filename_show_uses_item(self) -> None:
        d = infer_move_defaults(
            "/tmp/Descargas/S01E02.mkv",
            {"kind": "series", "title": "Mi Serie", "episode_label": "S01E02"},
        )
        self.assertEqual(d.category, "series")
        self.assertEqual(d.show, "Mi Serie")
        self.assertEqual(d.season, 1)
        self.assertEqual(d.episode, 2)

    def test_format_episode_label_fallbacks(self) -> None:
        self.assertEqual(format_episode_label(2, 3, "Título"), "S02E03 · Título")
        self.assertEqual(format_episode_label(2, 3), "S02E03")
        self.assertEqual(format_episode_label(2), "Temporada 2")
        self.assertEqual(format_episode_label("basura"), "Temporada 1")


class DestinationTests(unittest.TestCase):
    def test_resolve_movie_and_series(self) -> None:
        self.assertEqual(
            resolve_move_destination("movie", movies_folder="/tmp/Peliculas"),
            Path("/tmp/Peliculas"),
        )
        self.assertEqual(
            resolve_move_destination(
                "series",
                series_folder="/tmp/Series",
                show="The Office",
                season=3,
            ),
            Path("/tmp/Series") / "The Office" / "T3",
        )
        self.assertEqual(
            resolve_move_destination(
                "series",
                series_folder="/tmp/Series",
                show="A/B:C",
                season=1,
            ).parent.name,
            "ABC",
        )

    def test_resolve_rejects_invalid_values(self) -> None:
        with self.assertRaises(ValueError):
            resolve_move_destination("movie", movies_folder="")
        with self.assertRaises(ValueError):
            resolve_move_destination("series", series_folder="")
        with self.assertRaises(ValueError):
            resolve_move_destination("series", series_folder="/tmp/S", show=" ")
        with self.assertRaises(ValueError):
            resolve_move_destination("series", series_folder="/tmp/S", show="Show", season=0)
        with self.assertRaises(ValueError):
            resolve_move_destination("music", movies_folder="/tmp/P")

    def test_list_existing_series(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Beta").mkdir()
            (root / "alfa").mkdir()
            (root / ".oculta").mkdir()
            (root / "archivo.txt").write_text("x", encoding="utf-8")
            self.assertEqual(list_existing_series(root), ["alfa", "Beta"])
            self.assertEqual(list_existing_series(""), [])
            self.assertEqual(list_existing_series(root / "no-existe"), [])


class MoveLibraryDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def test_movie_default_and_switching_to_series(self) -> None:
        from ui.move_library_dialog import MoveLibraryDialog

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            movies = root / "Peliculas"
            series = root / "Series"
            movies.mkdir()
            (series / "Friends").mkdir(parents=True)
            path = root / "Descargas" / "Friends.S01E02.720p.mkv"
            path.parent.mkdir()
            path.write_bytes(b"x")
            dlg = MoveLibraryDialog(
                path,
                item={"path": str(path), "kind": "movie", "title": "Friends"},
                movies_folder=str(movies),
                series_folder=str(series),
                existing_series=["Friends", "Otra"],
            )
            self.addCleanup(dlg.deleteLater)
            # Por el nombre de episodio se preselecciona Series.
            self.assertEqual(dlg.current_category(), "series")
            self.assertIn(
                "Friends", [dlg.combo_show.itemText(i) for i in range(dlg.combo_show.count())]
            )
            self.assertIn(str(series), dlg.path_series.text())
            self.assertIn(str(movies), dlg.path_movie.text())
            self.assertIn(str(series / "Friends" / "T1"), dlg.preview_label.text())
            self.assertFalse(dlg.series_box.isHidden())
            self.assertTrue(dlg.select_category("movie"))
            self.assertTrue(dlg.series_box.isHidden())
            self.assertIn(str(movies), dlg.preview_label.text())
            self.assertTrue(dlg.select_category("series"))
            self.assertFalse(dlg.series_box.isHidden())
            dlg.set_show("Otra Serie")
            dlg.set_season(4)
            self.assertIn(str(series / "Otra Serie" / "T4"), dlg.preview_label.text())
            data = dlg.selected_data()
            self.assertEqual(data["category"], "series")
            self.assertEqual(data["show"], "Otra Serie")
            self.assertEqual(data["season"], 4)
            self.assertEqual(Path(data["dest_dir"]), series / "Otra Serie" / "T4")
            self.assertEqual(data["episode_label"], "S04E02")

    def test_dialog_disables_unconfigured_folder_and_validates_show(self) -> None:
        from ui.move_library_dialog import MoveLibraryDialog

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            movies = root / "Peliculas"
            movies.mkdir()
            path = root / "Peli.mkv"
            path.write_bytes(b"x")
            dlg = MoveLibraryDialog(
                path,
                item={"kind": "movie", "title": "Peli"},
                movies_folder=str(movies),
                series_folder="",
            )
            self.addCleanup(dlg.deleteLater)
            self.assertEqual(dlg.current_category(), "movie")
            self.assertFalse(dlg.radio_series.isEnabled())
            self.assertFalse(dlg.select_category("series"))
            data = dlg.selected_data()
            self.assertEqual(data["category"], "movie")
            self.assertEqual(data["kind"], "movie")
            self.assertEqual(data["dest_dir"], str(movies))

            dlg2 = MoveLibraryDialog(
                path,
                item={"kind": "series", "title": "Peli"},
                movies_folder="",
                series_folder=str(root / "Series"),
            )
            self.addCleanup(dlg2.deleteLater)
            self.assertEqual(dlg2.current_category(), "series")
            self.assertFalse(dlg2.radio_movie.isEnabled())
            # Serie vacía: OK deshabilitado y no se puede leer destino.
            dlg2.set_show("   ")
            self.assertFalse(dlg2._ok_button.isEnabled())
            with self.assertRaises(ValueError):
                dlg2.selected_data()
            dlg2.set_show("Nueva Serie")
            self.assertTrue(dlg2._ok_button.isEnabled())
            self.assertEqual(
                Path(dlg2.selected_data()["dest_dir"]),
                root / "Series" / "Nueva Serie" / "T1",
            )


class MediaDetailMoveButtonTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def test_local_file_shows_move_button_and_emits_item(self) -> None:
        from ui.media_detail_dialog import MediaDetailDialog

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "peli.mkv"
            path.write_bytes(b"x")
            item = {"title": "Peli", "kind": "movie", "path": str(path)}
            dlg = MediaDetailDialog(item=item, tmdb=None, tmdb_status="locked")
            self.addCleanup(dlg.deleteLater)
            self.assertFalse(dlg.btn_move_library.isHidden())
            received: list = []
            dlg.move_to_library_requested.connect(received.append)
            dlg._on_move_to_library()
            self.assertEqual(len(received), 1)
            self.assertEqual(received[0]["path"], str(path))

    def test_missing_file_and_external_detail_hide_move_button(self) -> None:
        from ui.media_detail_dialog import MediaDetailDialog

        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "no-existe.mkv"
            dlg = MediaDetailDialog(
                item={"title": "Peli", "kind": "movie", "path": str(missing)},
                tmdb=None,
                tmdb_status="locked",
            )
            self.addCleanup(dlg.deleteLater)
            self.assertTrue(dlg.btn_move_library.isHidden())

        dlg_ext = MediaDetailDialog(
            item={"title": "Estreno", "external": True},
            tmdb=None,
            tmdb_status="ok",
            external_details={"title": "Estreno", "overview": "Sinopsis"},
        )
        self.addCleanup(dlg_ext.deleteLater)
        self.assertTrue(dlg_ext.btn_move_library.isHidden())


if __name__ == "__main__":
    unittest.main()
