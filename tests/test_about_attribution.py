"""Atribución legal visible en Acerca de (F-05, sin GUI)."""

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

from ui.about import build_about_text, find_legal_dir  # noqa: E402


class AboutAttributionTests(unittest.TestCase):
    def test_tmdb_disclaimer_present(self) -> None:
        text = build_about_text()
        self.assertIn(
            "Este producto utiliza la API de TMDB pero no está respaldado "
            "ni certificado por TMDB.",
            text,
        )

    def test_openmeteo_attribution_present(self) -> None:
        self.assertIn("Open-Meteo", build_about_text())

    def test_frozen_onedir_pyinstaller6_finds_internal_legal_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "devhub.exe"
            exe.touch()
            internal = Path(tmp) / "_internal"
            internal.mkdir()
            (internal / "LICENSE").write_text("MIT", encoding="utf-8")
            with (
                mock.patch.object(sys, "frozen", True, create=True),
                mock.patch.object(sys, "executable", str(exe)),
            ):
                # resolve() en ambos: en Windows el temporal llega con
                # nombre corto 8.3 y find_legal_dir devuelve la ruta larga.
                self.assertEqual(find_legal_dir().resolve(), internal.resolve())


if __name__ == "__main__":
    unittest.main()
