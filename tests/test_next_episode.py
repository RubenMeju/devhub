"""Tests Fase 4: tarjeta del siguiente + autoplay (offscreen, sin red).

Deterministas: la cuenta atrás se avanza llamando a ``_on_tick()``
(la QTimer real solo se verifica en intervalo); ningún test espera 8 s.
"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from PySide6.QtWidgets import QApplication  # noqa: E402

import ui.player_widget as pw  # noqa: E402
from ui.next_episode_card import COUNTDOWN_SECONDS, NextEpisodeCard  # noqa: E402
from ui.player_widget import PlayerWidget  # noqa: E402


def _app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _teardown(widget: PlayerWidget) -> None:
    try:
        widget.shutdown()
    except Exception:
        pass
    try:
        widget.deleteLater()
    except Exception:
        pass
    _app().processEvents()


def _series_widget(autoplay: bool = True) -> PlayerWidget:
    widget = PlayerWidget()
    widget.set_autoplay_enabled(autoplay)
    widget._item = {"path": "/tmp/a.mp4", "title": "Show", "kind": "series"}
    widget._next_item = {
        "path": "/tmp/b.mp4", "title": "Show", "kind": "series",
        "show": "Show", "season": 8, "episode": 4, "episode_title": "T",
        "poster": None,
    }
    widget._duration_ms = 100000
    widget._fill_next_cards()
    return widget


class SuggestionTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()

    def tearDown(self) -> None:
        _app().processEvents()

    def test_appears_within_30s(self) -> None:
        widget = _series_widget()
        widget.show()
        try:
            widget._position_ms = 70000  # quedan 30 s
            widget._update_next_state()
            self.assertEqual(widget._next_card.state(), "suggestion")
            self.assertTrue(widget._next_card.isVisible())
            self.assertEqual(widget._next_card.kicker.text(), "Siguiente · S08E04")
        finally:
            _teardown(widget)

    def test_not_before_30s(self) -> None:
        widget = _series_widget()
        widget.show()
        try:
            widget._position_ms = 69999 - 30000  # quedan 60 s
            widget._duration_ms = 100000
            widget._update_next_state()
            self.assertEqual(widget._next_card.state(), "hidden")
            widget._position_ms = 10000
            widget._update_next_state()
            self.assertEqual(widget._next_card.state(), "hidden")
        finally:
            _teardown(widget)

    def test_unknown_duration_only_at_end(self) -> None:
        if not pw.has_multimedia():
            self.skipTest("Qt Multimedia unavailable")
        from PySide6.QtMultimedia import QMediaPlayer as _P

        widget = _series_widget()
        widget.show()
        try:
            widget._duration_ms = 0
            widget._position_ms = 50000
            widget._update_next_state()
            self.assertEqual(widget._next_card.state(), "hidden")
            widget._on_media_status(_P.MediaStatus.EndOfMedia)
            self.assertNotEqual(widget._next_card.state(), "hidden")
        finally:
            _teardown(widget)

    def test_no_card_without_next_movie_or_dismissed(self) -> None:
        widget = _series_widget()
        widget.show()
        try:
            widget._next_item = None  # último episodio / archivo borrado
            widget._position_ms = 90000
            widget._update_next_state()
            self.assertEqual(widget._next_card.state(), "hidden")
            widget._item = {"path": "/tmp/m.mp4", "title": "Peli", "kind": "movie"}
            widget._next_item = {"path": "/tmp/n.mp4", "title": "X", "kind": "movie"}
            widget._on_next_dismissed()  # flags coherentes aunque no elegible
            if pw.has_multimedia():
                from PySide6.QtMultimedia import QMediaPlayer as _P

                widget._on_media_status(_P.MediaStatus.EndOfMedia)
            self.assertEqual(widget._next_card.state(), "hidden")
        finally:
            _teardown(widget)

    def test_dismiss_does_not_reappear(self) -> None:
        widget = _series_widget()
        widget.show()
        try:
            widget._position_ms = 80000
            widget._update_next_state()
            self.assertEqual(widget._next_card.state(), "suggestion")
            widget._next_card.btn_close.click()
            self.assertTrue(widget._next_dismissed)
            widget._position_ms = 90000
            widget._update_next_state()
            self.assertEqual(widget._next_card.state(), "hidden")
        finally:
            _teardown(widget)

    def test_seek_back_hides_big_next_button(self) -> None:
        # Regresión: tras EndOfMedia el botón grande "Reproducir
        # siguiente" quedaba visible aunque el usuario buscara atrás.
        if not pw.has_multimedia():
            self.skipTest("Qt Multimedia unavailable")
        from types import SimpleNamespace

        from PySide6.QtMultimedia import QMediaPlayer as _P

        widget = _series_widget()
        widget.show()
        try:
            widget._on_media_status(_P.MediaStatus.EndOfMedia)
            self.assertTrue(widget._ended)
            self.assertTrue(widget.btn_next.isVisible())
            # Solo importa que setPosition acepte el seek.
            widget._player = SimpleNamespace(setPosition=lambda ms: None)
            self.assertTrue(widget.request_seek(1000, origin="keyboard"))
            self.assertFalse(widget._ended)
            self.assertFalse(widget.btn_next.isVisible())
        finally:
            _teardown(widget)


class CountdownTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()

    def tearDown(self) -> None:
        _app().processEvents()

    def _end(self, widget: PlayerWidget) -> None:
        from PySide6.QtMultimedia import QMediaPlayer as _P

        widget._on_media_status(_P.MediaStatus.EndOfMedia)

    def test_autoplay_on_counts_down_and_fires_once(self) -> None:
        if not pw.has_multimedia():
            self.skipTest("Qt Multimedia unavailable")
        widget = _series_widget(autoplay=True)
        widget.show()
        fired: list[dict] = []
        widget.next_requested.connect(fired.append)
        try:
            self._end(widget)
            card = widget._next_card
            self.assertEqual(card.state(), "countdown")
            self.assertTrue(card.is_counting())
            self.assertIn("8", card.countdown_label.text())
            for _ in range(COUNTDOWN_SECONDS):
                card._on_tick()
            self.assertEqual(len(fired), 1)
            self.assertEqual(fired[0]["path"], "/tmp/b.mp4")
            self.assertFalse(card.is_counting())
            # Ticks extra no re-disparan.
            card._on_tick()
            self.assertEqual(len(fired), 1)
        finally:
            _teardown(widget)

    def test_timer_resolution_1s(self) -> None:
        card = NextEpisodeCard()
        try:
            self.assertEqual(card._timer.interval(), 1000)
        finally:
            card.deleteLater()

    def test_cancel_does_not_fire(self) -> None:
        if not pw.has_multimedia():
            self.skipTest("Qt Multimedia unavailable")
        widget = _series_widget(autoplay=True)
        widget.show()
        fired: list[dict] = []
        widget.next_requested.connect(fired.append)
        try:
            self._end(widget)
            card = widget._next_card
            self.assertTrue(card.is_counting())
            card.btn_cancel.click()
            self.assertEqual(card.state(), "finished")
            self.assertFalse(card.is_counting())
            for _ in range(COUNTDOWN_SECONDS + 2):
                card._on_tick()
            self.assertEqual(fired, [])
        finally:
            _teardown(widget)

    def test_autoplay_off_manual_without_countdown(self) -> None:
        if not pw.has_multimedia():
            self.skipTest("Qt Multimedia unavailable")
        widget = _series_widget(autoplay=False)
        widget.show()
        fired: list[dict] = []
        widget.next_requested.connect(fired.append)
        try:
            self._end(widget)
            card = widget._next_card
            self.assertEqual(card.state(), "finished")
            self.assertFalse(card.is_counting())
            self.assertTrue(card.btn_play.isVisible())
            card.btn_play.click()
            self.assertEqual(len(fired), 1)
        finally:
            _teardown(widget)

    def test_seek_back_cancels_and_no_rearm(self) -> None:
        if not pw.has_multimedia():
            self.skipTest("Qt Multimedia unavailable")
        widget = _series_widget(autoplay=True)
        widget.show()
        try:
            self._end(widget)
            card = widget._next_card
            self.assertTrue(card.is_counting())
            widget._position_ms = 100000
            widget._note_manual_seek(10000)  # seek atrás
            self.assertTrue(widget._next_no_rearm)
            self.assertFalse(card.is_counting())
            self.assertEqual(card.state(), "finished")
            # Aunque vuelva a terminar, no rearma en este episodio.
            self._end(widget)
            self.assertFalse(card.is_counting())
            self.assertEqual(card.state(), "finished")
        finally:
            _teardown(widget)

    def test_stop_back_shutdown_cancel(self) -> None:
        if not pw.has_multimedia():
            self.skipTest("Qt Multimedia unavailable")
        for closer in ("stop", "back", "shutdown"):
            widget = _series_widget(autoplay=True)
            widget.show()
            try:
                self._end(widget)
                self.assertTrue(widget._next_card.is_counting())
                if closer == "stop":
                    if widget._player is None:
                        continue
                    widget.stop()
                elif closer == "back":
                    widget._on_back()
                else:
                    widget.shutdown()
                cards = [c for c in widget._next_cards()]
                self.assertTrue(
                    all(not c.is_counting() for c in cards),
                    f"cuenta activa tras {closer}",
                )
            finally:
                _teardown(widget)

    def test_fs_enter_exit_keeps_remaining(self) -> None:
        if not pw.has_multimedia():
            self.skipTest("Qt Multimedia unavailable")
        widget = _series_widget(autoplay=True)
        widget.show()
        _app().processEvents()
        try:
            self._end(widget)
            emb = widget._next_card
            self.assertTrue(emb.is_counting())
            for _ in range(3):
                emb._on_tick()  # restante 5
            widget.toggle_fullscreen()
            _app().processEvents()
            self.assertTrue(widget._is_fullscreen)
            fs = widget._next_card_fs
            self.assertIsNotNone(fs)
            assert fs is not None
            self.assertTrue(fs.is_counting())
            self.assertEqual(fs.countdown_remaining(), 5)
            self.assertFalse(emb.is_counting())
            widget.toggle_fullscreen()
            _app().processEvents()
            self.assertFalse(widget._is_fullscreen)
            self.assertTrue(emb.is_counting())
            self.assertEqual(emb.countdown_remaining(), 5)
            self.assertFalse(fs.is_counting())
        finally:
            _teardown(widget)


class SaveUnchangedTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()

    def tearDown(self) -> None:
        _app().processEvents()

    def test_save_progress_payload_unchanged(self) -> None:
        import tempfile

        widget = _series_widget(autoplay=True)
        widget.show()
        tmp = tempfile.NamedTemporaryFile(suffix=".mp4", delete=False)
        try:
            path = tmp.name
            tmp.close()
            widget._item = dict(widget._item or {})
            widget._item["path"] = path
            payloads: list[dict] = []
            widget.save_progress.connect(payloads.append)
            widget._position_ms = 80000
            widget._update_next_state()
            widget._on_position_changed(80001)
            self.assertGreaterEqual(len(payloads), 1)
            for payload in payloads:
                self.assertEqual(
                    set(payload.keys()),
                    {"path", "title", "kind", "progress_ms", "duration_ms",
                     "year", "subtitle"},
                )
                self.assertEqual(payload["progress_ms"], 80001)
                self.assertEqual(payload["duration_ms"], 100000)
        finally:
            try:
                Path(path).unlink()
            except Exception:
                pass
            _teardown(widget)

    def test_no_multimedia_does_not_break(self) -> None:
        widget = PlayerWidget()
        widget.show()
        try:
            widget._player = None
            widget._item = {"path": "/tmp/a.mp4", "title": "S", "kind": "series"}
            widget._next_item = {"path": "/tmp/b.mp4", "title": "S",
                                 "kind": "series"}
            widget._duration_ms = 100000
            widget._position_ms = 90000
            widget._update_next_state()  # no debe lanzar
            self.assertEqual(widget._next_card.state(), "suggestion")
            widget._player = None
            widget._on_next_cancel()
            widget._on_next_dismissed()
        finally:
            _teardown(widget)


class SettingsTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()

    def tearDown(self) -> None:
        _app().processEvents()

    def test_autoplay_toggle_persists(self) -> None:
        from core import config as cfg

        self.assertTrue(cfg.sanitize_autoplay_next(None))
        self.assertTrue(cfg.sanitize_autoplay_next("x"))
        self.assertFalse(cfg.sanitize_autoplay_next(False))
        self.assertTrue(cfg.sanitize_autoplay_next(True))

        captured: dict = {}

        def _fake_update_config(mut):
            dummy: dict = {"media": {}}
            mut(dummy)
            captured.update(dummy)
            return dummy, mock.Mock()

        with mock.patch.object(
            cfg, "update_config", side_effect=_fake_update_config
        ):
            fresh, _res = cfg.update_media_preferences(autoplay_next=False)
            self.assertFalse(fresh["media"]["autoplay_next"])
            self.assertEqual(captured["media"]["autoplay_next"], False)
            with self.assertRaises(Exception):
                cfg.update_media_preferences(autoplay_next="si")

    def test_dialog_checkbox_reflects_config(self) -> None:
        from ui.settings_dialog import SettingsDialog

        dlg = SettingsDialog(config={"media": {"autoplay_next": False}})
        try:
            self.assertFalse(dlg.chk_autoplay_next.isChecked())
        finally:
            dlg.deleteLater()
        dlg2 = SettingsDialog(config={"media": {}})
        try:
            self.assertTrue(dlg2.chk_autoplay_next.isChecked())
        finally:
            dlg2.deleteLater()

    def test_mouse_led_off_toggle_persists(self) -> None:
        from core import config as cfg

        self.assertTrue(cfg.sanitize_mouse_led_off_in_fullscreen(None))
        self.assertTrue(cfg.sanitize_mouse_led_off_in_fullscreen("x"))
        self.assertTrue(cfg.sanitize_mouse_led_off_in_fullscreen(1))
        self.assertFalse(cfg.sanitize_mouse_led_off_in_fullscreen(False))
        self.assertTrue(cfg.sanitize_mouse_led_off_in_fullscreen(True))

        captured: dict = {}

        def _fake_update_config(mut):
            dummy: dict = {"media": {}}
            mut(dummy)
            captured.update(dummy)
            return dummy, mock.Mock()

        with mock.patch.object(
            cfg, "update_config", side_effect=_fake_update_config
        ):
            fresh, _res = cfg.update_media_preferences(
                mouse_led_off_in_fullscreen=False
            )
            self.assertFalse(fresh["media"]["mouse_led_off_in_fullscreen"])
            self.assertEqual(
                captured["media"]["mouse_led_off_in_fullscreen"], False
            )
            with self.assertRaises(Exception):
                cfg.update_media_preferences(mouse_led_off_in_fullscreen="si")

    def test_dialog_mouse_led_checkbox_reflects_config(self) -> None:
        from ui.settings_dialog import SettingsDialog

        dlg = SettingsDialog(
            config={"media": {"mouse_led_off_in_fullscreen": False}}
        )
        try:
            self.assertFalse(dlg.chk_mouse_led_off.isChecked())
        finally:
            dlg.deleteLater()
        dlg2 = SettingsDialog(config={"media": {}})
        try:
            self.assertTrue(dlg2.chk_mouse_led_off.isChecked())
        finally:
            dlg2.deleteLater()


class CardHeightTests(unittest.TestCase):
    """La tarjeta horizontal no supera ~130 px en ningún estado."""

    def setUp(self) -> None:
        _app()

    def tearDown(self) -> None:
        _app().processEvents()

    def _heights(self, card: NextEpisodeCard) -> int:
        card.show()
        _app().processEvents()
        hint = int(card.sizeHint().height())
        card.hide()
        return hint

    def test_height_within_budget_in_all_states(self) -> None:
        import tempfile

        from PySide6.QtGui import QPixmap

        for poster in (None, "poster"):
            card = NextEpisodeCard()
            try:
                if poster is not None:
                    tmp = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
                    try:
                        pix = QPixmap(320, 480)
                        pix.fill("#123456")
                        pix.save(tmp.name)
                        tmp.close()
                        card.set_next("Show", 8, 4, "Episodio", tmp.name)
                    finally:
                        Path(tmp.name).unlink(missing_ok=True)
                else:
                    card.set_next("Show", 8, 4, "Episodio", None)
                for compact in (False, True):
                    card.set_compact(compact)
                    card.show_suggestion()
                    self.assertLessEqual(self._heights(card), 130)
                    card.show_finished()
                    self.assertLessEqual(self._heights(card), 130)
                    card.start_countdown(8)
                    try:
                        self.assertLessEqual(self._heights(card), 130)
                        self.assertTrue(card.countdown_label.isVisibleTo(card))
                        self.assertTrue(card.btn_cancel.isVisibleTo(card))
                    finally:
                        card.cancel_countdown()
                    card.hide_card()
            finally:
                card.deleteLater()

    def test_thumbnail_click_fires_play_once(self) -> None:
        card = NextEpisodeCard()
        try:
            fired: list = []
            card.play_requested.connect(lambda: fired.append(True))
            card.set_next("Show", 8, 4, "Episodio", None)
            card.show_suggestion()
            _app().processEvents()
            self.assertTrue(card.thumb_frame.isVisibleTo(card))
            card.btn_play.click()
            self.assertEqual(len(fired), 1)
        finally:
            card.deleteLater()


if __name__ == "__main__":
    unittest.main()
