"""Tests del flash central play/pausa con pop + fade (YouTube-like).

Cubre, en offscreen y sin medios reales:
- QSS diferenciado play (acento) vs pausa (oscuro).
- flash() no deja timers/animaciones colgadas y es re-llamable.
- _ensure_center_flash() comparte instancia embebido/fullscreen.
- Clic izquierdo en el vídeo embebido alterna reproducción.
"""

from __future__ import annotations

import os
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from PySide6.QtCore import QEvent, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QPointingDevice, QMouseEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from ui.player_overlay import CenterFlashOverlay  # noqa: E402
from ui.player_widget import PlayerWidget  # noqa: E402
from ui.theme import center_flash_qss  # noqa: E402


def _app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


class CenterFlashStyleTests(unittest.TestCase):
    def test_play_uses_accent_pause_uses_dark(self) -> None:
        play = center_flash_qss(playing=True)
        pause = center_flash_qss(playing=False)
        self.assertIn("#3b9dff", play)
        self.assertIn("rgba(0, 0, 0, 140)", pause)
        self.assertNotEqual(play, pause)

    def test_flash_cycles_without_hanging(self) -> None:
        _app()
        flash = CenterFlashOverlay()
        flash.setGeometry(100, 100, flash.FLASH_SIZE, flash.FLASH_SIZE)
        flash.flash(True)
        flash.flash(False)  # re-llamada rápida: debe cancelar la anterior
        flash.cancel()
        self.assertFalse(flash.isVisible())


class EmbeddedCenterClickTests(unittest.TestCase):
    def test_left_click_toggles_play(self) -> None:
        _app()
        w = PlayerWidget()
        w.show()
        try:
            calls: list[int] = []
            w.toggle_play = lambda: calls.append(1)  # type: ignore[method-assign]
            press = QMouseEvent(
                QEvent.Type.MouseButtonPress,
                QPointF(10, 10),
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
                QPointingDevice(),
            )
            w.eventFilter(w.video_container, press)
            self.assertGreaterEqual(len(calls), 1)
        finally:
            w._cleanup_fs()

    def test_right_click_does_not_toggle(self) -> None:
        _app()
        w = PlayerWidget()
        w.show()
        try:
            calls: list[int] = []
            w.toggle_play = lambda: calls.append(1)  # type: ignore[method-assign]
            press = QMouseEvent(
                QEvent.Type.MouseButtonPress,
                QPointF(10, 10),
                Qt.MouseButton.RightButton,
                Qt.MouseButton.RightButton,
                Qt.KeyboardModifier.NoModifier,
                QPointingDevice(),
            )
            w.eventFilter(w.video_container, press)
            self.assertEqual(len(calls), 0)
        finally:
            w._cleanup_fs()

    def test_shared_flash_instance(self) -> None:
        _app()
        w = PlayerWidget()
        try:
            first = w._ensure_center_flash()
            second = w._ensure_center_flash()
            self.assertIsNotNone(first)
            self.assertIs(first, second)
        finally:
            w._cleanup_fs()


if __name__ == "__main__":
    unittest.main()
