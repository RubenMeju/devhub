"""Tests directos de los mixins de Ocio y sus workers (Fase 3, 2026-12).

Hasta aquí ocio_posters/ocio_music/ocio_send/ocio_workers solo se
cubrían indirectamente vía OcioTab (8-28%). Aquí se ejercitan método a
método sobre una pestaña real offscreen con temporales, mockeando solo
colaboradores externos (QMessageBox, hilos de red, contexto TMDB).
Los workers QThread se ejecutan con run() síncrono: las señales se
entregan directas en el mismo hilo.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class _OcioTabFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def _pump(self) -> None:
        self._app.processEvents()
        self._app.processEvents()

    def _make_tab(self, tmp: str, media_extra: dict | None = None):
        from core.media_manager import MediaManager
        from ui.ocio_tab import OcioTab

        root = Path(tmp)
        media = {
            "movies_folder": str(root / "pelis"),
            "series_folder": str(root / "series"),
            "download_folders": [str(root / "dl")],
            "scan_on_startup": False,
        }
        media.update(media_extra or {})
        tab = OcioTab(config={"media": media})
        tab._media_manager = MediaManager(str(root / "history.json"))

        def _cleanup() -> None:
            try:
                tab.cleanup()
            except Exception:
                pass
            tab.deleteLater()
            self._pump()

        self.addCleanup(_cleanup)
        return tab


class PostersMixinTests(_OcioTabFixture):
    def test_tmdb_status_message(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            self.assertIn("No hay clave", tab._tmdb_status_message("missing"))
            self.assertIn("Bóveda bloqueada", tab._tmdb_status_message("locked"))
            self.assertIn("Bóveda bloqueada", tab._tmdb_status_message("otra"))

    def test_invalidate_home_posters(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            calls: list[str] = []

            class FakeService:
                def invalidate(self, path: str) -> None:
                    if path == "/bad.jpg":
                        raise ValueError("boom")
                    calls.append(path)

            tab._image_service = FakeService()  # type: ignore[misc]
            tab._invalidate_home_posters(["/a.jpg", None, "", 123, "/bad.jpg", "/b.jpg"])
            self.assertEqual(calls, ["/a.jpg", "/b.jpg"])
            tab._image_service = None  # type: ignore[misc]
            tab._invalidate_home_posters(["/a.jpg"])  # no-op, no lanza

    def test_is_poster_download_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            dl = Path(tmp) / "dl"
            dl.mkdir()
            tab._poster_download_roots = [os.path.realpath(str(dl))]
            self.assertTrue(tab._is_poster_download_path(str(dl / "p.mkv")))
            self.assertFalse(tab._is_poster_download_path(str(Path(tmp) / "fuera.mkv")))
            self.assertFalse(tab._is_poster_download_path(None))
            self.assertFalse(tab._is_poster_download_path(""))
            tab._poster_download_roots = []
            self.assertFalse(tab._is_poster_download_path(str(dl / "p.mkv")))

    def test_on_poster_progress_updates_label(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            long_title = "Titulo" * 10
            tab._on_poster_progress(2, 5, long_title)
            self.assertTrue(tab.scan_label.text().startswith("Descargando 2/5 · "))
            self.assertIn("…", tab.scan_label.text())
            self.assertEqual(tab.scan_label.toolTip(), long_title)

    def test_redownload_without_tmdb_context_informs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            tab._redownload_thread = None
            with (
                mock.patch.object(tab, "_tmdb_context_or_none", return_value=(None, "locked")),
                mock.patch("ui.ocio_posters.QMessageBox") as box,
            ):
                tab._on_redownload_poster({"id": "x"})
            box.information.assert_called_once()
            self.assertIn("Bóveda bloqueada", box.information.call_args[0][2])
            self.assertIsNone(getattr(tab, "_redownload_thread", None))

    def test_redownload_finished_invalid_result_and_fallback_item(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            seen: list = []
            with mock.patch.object(
                tab,
                "_apply_redownload_result",
                side_effect=lambda item, result: seen.append((item, result)),
            ):
                tab._on_redownload_finished("no-dict", {"id": "m1"})
                tab._redownload_item = {"id": "stored"}
                tab._on_redownload_finished({"downloaded": True})
            self.assertEqual(seen[0], ({"id": "m1"}, {"error": "Resultado no válido."}))
            self.assertEqual(seen[1], ({"id": "stored"}, {"downloaded": True}))

    def test_redownload_thread_finished_clears_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            tab._redownload_thread = object()  # type: ignore[misc]
            tab._redownload_item = {"id": "x"}
            tab._on_redownload_thread_finished()
            self.assertIsNone(tab._redownload_thread)
            self.assertIsNone(tab._redownload_item)

    def test_apply_redownload_error_stale_vs_warning(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            item = {"id": "m1", "kind": "movie"}
            with mock.patch("ui.ocio_posters.QMessageBox") as box:
                tab._apply_redownload_result(item, {"error": "sesión caducada", "stale": True})
                box.information.assert_called_once()
                box.warning.assert_not_called()
            with mock.patch("ui.ocio_posters.QMessageBox") as box:
                tab._apply_redownload_result(item, {"error": "red caída"})
                box.warning.assert_called_once()
                box.information.assert_not_called()

    def test_apply_redownload_downloaded_movie_refreshes_grid(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            item = {"id": "m1", "kind": "movie", "poster": "/tmp/p.jpg"}
            tab.movies_grid._all_items = [dict(item)]
            with mock.patch("ui.ocio_posters.QMessageBox") as box:
                tab._apply_redownload_result(item, {"downloaded": True})
            box.information.assert_called_once()
            self.assertIn("Póster actualizado", box.information.call_args[0][2])

    def test_on_poster_completed_closing_is_noop(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            with (
                mock.patch.object(tab, "_is_closing", return_value=True),
                mock.patch.object(tab, "_set_scan_spinning") as spin,
            ):
                tab._on_poster_completed({"movies": []})
            spin.assert_not_called()

    def test_on_poster_completed_restores_ui(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            with (
                mock.patch.object(tab, "_is_closing", return_value=False),
                mock.patch("ui.ocio_posters.QMessageBox") as box,
            ):
                tab._on_poster_completed(
                    {"movies": [], "series": [], "downloaded": [], "errors": []}
                )
            self.assertTrue(tab.btn_posters.isEnabled())
            box.information.assert_called_once()

    def test_redownload_poster_starts_thread_when_context_ok(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            tab._worker_registry = None
            tab._redownload_thread = None
            tmdb = SimpleNamespace(snapshot=object(), store=object())
            with (
                mock.patch.object(tab, "_tmdb_context_or_none", return_value=(tmdb, "ok")),
                mock.patch("ui.ocio_posters._SinglePosterThread") as thread_cls,
            ):
                tab._on_redownload_poster({"id": "m1"})
                thread_cls.assert_called_once()
                thread_cls.return_value.start.assert_called_once()
                self.assertIs(tab._redownload_thread, thread_cls.return_value)

    def test_apply_redownload_seasons_downloaded_refreshes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            item = {"seasons": {}, "title": "Serie", "poster": "/x.jpg"}
            with (
                mock.patch.object(tab, "_refresh_series_grid") as refresh,
                mock.patch.object(tab, "_refresh_home") as home,
                mock.patch("ui.ocio_posters.QMessageBox") as box,
            ):
                tab._apply_redownload_result(item, {"downloaded": True})
            refresh.assert_called_once()
            home.assert_called_once()
            box.information.assert_called_once()

    def test_download_missing_posters_starts_batch_thread(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            tab._worker_registry = None
            tab._poster_thread = None

            class FakeDialog:
                def __init__(self, *a, **k):
                    pass

                def exec(self):
                    return True

                def selections(self):
                    return {"movies": True, "series": False, "downloads": False}

            tmdb = SimpleNamespace(snapshot=object(), store=object())
            with (
                mock.patch.object(tab, "_tmdb_context_or_none", return_value=(tmdb, "ok")),
                mock.patch("ui.poster_dialog.PosterDownloadDialog", FakeDialog),
                mock.patch("ui.ocio_posters.PosterDownloaderThread") as thread_cls,
            ):
                tab._download_missing_posters()
                thread_cls.assert_called_once()
                self.assertEqual(thread_cls.call_args.kwargs["kinds"], ["movie"])
                thread_cls.return_value.start.assert_called_once()
            self.assertFalse(tab.btn_posters.isEnabled())


class MusicMixinTests(_OcioTabFixture):
    def _audio(self, tmp: str, name: str) -> str:
        path = Path(tmp) / name
        path.write_bytes(b"audio")
        return str(path)

    def test_artist_all_tracks_order_and_filter(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            a = self._audio(tmp, "a.mp3")
            b = self._audio(tmp, "b.mp3")
            c = self._audio(tmp, "c.mp3")
            artist = {
                "albums": [
                    {"tracks": [{"path": a}, "basura", {"path": ""}, {"x": 1}]},
                    "no-dict",
                    {"tracks": [{"path": b}]},
                ],
                "loose_tracks": [{"path": c}, None],
            }
            paths = [t["path"] for t in tab._artist_all_tracks(artist)]
            self.assertEqual(paths, [a, b, c])
            self.assertEqual(tab._artist_all_tracks({}), [])

    def test_find_music_group_for(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            g1 = {"rel_dir": "Rock", "tracks": [{"path": "/a.mp3"}]}
            g2 = {"rel_dir": "Jazz", "tracks": [{"path": "/b.mp3"}]}
            tab._music_groups = [g1, "basura", g2]
            self.assertIs(tab._find_music_group_for({"rel_dir": "Jazz"}), g2)
            self.assertIs(tab._find_music_group_for({"path": "/a.mp3"}), g1)
            self.assertIsNone(tab._find_music_group_for({"path": "/zz.mp3"}))

    def test_enqueue_track_requires_file_and_dedupes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            a = self._audio(tmp, "a.mp3")
            tab._music_queue = []
            self.assertTrue(tab._enqueue_track({"path": a}, notify=False))
            self.assertFalse(tab._enqueue_track({"path": a}, notify=False))
            self.assertFalse(tab._enqueue_track({"path": "/nope.mp3"}, notify=False))
            self.assertFalse(tab._enqueue_track({}, notify=False))
            self.assertEqual(len(tab._music_queue), 1)

    def test_enqueue_artist_and_folder_kinds(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            a = self._audio(tmp, "a.mp3")
            b = self._audio(tmp, "b.mp3")
            tab._music_queue = []
            tab._on_music_enqueue(
                {
                    "kind": "musicartist",
                    "albums": [{"tracks": [{"path": a}]}],
                    "loose_tracks": [{"path": b}],
                }
            )
            self.assertEqual(len(tab._music_queue), 2)
            tab._on_music_enqueue({"kind": "musicdir", "tracks": [{"path": a}, {"path": b}]})
            # Duplicadas: no crece.
            self.assertEqual(len(tab._music_queue), 2)

    def test_play_music_artist_no_tracks_informs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            tab._music_queue = []
            with mock.patch("ui.music_controller.QMessageBox") as box:
                tab._play_music_artist({"albums": []})
            box.information.assert_called_once()
            self.assertEqual(tab._music_queue, [])

    def test_play_music_artist_sets_queue(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            a = self._audio(tmp, "a.mp3")
            b = self._audio(tmp, "b.mp3")
            played: list = []
            with mock.patch.object(tab, "_play_item", side_effect=lambda it: played.append(it)):
                tab._play_music_artist({"albums": [{"tracks": [{"path": a}, {"path": b}]}]})
            self.assertEqual([t["path"] for t in tab._music_queue], [a, b])
            self.assertTrue(tab._music_queue_active)
            self.assertEqual(tab._music_queue_pos, 0)
            self.assertEqual([p["path"] for p in played], [a])

    def test_play_music_track_single_and_group(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            a = self._audio(tmp, "a.mp3")
            b = self._audio(tmp, "b.mp3")
            tab._music_groups = [{"rel_dir": "Rock", "tracks": [{"path": a}, {"path": b}]}]
            played: list = []
            with mock.patch.object(tab, "_play_item", side_effect=lambda it: played.append(it)):
                tab._play_music_track({"path": b, "rel_dir": "Rock"})
                self.assertEqual(len(tab._music_queue), 2)
                self.assertEqual(tab._music_queue_pos, 1)
                tab._play_music_track({"path": a})
            self.assertEqual([p["path"] for p in played], [b, a])

    def test_advance_music_queue(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            a = self._audio(tmp, "a.mp3")
            b = self._audio(tmp, "b.mp3")
            played: list = []
            tab._music_queue = [{"path": a}, {"path": b}]
            tab._music_queue_pos = 0
            tab._music_queue_active = True
            with mock.patch.object(tab, "_play_item", side_effect=lambda it: played.append(it)):
                self.assertTrue(tab._advance_music_queue())
                self.assertEqual(tab._music_queue_pos, 1)
                self.assertFalse(tab._advance_music_queue())
            self.assertFalse(tab._music_queue_active)
            self.assertEqual(tab._music_queue_pos, -1)
            self.assertEqual([p["path"] for p in played], [b])
            self.assertFalse(tab._advance_music_queue())


class SendMixinTests(_OcioTabFixture):
    def _existing_file(self, tmp: str, name: str = "peli.mkv") -> Path:
        path = Path(tmp) / name
        path.write_bytes(b"video")
        return path

    def test_send_busy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            tab._copy_thread = None
            tab._copy_series_thread = None
            tab._move_thread = None
            self.assertFalse(tab._send_busy())
            running = SimpleNamespace(isRunning=lambda: True)
            tab._copy_thread = running  # type: ignore[misc]
            with mock.patch("ui.ocio_send.QMessageBox") as box:
                self.assertTrue(tab._send_busy())
            box.information.assert_called_once()
            tab._copy_thread = None
            tab._move_thread = running  # type: ignore[misc]
            with mock.patch("ui.ocio_send.QMessageBox") as box:
                self.assertTrue(tab._send_busy())
            box.information.assert_called_once()
            self.assertEqual(box.information.call_args[0][1], "Mover")

    def test_send_download_rejected_while_move_running(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            src = self._existing_file(tmp)
            tab._move_thread = SimpleNamespace(isRunning=lambda: True)  # type: ignore[misc]
            with mock.patch("ui.ocio_send.QMessageBox") as box:
                tab._on_send_download({"path": str(src)}, "movies")
            box.information.assert_called_once()
            self.assertEqual(box.information.call_args[0][1], "Mover")

    def test_on_send_download_missing_file_informs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            with mock.patch("ui.ocio_send.QMessageBox") as box:
                tab._on_send_download({"path": "/no/existe.mkv"}, "movies")
            box.information.assert_called_once()
            self.assertIn("ya no existe", box.information.call_args[0][2])

    def test_on_send_download_without_dest_folder(self) -> None:
        from PySide6.QtWidgets import QMessageBox as _RealBox

        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp, {"movies_folder": ""})
            src = self._existing_file(tmp)
            with (
                mock.patch.object(tab, "_open_settings") as open_settings,
                mock.patch("ui.ocio_send.QMessageBox") as box,
            ):
                # La comparación de producción es contra
                # QMessageBox.StandardButton del módulo parcheado.
                box.StandardButton.Yes = _RealBox.StandardButton.Yes
                box.StandardButton.No = _RealBox.StandardButton.No
                box.question.return_value = _RealBox.StandardButton.No
                tab._on_send_download({"path": str(src)}, "movies")
                open_settings.assert_not_called()
                box.question.return_value = _RealBox.StandardButton.Yes
                tab._on_send_download({"path": str(src)}, "movies")
                open_settings.assert_called_once()

    def test_on_send_download_done_rescans(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            tab._copy_thread = object()  # type: ignore[misc]
            with (
                mock.patch.object(tab, "_is_closing", return_value=False),
                mock.patch.object(tab, "_start_scan", return_value=True) as scan,
                mock.patch("ui.ocio_send.QMessageBox") as box,
            ):
                tab._on_send_download_done("/lib/Peli.mkv", "películas")
            self.assertIsNone(tab._copy_thread)
            box.information.assert_called_once()
            self.assertIn("Copiado a películas: Peli.mkv", box.information.call_args[0][2])
            scan.assert_called_once()

    def test_on_send_download_failed_warns(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            tab._copy_thread = object()  # type: ignore[misc]
            with (
                mock.patch.object(tab, "_is_closing", return_value=False),
                mock.patch.object(tab, "_refresh_home") as refresh,
                mock.patch("ui.ocio_send.QMessageBox") as box,
            ):
                tab._on_send_download_failed("sin espacio")
            self.assertIsNone(tab._copy_thread)
            box.warning.assert_called_once()
            refresh.assert_called_once()

    def test_on_send_show_without_episodes_informs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            with mock.patch("ui.ocio_send.QMessageBox") as box:
                tab._on_send_show({"seasons": {}})
            box.information.assert_called_once()
            self.assertIn("No hay episodios", box.information.call_args[0][2])

    def test_on_send_show_progress_label(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            tab._on_send_show_progress(1, 3, "EpisodioLargo" * 5)
            self.assertTrue(tab.scan_label.text().startswith("Copiando serie 1/3 · "))

    def test_on_send_show_done_cancelled_skips_delete_prompt(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            tab._copy_series_thread = object()  # type: ignore[misc]
            with (
                mock.patch.object(tab, "_is_closing", return_value=False),
                mock.patch.object(tab, "_start_scan", return_value=True),
                mock.patch.object(tab, "_ask_delete_sources") as ask,
                mock.patch("ui.ocio_send.QMessageBox") as box,
            ):
                tab._on_send_show_done({"cancelled": True, "copied": []})
            box.information.assert_called_once()
            ask.assert_not_called()

    def _fake_message_box(self, clicked_index: int):
        """QMessageBox falso: botones keep/files/all como centinelas."""
        keep, files, all_ = object(), object(), object()
        buttons = [keep, files, all_]

        class FakeBox:
            ButtonRole = SimpleNamespace(AcceptRole=0, DestructiveRole=1)
            Icon = SimpleNamespace(Question=2)

            def __init__(self, *a, **k):
                self._clicked = buttons[clicked_index]

            def setWindowTitle(self, *a):
                pass

            def setText(self, *a):
                pass

            def setIcon(self, *a):
                pass

            def addButton(self, *a):
                return buttons.pop(0)

            def setDefaultButton(self, *a):
                pass

            def exec(self):
                return 0

            def clickedButton(self):
                return self._clicked

        return FakeBox, buttons

    def test_on_send_download_starts_copy_thread(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            src = self._existing_file(tmp)
            dest = str(Path(tmp) / "pelis")
            tab._copy_thread = None
            with (
                mock.patch("ui.ocio_send._CopyDownloadThread") as thread_cls,
                mock.patch.object(tab, "_track_worker", return_value=True),
            ):
                tab._on_send_download({"path": str(src)}, "movies")
                thread_cls.assert_called_once_with(str(src), dest, parent=tab)
                thread_cls.return_value.start.assert_called_once()
                self.assertIs(tab._copy_thread, thread_cls.return_value)

    def test_on_send_show_starts_series_thread(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            ep = self._existing_file(tmp, "S01E01.mkv")
            tab._copy_thread = None
            tab._copy_series_thread = None
            show = {"title": "Serie X", "seasons": {1: [{"path": str(ep)}]}}
            with (
                mock.patch("ui.ocio_send._CopySeriesThread") as thread_cls,
                mock.patch.object(tab, "_track_worker", return_value=True),
            ):
                tab._on_send_show(show)
                thread_cls.assert_called_once()
                thread_cls.return_value.start.assert_called_once()
                self.assertIs(tab._copy_series_thread, thread_cls.return_value)

    def test_ask_delete_sources_keep_is_noop(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            fake_box, _btns = self._fake_message_box(0)
            with (
                mock.patch("ui.ocio_send.QMessageBox", fake_box),
                mock.patch("core.downloads_service.delete_copied_sources") as delete,
            ):
                tab._ask_delete_sources("Serie", "/lib/Serie", [("/dl/e.mkv", "/lib/e.mkv")], [])
            delete.assert_not_called()

    def test_ask_delete_sources_files_deletes_via_service(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            dl = Path(tmp) / "dl"
            dl.mkdir(exist_ok=True)
            ep = dl / "e1.mkv"
            ep.write_bytes(b"video")
            fake_box, _btns = self._fake_message_box(1)
            fake_box.information = mock.Mock()  # type: ignore[attr-defined]
            with (
                mock.patch("ui.ocio_send.QMessageBox", fake_box),
                mock.patch.object(tab, "_start_scan", return_value=True) as scan,
            ):
                tab._ask_delete_sources(
                    "Serie", "/lib/Serie", [(str(ep), "/lib/Serie/T1/e1.mkv")], []
                )
            self.assertFalse(ep.exists())
            scan.assert_called_once()


class WorkersTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def test_single_poster_thread_movie_and_show(self) -> None:
        from ui.ocio_workers import _SinglePosterThread

        results: list = []
        with mock.patch(
            "core.poster_downloader.PosterDownloader._download_single_poster",
            return_value={"downloaded": True},
        ) as single:
            thread = _SinglePosterThread({"id": "1"}, object(), object())
            thread.finished_result.connect(results.append)
            thread.run()
            single.assert_called_once()
        self.assertEqual(results, [{"downloaded": True}])

        results.clear()
        with mock.patch(
            "core.poster_downloader.PosterDownloader._download_show_poster",
            return_value={"downloaded": True},
        ) as show:
            thread = _SinglePosterThread(
                {"seasons": {}, "show_key": "k", "title": "T"}, object(), object()
            )
            thread.finished_result.connect(results.append)
            thread.run()
            show.assert_called_once()
        self.assertEqual(results, [{"downloaded": True}])

    def test_single_poster_thread_exception_becomes_error_dict(self) -> None:
        from ui.ocio_workers import _SinglePosterThread

        results: list = []
        with mock.patch(
            "core.poster_downloader.PosterDownloader._download_single_poster",
            side_effect=RuntimeError("red caída"),
        ):
            thread = _SinglePosterThread({"id": "1"}, object(), object())
            thread.finished_result.connect(results.append)
            thread.run()
        self.assertEqual(results, [{"error": "red caída"}])

    def test_novedades_cancelled_emits_nothing(self) -> None:
        from ui.ocio_workers import _NovedadesFetchThread

        ready: list = []
        thread = _NovedadesFetchThread(None)
        thread.ready.connect(ready.append)
        thread.cancel()
        thread.run()
        self.assertEqual(ready, [])

    def test_novedades_fallback_filters_non_dicts(self) -> None:
        from ui.ocio_workers import _NovedadesFetchThread

        ready: list = []
        thread = _NovedadesFetchThread(object())
        thread.ready.connect(ready.append)
        with (
            mock.patch("core.tmdb_provider.resolve_tmdb_context", return_value=None),
            mock.patch(
                "core.tmdb_novedades.refresh_novedades", side_effect=RuntimeError("sin red")
            ),
            mock.patch(
                "core.tmdb_novedades.load_cached_novedades",
                return_value=[{"id": 1}, "basura", {"id": 2}],
            ),
        ):
            thread.run()
        self.assertEqual(ready, [[{"id": 1}, {"id": 2}]])

    def test_copy_download_thread_success(self) -> None:
        from ui.ocio_workers import _CopyDownloadThread

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "peli.mkv"
            src.write_bytes(b"x")
            dest_dir = root / "destino"
            done: list = []
            failed: list = []
            thread = _CopyDownloadThread(str(src), str(dest_dir))
            thread.done.connect(done.append)
            thread.failed.connect(failed.append)
            thread.run()
            self.assertEqual(failed, [])
            self.assertEqual(len(done), 1)
            self.assertTrue(Path(done[0]).is_file())

    def test_copy_download_thread_cancelled_and_missing(self) -> None:
        from ui.ocio_workers import _CopyDownloadThread

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "peli.mkv"
            src.write_bytes(b"x")
            dest_dir = root / "destino"
            cancelled: list = []
            thread = _CopyDownloadThread(str(src), str(dest_dir))
            thread.cancelled.connect(lambda: cancelled.append(True))
            thread.cancel()
            thread.run()
            self.assertEqual(cancelled, [True])
            self.assertFalse((dest_dir / "peli.mkv").exists())

            failed: list = []
            thread2 = _CopyDownloadThread(str(root / "nope.mkv"), str(dest_dir))
            thread2.failed.connect(failed.append)
            thread2.run()
            self.assertEqual(len(failed), 1)
            self.assertIn("ya no existe", failed[0])

    def test_copy_series_thread_success_and_failure(self) -> None:
        from ui.ocio_workers import _CopySeriesThread

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dl = root / "dl"
            dl.mkdir()
            ep = dl / "S01E01.mkv"
            ep.write_bytes(b"x")
            done: list = []
            failed: list = []
            progress: list = []
            thread = _CopySeriesThread(
                "Serie", [{"path": str(ep), "season": 1}], str(root / "series")
            )
            thread.done.connect(done.append)
            thread.failed.connect(failed.append)
            thread.progress.connect(lambda *a: progress.append(a))
            thread.run()
            self.assertEqual(failed, [])
            self.assertEqual(len(done), 1)
            self.assertEqual(done[0]["show_title"], "Serie")
            self.assertEqual(len(done[0]["copied"]), 1)
            self.assertTrue(progress)

            failed.clear()
            thread2 = _CopySeriesThread("Serie", [], str(root / "series"))
            thread2.failed.connect(failed.append)
            thread2.run()
            self.assertEqual(len(failed), 1)
            self.assertIn("No hay episodios", failed[0])


if __name__ == "__main__":
    unittest.main()
