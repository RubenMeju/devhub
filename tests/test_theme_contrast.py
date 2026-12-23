"""Contraste WCAG de los tokens de texto del tema (Fase 4).

Fija los ratios medidos el 2026-12-23 (TEXT_FAINT 5,46:1 sobre
SURFACE_ALT es el peor caso) para que un cambio de paleta no baje
del AA de texto normal (4,5:1) sin darse cuenta. Solo tokens de
texto sobre fondos de superficie; BORDER es decorativo (1,24:1).
"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _luminance(hex_color: str) -> float:
    h = hex_color.lstrip("#")
    channels = [int(h[i : i + 2], 16) / 255.0 for i in (0, 2, 4)]

    def _linear(c: float) -> float:
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (_linear(c) for c in channels)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _ratio(fg: str, bg: str) -> float:
    l1, l2 = _luminance(fg), _luminance(bg)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


class ThemeContrastTests(unittest.TestCase):
    def test_text_tokens_meet_aa_on_surfaces(self) -> None:
        from ui import theme

        backgrounds = [theme.BG, theme.SURFACE, theme.SURFACE_ALT]
        for fg_name in ("TEXT", "TEXT_MUTED", "TEXT_FAINT"):
            fg = getattr(theme, fg_name)
            for bg in backgrounds:
                self.assertGreaterEqual(
                    _ratio(fg, bg), 4.5, f"{fg_name} sobre {bg}"
                )

    def test_accent_on_bg_is_readable(self) -> None:
        from ui import theme

        self.assertGreaterEqual(_ratio(theme.ACCENT, theme.BG), 4.5)


if __name__ == "__main__":
    unittest.main()
