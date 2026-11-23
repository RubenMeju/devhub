"""Tests de pantalla completa del reproductor (opción A del diagnóstico).

Cubre, sin datos reales ni medios personales:
- Creación de ControlOverlay + FullscreenWindow.
- Mostrar / ocultar controles y cursor.
- Temporizador único singleShot (~3s) y su reinicio.
- Protección durante interacción con sliders.
- Play/pausa, seek, volumen y silencio desde el overlay.
- Sincronización entre controles normales y fullscreen.
- Salida por botón y por Escape.
- Conmutación de VideoOutput sin detener el reproductor.
- Continuidad de posición, cierre de ventana, stop, error y shutdown.

Todo offscreen; los ficheros son sintéticos en directorios temporales.
"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from ui import player_widget as pw  # noqa: E402
from ui.player_overlay import (  # noqa: E402
    HIDE_DELAY_MS,
    ControlOverlay,
    FullscreenWindow,
)
from ui.player_widget import PlayerWidget  # noqa: E402


def _app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _make_widget() -> PlayerWidget:
    _app()
    return PlayerWidget()


class OverlayCreationTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()

    def test_overlay_has_all_controls(self) -> None:
        overlay = ControlOverlay()
        try:
            for name in (
                "btn_play",
                "seek_slider",
                "time_current",
                "time_total",
                "btn_mute",
                "volume_slider",
                "btn_exit",
            ):
                self.assertTrue(hasattr(overlay, name), name)
            self.assertEqual(overlay.seek_slider.orientation(), Qt.Orientation.Horizontal)
            self.assertEqual(overlay.volume_slider.maximum(), 100)
        finally:
            overlay.deleteLater()

    def test_fullscreen_window_has_video_and_osd(self) -> None:
        from ui.player_overlay import FullscreenWindow as _FW

        win = FullscreenWindow()
        try:
            self.assertIsNotNone(win.video_widget)
            # La OSD es top-level (hija del servidor X, no de la ventana).
            osd = ControlOverlay(None, top_level=True)
            try:
                self.assertTrue(bool(osd.windowFlags() & Qt.WindowType.WindowStaysOnTopHint))
                self.assertTrue(
                    bool(osd.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus)
                )
                self.assertTrue(
                    bool(osd.windowFlags() & Qt.WindowType.X11BypassWindowManagerHint)
                )
                win.overlay = osd
                win.resize(1280, 720)
                win.show()
                _app().processEvents()
                win.place_overlay(osd)
                osd.setVisible(True)
                _app().processEvents()
                g = osd.geometry()
                fg = win.geometry()
                self.assertGreater(g.width(), 200)
                # Abajo y centrada respecto a la ventana fullscreen.
                self.assertGreaterEqual(g.y(), fg.y() + fg.height() - 64 - 40)
                self.assertLessEqual(g.y() + g.height(), fg.y() + fg.height() + 40)
                self.assertGreaterEqual(g.x(), fg.x())
            finally:
                osd.deleteLater()
        finally:
            win.deleteLater()

    def test_hide_delay_is_about_3s(self) -> None:
        self.assertEqual(HIDE_DELAY_MS, 3000)


class FullscreenEnterExitTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()
        if not pw.has_multimedia():
            self.skipTest("Qt Multimedia unavailable")

    def test_enter_switches_video_output_and_exit_restores(self) -> None:
        widget = _make_widget()
        try:
            widget.toggle_fullscreen()
            _app().processEvents()
            self.assertTrue(widget._is_fullscreen)
            self.assertTrue(widget._fs_window.isVisible())
            self.assertTrue(widget._fs_overlay.isVisible())
            self.assertIs(widget._player.videoOutput(), widget._fs_window.video_widget)
            widget.exit_fullscreen()
            _app().processEvents()
            self.assertFalse(widget._is_fullscreen)
            self.assertFalse(widget._fs_window.isVisible())
            self.assertIs(widget._player.videoOutput(), widget._video)
        finally:
            widget.shutdown()
            widget.deleteLater()

    def test_toggle_twice_returns_to_normal(self) -> None:
        widget = _make_widget()
        try:
            widget.toggle_fullscreen()
            widget.toggle_fullscreen()
            self.assertFalse(widget._is_fullscreen)
            self.assertIs(widget._player.videoOutput(), widget._video)
        finally:
            widget.shutdown()
            widget.deleteLater()

    def test_exit_button_signal_leaves_fullscreen(self) -> None:
        widget = _make_widget()
        try:
            widget.toggle_fullscreen()
            widget._fs_overlay.exit_requested.emit()
            _app().processEvents()
            self.assertFalse(widget._is_fullscreen)
            # La OSD es top-level: no se oculta con la ventana, debe
            # ocultarse explícitamente al salir.
            self.assertFalse(widget._fs_overlay.isVisible())
        finally:
            widget.shutdown()
            widget.deleteLater()

    def test_single_qmediaplayer_no_recreation(self) -> None:
        widget = _make_widget()
        try:
            player_before = widget._player
            widget.toggle_fullscreen()
            self.assertIs(widget._player, player_before)
            widget.exit_fullscreen()
            self.assertIs(widget._player, player_before)
        finally:
            widget.shutdown()
            widget.deleteLater()


class VisibilityTimerTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()
        if not pw.has_multimedia():
            self.skipTest("Qt Multimedia unavailable")

    def test_timer_is_single_shot_3s(self) -> None:
        widget = _make_widget()
        try:
            self.assertTrue(widget._hide_timer.isSingleShot())
            self.assertEqual(widget._hide_timer.interval(), 3000)
        finally:
            widget.deleteLater()

    def test_activity_shows_and_timeout_hides_with_cursor(self) -> None:
        from PySide6.QtCore import QEvent, QPointF
        from PySide6.QtGui import QMouseEvent

        widget = _make_widget()
        try:
            widget.toggle_fullscreen()
            # Forzar ocultación y comprobar cursor oculto.
            widget._hide_fs_controls()
            self.assertFalse(widget._fs_overlay.isVisible())
            self.assertEqual(
                widget._fs_window.cursor().shape(), Qt.CursorShape.BlankCursor
            )
            # Actividad (vía eventFilter, como un movimiento real) muestra.
            ev = QMouseEvent(
                QEvent.Type.MouseMove,
                QPointF(100, 100),
                Qt.MouseButton.NoButton,
                Qt.MouseButton.NoButton,
                Qt.KeyboardModifier.NoModifier,
            )
            widget.eventFilter(widget._fs_window, ev)
            self.assertTrue(widget._fs_overlay.isVisible())
            self.assertEqual(
                widget._fs_window.cursor().shape(), Qt.CursorShape.ArrowCursor
            )
            self.assertTrue(widget._hide_timer.isActive())
            # Timeout oculta de nuevo.
            widget._on_hide_timeout()
            self.assertFalse(widget._fs_overlay.isVisible())
            self.assertEqual(
                widget._fs_window.cursor().shape(), Qt.CursorShape.BlankCursor
            )
        finally:
            widget.shutdown()
            widget.deleteLater()

    def test_interaction_blocks_hiding_until_released(self) -> None:
        widget = _make_widget()
        try:
            widget.toggle_fullscreen()
            overlay = widget._fs_overlay
            overlay.seek_slider.sliderPressed.emit()
            self.assertTrue(overlay.is_interacting())
            widget._on_hide_timeout()  # debe rearmar, no ocultar
            self.assertTrue(overlay.isVisible())
            self.assertTrue(widget._hide_timer.isActive())
            overlay.seek_slider.sliderReleased.emit()
            self.assertFalse(overlay.is_interacting())
            widget._on_hide_timeout()
            self.assertFalse(overlay.isVisible())
        finally:
            widget.shutdown()
            widget.deleteLater()


class OverlayControlsTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()
        if not pw.has_multimedia():
            self.skipTest("Qt Multimedia unavailable")

    def test_play_pause_from_overlay_uses_same_slot(self) -> None:
        widget = _make_widget()
        try:
            widget.toggle_fullscreen()
            with mock.patch.object(widget, "toggle_play") as toggle:
                widget._fs_overlay.btn_play.click()
                self.assertTrue(toggle.called)
        finally:
            widget.shutdown()
            widget.deleteLater()

    def test_state_change_syncs_both_play_buttons(self) -> None:
        from PySide6.QtMultimedia import QMediaPlayer as _P

        widget = _make_widget()
        try:
            widget.toggle_fullscreen()
            with mock.patch.object(
                type(widget._player),
                "playbackState",
                return_value=_P.PlaybackState.PlayingState,
            ):
                widget._on_state_changed(_P.PlaybackState.PlayingState)
            # El embebido indica el estado solo con icono (Fase 1);
            # el overlay fullscreen conserva texto hasta F1.3.
            # Ver _refresh_play_button y ControlOverlay.set_playing.
            self.assertFalse(widget.btn_play.icon().isNull())
            self.assertIn("Espacio", widget.btn_play.toolTip())
            self.assertFalse(widget._fs_overlay.btn_play.icon().isNull())
            self.assertIn("Espacio", widget._fs_overlay.btn_play.toolTip())
            with mock.patch.object(
                type(widget._player),
                "playbackState",
                return_value=_P.PlaybackState.PausedState,
            ):
                widget._on_state_changed(_P.PlaybackState.PausedState)
            self.assertFalse(widget.btn_play.icon().isNull())
            self.assertIn("Espacio", widget.btn_play.toolTip())
            self.assertFalse(widget._fs_overlay.btn_play.icon().isNull())
            self.assertIn("Espacio", widget._fs_overlay.btn_play.toolTip())
        finally:
            widget.shutdown()
            widget.deleteLater()

    def test_position_syncs_overlay_slider_and_times(self) -> None:
        widget = _make_widget()
        try:
            widget.toggle_fullscreen()
            widget._on_duration_changed(120000)
            widget._on_position_changed(61000)
            self.assertEqual(widget._fs_overlay.seek_slider.maximum(), 120000)
            self.assertEqual(widget._fs_overlay.seek_slider.value(), 61000)
            self.assertEqual(widget._fs_overlay.time_current.text(), "1:01")
            self.assertEqual(widget._fs_overlay.time_total.text(), "2:00")
            self.assertEqual(widget.seek_slider.value(), 61000)
        finally:
            widget.shutdown()
            widget.deleteLater()

    def test_seek_from_overlay_moves_player(self) -> None:
        widget = _make_widget()
        try:
            widget.toggle_fullscreen()
            widget._duration_ms = 120000
            with mock.patch.object(widget._player, "setPosition") as set_pos:
                widget._fs_overlay.seek_requested.emit(45000)
                self.assertTrue(set_pos.called)
                self.assertEqual(set_pos.call_args[0][0], 45000)
            self.assertEqual(widget._position_ms, 45000)
        finally:
            widget.shutdown()
            widget.deleteLater()

    def test_volume_and_mute_sync_both_ways(self) -> None:
        widget = _make_widget()
        try:
            widget.toggle_fullscreen()
            widget._on_volume_changed(30)
            self.assertEqual(widget._fs_overlay.volume_slider.value(), 30)
            # Overlay -> reproductor (sin bucle de señales).
            widget._fs_overlay.volume_changed.emit(55)
            _app().processEvents()
            self.assertEqual(widget.volume_slider.value(), 55)
            # Mute desde overlay usa el mismo slot y sincroniza iconos.
            # Ambos usan solo icono SVG (Fase 1).
            widget.toggle_mute()
            self.assertFalse(widget.btn_mute.icon().isNull())
            self.assertIn("(M)", widget.btn_mute.toolTip())
            self.assertFalse(widget._fs_overlay.btn_mute.icon().isNull())
            widget.toggle_mute()
            self.assertFalse(widget.btn_mute.icon().isNull())
            self.assertFalse(widget._fs_overlay.btn_mute.icon().isNull())
        finally:
            widget.shutdown()
            widget.deleteLater()


class KeyboardTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()

    def test_fullscreen_keys_emit_actions(self) -> None:
        from PySide6.QtCore import QEvent
        from PySide6.QtGui import QKeyEvent

        win = FullscreenWindow()
        try:
            # Registrar acción y valor por separado.
            seen: list[str] = []
            vals: list[int] = []
            win.key_action.connect(seen.append)
            win.key_value.connect(vals.append)

            def press(key) -> None:
                ev = QKeyEvent(QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier)
                win.keyPressEvent(ev)

            press(Qt.Key.Key_Escape)
            press(Qt.Key.Key_Space)
            press(Qt.Key.Key_Left)
            press(Qt.Key.Key_M)
            self.assertEqual(seen, ["play_toggle", "seek_delta", "mute"])
            # Escape emite exit_requested en lugar de key_action.
            self.assertEqual(vals, [-1, -10000, -1])
        finally:
            win.deleteLater()

    def test_escape_request_exits_fullscreen(self) -> None:
        if not pw.has_multimedia():
            self.skipTest("Qt Multimedia unavailable")
        widget = _make_widget()
        try:
            widget.toggle_fullscreen()
            widget._fs_window.exit_requested.emit()
            self.assertFalse(widget._is_fullscreen)
        finally:
            widget.shutdown()
            widget.deleteLater()

    def test_key_actions_drive_player(self) -> None:
        if not pw.has_multimedia():
            self.skipTest("Qt Multimedia unavailable")
        widget = _make_widget()
        try:
            widget.toggle_fullscreen()
            widget._position_ms = 50000
            widget._duration_ms = 120000
            with mock.patch.object(widget, "toggle_play") as toggle:
                widget._on_fs_key_action("play_toggle")
                self.assertTrue(toggle.called)
            with mock.patch.object(widget, "toggle_mute") as mute:
                widget._on_fs_key_action("mute")
                self.assertTrue(mute.called)
            with mock.patch.object(widget._player, "setPosition") as set_pos:
                widget._fs_key_value = -10000
                widget._on_fs_key_action("seek_delta")
                set_pos.assert_called_once_with(40000)
            widget._on_fs_key_action("exit")
            self.assertFalse(widget._is_fullscreen)
        finally:
            widget.shutdown()
            widget.deleteLater()


class LifecycleTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()
        if not pw.has_multimedia():
            self.skipTest("Qt Multimedia unavailable")
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_position_preserved_across_enter_exit(self) -> None:
        widget = _make_widget()
        try:
            widget._position_ms = 77000
            widget._duration_ms = 200000
            widget.toggle_fullscreen()
            self.assertEqual(widget._position_ms, 77000)
            widget.exit_fullscreen()
            self.assertEqual(widget._position_ms, 77000)
            self.assertEqual(widget._duration_ms, 200000)
        finally:
            widget.shutdown()
            widget.deleteLater()

    def test_stop_in_fullscreen_keeps_window_no_zero_save(self) -> None:
        widget = _make_widget()
        try:
            fake = self.root / "clip.mp4"
            fake.write_bytes(b"fake-video")
            widget._item = {"path": str(fake), "title": "X", "kind": "movie"}
            widget._position_ms = 42000
            widget._duration_ms = 100000
            widget.toggle_fullscreen()
            saves: list[dict] = []
            widget.save_progress.connect(saves.append)
            widget.stop()
            # Stop expreso no cierra la ventana: el usuario puede reanudar.
            self.assertTrue(widget._is_fullscreen)
            self.assertTrue(all(s["progress_ms"] == 42000 for s in saves))
        finally:
            widget.shutdown()
            widget.deleteLater()

    def test_open_new_item_and_error_leave_fullscreen(self) -> None:
        widget = _make_widget()
        try:
            widget.toggle_fullscreen()
            fake = self.root / "next.mp4"
            fake.write_bytes(b"fake-video")
            widget.open_item({"path": str(fake), "title": "Next", "kind": "movie"})
            self.assertFalse(widget._is_fullscreen)
            widget.toggle_fullscreen()
            widget._on_player_error("err", "boom")
            self.assertFalse(widget._is_fullscreen)
        finally:
            widget.shutdown()
            widget.deleteLater()

    def test_shutdown_closes_window_no_orphan(self) -> None:
        widget = _make_widget()
        try:
            widget.toggle_fullscreen()
            win = widget._fs_window
            widget.shutdown()
            _app().processEvents()
            self.assertFalse(widget._is_fullscreen)
            self.assertFalse(win.isVisible())
        finally:
            widget.deleteLater()


class InternalChildTrackingTests(unittest.TestCase):
    """A: los descendientes del vídeo reciben tracking + filtro (sin
    depender de movimientos sintéticos dirigidos al resultado final)."""

    def setUp(self) -> None:
        _app()
        if not pw.has_multimedia():
            self.skipTest("Qt Multimedia unavailable")

    def test_existing_video_children_tracked(self) -> None:
        widget = _make_widget()
        try:
            widget.toggle_fullscreen()
            video = widget._fs_window.video_widget
            kids = video.findChildren(QWidget)
            self.assertTrue(kids, "Qt6 expone un hijo interno de vídeo")
            for kid in kids:
                self.assertTrue(kid.hasMouseTracking())
                self.assertTrue(bool(kid.property("devhubFsTracked")))
            self.assertTrue(bool(video.property("devhubFsTracked")))
        finally:
            widget.shutdown()
            widget.deleteLater()

    def test_late_child_via_child_added_gets_tracking(self) -> None:
        from PySide6.QtCore import QEvent

        widget = _make_widget()
        try:
            widget.toggle_fullscreen()
            video = widget._fs_window.video_widget
            late = QWidget(video)  # simula el contenedor interno tardío
            try:
                ev = QEvent(QEvent.Type.ChildAdded)
                # QChildEvent real: construirlo para llevar el hijo.
                from PySide6.QtCore import QChildEvent

                ev = QChildEvent(QEvent.Type.ChildAdded, late)
                widget.eventFilter(video, ev)
                self.assertTrue(late.hasMouseTracking())
                self.assertTrue(bool(late.property("devhubFsTracked")))
                # El movimiento sobre ese hijo llega al filtro.
                from PySide6.QtCore import QPointF
                from PySide6.QtGui import QMouseEvent

                move = QMouseEvent(
                    QEvent.Type.MouseMove,
                    QPointF(5, 5),
                    Qt.MouseButton.NoButton,
                    Qt.MouseButton.NoButton,
                    Qt.KeyboardModifier.NoModifier,
                )
                widget._hide_fs_controls()
                widget.eventFilter(late, move)
                self.assertTrue(widget._fs_overlay.isVisible())
            finally:
                late.deleteLater()
        finally:
            widget.shutdown()
            widget.deleteLater()

    def test_repeated_install_is_idempotent(self) -> None:
        widget = _make_widget()
        try:
            widget.toggle_fullscreen()
            overlay = widget._fs_overlay
            before = len(overlay.findChildren(QWidget))
            widget._track_fs_video_children()
            widget._track_fs_video_children()
            widget._install_fs_tracking(overlay)
            # La marca evita duplicados; el filtro sigue siendo uno.
            self.assertTrue(bool(overlay.property("devhubFsTracked")))
            self.assertEqual(before, len(overlay.findChildren(QWidget)))
        finally:
            widget.shutdown()
            widget.deleteLater()


class CursorPollTests(unittest.TestCase):
    """B: sondeo de respaldo con QCursor.pos controlada (mocks)."""

    def setUp(self) -> None:
        _app()
        if not pw.has_multimedia():
            self.skipTest("Qt Multimedia unavailable")

    def _enter(self) -> PlayerWidget:
        widget = _make_widget()
        widget.toggle_fullscreen()
        return widget

    def test_position_change_shows_controls(self) -> None:
        from PySide6.QtCore import QPoint

        widget = self._enter()
        try:
            widget._hide_fs_controls()
            self.assertFalse(widget._fs_overlay.isVisible())
            widget._fs_last_cursor_pos = QPoint(10, 10)
            with mock.patch(
                "PySide6.QtGui.QCursor.pos", return_value=QPoint(400, 300)
            ):
                widget._on_fs_poll()
            self.assertTrue(widget._fs_overlay.isVisible())
            self.assertTrue(widget._hide_timer.isActive())
        finally:
            widget.shutdown()
            widget.deleteLater()

    def test_quiet_position_does_not_restart_hiding(self) -> None:
        from PySide6.QtCore import QPoint

        widget = self._enter()
        try:
            widget._hide_timer.stop()
            self.assertFalse(widget._hide_timer.isActive())
            widget._fs_last_cursor_pos = QPoint(400, 300)
            with mock.patch(
                "PySide6.QtGui.QCursor.pos", return_value=QPoint(400, 300)
            ):
                widget._on_fs_poll()
                widget._on_fs_poll()
            self.assertFalse(widget._hide_timer.isActive())
        finally:
            widget.shutdown()
            widget.deleteLater()

    def test_poll_never_hides_controls(self) -> None:
        from PySide6.QtCore import QPoint

        widget = self._enter()
        try:
            self.assertTrue(widget._fs_overlay.isVisible())
            widget._fs_last_cursor_pos = QPoint(1, 1)
            with mock.patch(
                "PySide6.QtGui.QCursor.pos", return_value=QPoint(999, 999)
            ):
                widget._on_fs_poll()
            self.assertTrue(widget._fs_overlay.isVisible())
        finally:
            widget.shutdown()
            widget.deleteLater()

    def test_poll_timer_stops_on_exit(self) -> None:
        widget = self._enter()
        try:
            self.assertTrue(widget._poll_timer.isActive())
            self.assertEqual(widget._poll_timer.interval(), 200)
            widget.exit_fullscreen()
            self.assertFalse(widget._poll_timer.isActive())
            self.assertIsNone(widget._fs_last_cursor_pos)
        finally:
            widget.shutdown()
            widget.deleteLater()

    def test_poll_timer_stops_on_shutdown(self) -> None:
        widget = self._enter()
        try:
            win = widget._fs_window
            widget.shutdown()
            self.assertFalse(widget._poll_timer.isActive())
            self.assertFalse(widget._hide_timer.isActive())
            self.assertFalse(win.isVisible())
        finally:
            widget.deleteLater()

    def test_destroyed_window_stops_timers(self) -> None:
        from PySide6.QtCore import QEventLoop, QTimer

        widget = self._enter()
        try:
            widget._fs_window.deleteLater()
            loop = QEventLoop()
            QTimer.singleShot(300, loop.quit)
            loop.exec()
            self.assertFalse(widget._is_fullscreen)
            self.assertFalse(widget._poll_timer.isActive())
            self.assertFalse(widget._hide_timer.isActive())
            self.assertIsNone(widget._fs_window)
            # Sin ventana no hay actividad posible: el sondeo es inocuo.
            widget._on_fs_poll()
        finally:
            widget.deleteLater()

    def test_hide_after_inactivity_and_hold_while_interacting(self) -> None:
        widget = self._enter()
        try:
            # Inactividad -> el singleshot de 3 s oculta.
            widget._on_hide_timeout()
            self.assertFalse(widget._fs_overlay.isVisible())
            # Reaparece por actividad y se mantiene durante el drag.
            widget._on_fs_activity()
            overlay = widget._fs_overlay
            overlay.seek_slider.sliderPressed.emit()
            widget._on_hide_timeout()
            self.assertTrue(overlay.isVisible())
            overlay.seek_slider.sliderReleased.emit()
            widget._on_hide_timeout()
            self.assertFalse(overlay.isVisible())
        finally:
            widget.shutdown()
            widget.deleteLater()


if __name__ == "__main__":
    unittest.main()
