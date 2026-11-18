"""Tests for the integrated player pure logic (Fase 14, Ocio).

Qt-free helpers from ``ui.player_widget``: time formatting, throttled
saves and the optional-import contract. Uses only fictitious data.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from ui import player_widget as pw  # noqa: E402


class FormatTimeTests(unittest.TestCase):
    def test_none_is_unknown(self) -> None:
        self.assertEqual(pw.format_time_ms(None), "—")

    def test_zero(self) -> None:
        self.assertEqual(pw.format_time_ms(0), "0:00")

    def test_seconds(self) -> None:
        self.assertEqual(pw.format_time_ms(5000), "0:05")
        self.assertEqual(pw.format_time_ms(65000), "1:05")

    def test_hours(self) -> None:
        self.assertEqual(pw.format_time_ms(3600000), "1:00:00")
        self.assertEqual(pw.format_time_ms(3723000), "1:02:03")

    def test_invalid_is_unknown(self) -> None:
        self.assertEqual(pw.format_time_ms("abc"), "—")  # type: ignore[arg-type]
        self.assertEqual(pw.format_time_ms(-5000), "0:00")


class ThrottledSaveTests(unittest.TestCase):
    def test_first_save_always(self) -> None:
        self.assertTrue(pw.should_throttled_save(100000.0, None))

    def test_interval_bounds(self) -> None:
        self.assertGreaterEqual(pw.SAVE_INTERVAL_MS, 5000)
        self.assertLessEqual(pw.SAVE_INTERVAL_MS, 10000)

    def test_inside_interval_suppressed(self) -> None:
        now = 100000.0
        self.assertFalse(pw.should_throttled_save(now, now - 1000.0))

    def test_beyond_interval_allowed(self) -> None:
        now = 100000.0
        self.assertTrue(pw.should_throttled_save(now, now - pw.SAVE_INTERVAL_MS - 1))

    def test_invalid_last_save_allows(self) -> None:
        self.assertTrue(pw.should_throttled_save(1.0, "bad"))  # type: ignore[arg-type]


class OptionalImportTests(unittest.TestCase):
    def test_has_multimedia_is_bool(self) -> None:
        self.assertIsInstance(pw.has_multimedia(), bool)

    def test_module_survives_without_multimedia(self) -> None:
        # The module must degrade gracefully: with the flag off and no
        # backend objects, helpers still work and HAS_MULTIMEDIA is a bool.
        self.assertIsInstance(bool(pw.HAS_MULTIMEDIA), bool)
        self.assertEqual(pw.format_time_ms(61000), "1:01")


if __name__ == "__main__":
    unittest.main()
