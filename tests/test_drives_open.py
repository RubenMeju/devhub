"""Tests de core/platform_utils.open_path_in_explorer.

Sin abrir nada real: QDesktopServices, os.startfile y
launch_detached siempre mockeados; las rutas existen solo en
directorios temporales.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core import platform_utils as pu  # noqa: E402


class OpenPathTests(unittest.TestCase):
    def test_empty_or_missing_returns_false(self) -> None:
        self.assertFalse(pu.open_path_in_explorer(""))
        self.assertFalse(pu.open_path_in_explorer("/no/existe/devhub-xyz"))

    def test_qt_success_does_not_call_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with (
                mock.patch(
                    "PySide6.QtGui.QDesktopServices.openUrl",
                    return_value=True,
                ) as open_url,
                mock.patch.object(pu, "launch_detached") as detached,
            ):
                self.assertTrue(pu.open_path_in_explorer(tmp))
                open_url.assert_called_once()
                detached.assert_not_called()

    def test_qt_false_falls_back_to_xdg_open_on_linux(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with (
                mock.patch(
                    "PySide6.QtGui.QDesktopServices.openUrl",
                    return_value=False,
                ),
                mock.patch.object(pu, "launch_detached") as detached,
                mock.patch.object(pu, "_os_name", return_value="posix"),
            ):
                self.assertTrue(pu.open_path_in_explorer(tmp))
                detached.assert_called_once()
                self.assertEqual(detached.call_args[0][0], ["xdg-open", str(Path(tmp))])

    def test_qt_exception_falls_back(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with (
                mock.patch(
                    "PySide6.QtGui.QDesktopServices.openUrl",
                    side_effect=RuntimeError("Qt caído"),
                ),
                mock.patch.object(pu, "launch_detached") as detached,
                mock.patch.object(pu, "_os_name", return_value="posix"),
            ):
                self.assertTrue(pu.open_path_in_explorer(tmp))
                detached.assert_called_once()

    def test_fallback_failure_returns_false(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with (
                mock.patch(
                    "PySide6.QtGui.QDesktopServices.openUrl",
                    return_value=False,
                ),
                mock.patch.object(
                    pu, "launch_detached", side_effect=OSError("sin xdg-open")
                ),
                mock.patch.object(pu, "_os_name", return_value="posix"),
            ):
                self.assertFalse(pu.open_path_in_explorer(tmp))

    def test_windows_uses_startfile(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with (
                mock.patch(
                    "PySide6.QtGui.QDesktopServices.openUrl",
                    return_value=False,
                ),
                mock.patch.object(pu, "_os_name", return_value="nt"),
                mock.patch("os.startfile", create=True) as startfile,
            ):
                self.assertTrue(pu.open_path_in_explorer(tmp))
                startfile.assert_called_once()


if __name__ == "__main__":
    unittest.main()
