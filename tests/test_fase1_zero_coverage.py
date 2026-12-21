"""Fase 1 (auditoría 2026-12): cobertura real de los módulos que la
suite rápida dejaba al 0 % — latency_probe, diálogos de logs/música/
series/atajos y el diálogo de actualización.

Los diálogos se construyen de verdad (sin Mock de la clase bajo test);
solo se sustituyen colaboradores externos (subprocess de Docker,
red/probe_tcp, QDesktopServices). ``singleinstance`` queda fuera a
propósito: su suite es lenta por colisión de socket global bajo xdist
(ver SLOW_CLASSES en conftest.py).
"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class _QtBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])


class NetLatencyTests(_QtBase):
    def test_invalid_interval_timeout_fall_back(self) -> None:
        from ui.latency_probe import PROBE_INTERVAL_S, LatencyProbe

        probe = LatencyProbe("h", 443, interval_s="basura", timeout_s=None)
        self.assertEqual(probe._interval, PROBE_INTERVAL_S)
        self.assertEqual(probe._timeout, 1.0)
        self.assertFalse(probe.is_paused)

    def test_pause_resume_stop_without_starting(self) -> None:
        from ui.latency_probe import LatencyProbe

        probe = LatencyProbe("h", 443)
        probe.pause()
        self.assertTrue(probe.is_paused)
        probe.resume()
        self.assertFalse(probe.is_paused)
        probe.stop()  # hilo nunca arrancado: no debe colgar ni lanzar

    def test_run_emits_probe_result_once_then_stops(self) -> None:
        from ui.latency_probe import LatencyProbe

        probe = LatencyProbe("example.com", 443, interval_s=60)
        seen: list = []
        probe.latency_ready.connect(seen.append)

        def fake_probe(host, port, timeout):  # noqa: ANN001
            probe._stop_event.set()
            return (12.5, None)

        with mock.patch("core.netstats.probe_tcp", side_effect=fake_probe):
            probe.run()
        self.assertEqual(seen, [12.5])

    def test_run_probe_exception_emits_none(self) -> None:
        from ui.latency_probe import LatencyProbe

        probe = LatencyProbe("example.com", 443, interval_s=60)
        seen: list = []
        probe.latency_ready.connect(seen.append)

        def boom(host, port, timeout):  # noqa: ANN001
            probe._stop_event.set()
            raise OSError("sin ruta")

        with mock.patch("core.netstats.probe_tcp", side_effect=boom):
            probe.run()
        self.assertEqual(seen, [None])

    def test_run_paused_never_probes(self) -> None:
        # OJO (re-auditoría): la versión anterior lanzaba AssertionError
        # desde el mock, pero LatencyProbe.run captura Exception — el
        # test pasaba aunque sondeara. Ahora se cuentan llamadas.
        from ui.latency_probe import LatencyProbe

        probe = LatencyProbe("example.com", 443)
        probe.pause()
        probe._stop_event.set()
        with mock.patch("core.netstats.probe_tcp") as probe_tcp:
            probe.run()
        probe_tcp.assert_not_called()


class ShortcutsHelpTests(_QtBase):
    def test_table_lists_every_registered_shortcut(self) -> None:
        from PySide6.QtWidgets import QTableWidget

        from ui.shortcuts import shortcut_list
        from ui.shortcuts_help_dialog import ShortcutsHelpDialog

        dialog = ShortcutsHelpDialog()
        tables = dialog.findChildren(QTableWidget)
        self.assertEqual(len(tables), 1)
        entries = shortcut_list()
        self.assertEqual(tables[0].rowCount(), len(entries))
        self.assertGreater(len(entries), 0)
        self.assertEqual(tables[0].item(0, 0).text(), entries[0]["sequence"])
        self.assertEqual(tables[0].item(0, 1).text(), entries[0]["description"])
        self.assertIn("Atajos", dialog.windowTitle())

    def test_show_helper_never_raises(self) -> None:
        from ui import shortcuts_help_dialog as mod

        with mock.patch.object(
            mod.ShortcutsHelpDialog, "exec", return_value=0) as exec_mock:
            mod.show_shortcuts_help(None)
        exec_mock.assert_called_once()


class DockerLogsDialogTests(_QtBase):
    def _dialog(self):
        from ui.docker_logs_dialog import DockerLogsDialog

        return DockerLogsDialog("web", tail=50)

    def test_initial_state(self) -> None:
        dialog = self._dialog()
        self.assertIn("web", dialog.windowTitle())
        self.assertTrue(dialog.text.isReadOnly())
        self.assertEqual(dialog.text.toPlainText(), "Cargando logs…")

    def test_finished_ok_renders_output_and_message(self) -> None:
        dialog = self._dialog()
        dialog._on_logs_finished(
            {"ok": True, "output": "linea1\nlinea2", "message": "listo"})
        self.assertEqual(dialog.text.toPlainText(), "linea1\nlinea2")
        self.assertEqual(dialog.status_label.text(), "listo")
        self.assertTrue(dialog.btn_refresh.isEnabled())

    def test_finished_error_keeps_text_and_shows_message(self) -> None:
        dialog = self._dialog()
        dialog._on_logs_finished({"ok": False, "message": "fallo docker"})
        self.assertEqual(dialog.text.toPlainText(), "Cargando logs…")
        self.assertEqual(dialog.status_label.text(), "fallo docker")

    def test_set_known_and_copy_to_clipboard(self) -> None:
        from PySide6.QtWidgets import QApplication

        dialog = self._dialog()
        dialog.set_known(["web", "db"])
        self.assertEqual(dialog._known, {"web", "db"})
        dialog.set_known(None)
        self.assertIsNone(dialog._known)
        dialog.text.setPlainText("para copiar")
        dialog._copy_to_clipboard()
        clipboard = QApplication.clipboard()
        self.assertIsNotNone(clipboard)
        self.assertEqual(clipboard.text(), "para copiar")

    def test_refresh_starts_worker_with_known_and_tail(self) -> None:
        dialog = self._dialog()
        dialog.set_known(["web"])
        fake = mock.MagicMock()

        class _FakeWorker:
            def __init__(self, action, name, known=None, parent=None, tail=None):
                fake.action, fake.name = action, name
                fake.known, fake.tail = known, tail
                self.action_finished = mock.MagicMock()
                self.finished = mock.MagicMock()
                fake.instance = self

            def connect(self, *a, **k):  # noqa: ANN002, ANN003
                pass

            def start(self):
                fake.started = True

        # DockerActionWorker es Signal-denso; basta verificar la llamada.
        with mock.patch(
            "core.docker_actions.DockerActionWorker", _FakeWorker):
            dialog.refresh_logs()
        self.assertEqual(fake.action, "logs")
        self.assertEqual(fake.name, "web")
        self.assertEqual(fake.known, {"web"})
        self.assertEqual(fake.tail, 50)
        self.assertTrue(fake.started)

    def test_close_detaches_running_worker(self) -> None:
        from PySide6.QtGui import QCloseEvent

        from ui.docker_logs_dialog import _DETACHED_WORKERS

        dialog = self._dialog()
        fake_worker = mock.MagicMock()
        fake_worker.isRunning.return_value = True
        release_callbacks: list = []
        fake_worker.finished.connect.side_effect = release_callbacks.append
        dialog._worker = fake_worker
        dialog.closeEvent(QCloseEvent())
        self.assertIn(fake_worker, _DETACHED_WORKERS)
        fake_worker.setParent.assert_called_once_with(None)
        # Al terminar el worker, el callback de release lo libera.
        self.assertEqual(len(release_callbacks), 1)
        release_callbacks[0]()
        self.assertNotIn(fake_worker, _DETACHED_WORKERS)


def _track(path: str, title: str = "Canción") -> dict:
    return {"path": path, "title": title, "artist": "Artista",
            "track_no": 3}


class MusicDialogsTests(_QtBase):
    def test_artist_dialog_emits_play_and_enqueue(self) -> None:
        from ui.music_artist_dialog import MusicArtistDialog

        artist = {
            "title": "Cantante X",
            "subtitle": "2 álbumes",
            "albums": [{"title": "Álbum A", "album_year": 2021,
                        "tracks": [_track("/m/a1.mp3")]}],
            "loose_tracks": [_track("/m/suelta.mp3")],
        }
        dialog = MusicArtistDialog(artist, watched_paths={"/m/a1.mp3"})
        played: list[dict] = []
        enqueued: list[dict] = []
        dialog.play_artist_requested.connect(played.append)
        dialog.enqueue_requested.connect(enqueued.append)
        dialog.btn_play_all.click()
        dialog.btn_enqueue_all.click()
        self.assertEqual(played[0]["title"], "Cantante X")
        self.assertEqual(enqueued[0]["title"], "Cantante X")

    def test_artist_dialog_empty(self) -> None:
        from ui.music_artist_dialog import MusicArtistDialog

        dialog = MusicArtistDialog({"title": "Vacío"})
        labels = [w.text() for w in dialog.findChildren(
            type(dialog.btn_play_all))]
        self.assertTrue(labels)  # botones presentes pese a vacío

    def test_folder_dialog_emits_play_and_enqueue(self) -> None:
        from ui.music_folder_dialog import MusicFolderDialog

        group = {"title": "Carpeta Y", "rel_dir": "Y",
                 "tracks": [_track("/m/y1.mp3"), _track("/m/y2.mp3")]}
        dialog = MusicFolderDialog(group, watched_paths={"/m/y1.mp3"})
        played: list[dict] = []
        enqueued: list[dict] = []
        dialog.play_folder_requested.connect(played.append)
        dialog.enqueue_requested.connect(enqueued.append)
        dialog.btn_play_all.click()
        dialog.btn_enqueue_all.click()
        self.assertEqual(played[0]["title"], "Carpeta Y")
        self.assertEqual(len(enqueued[0]["tracks"]), 2)

    def test_folder_dialog_empty(self) -> None:
        from ui.music_folder_dialog import MusicFolderDialog

        dialog = MusicFolderDialog({"title": "Sin pistas", "tracks": []})
        self.assertIn("Sin pistas", dialog.windowTitle())


def _episode(path: str, season: int, number: int) -> dict:
    return {
        "path": path,
        "season": season,
        "episode": number,
        "episode_title": f"Ep {number}",
        "episode_label": f"T{season} E{number}",
        "title": "Serie X",
    }


class SeriesDialogTests(_QtBase):
    def _show(self) -> dict:
        return {
            "title": "Serie X",
            "poster": None,
            "seasons": {
                1: [_episode("/s/s01e01.mkv", 1, 1),
                    _episode("/s/s01e02.mkv", 1, 2)],
                2: [_episode("/s/s02e01.mkv", 2, 1)],
            },
        }

    def test_constructs_and_picks_first_unwatched(self) -> None:
        from ui.series_dialog import SeriesDetailDialog

        dialog = SeriesDetailDialog(
            self._show(), None, watched_paths={"/s/s01e01.mkv"})
        self.assertIn("2 temporadas · 3 episodios",
                      dialog.meta_label.text())
        first = dialog._first_unwatched()
        self.assertIsNotNone(first)
        self.assertEqual(first["path"], "/s/s01e02.mkv")
        self.assertIn("Ver", dialog.btn_play.text())

    def test_continue_emits_episode_and_season_switch_rebuilds(self) -> None:
        from ui.series_dialog import SeriesDetailDialog

        dialog = SeriesDetailDialog(
            self._show(), None, watched_paths={"/s/s01e01.mkv"})
        played: list[dict] = []
        dialog.play_requested.connect(played.append)
        dialog._on_continue()
        self.assertEqual([p["path"] for p in played], ["/s/s01e02.mkv"])
        dialog._set_season(2)
        self.assertEqual(dialog._current_season, 2)
        self.assertEqual(
            [r.episode()["path"] for r in dialog._episode_rows],
            ["/s/s02e01.mkv"],
        )

    def test_refresh_watched_resets_resume_point(self) -> None:
        from ui.series_dialog import SeriesDetailDialog

        dialog = SeriesDetailDialog(
            self._show(), None, watched_paths={"/s/s01e01.mkv"})
        dialog.refresh_watched(set())
        self.assertEqual(dialog._first_unwatched()["path"], "/s/s01e01.mkv")

    def test_episode_state_labels(self) -> None:
        from ui.series_dialog import _episode_state

        ep = _episode("/s/x.mkv", 1, 9)
        self.assertEqual(_episode_state(ep, set()), ("· Sin ver", None))
        self.assertEqual(
            _episode_state(ep, {"/s/x.mkv"}), ("✓ Visto", None))
        in_progress = {
            **ep, "progress_ms": 50_000, "duration_ms": 100_000,
        }
        label, percent = _episode_state(in_progress, set())
        self.assertEqual(percent, 50)
        self.assertIn("Continuar", label)

    def test_episode_card_exposes_episode_copy(self) -> None:
        from ui.series_dialog import _EpisodeCard

        ep = _episode("/s/s01e01.mkv", 1, 1)
        card = _EpisodeCard(ep, set())
        self.assertEqual(card.episode()["path"], "/s/s01e01.mkv")


class UpdateDialogTests(_QtBase):
    def _info(self, **kw) -> object:
        from core.update_check import UpdateInfo

        base = dict(
            current="0.1.0", latest="v0.2.0", available=True,
            url="https://github.com/r/releases/v0.2.0",
            asset_name="DevHub-0.2.0-x86_64.AppImage",
            asset_url="https://github.com/dl/AppImage",
            signature_asset_url="https://github.com/dl/AppImage.sig",
            hash_asset_url="https://github.com/dl/SHA256.txt",
        )
        base.update(kw)
        return UpdateInfo(**base)

    def test_available_with_signature_offers_auto_update(self) -> None:
        from ui.update_dialog import UpdateDialog

        with mock.patch(
            "core.updater.can_self_update", return_value=(True, "")):
            with mock.patch(
                "core.platform_utils.is_windows", return_value=False):
                dialog = UpdateDialog(self._info())
        self.assertIsNotNone(dialog._update_btn)
        self.assertIsNone(dialog._download_btn)

    def test_available_without_signature_falls_back_to_manual(self) -> None:
        from ui.update_dialog import UpdateDialog

        dialog = UpdateDialog(
            self._info(signature_asset_url=None))
        self.assertIsNone(dialog._update_btn)
        self.assertIsNotNone(dialog._download_btn)

    def test_open_news_revalidates_url_before_opening(self) -> None:
        from ui.update_dialog import UpdateDialog

        evil = UpdateDialog(self._info(
            url="https://evil.example.com/phish"))
        with mock.patch(
            "ui.update_dialog.QDesktopServices.openUrl") as opener:
            evil._open_news()
        opener.assert_not_called()

        good = UpdateDialog(self._info(
            available=False, prerelease_only=True))
        with mock.patch(
            "ui.update_dialog.QDesktopServices.openUrl") as opener:
            good._open_news()
        opener.assert_called_once()

    def test_skip_version_marks_skipped(self) -> None:
        from ui.update_dialog import UpdateDialog

        dialog = UpdateDialog(self._info())
        with mock.patch(
            "ui.update_dialog.UpdateController.mark_skipped") as mark:
            dialog._skip_version()
        mark.assert_called_once_with("v0.2.0")

    def test_error_info_shows_no_update_buttons(self) -> None:
        from ui.update_dialog import UpdateDialog

        dialog = UpdateDialog(self._info(
            available=False, error="HTTP 500", url=None))
        self.assertIsNone(dialog._update_btn)
        self.assertIsNone(dialog._download_btn)
        self.assertIsNone(dialog._news_btn)


class PosterDialogConstructionTests(_QtBase):
    """Re-auditoría: PosterDownloadDialog nunca se construía en tests
    (la clase de bug latente que cazó el de DockerLogs)."""

    def test_constructs_and_reflects_counts(self) -> None:
        from ui.poster_dialog import PosterDownloadDialog

        dialog = PosterDownloadDialog(
            movies_count=3, series_count=2, downloads_count=1)
        self.assertIn("Descargar portadas", dialog.windowTitle())
        self.assertEqual(
            dialog.selections(),
            {"movies": True, "series": True,
             "downloads": True, "only_missing": True},
        )
        self.assertIn("hasta 6 elementos", dialog.info_label.text())

    def test_toggles_update_selections_and_info(self) -> None:
        from ui.poster_dialog import PosterDownloadDialog

        dialog = PosterDownloadDialog(
            movies_count=3, series_count=2, downloads_count=0)
        self.assertFalse(dialog.selections()["downloads"])
        dialog.chk_movies.setChecked(False)
        self.assertFalse(dialog.selections()["movies"])
        dialog.radio_force.setChecked(True)
        self.assertFalse(dialog.selections()["only_missing"])
        self.assertIn("re-descarga", dialog.info_label.text())

    def test_progress_widget_smoke(self) -> None:
        from ui.poster_dialog import PosterDownloadProgressWidget

        widget = PosterDownloadProgressWidget()
        widget.set_value(2, 5)
        self.assertEqual(widget.bar.value(), 2)
        widget.set_title("Película X")
        self.assertIn("Película X", widget.label.text())
        widget.set_done()
        self.assertEqual(widget.bar.value(), 100)


if __name__ == "__main__":
    unittest.main()
