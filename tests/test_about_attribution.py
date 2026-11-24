"""Atribución legal visible en Acerca de (F-05, sin GUI)."""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from ui.about import build_about_text  # noqa: E402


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


if __name__ == "__main__":
    unittest.main()
