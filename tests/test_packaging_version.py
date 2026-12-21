"""La versión del AppImage debe coincidir con core/version.py.

El nombre del asset (``DevHub-<versión>-x86_64.AppImage``) está
hardcodeado en la receta de AppImageBuilder; el updater lo busca por
nombre exacto en la Release. Si la receta y ``core/version.py``
divergen en un bump de versión, el AppImage se llamaría como la
release anterior (y el CI solo comprueba tag == version.py).
"""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


class PackagingVersionTests(unittest.TestCase):
    def test_appimagebuilder_filename_matches_version(self) -> None:
        from core.version import __version__

        recipe = (
            PROJECT_ROOT / "packaging" / "linux" / "AppImageBuilder.yml"
        ).read_text(encoding="utf-8")
        match = re.search(r"file_name:\s*DevHub-([0-9][^/\s]*)-x86_64\.AppImage", recipe)
        self.assertIsNotNone(match, "file_name DevHub-*-x86_64.AppImage no encontrado")
        assert match is not None
        self.assertEqual(match.group(1), __version__)

    def test_documented_current_version_matches(self) -> None:
        """Toda mención a "la versión actual" fuera de la receta también
        debe coincidir con core/version.py (README, BUILDING, manifiesto
        y plantilla de issue decían 0.1.0/0.3.x con la fuente en 0.4.0).
        """
        from core.version import __version__

        checks = {
            "README.md": r"versión actual:\s*([0-9][^/\s]*)",
            "docs/BUILDING.md": r"distribución\s+([0-9][^/\s]*)\s+\(fijadas\)",
            "docs/DEPENDENCY-MANIFEST.md": r"DevHub\s+([0-9][^/\s]*)",
            ".github/ISSUE_TEMPLATE/bug.yml": r'placeholder:\s*"([^"]+)"',
        }
        for relative, pattern in checks.items():
            with self.subTest(file=relative):
                text = (PROJECT_ROOT / relative).read_text(encoding="utf-8")
                match = re.search(pattern, text)
                self.assertIsNotNone(match, f"{pattern} no encontrado en {relative}")
                assert match is not None
                self.assertEqual(match.group(1), __version__, relative)

    def test_appimagebuilder_appinfo_version_matches_version(self) -> None:
        from core.version import __version__

        recipe = (
            PROJECT_ROOT / "packaging" / "linux" / "AppImageBuilder.yml"
        ).read_text(encoding="utf-8")
        match = re.search(r"(?ms)^\s*app_info:.*?^\s+version:\s*(\S+)\s*$", recipe)
        self.assertIsNotNone(match, "app_info.version no encontrado en la receta")
        assert match is not None
        self.assertEqual(match.group(1), __version__)


if __name__ == "__main__":
    unittest.main()
