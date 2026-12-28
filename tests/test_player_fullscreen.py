"""Tests directos de ui/player_fullscreen.py (antes sin fichero propio).

Básicos estructurales offscreen: creación/reutilización de la ventana
FS, salida sin FS (no-op), y la visibilidad del botón «siguiente» en
FS siguiendo el criterio único ``_next_eligible`` (fuente declarada
``_next_source`` manda sobre el ``kind``).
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
_TESTS_DIR = Path(__file__).resolve().parent
if str(_TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(_TESTS_DIR))

from PySide6.QtWidgets import QApplication  # noqa: E402

from ui.player_helpers import has_multimedia  # noqa: E402
from ui.player_widget import PlayerWidget  # noqa: E402


def _app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _teardown(widget: PlayerWidget) -> None:
    try:
        widget._cleanup_fs()
    except Exception:
        pass
    try:
        widget.shutdown()
    except Exception:
        pass
    try:
        widget.deleteLater()
    except Exception:
        pass
    _app().processEvents()


class FullscreenWindowTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()

    def tearDown(self) -> None:
        _app().processEvents()

    def test_ensure_fs_window_idempotent(self) -> None:
        if not has_multimedia():
            self.skipTest("Qt Multimedia unavailable")
        w = PlayerWidget()
        try:
            self.assertTrue(w._ensure_fs_window())
            first = w._fs_window
            self.assertIsNotNone(first)
            self.assertIsNotNone(w._fs_overlay)
            self.assertTrue(w._ensure_fs_window())  # reutiliza
            self.assertIs(w._fs_window, first)
            # Sin duplicar conexiones: una emisión = una llamada.
            ov = w._fs_overlay
            with mock.patch.object(w, "seek_by") as sp:
                ov.skip_requested.emit(20000)
                self.assertEqual(sp.call_count, 1)
        finally:
            _teardown(w)

    def test_exit_fullscreen_without_fs_is_noop(self) -> None:
        if not has_multimedia():
            self.skipTest("Qt Multimedia unavailable")
        w = PlayerWidget()
        try:
            self.assertFalse(bool(getattr(w, "_is_fullscreen", False)))
            w.exit_fullscreen()  # no debe lanzar ni cambiar estado
            self.assertFalse(bool(getattr(w, "_is_fullscreen", False)))
        finally:
            _teardown(w)

    def test_fs_next_button_follows_next_source(self) -> None:
        # _sync_fs_all usa _next_eligible(): la fuente declarada
        # manda. Con fuente «music» el botón FS no aparece aunque el
        # item sea de serie; con «series» sí (y si se descarta, no).
        if not has_multimedia():
            self.skipTest("Qt Multimedia unavailable")
        w = PlayerWidget()
        try:
            self.assertTrue(w._ensure_fs_window())
            w._item = {"path": "/tmp/a.mkv", "title": "Show", "kind": "series"}
            w._next_item = {"path": "/tmp/b.mkv", "title": "Show",
                            "kind": "series"}
            w._next_dismissed = False
            w._next_source = "music"
            w._sync_fs_all()
            self.assertTrue(w._fs_overlay.btn_next.isHidden())
            w._next_source = "series"
            w._sync_fs_all()
            self.assertFalse(w._fs_overlay.btn_next.isHidden())
            w._next_dismissed = True
            w._sync_fs_all()
            self.assertTrue(w._fs_overlay.btn_next.isHidden())
        finally:
            _teardown(w)


if __name__ == "__main__":
    unittest.main()
