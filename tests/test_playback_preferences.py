"""Tests de las preferencias A–G del tab Reproducción.

Saneadores nuevos (core.config), matcher de idiomas de pistas
(player_helpers), cuenta atrás configurable (player_next), salto
rápido (PlayerWidget) y handlers/hot-apply del diálogo de Ajustes
(patrón de SettingsPlaybackLedTests). Todo offscreen y sin tocar la
config real.
"""

from __future__ import annotations

import copy
import os
import sys
import tempfile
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


class NewSanitizersTests(unittest.TestCase):
    def test_defaults(self) -> None:
        from core.config import DEFAULT_CONFIG

        media = DEFAULT_CONFIG["media"]
        self.assertTrue(media["video_resume"])
        self.assertEqual(media["autoplay_countdown_seconds"], 8)
        self.assertEqual(media["skip_interval_seconds"], 20)
        self.assertEqual(media["idle_inhibit_mode"], "fullscreen")
        self.assertEqual(media["audio_language"], "")
        self.assertEqual(media["subtitle_preference"], "auto")
        self.assertEqual(media["finished_threshold_percent"], 95)
        # «—» ya no entra en compacto: la clave desapareció del esquema.
        self.assertNotIn("music_compact_on_minimize", media)

    def test_sanitizers(self) -> None:
        from core.config import (
            sanitize_autoplay_countdown,
            sanitize_finished_threshold,
            sanitize_idle_inhibit_mode,
            sanitize_skip_interval,
            sanitize_subtitle_preference,
            sanitize_track_language,
            sanitize_video_resume,
        )

        self.assertTrue(sanitize_video_resume(None))
        self.assertFalse(sanitize_video_resume(False))
        self.assertTrue(sanitize_video_resume("si"))

        self.assertEqual(sanitize_autoplay_countdown(None), 8)
        self.assertEqual(sanitize_autoplay_countdown(True), 8)
        self.assertEqual(sanitize_autoplay_countdown(0), 0)
        self.assertEqual(sanitize_autoplay_countdown(5), 5)
        self.assertEqual(sanitize_autoplay_countdown(99), 30)
        self.assertEqual(sanitize_autoplay_countdown(-3), 0)
        self.assertEqual(sanitize_autoplay_countdown("x"), 8)

        self.assertEqual(sanitize_skip_interval(10), 10)
        self.assertEqual(sanitize_skip_interval(60), 60)
        self.assertEqual(sanitize_skip_interval(7), 20)
        self.assertEqual(sanitize_skip_interval(None), 20)
        self.assertEqual(sanitize_skip_interval(True), 20)

        self.assertEqual(sanitize_finished_threshold(None), 95)
        self.assertEqual(sanitize_finished_threshold(50), 80)
        self.assertEqual(sanitize_finished_threshold(101), 100)
        self.assertEqual(sanitize_finished_threshold(90), 90)

        self.assertEqual(sanitize_idle_inhibit_mode("PLAYING"), "playing")
        self.assertEqual(sanitize_idle_inhibit_mode("never"), "never")
        self.assertEqual(sanitize_idle_inhibit_mode("basura"), "fullscreen")
        self.assertEqual(sanitize_idle_inhibit_mode(None), "fullscreen")

        self.assertEqual(sanitize_track_language("ES"), "es")
        self.assertEqual(sanitize_track_language("auto"), "")
        self.assertEqual(sanitize_track_language(""), "")
        self.assertEqual(sanitize_track_language("xx"), "")
        self.assertEqual(sanitize_track_language(None), "")

        self.assertEqual(sanitize_subtitle_preference("OFF"), "off")
        self.assertEqual(sanitize_subtitle_preference("EN"), "en")
        self.assertEqual(sanitize_subtitle_preference("xx"), "auto")
        self.assertEqual(sanitize_subtitle_preference(None), "auto")


class TrackLanguageMatcherTests(unittest.TestCase):
    def test_matches(self) -> None:
        from ui.player_helpers import pick_track_by_language, track_language_matches

        self.assertTrue(track_language_matches("Spanish", "es"))
        self.assertTrue(track_language_matches("es", "es"))
        self.assertTrue(track_language_matches("spa", "es"))
        self.assertTrue(track_language_matches("Español (Latinoamérica)", "es"))
        self.assertTrue(track_language_matches("English", "en"))
        self.assertTrue(track_language_matches("inglés", "en"))
        self.assertTrue(track_language_matches("Deutsch", "de"))
        self.assertTrue(track_language_matches("German", "de"))
        self.assertFalse(track_language_matches("", "es"))
        self.assertFalse(track_language_matches(None, "es"))
        self.assertFalse(track_language_matches("Japanese", "es"))
        self.assertFalse(track_language_matches("Spanish", ""))
        self.assertFalse(track_language_matches("Spanish", "xx"))

        self.assertEqual(pick_track_by_language(["English", "español", "Français"], "es"), 1)
        self.assertIsNone(pick_track_by_language(["English"], "es"))
        self.assertIsNone(pick_track_by_language([], "es"))
        self.assertIsNone(pick_track_by_language(None, "es"))


class PlaybackRateSanitizerTests(unittest.TestCase):
    def test_sanitize_playback_rate(self) -> None:
        from core.config import PLAYBACK_RATES, sanitize_playback_rate

        self.assertEqual(sanitize_playback_rate(None), 1.0)
        self.assertEqual(sanitize_playback_rate("x"), 1.0)
        self.assertEqual(sanitize_playback_rate(0.5), 0.5)
        self.assertEqual(sanitize_playback_rate(2), 2.0)
        self.assertEqual(sanitize_playback_rate(99), 2.0)
        self.assertEqual(sanitize_playback_rate(0.1), 0.5)
        self.assertEqual(sanitize_playback_rate(1.3), 1.25)
        for rate in PLAYBACK_RATES:
            self.assertEqual(sanitize_playback_rate(rate), rate)

    def test_read_persisted_media_value(self) -> None:
        # Sin fusionar defaults: clave ausente = None aunque el
        # esquema tenga default (es lo que distingue "nunca escrita").
        import json as _json

        from core.config import read_persisted_media_value

        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "config.json"
            self.assertIsNone(read_persisted_media_value("playback_rate", cfg))
            cfg.write_text(_json.dumps({"media": {"volume": 55}}), encoding="utf-8")
            self.assertIsNone(read_persisted_media_value("playback_rate", cfg))
            self.assertEqual(read_persisted_media_value("volume", cfg), 55)
            cfg.write_text(_json.dumps({"media": {"playback_rate": 1.5}}), encoding="utf-8")
            self.assertEqual(read_persisted_media_value("playback_rate", cfg), 1.5)
            cfg.write_text("{no json", encoding="utf-8")
            self.assertIsNone(read_persisted_media_value("playback_rate", cfg))


class SupportedVideoPathTests(unittest.TestCase):
    def test_common_containers_included(self) -> None:
        # Antes solo .mp4/.mkv/.avi/.webm: .mov/.wmv/.ts… (reproducibles
        # por el backend FFmpeg) eran invisibles para escáner y drop.
        from core.media_manager import VIDEO_EXTENSIONS
        from ui.player_helpers import is_supported_video_path

        for ext in (
            ".mp4",
            ".mkv",
            ".avi",
            ".webm",
            ".mov",
            ".m4v",
            ".wmv",
            ".mpg",
            ".mpeg",
            ".ts",
            ".m2ts",
            ".ogv",
            ".3gp",
            ".flv",
        ):
            self.assertIn(ext, VIDEO_EXTENSIONS)
            self.assertTrue(is_supported_video_path(f"/tmp/peli{ext}"), ext)
        self.assertFalse(is_supported_video_path("/tmp/nota.txt"))


class _FakeSignal:
    def __init__(self) -> None:
        self.emitted = 0

    def emit(self) -> None:
        self.emitted += 1


class _FakeCard:
    def __init__(self) -> None:
        self.play_requested = _FakeSignal()
        self.started: int | None = None

    def is_counting(self) -> bool:
        return False

    def start_countdown(self, seconds: int) -> None:
        self.started = int(seconds)


class CountdownTests(unittest.TestCase):
    def _player(self) -> tuple[object, _FakeCard]:
        from ui.player_next import PlayerNextMixin

        obj = object.__new__(PlayerNextMixin)
        card = _FakeCard()
        obj._autoplay_enabled = True  # type: ignore[attr-defined]
        obj._next_no_rearm = False  # type: ignore[attr-defined]
        obj._is_fullscreen = False  # type: ignore[attr-defined]
        obj._next_card = card  # type: ignore[attr-defined]
        obj._next_card_fs = None  # type: ignore[attr-defined]
        obj._sync_next_visibility = lambda: None  # type: ignore[method-assign]
        return obj, card

    def test_zero_countdown_plays_immediately(self) -> None:
        obj, card = self._player()
        obj.set_autoplay_countdown(0)  # type: ignore[attr-defined]
        obj._start_next_countdown()  # type: ignore[attr-defined]
        self.assertEqual(card.play_requested.emitted, 1)
        self.assertIsNone(card.started)

    def test_configured_countdown_starts_card(self) -> None:
        obj, card = self._player()
        obj.set_autoplay_countdown(5)  # type: ignore[attr-defined]
        obj._start_next_countdown()  # type: ignore[attr-defined]
        self.assertEqual(card.started, 5)
        self.assertEqual(card.play_requested.emitted, 0)

    def test_setter_sanitizes(self) -> None:
        obj, _card = self._player()
        obj.set_autoplay_countdown(99)  # type: ignore[attr-defined]
        self.assertEqual(obj._autoplay_countdown_seconds, 30)  # type: ignore[attr-defined]


class SkipIntervalTests(unittest.TestCase):
    def test_setter_propagates_to_embedded_bar(self) -> None:
        from helpers import qapp, stop_timers, teardown_player_widget
        from ui.player_widget import PlayerWidget

        qapp()
        w = PlayerWidget()
        stop_timers(w, ("_poll_timer",))
        try:
            w.set_skip_interval_seconds(30)
            self.assertEqual(w._skip_ms, 30000)
            self.assertIn("30 segundos", w.btn_back20.toolTip())
            self.assertIn("30 segundos", w.btn_fwd20.toolTip())
            # Fuera del conjunto admitido: vuelve a 20.
            w.set_skip_interval_seconds(7)
            self.assertEqual(w._skip_ms, 20000)
        finally:
            teardown_player_widget(w)


def _fake_update_factory(base: dict):
    from core.config import WriteResult

    state = {"current": copy.deepcopy(base)}

    def fake_update(mutator):
        fresh = copy.deepcopy(state["current"])
        mutator(fresh)
        state["current"] = fresh
        return fresh, WriteResult(
            state="REPLACED_VERIFIED",
            verified=True,
            durability_confirmed=True,
            needs_verify=False,
            warning=None,
        )

    return fake_update


class PlaybackSettingsDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def _make_dialog(self, tmp: str, extra: dict | None = None, sink: list | None = None):
        from ui.settings_dialog import SettingsDialog

        dlg = SettingsDialog(
            config={"media": {}, **(extra or {})},
            data_dir=Path(tmp),
            vault_path=Path(tmp) / "vault.enc",
            on_config_fresh=(sink.append if sink is not None else None),
        )
        self.addCleanup(dlg.deleteLater)
        return dlg

    @staticmethod
    def _select(dlg, combo, data) -> None:
        combo.blockSignals(True)
        try:
            combo.setCurrentIndex(combo.findData(data))
        finally:
            combo.blockSignals(False)

    def test_refresh_applies_new_preferences_without_saving(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sink: list = []
            dlg = self._make_dialog(tmp, sink=sink)
            dlg.refresh(
                {
                    "media": {
                        "autoplay_next": False,
                        "autoplay_countdown_seconds": 0,
                        "video_resume": False,
                        "skip_interval_seconds": 30,
                        "finished_threshold_percent": 90,
                        "idle_inhibit_mode": "playing",
                        "volume": 33,
                        "audio_language": "es",
                        "subtitle_preference": "off",
                    }
                }
            )
            self.assertFalse(dlg.chk_video_resume.isChecked())
            self.assertEqual(dlg.spin_autoplay_countdown.value(), 0)
            self.assertFalse(dlg.spin_autoplay_countdown.isEnabled())
            self.assertEqual(dlg.combo_skip_interval.currentData(), 30)
            self.assertEqual(dlg.combo_finished_threshold.currentData(), 90)
            self.assertEqual(dlg.combo_idle_inhibit.currentData(), "playing")
            self.assertEqual(dlg.spin_volume_initial.value(), 33)
            self.assertEqual(dlg.combo_audio_language.currentData(), "es")
            self.assertEqual(dlg.combo_subtitle_preference.currentData(), "off")
            self.assertEqual(sink, [])

    def test_handlers_persist_and_hot_apply(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sink: list = []
            dlg = self._make_dialog(tmp, sink=sink)
            player = mock.Mock()
            ocio = mock.Mock()
            ocio._player_widget = player
            dlg._ocio = ocio
            base = {"media": {}}
            with mock.patch("core.config.update_config", side_effect=_fake_update_factory(base)):
                dlg._on_video_resume_toggled(False)
                self.assertFalse(sink[-1]["media"]["video_resume"])

                dlg._on_autoplay_countdown_changed(5)
                self.assertEqual(sink[-1]["media"]["autoplay_countdown_seconds"], 5)
                player.set_autoplay_countdown.assert_called_with(5)

                self._select(dlg, dlg.combo_skip_interval, 30)
                dlg._on_skip_interval_changed()
                self.assertEqual(sink[-1]["media"]["skip_interval_seconds"], 30)
                player.set_skip_interval_seconds.assert_called_with(30)

                self._select(dlg, dlg.combo_finished_threshold, 90)
                dlg._on_finished_threshold_changed()
                self.assertEqual(sink[-1]["media"]["finished_threshold_percent"], 90)

                self._select(dlg, dlg.combo_idle_inhibit, "playing")
                dlg._on_idle_inhibit_changed()
                self.assertEqual(sink[-1]["media"]["idle_inhibit_mode"], "playing")
                player.set_idle_inhibit_mode.assert_called_with("playing")

                dlg._on_volume_initial_changed(41)
                self.assertEqual(sink[-1]["media"]["volume"], 41)
                player.set_volume_percent.assert_called_with(41)

                self._select(dlg, dlg.combo_audio_language, "es")
                dlg._on_audio_language_changed()
                self.assertEqual(sink[-1]["media"]["audio_language"], "es")
                player.set_preferred_track_languages.assert_called_with("es", "auto")

                self._select(dlg, dlg.combo_subtitle_preference, "off")
                dlg._on_subtitle_preference_changed()
                self.assertEqual(sink[-1]["media"]["subtitle_preference"], "off")
                player.set_preferred_track_languages.assert_called_with("es", "off")

                dlg._on_autoplay_next_toggled(False)
                self.assertFalse(sink[-1]["media"]["autoplay_next"])
                self.assertFalse(dlg.spin_autoplay_countdown.isEnabled())

    def test_copy_playback_diagnostics_player_and_fallback(self) -> None:
        from PySide6.QtWidgets import QApplication

        with tempfile.TemporaryDirectory() as tmp:
            dlg = self._make_dialog(tmp)
            player = mock.Mock()
            player.playback_diagnostics_text.return_value = "DIAGNÓSTICO PRUEBA"
            dlg._ocio = mock.Mock()
            dlg._ocio._player_widget = player
            QApplication.clipboard().setText("")
            dlg._on_copy_playback_diagnostics()
            self.assertEqual(QApplication.clipboard().text(), "DIAGNÓSTICO PRUEBA")
            self.assertIn("copiado", dlg.playback_status.text())

            dlg._ocio = None
            QApplication.clipboard().setText("")
            dlg._on_copy_playback_diagnostics()
            fallback = QApplication.clipboard().text()
            self.assertIn("Diagnóstico del reproductor de DevHub", fallback)
            self.assertIn("Copiar", dlg.btn_player_diagnostics.text())


class TitleMinimizeTests(unittest.TestCase):
    """«—» de la barra de título: música activa → modo compacto.

    Es la única entrada al reproductor compacto (los botones
    «Minimizar»/«Vista compacta» de los reproductores musicales se
    eliminaron). Sin música activa, o ya en compacto, minimiza
    clásico. «❐» es la única salida: restaura el estado anterior.
    """

    @staticmethod
    def _window(active: bool = True, compact: bool = False, panel: bool = True):
        from ui.main_window import MainWindow

        win = MainWindow.__new__(MainWindow)
        win.config = {"media": {}}
        win._compact_mode = compact
        win._music_compact_panel = object() if panel else None
        win._music_last_payload = {"active": active}
        calls: list[str] = []
        win.toggle_compact_mode = lambda: calls.append("compact")
        win.showMinimized = lambda: calls.append("minimize")
        return win, calls

    def _run(self, win) -> None:
        from ui.main_window import MainWindow

        MainWindow._on_title_minimize_requested(win)

    def test_active_music_enters_compact(self) -> None:
        win, calls = self._window(active=True)
        self._run(win)
        self.assertEqual(calls, ["compact"])

    def test_no_music_minimizes_classic(self) -> None:
        win, calls = self._window(active=False)
        self._run(win)
        self.assertEqual(calls, ["minimize"])

    def test_already_compact_minimizes_classic(self) -> None:
        win, calls = self._window(active=True, compact=True)
        self._run(win)
        self.assertEqual(calls, ["minimize"])

    def test_no_panel_minimizes_classic(self) -> None:
        win, calls = self._window(active=True, panel=False)
        self._run(win)
        self.assertEqual(calls, ["minimize"])


class TitleMaximizeCompactTests(unittest.TestCase):
    """«❐» de la barra de título: en compacto sale restaurando."""

    @staticmethod
    def _window(compact: bool, maximized: bool = False):
        from ui.main_window import MainWindow

        win = MainWindow.__new__(MainWindow)
        win.config = {"media": {}}
        win._compact_mode = compact
        win.title_bar = None
        calls: list[str] = []
        win._exit_compact_mode = lambda: calls.append("exit-compact")
        win.showNormal = lambda: calls.append("normal")
        win.showMaximized = lambda: calls.append("maximized")
        win._maximized = maximized
        win.isMaximized = lambda: bool(win._maximized)
        return win, calls

    def test_in_compact_exits_compact(self) -> None:
        from ui.main_window import MainWindow

        win, calls = self._window(compact=True)
        MainWindow._on_title_maximize_requested(win)
        self.assertEqual(calls, ["exit-compact"])

    def test_not_compact_maximizes(self) -> None:
        from ui.main_window import MainWindow

        win, calls = self._window(compact=False, maximized=False)
        MainWindow._on_title_maximize_requested(win)
        self.assertEqual(calls, ["maximized"])

    def test_not_compact_restores(self) -> None:
        from ui.main_window import MainWindow

        win, calls = self._window(compact=False, maximized=True)
        MainWindow._on_title_maximize_requested(win)
        self.assertEqual(calls, ["normal"])


class CompactAutoExitTests(unittest.TestCase):
    """Sin música, el modo compacto se sale solo (no queda vacío)."""

    @staticmethod
    def _window(compact: bool):
        from ui.main_window import MainWindow

        win = MainWindow.__new__(MainWindow)
        win.config = {"media": {}}
        win._compact_mode = compact
        win._music_mini = None
        win._music_compact_panel = None
        win._music_last_payload = {}
        calls: list[str] = []
        win._exit_compact_mode = lambda: calls.append("exit")
        return win, calls

    def test_stopped_music_exits_compact(self) -> None:
        from ui.main_window import MainWindow

        win, calls = self._window(compact=True)
        MainWindow._on_music_playback_state(win, {"active": False})
        self.assertEqual(calls, ["exit"])

    def test_active_music_stays_in_compact(self) -> None:
        from ui.main_window import MainWindow

        win, calls = self._window(compact=True)
        MainWindow._on_music_playback_state(win, {"active": True})
        self.assertEqual(calls, [])

    def test_inactive_outside_compact_no_exit(self) -> None:
        from ui.main_window import MainWindow

        win, calls = self._window(compact=False)
        MainWindow._on_music_playback_state(win, {"active": False})
        self.assertEqual(calls, [])


class CompactToggleMaximizedTests(unittest.TestCase):
    """toggle_compact_mode con la ventana MAXIMIZADA (arranque habitual).

    Sin salir del maximizado primero, el WM ignora el resize y el
    panel quedaba dentro de la ventana maximizada («otra vista»);
    al salir hay que restaurar el ESTADO maximizado, no una
    geometría gigante.
    """

    @staticmethod
    def _window(maximized: bool):
        from ui.main_window import MainWindow

        win = MainWindow.__new__(MainWindow)
        win.config = {"media": {}}
        win._compact_mode = False
        win._compact_prev_geometry = None
        win._compact_prev_minimum = None
        win._compact_prev_maximized = False
        win._music_last_payload = {"active": True}
        win._music_mini = None
        win._music_compact_panel = mock.Mock()
        win.tabs = mock.Mock()
        win.ocio_tab = mock.Mock()
        win.ocio_tab._music_queue = []
        win.ocio_tab._music_queue_pos_int = lambda: -1
        win.title_bar = None
        order: list[str] = []
        win.isMaximized = lambda: maximized
        win.geometry = lambda: object()
        win.minimumSize = lambda: object()
        win.showNormal = lambda: order.append("showNormal")
        win.showMaximized = lambda: order.append("showMaximized")
        win.setGeometry = lambda *a: order.append("setGeometry")
        win.resize = lambda *a: order.append("resize")
        win.setMinimumSize = lambda *a: None
        win.width = lambda: 800
        return win, order

    def test_enter_from_maximized_shows_normal_before_resize(self) -> None:
        from ui.main_window import MainWindow

        win, order = self._window(maximized=True)
        MainWindow.toggle_compact_mode(win)
        self.assertTrue(win._compact_mode)
        self.assertTrue(win._compact_prev_maximized)
        self.assertIn("showNormal", order)
        self.assertIn("resize", order)
        self.assertLess(order.index("showNormal"), order.index("resize"))

    def test_enter_from_normal_skips_show_normal(self) -> None:
        from ui.main_window import MainWindow

        win, order = self._window(maximized=False)
        MainWindow.toggle_compact_mode(win)
        self.assertTrue(win._compact_mode)
        self.assertFalse(win._compact_prev_maximized)
        self.assertNotIn("showNormal", order)
        self.assertIn("resize", order)

    def test_exit_restores_maximized_state(self) -> None:
        from ui.main_window import MainWindow

        win, order = self._window(maximized=True)
        win._compact_prev_maximized = True
        win._compact_mode = True
        order.clear()
        MainWindow._exit_compact_mode(win)
        self.assertIn("showMaximized", order)
        self.assertNotIn("setGeometry", order)

    def test_exit_restores_geometry_when_not_maximized(self) -> None:
        from ui.main_window import MainWindow

        win, order = self._window(maximized=False)
        win._compact_prev_geometry = object()
        win._compact_mode = True
        order.clear()
        MainWindow._exit_compact_mode(win)
        self.assertIn("setGeometry", order)
        self.assertNotIn("showMaximized", order)


if __name__ == "__main__":
    unittest.main()
