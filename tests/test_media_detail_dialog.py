"""Tests de ui.media_detail_dialog (ficha de detalle de Ocio)."""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class PlayActionTextTests(unittest.TestCase):
    def test_play_action_text(self) -> None:
        from ui.media_detail_dialog import _play_action_text

        self.assertEqual(_play_action_text({}), "▶ Reproducir")
        self.assertEqual(
            _play_action_text({"progress_ms": 60_000, "duration_ms": 3_600_000}),
            "▶ Continuar viendo",
        )
        self.assertEqual(
            _play_action_text(
                {
                    "progress_ms": 3_500_000,
                    "duration_ms": 3_600_000,
                    "watched_at": "2026-12-30T10:00:00",
                }
            ),
            "▶ Reproducir",
        )
        self.assertEqual(_play_action_text({"progress_ms": "basura"}), "▶ Reproducir")


class MediaDetailDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def test_without_tmdb_statuses(self) -> None:
        from ui.media_detail_dialog import MediaDetailDialog

        item = {"title": "Matrix", "kind": "movie", "year": 1999}
        dlg = MediaDetailDialog(item, None, tmdb_status="missing")
        self.assertIn("no hay clave TMDB", dlg.overview_label.text())
        self.assertFalse(dlg.btn_trailer.isEnabled())
        dlg.deleteLater()

        dlg2 = MediaDetailDialog({"title": "Serie X", "kind": "series"}, None, tmdb_status="locked")
        self.assertIn("desbloquea la Bóveda", dlg2.overview_label.text())
        self.assertIn("Serie", dlg2.meta_label.text())
        dlg2.deleteLater()

    def test_external_details_paint(self) -> None:
        from ui.media_detail_dialog import MediaDetailDialog

        details = {
            "title": "Estreno",
            "release_date": "2026-05-14",
            "rating": 7.85,
            "genres": ["Acción", "Ciencia ficción", "", "Terror"],
            "overview": "Sinopsis externa",
            "trailer_url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        }
        dlg = MediaDetailDialog(
            {"title": "Estreno", "kind": "movie"},
            None,
            external_details=details,
        )
        self.assertEqual(dlg.title_label.text(), "Estreno")
        self.assertIn("Estreno 14/05/2026", dlg.meta_label.text())
        self.assertIn("★ 7.8", dlg.meta_label.text())
        self.assertEqual(dlg.overview_label.text(), "Sinopsis externa")
        self.assertTrue(dlg.btn_trailer.isEnabled())
        self.assertTrue(dlg.btn_play.isHidden())
        self.assertTrue(dlg.btn_folder.isHidden())
        self.assertTrue(dlg.btn_redownload_poster.isHidden())
        self.assertTrue(dlg.btn_move_library.isHidden())
        # Sin tráiler válido: botón deshabilitado y tooltip.
        dlg2 = MediaDetailDialog(
            {"title": "Sin tráiler"},
            None,
            external_details={"title": "Sin tráiler", "overview": ""},
        )
        self.assertFalse(dlg2.btn_trailer.isEnabled())
        self.assertEqual(dlg2.overview_label.text(), "Sin sinopsis disponible en TMDB.")
        dlg.deleteLater()
        dlg2.deleteLater()

    def test_details_ready_error_and_stale(self) -> None:
        from PySide6.QtGui import QImage

        from ui.media_detail_dialog import MediaDetailDialog

        dlg = MediaDetailDialog({"title": "Peli", "kind": "movie"}, None)
        img = QImage(20, 30, QImage.Format.Format_RGB32)
        img.fill(0xFF0000)
        details = {
            "title": "Peli TMDB",
            "year": 2020,
            "rating": 8.2,
            "runtime": 130,
            "genres": ["Drama", "Acción"],
            "overview": "Una sinopsis.",
            "trailer_url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        }
        dlg._on_details_ready(details, img, img)
        self.assertEqual(dlg.title_label.text(), "Peli TMDB")
        self.assertIn("2020", dlg.meta_label.text())
        self.assertIn("★ 8.2", dlg.meta_label.text())
        self.assertIn("2h 10min", dlg.meta_label.text())
        self.assertIn("Película", dlg.meta_label.text())
        self.assertEqual(dlg.overview_label.text(), "Una sinopsis.")
        self.assertTrue(dlg.btn_trailer.isEnabled())
        self.assertFalse(dlg.poster_label.pixmap().isNull())
        dlg._on_details_ready({"title": "X", "runtime": 45}, None, None)
        self.assertIn("45min", dlg.meta_label.text())
        dlg._on_details_ready({"error": "caída de red"}, None, None)
        self.assertIn("caída de red", dlg.overview_label.text())
        dlg._on_details_error("timeout")
        self.assertIn("timeout", dlg.overview_label.text())
        dlg._on_details_stale("interrupted")
        self.assertNotIn("Sesión de bóveda", dlg.overview_label.text())
        dlg._on_details_stale("stale")
        self.assertIn("Sesión de bóveda cambiada", dlg.overview_label.text())
        dlg.deleteLater()

    def test_actions_emit_signals(self) -> None:
        from PySide6.QtGui import QDesktopServices

        from ui.media_detail_dialog import MediaDetailDialog

        item = {"title": "Peli", "kind": "movie", "path": "/tmp/peli.mkv"}
        dlg = MediaDetailDialog(item, None)
        got: dict[str, object] = {}
        dlg.play_requested.connect(lambda it: got.setdefault("play", it))
        dlg.poster_redownload_requested.connect(lambda it: got.setdefault("redl", it))
        dlg.send_to_movies_requested.connect(lambda it: got.setdefault("movies", it))
        dlg.send_to_series_requested.connect(lambda it: got.setdefault("series", it))
        dlg.move_to_library_requested.connect(lambda it: got.setdefault("move", it))
        with mock.patch.object(dlg, "accept"):
            dlg._on_play()
            dlg._on_redownload()
            dlg._on_send_movies()
            dlg._on_send_series()
            dlg._on_move_to_library()
        self.assertEqual(set(got), {"play", "redl", "movies", "series", "move"})
        # Tráiler vacío no abre nada; con URL válida usa QDesktopServices.
        with mock.patch.object(QDesktopServices, "openUrl") as open_url:
            dlg._trailer_url = None
            dlg._on_trailer()
            open_url.assert_not_called()
            dlg._trailer_url = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
            dlg._on_trailer()
            open_url.assert_called_once()
        with mock.patch.object(QDesktopServices, "openUrl") as open_url:
            dlg._on_folder()
            open_url.assert_called_once()
        dlg.deleteLater()

    def test_fetch_thread_lifecycle_and_download(self) -> None:
        from PySide6.QtGui import QImage

        from ui.media_detail_dialog import MediaDetailFetchThread

        store = SimpleNamespace(is_available=True, is_fresh=lambda gen: True)
        snap = SimpleNamespace(key="k", generation=1)
        tmdb = SimpleNamespace(store=store, snapshot=snap)
        thread = MediaDetailFetchThread(tmdb, "movie", "Peli", 2020)
        self.assertFalse(thread.is_aborted())
        self.assertEqual(thread._abort_reason(), "interrupted")
        thread.abort()
        self.assertTrue(thread.is_aborted())
        self.assertEqual(thread._abort_reason(), "interrupted")
        locked = MediaDetailFetchThread(
            SimpleNamespace(
                store=SimpleNamespace(is_available=False, is_fresh=lambda g: False), snapshot=snap
            ),
            "movie",
            "Peli",
        )
        self.assertEqual(locked._abort_reason(), "locked")
        # run sin tmdb emite error.
        errors: list[str] = []
        empty = MediaDetailFetchThread(None, "movie", "Peli")
        empty.error.connect(errors.append)
        empty.run()
        self.assertEqual(errors, ["Sin cliente TMDB"])
        # _download_image: URL no permitida devuelve None sin red.
        self.assertIsNone(thread._download_image("https://evil.example/x.jpg", (10, 10)))
        self.assertIsNone(thread._download_image(None, (10, 10)))
        # run completo con cliente mockeado.
        ready: list[tuple] = []
        fake_client = mock.MagicMock()
        fake_client.find_details.return_value = {
            "title": "Peli",
            "poster_url": None,
            "backdrop_url": None,
        }
        t2 = MediaDetailFetchThread(tmdb, "movie", "Peli", 2020)
        t2.ready.connect(lambda *a: ready.append(a))
        with mock.patch("ui.media_detail_dialog.TMDBClient", return_value=fake_client):
            t2.run()
        self.assertEqual(len(ready), 1)
        self.assertEqual(ready[0][0]["title"], "Peli")
        # Error del cliente → señal error.
        errs: list[str] = []
        t3 = MediaDetailFetchThread(tmdb, "movie", "Peli")
        t3.error.connect(errs.append)
        bad_client = mock.MagicMock()
        bad_client.find_details.side_effect = RuntimeError("fallo red")
        with mock.patch("ui.media_detail_dialog.TMDBClient", return_value=bad_client):
            t3.run()
        self.assertEqual(errs, ["fallo red"])
        # Descarga válida con open_allowed_url mockeado.
        data = b"not-an-image"
        resp = mock.MagicMock()
        resp.status = 200
        resp.__enter__.return_value = resp
        with (
            mock.patch("ui.media_detail_dialog.is_allowed_image_url", return_value=True),
            mock.patch("core.http_body.open_allowed_url", return_value=resp),
            mock.patch("core.http_body.read_body_bounded", return_value=data),
        ):
            self.assertIsNone(
                thread._download_image("https://image.tmdb.org/t/p/w500/x.jpg", (10, 10))
            )
        # Imagen real decodificada y escalada.
        from PySide6.QtCore import QBuffer, QIODevice

        img = QImage(100, 150, QImage.Format.Format_RGB32)
        img.fill(0x00FF00)
        buf = QBuffer()
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        img.save(buf, "PNG")
        png = bytes(buf.data())
        resp2 = mock.MagicMock()
        resp2.status = 200
        resp2.__enter__.return_value = resp2
        with (
            mock.patch("ui.media_detail_dialog.is_allowed_image_url", return_value=True),
            mock.patch("core.http_body.open_allowed_url", return_value=resp2),
            mock.patch("core.http_body.read_body_bounded", return_value=png),
        ):
            out = thread._download_image("https://image.tmdb.org/t/p/w500/x.jpg", (30, 45))
        self.assertIsNotNone(out)
        assert out is not None
        self.assertLessEqual(out.width(), 30)
        self.assertLessEqual(out.height(), 45)

    def test_abort_fetch_on_close(self) -> None:
        from ui.media_detail_dialog import MediaDetailDialog

        dlg = MediaDetailDialog({"title": "Peli"}, None)
        fake_thread = mock.MagicMock()
        dlg._fetch_thread = fake_thread
        dlg._abort_fetch()
        fake_thread.abort.assert_called_once()
        fake_thread.setParent.assert_called_once_with(None)
        dlg._abort_fetch()
        dlg.deleteLater()


if __name__ == "__main__":
    unittest.main()
