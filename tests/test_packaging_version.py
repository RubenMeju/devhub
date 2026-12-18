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
