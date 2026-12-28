"""Tests Fase 0+1 del reproductor (auditoría 2026-12).

- A1: soltar el volumen ya no emite seek espurio.
- A2: clic-seek emite sliderMoved una sola vez (down=True) y el release
  no duplica setPosition para el mismo destino.
- A3: atajos embebidos (guardas: visible/sin FS) y volumen ±5.
- A4: estado visible en fullscreen (buffering/error).
- Sesiones: heartbeat/checkpoint y reparación de línea parcial JSONL.
- Resume abandonado: no sobrescribe el progreso previo con ~0.
- _ended se resetea al buscar atrás / reproducir tras fin.
- Detener persistente: marca restart en el historial sobrevive al
  reinicio (OcioTab nuevo, sin _restart_paths en memoria).
- Poda acotada del historial en disco.

Todo offscreen, sin backend real ni clips.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
_TESTS_DIR = Path(__file__).resolve().parent
if str(_TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(_TESTS_DIR))

from PySide6.QtWidgets import QApplication  # noqa: E402

from core import media_manager as mm_mod  # noqa: E402
from core import watch_sessions as ws  # noqa: E402
from core.media_manager import MediaManager  # noqa: E402
from ui import ocio_tab as ocio_mod  # noqa: E402
from ui.player_overlay import ControlOverlay  # noqa: E402
from ui.player_widget import PlayerWidget  # noqa: E402
from ui.player_helpers import has_multimedia  # noqa: E402
from ui.seek_slider import ClickSeekSlider  # noqa: E402


def _app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _teardown(widget) -> None:  # type: ignore[no-untyped-def]
    from helpers import teardown_player_widget

    teardown_player_widget(widget)


def _fake_item(widget: PlayerWidget, path: str) -> None:
    widget._item = {"path": path, "title": "X", "kind": "movie"}
    widget._duration_ms = 120000
    widget._position_ms = 10000


class VolumeReleaseTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()

    def test_volume_released_emits_no_seek(self) -> None:
        overlay = ControlOverlay(embedded=True)
        try:
            seeks: list[int] = []
            overlay.seek_requested.connect(seeks.append)
            overlay.seek_slider.blockSignals(True)
            try:
                overlay.seek_slider.setRange(0, 120000)
                overlay.seek_slider.setValue(30000)
            finally:
                overlay.seek_slider.blockSignals(False)
            overlay.volume_slider.sliderReleased.emit()
            self.assertEqual(seeks, [], "soltar volumen no debe seekear")
            overlay.seek_slider.sliderReleased.emit()
            self.assertEqual(seeks, [30000])
        finally:
            overlay.deleteLater()


class VolumeOver100Tests(unittest.TestCase):
    def setUp(self) -> None:
        _app()

    def test_volume_over_100_caps_qt_and_schedules_gain(self) -> None:
        from ui.player_widget import PlayerWidget

        if not has_multimedia():
            self.skipTest("Qt Multimedia unavailable")
        w = PlayerWidget()
        try:
            fake_audio = mock.Mock()
            fake_audio.volume.return_value = 1.0
            w._audio = fake_audio
            w.set_volume_percent(150)
            self.assertEqual(w._volume_percent, 150)
            # Qt recorta a 1.0; el exceso va por stream_gain.
            fake_audio.setVolume.assert_called_with(1.0)
            self.assertIsNotNone(getattr(w, "_stream_gain_timer", None))
            w._on_volume_changed(180)
            self.assertEqual(w._volume_percent, 180)
            fake_audio.setVolume.assert_called_with(1.0)
            w._on_volume_changed(90)
            self.assertEqual(w._volume_percent, 90)
            fake_audio.setVolume.assert_called_with(0.9)
        finally:
            _teardown(w)


class ClickSeekTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()

    def test_press_emits_moved_once_while_down(self) -> None:
        from PySide6.QtCore import QPointF, Qt
        from PySide6.QtGui import QMouseEvent

        slider = ClickSeekSlider(Qt.Orientation.Horizontal)
        try:
            slider.setRange(0, 100000)
            slider.resize(200, 30)
            slider.show()
            _app().processEvents()
            seen: list[tuple[int, bool]] = []
            slider.sliderMoved.connect(
                lambda v: seen.append((int(v), bool(slider.isSliderDown())))
            )
            ev = QMouseEvent(
                QMouseEvent.Type.MouseButtonPress,
                QPointF(100, 15),
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            )
            slider.mousePressEvent(ev)
            self.assertEqual(len(seen), 1, seen)
            self.assertTrue(seen[0][1], "sliderMoved debe llegar con down=True")
        finally:
            slider.deleteLater()

    def test_release_same_value_is_deduped(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            clip = Path(tmp) / "x.mp4"
            clip.write_bytes(b"\x00" * 16)
            w = PlayerWidget()
            try:
                _fake_item(w, str(clip))
                w._player = mock.Mock()
                w._last_manual_seek_ms = 0.0
                self.assertTrue(w.request_seek(40000, origin="slider"))
                self.assertTrue(w.request_seek(40000, origin="release"))
                w._player.setPosition.assert_called_once_with(40000)
            finally:
                _teardown(w)


class EmbeddedKeysTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()

    def _shown_widget(self, clip: str) -> PlayerWidget:
        w = PlayerWidget()
        _fake_item(w, clip)
        w._player = mock.Mock()
        w.show()
        _app().processEvents()
        return w

    def test_seek_key_acts_when_visible(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            clip = Path(tmp) / "x.mp4"
            clip.write_bytes(b"\x00" * 16)
            w = self._shown_widget(str(clip))
            try:
                self.assertTrue(w._handle_player_key("seek_fwd"))
                w._player.setPosition.assert_called_once_with(30000)
            finally:
                _teardown(w)

    def test_eventfilter_only_consumes_when_player_acts(self) -> None:
        # Regresión CI: un QShortcut de aplicación se comía ←/→ aunque
        # el reproductor no actuara (rompía navegación de chips Ocio).
        # El eventFilter solo consume si _handle_player_key actúa.
        from PySide6.QtCore import QEvent, Qt
        from PySide6.QtGui import QKeyEvent

        with tempfile.TemporaryDirectory() as tmp:
            clip = Path(tmp) / "x.mp4"
            clip.write_bytes(b"\x00" * 16)
            w = PlayerWidget()
            try:
                _fake_item(w, str(clip))
                w._player = mock.Mock()
                ev = QKeyEvent(
                    QEvent.Type.KeyPress, Qt.Key.Key_Right,
                    Qt.KeyboardModifier.NoModifier,
                )
                # Oculto: no consume (la tecla sigue para el widget focuseado).
                self.assertFalse(w.eventFilter(w, ev))
                w._player.setPosition.assert_not_called()
                w.show()
                _app().processEvents()
                self.assertTrue(w.eventFilter(w, ev))
                w._player.setPosition.assert_called_once_with(30000)
            finally:
                _teardown(w)

    def test_keys_ignored_when_hidden_or_fullscreen(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            clip = Path(tmp) / "x.mp4"
            clip.write_bytes(b"\x00" * 16)
            w = PlayerWidget()
            try:
                _fake_item(w, str(clip))
                w._player = mock.Mock()
                self.assertFalse(w._handle_player_key("seek_fwd"))
                w.show()
                _app().processEvents()
                w._is_fullscreen = True
                self.assertFalse(w._handle_player_key("seek_fwd"))
                w._player.setPosition.assert_not_called()
            finally:
                _teardown(w)

    def test_no_appwide_escape_shortcut_and_fs_window_handles_escape(self) -> None:
        # Regresión: el QShortcut de Esc era ApplicationShortcut y
        # secuestraba Esc en toda la app; fuera de FS su handler era un
        # no-op que consumía la tecla (los diálogos modales perdían
        # "Esc para cerrar"). La ventana FS ya responde a Esc sola.
        from PySide6.QtCore import QEvent, Qt
        from PySide6.QtGui import QKeyEvent

        from ui.player_overlay import FullscreenWindow

        w = PlayerWidget()
        try:
            self.assertIsNone(w._esc_shortcut)
        finally:
            _teardown(w)

        win = FullscreenWindow()
        try:
            fired: list[bool] = []
            win.exit_requested.connect(lambda: fired.append(True))
            ev = QKeyEvent(
                QEvent.Type.KeyPress, Qt.Key.Key_Escape,
                Qt.KeyboardModifier.NoModifier,
            )
            win.keyPressEvent(ev)
            self.assertEqual(len(fired), 1)
        finally:
            win.deleteLater()
            _app().processEvents()

    def test_stop_button_and_media_stop_key_reach_stop(self) -> None:
        # Regresión: PlayerWidget.stop() era inalcanzable desde la UI
        # (sin botón ni tecla); la maquinaria restart quedaba muerta.

        if not has_multimedia():
            self.skipTest("Qt Multimedia unavailable")
        w = PlayerWidget()
        try:
            item = {"path": "/tmp/x.mp4", "title": "X", "kind": "movie"}
            w._item = dict(item)
            self.assertIsNotNone(w._emb_bar.btn_stop)
            stopped: list = []
            w.stopped.connect(lambda it: stopped.append(it))
            w._emb_bar.btn_stop.click()
            self.assertEqual([s["path"] for s in stopped], ["/tmp/x.mp4"])
            # Tecla multimedia Stop también delega en stop().
            w._item = dict(item)
            self.assertTrue(w._handle_player_key("stop"))
            self.assertEqual(len(stopped), 2)
        finally:
            _teardown(w)

    def test_playback_rate_cycle_apply_and_persist(self) -> None:

        if not has_multimedia():
            self.skipTest("Qt Multimedia unavailable")
        w = PlayerWidget()
        try:
            rates: list[float] = []
            w.playback_rate_changed.connect(rates.append)
            w._playback_rate = 1.0
            w._player = mock.Mock()
            w._cycle_playback_rate(1)
            self.assertEqual(w._playback_rate, 1.25)
            w._player.setPlaybackRate.assert_called_with(1.25)
            self.assertEqual(w._emb_bar.btn_rate.text(), "1.25×")
            w._set_playback_rate(2.0)
            w._cycle_playback_rate(1)  # envuelve al mínimo de la escala
            self.assertEqual(w._playback_rate, 0.5)
            w._cycle_playback_rate(-1)  # y de vuelta al máximo
            self.assertEqual(w._playback_rate, 2.0)
            # La persistencia vive ahora en core.config via senal
            # (el bridge la guarda en media.playback_rate).
            self.assertEqual(rates[0], 1.25)
            self.assertEqual(rates[-1], 2.0)
        finally:
            _teardown(w)


class PlaybackRateMigrationTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()

    def test_legacy_qsettings_rate_migrates_once_via_signal(self) -> None:
        from ui.player_helpers import has_multimedia

        if not has_multimedia():
            self.skipTest("Qt Multimedia unavailable")
        from PySide6.QtCore import QSettings

        import core.config as cfg_mod

        settings = QSettings("DevHub", "DevHub")
        previous = settings.value("media/playback_rate")
        w = PlayerWidget()
        try:
            rates: list[float] = []
            w.playback_rate_changed.connect(rates.append)
            w._playback_rate = None
            settings.setValue("media/playback_rate", 1.5)
            settings.sync()
            with tempfile.TemporaryDirectory() as tmp:
                # Sin clave persistida (fichero temporal inexistente):
                # debe ganar el legacy de QSettings y migrarlo una vez.
                fake_cfg = Path(tmp) / "config.json"
                with mock.patch.object(cfg_mod, "CONFIG_FILE", fake_cfg):
                    self.assertEqual(w._loaded_playback_rate(), 1.5)
            self.assertEqual(rates, [1.5])
            # Cacheado: la segunda lectura no reemite la migracion.
            self.assertEqual(w._loaded_playback_rate(), 1.5)
            self.assertEqual(rates, [1.5])
        finally:
            _teardown(w)
            if previous is None:
                settings.remove("media/playback_rate")
            else:
                settings.setValue("media/playback_rate", previous)
            settings.sync()


class FullscreenStatusTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()

    def test_fs_status_label_visible_only_with_text(self) -> None:
        overlay = ControlOverlay(top_level=True)
        try:
            self.assertFalse(overlay.is_embedded)
            overlay.set_status("Cargando…")
            self.assertEqual(overlay.status_label.text(), "Cargando…")
            self.assertTrue(overlay.status_label.isVisibleTo(overlay))
            overlay.set_status("")
            self.assertFalse(overlay.status_label.isVisibleTo(overlay))
        finally:
            overlay.deleteLater()

    def test_player_status_mirrors_to_fs_overlay(self) -> None:
        w = PlayerWidget()
        overlay = ControlOverlay(top_level=True)
        try:
            w._fs_overlay = overlay
            w._set_status_message("Buffer insuficiente…")
            self.assertEqual(w.status_label.text(), "Buffer insuficiente…")
            self.assertEqual(
                overlay.status_label.text(), "Buffer insuficiente…"
            )
        finally:
            overlay.deleteLater()
            _teardown(w)


class SessionPhase1Tests(unittest.TestCase):
    def setUp(self) -> None:
        _app()
        self.tmp = tempfile.TemporaryDirectory()
        self.clip = str(Path(self.tmp.name) / "clip.mp4")
        Path(self.clip).write_bytes(b"\x00" * 64)
        self.jsonl = Path(self.tmp.name) / "watch_sessions.jsonl"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _record(self, seconds: int = 90) -> dict:
        return {
            "v": 1, "path": "/v/a.mp4", "title": "A", "kind": "movie",
            "show": None, "season": None, "episode": None,
            "started_at": "2026-01-01T10:00:00+01:00", "date": "2026-01-01",
            "seconds_played": seconds,
        }

    def test_partial_line_repaired_on_append(self) -> None:
        self.jsonl.write_text('{"v": 1, "path": "/cort', encoding="utf-8")
        self.assertTrue(ws.append_session(self._record(), path=self.jsonl))
        out = ws.read_sessions(self.jsonl, include_archived=False)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["seconds_played"], 90)

    def test_heartbeat_writes_checkpoint(self) -> None:
        w = PlayerWidget()
        try:
            w._session_file = self.jsonl
            w._start_session({"path": self.clip, "title": "Clip", "kind": "movie"})
            self.assertTrue(w._session_open)
            self.assertIsNotNone(w._session_heartbeat_timer)
            self.assertTrue(w._session_heartbeat_timer.isActive())
            w._session_tracker._total_s = 65.0
            w._on_session_heartbeat()
            out = ws.read_sessions(self.jsonl, include_archived=False)
            self.assertEqual(len(out), 1)
            self.assertEqual(out[0]["seconds_played"], 65)
            self.assertEqual(w._session_tracker.seconds(), 0.0)
            # La sesión sigue abierta tras el checkpoint.
            self.assertTrue(w._session_open)
        finally:
            _teardown(w)


class ResumeAbandonedTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()
        self.tmp = tempfile.TemporaryDirectory()
        self.clip = str(Path(self.tmp.name) / "clip.mp4")
        Path(self.clip).write_bytes(b"\x00" * 64)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_abandoned_resume_not_overwritten_with_zero(self) -> None:
        w = PlayerWidget()
        try:
            _fake_item(w, self.clip)
            w._player = mock.Mock()
            w._seeking_resume = True
            w._pending_resume_ms = 60000
            w._resume_target_ms = 60000
            w._position_ms = 0
            w._abandon_resume(start_playback=True)
            w._player.play.assert_called()
            saves: list[dict] = []
            w.save_progress.connect(saves.append)
            w._emit_save(force=True)
            self.assertEqual(saves[-1]["progress_ms"], 60000)
            # Un seek manual del usuario sí manda.
            w._last_manual_seek_ms = 0.0
            self.assertTrue(w.request_seek(5000, origin="slider"))
            self.assertEqual(saves[-1]["progress_ms"], 5000)
        finally:
            _teardown(w)

    def test_seek_back_clears_ended_and_new_session_on_play(self) -> None:

        if not has_multimedia():
            self.skipTest("Qt Multimedia unavailable")
        w = PlayerWidget()
        try:
            _fake_item(w, self.clip)
            w._player = mock.Mock()
            w._ended = True
            w._last_manual_seek_ms = 0.0
            self.assertTrue(w.request_seek(1000, origin="button"))
            self.assertFalse(w._ended)
            # Reproducir tras cerrar sesión (fin/stop) abre una nueva.
            w._session_open = False
            w._ended = True
            from PySide6.QtMultimedia import QMediaPlayer as _P

            w._player.playbackState.return_value = _P.PlaybackState.StoppedState
            w.toggle_play()
            self.assertFalse(w._ended)
            self.assertTrue(w._session_open)
        finally:
            _teardown(w)


class PersistentStopTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _manager(self) -> MediaManager:
        return MediaManager(history_path=str(self.root / "media_history.json"))

    def _ocio_light(self, manager: MediaManager):  # type: ignore[no-untyped-def]
        tab = ocio_mod.OcioTab.__new__(ocio_mod.OcioTab)
        tab._media_manager = manager
        tab._restart_paths = set()
        tab._load_history = mock.Mock()
        tab._active_series_dialog = None
        tab._watched_paths = mock.Mock(return_value=set())
        tab._player_item = None
        tab._media_config = None
        tab.view_stack = mock.Mock()
        tab.player_page = mock.Mock()
        tab._history_ui_last_ms = None
        return tab

    def test_restart_flag_survives_new_ocio_instance(self) -> None:
        manager = self._manager()
        path = "/ficticia/peli.mkv"
        manager.mark_watched(
            path=path, title="Peli", kind="movie",
            progress_ms=5000, duration_ms=10000,
        )
        tab = self._ocio_light(manager)
        tab._on_player_save(
            {"path": path, "title": "Peli", "kind": "movie",
             "progress_ms": 5000, "duration_ms": 10000, "restart": True}
        )
        # Nueva instancia sin _restart_paths (reinicio de la app).
        tab2 = self._ocio_light(manager)
        item = {"path": path, "title": "Peli", "kind": "movie"}
        self.assertIsNone(tab2._resume_position_ms(item))
        # Un guardado normal posterior rehabilita el resume.
        tab2._on_player_save(
            {"path": path, "title": "Peli", "kind": "movie",
             "progress_ms": 100, "duration_ms": 10000}
        )
        self.assertEqual(tab2._resume_position_ms(item), 100)

    def test_stop_emits_restart_save_with_position(self) -> None:
        clip = self.root / "clip.mp4"
        clip.write_bytes(b"\x00" * 16)
        w = PlayerWidget()
        try:
            _fake_item(w, str(clip))
            w._position_ms = 45000
            w._player = mock.Mock()
            saves: list[dict] = []
            w.save_progress.connect(saves.append)
            w.stop()
            self.assertTrue(saves)
            self.assertEqual(saves[-1]["progress_ms"], 45000)
            self.assertTrue(saves[-1].get("restart"))
        finally:
            _teardown(w)

    def test_history_pruned_to_cap(self) -> None:
        manager = self._manager()
        with mock.patch.object(mm_mod, "HISTORY_MAX_ENTRIES", 3):
            for i in range(5):
                manager.mark_watched(
                    path=f"/ficticia/p{i}.mkv", title=f"P{i}", kind="movie",
                    progress_ms=1000, duration_ms=10000,
                    watched_at=f"2026-01-0{i + 1}T10:00:00+00:00",
                )
            records = manager.get_history(limit=10)
        self.assertEqual(len(records), 3)
        paths = {r["path"] for r in records}
        self.assertNotIn("/ficticia/p0.mkv", paths)
        self.assertIn("/ficticia/p4.mkv", paths)


class VideoClickToggleTests(unittest.TestCase):
    """Regresión: clic en el vídeo = UN toggle (embebido y fullscreen).

    El filtro del reproductor está en la app, el contenedor, el vídeo
    y su hijo interno. Sin consumir el evento, la propagación lo
    re-disparaba en cada nivel (4 toggles por clic: pausa+play, neto
    nulo) y el clic parecía no hacer nada en ambos modos. Se usa
    entrega real (QTest), que es la que propaga como el usuario.
    """

    def setUp(self) -> None:
        _app()

    def _shown_widget(self, clip: str) -> PlayerWidget:

        if not has_multimedia():
            self.skipTest("Qt Multimedia unavailable")
        w = PlayerWidget()
        _fake_item(w, clip)
        w.show()
        _app().processEvents()
        return w

    def test_embedded_video_click_toggles_once(self) -> None:
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest

        with tempfile.TemporaryDirectory() as tmp:
            clip = Path(tmp) / "x.mp4"
            clip.write_bytes(b"\x00" * 16)
            w = self._shown_widget(str(clip))
            try:
                with mock.patch.object(w, "toggle_play") as toggle:
                    QTest.mouseClick(
                        w._video, Qt.MouseButton.LeftButton,
                        Qt.KeyboardModifier.NoModifier, w._video.rect().center(),
                    )
                    _app().processEvents()
                    toggle.assert_called_once_with()
                    QTest.mouseClick(
                        w._video, Qt.MouseButton.LeftButton,
                        Qt.KeyboardModifier.NoModifier, w._video.rect().center(),
                    )
                    _app().processEvents()
                    self.assertEqual(toggle.call_count, 2)
                    # Clic derecho: menú de pistas, nunca toggle.
                    toggle.reset_mock()
                    QTest.mouseClick(
                        w._video, Qt.MouseButton.RightButton,
                        Qt.KeyboardModifier.NoModifier, w._video.rect().center(),
                    )
                    _app().processEvents()
                    toggle.assert_not_called()
            finally:
                _teardown(w)

    def test_fs_video_click_toggles_once_and_dblclick_exits(self) -> None:
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest

        with tempfile.TemporaryDirectory() as tmp:
            clip = Path(tmp) / "x.mp4"
            clip.write_bytes(b"\x00" * 16)
            w = self._shown_widget(str(clip))
            try:
                w.toggle_fullscreen()
                _app().processEvents()
                self.assertTrue(w._is_fullscreen)
                video = w._fs_window.video_widget
                with mock.patch.object(w, "toggle_play") as toggle:
                    QTest.mouseClick(
                        video, Qt.MouseButton.LeftButton,
                        Qt.KeyboardModifier.NoModifier, video.rect().center(),
                    )
                    _app().processEvents()
                    toggle.assert_called_once_with()
                    self.assertTrue(w._is_fullscreen)
                    # Doble clic: sigue saliendo de fullscreen.
                    QTest.mouseDClick(
                        video, Qt.MouseButton.LeftButton,
                        Qt.KeyboardModifier.NoModifier, video.rect().center(),
                    )
                    _app().processEvents()
                    self.assertFalse(w._is_fullscreen)
            finally:
                if w._is_fullscreen:
                    w.toggle_fullscreen()
                    _app().processEvents()
                _teardown(w)

    def test_fullscreen_opens_on_player_screen(self) -> None:
        from PySide6.QtGui import QGuiApplication

        with tempfile.TemporaryDirectory() as tmp:
            clip = Path(tmp) / "x.mp4"
            clip.write_bytes(b"\x00" * 16)
            w = self._shown_widget(str(clip))
            try:
                primary = QGuiApplication.primaryScreen()
                if primary is None:
                    self.skipTest("sin pantalla primaria")
                screen = w._player_screen()
                self.assertIsNotNone(screen)
                self.assertEqual(screen.geometry(), primary.geometry())
                w.toggle_fullscreen()
                _app().processEvents()
                self.assertTrue(w._is_fullscreen)
                self.assertEqual(
                    w._fs_window.geometry(), primary.geometry()
                )
                self.assertEqual(
                    w._fs_window.screen().geometry(), primary.geometry()
                )
            finally:
                if w._is_fullscreen:
                    w.toggle_fullscreen()
                    _app().processEvents()
                _teardown(w)


if __name__ == "__main__":
    unittest.main()
