"""Cierre del diálogo de serie al pulsar Ver (F-00b, offscreen).

El diálogo se abre con ``exec()`` (bucle modal): al pulsar Ver (o doble
clic en un episodio, o Continuar) el diálogo debe cerrarse solo tras
emitir la petición, y la reproducción ocurre UNA vez tras el cierre.
Si el archivo no existe, el diálogo sigue abierto con el aviso actual.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from ui import ocio_tab as ocio_mod  # noqa: E402


def _make_tab():
    tab = ocio_mod.OcioTab.__new__(ocio_mod.OcioTab)
    tab._active_series_dialog = None
    tab._series_pending_play = None
    tab._play_item = mock.Mock()
    return tab


class SeriesDialogCloseTests(unittest.TestCase):
    def test_ver_closes_and_defers_single_play(self) -> None:
        tmp = tempfile.NamedTemporaryFile(suffix=".mp4", delete=False)
        try:
            path = tmp.name
            tmp.close()
            tab = _make_tab()
            dlg = mock.Mock()
            tab._active_series_dialog = dlg
            ep = {"path": path, "title": "Show", "kind": "series"}
            tab._on_series_dialog_play(ep)
            # Cierra el diálogo y NO reproduce dentro del bucle modal.
            dlg.accept.assert_called_once_with()
            tab._play_item.assert_not_called()
            self.assertEqual(tab._series_pending_play, ep)
            # Tras el cierre (fin de exec): una sola reproducción.
            tab._play_item(tab._series_pending_play)
            tab._play_item.assert_called_once_with(ep)
        finally:
            Path(path).unlink(missing_ok=True)

    def test_missing_file_keeps_dialog_open_with_warning(self) -> None:
        tab = _make_tab()
        dlg = mock.Mock()
        tab._active_series_dialog = dlg
        ep = {
            "path": "/tmp/devhub-no-existe-xyz123.mp4",
            "title": "Show",
            "kind": "series",
        }
        tab._on_series_dialog_play(ep)
        dlg.accept.assert_not_called()
        tab._play_item.assert_called_once_with(ep)
        self.assertIsNone(tab._series_pending_play)

    def test_show_dict_resolves_first_unwatched(self) -> None:
        tmp = tempfile.NamedTemporaryFile(suffix=".mp4", delete=False)
        try:
            path = tmp.name
            tmp.close()
            tab = _make_tab()
            dlg = mock.Mock()
            tab._active_series_dialog = dlg
            ep = {"path": path, "title": "Show", "kind": "series"}
            with mock.patch.object(
                ocio_mod.OcioTab,
                "_first_unwatched_episode",
                return_value=ep,
            ):
                tab._on_series_dialog_play(
                    {"title": "Show", "seasons": {1: [ep]}}
                )
            dlg.accept.assert_called_once_with()
            self.assertEqual(tab._series_pending_play, ep)
        finally:
            Path(path).unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
