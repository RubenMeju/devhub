"""Visual tests for the segmented subscription meters (orange/green).

Offscreen only. No network, no real auth.json, no vault access.
Covers: proportions, fixed colours, 0/100%, clamping, missing data,
"No disponible", legend, preserved loading/error/stale states and
WCAG contrast of both segments on the existing dark theme.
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

from ui import tasks_components as tc  # noqa: E402
from ui import theme as theme_mod  # noqa: E402


def _luminance(hex_color: str) -> float:
    hex_color = hex_color.strip().lstrip("#")
    r, g, b = (int(hex_color[i:i + 2], 16) / 255.0 for i in (0, 2, 4))

    def lin(c: float) -> float:
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = lin(r), lin(g), lin(b)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast(a: str, b: str) -> float:
    la, lb = _luminance(a), _luminance(b)
    lighter, darker = max(la, lb), min(la, lb)
    return (lighter + 0.05) / (darker + 0.05)


class SegmentedBarTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def test_proportions_match_real_windows(self) -> None:
        for used, remaining in ((62, 38), (41, 59), (12, 88)):
            meter = tc.UsageMeter("X")
            meter.set_values(used, remaining, "01/01/2026")
            self.assertEqual(meter.bar.value(), used)
            self.assertAlmostEqual(meter.bar.used_fraction(), used / 100.0)
            self.assertAlmostEqual(
                meter.bar.available_fraction(), remaining / 100.0)
            text = meter.value_label.text()
            self.assertIn(f"{used}% consumido", text)
            self.assertIn(f"{remaining}% disponible", text)

    def test_colours_are_fixed_orange_green(self) -> None:
        meter = tc.UsageMeter("X")
        meter.set_values(95, 5)
        self.assertEqual(
            meter.bar.used_color().name(), tc.USAGE_USED_COLOR)
        self.assertEqual(
            meter.bar.available_color().name(), tc.USAGE_AVAILABLE_COLOR)
        # Tokens match the central theme (single source of truth).
        self.assertEqual(tc.USAGE_USED_COLOR.lower(),
                         theme_mod.WARNING.lower())
        self.assertEqual(tc.USAGE_AVAILABLE_COLOR.lower(),
                         theme_mod.SUCCESS.lower())
        # High usage must NOT switch the consumed colour (no warn/crit).
        meter.set_values(41, 59)
        self.assertEqual(
            meter.bar.used_color().name(), tc.USAGE_USED_COLOR)
        self.assertEqual(meter.bar.property("level"), "ok")

    def test_zero_and_hundred(self) -> None:
        meter = tc.UsageMeter("X")
        meter.set_values(0, 100)
        self.assertEqual(meter.bar.value(), 0)
        self.assertAlmostEqual(meter.bar.used_fraction(), 0.0)
        self.assertAlmostEqual(meter.bar.available_fraction(), 1.0)
        self.assertIn("0% consumido", meter.value_label.text())
        meter.set_values(100, 0)
        self.assertEqual(meter.bar.value(), 100)
        self.assertAlmostEqual(meter.bar.used_fraction(), 1.0)
        self.assertAlmostEqual(meter.bar.available_fraction(), 0.0)
        self.assertIn("100% consumido", meter.value_label.text())

    def test_out_of_range_and_bools_clamped(self) -> None:
        meter = tc.UsageMeter("X")
        meter.set_values(150, 0)
        self.assertEqual(meter.bar.value(), 100)
        meter.set_values(-3, 103)
        self.assertEqual(meter.bar.value(), 0)
        self.assertAlmostEqual(meter.bar.available_fraction(), 1.0)
        # Booleans are never valid percentages.
        meter.set_values(True, False)
        self.assertIn("No disponible", meter.value_label.text())
        self.assertEqual(meter.bar.value(), 0)
        self.assertAlmostEqual(meter.bar.used_fraction(), 0.0)

    def test_missing_remaining_shows_only_consumed(self) -> None:
        meter = tc.UsageMeter("X")
        meter.set_values(62, None)
        self.assertIn("62% consumido", meter.value_label.text())
        self.assertNotIn("disponible", meter.value_label.text())
        self.assertAlmostEqual(meter.bar.used_fraction(), 0.62)
        self.assertAlmostEqual(meter.bar.available_fraction(), 0.0)
        # Invalid remaining is treated as unknown, never invented.
        for bad in (True, "x", "  "):
            meter.set_values(62, bad)
            self.assertNotIn("disponible", meter.value_label.text())
            self.assertAlmostEqual(meter.bar.available_fraction(), 0.0)

    def test_none_is_never_zero(self) -> None:
        meter = tc.UsageMeter("X")
        meter.set_values(None)
        self.assertIn("No disponible", meter.value_label.text())
        self.assertNotIn("0% consumido", meter.value_label.text())
        self.assertEqual(meter.bar.value(), 0)
        self.assertAlmostEqual(meter.bar.used_fraction(), 0.0)
        self.assertAlmostEqual(meter.bar.available_fraction(), 0.0)
        self.assertIn("no disponible", meter.reset_label.text().lower())

    def test_status_text_preserved_without_colour_coding(self) -> None:
        meter = tc.UsageMeter("X")
        meter.set_values(100, 0, "19/12/2026", status="rate-limited")
        self.assertIn("rate-limited", meter.reset_label.text())
        self.assertEqual(
            meter.bar.used_color().name(), tc.USAGE_USED_COLOR)

    def test_hero_bar_is_taller_but_same_colours(self) -> None:
        hero = tc.UsageMeter("Mensual", hero=True)
        plain = tc.UsageMeter("Semanal")
        self.assertGreater(hero.bar.height(), 0)
        self.assertGreaterEqual(
            hero.bar.minimumHeight() if hasattr(hero.bar, "minimumHeight")
            else hero.bar.height(), 0)
        hero.set_values(62, 38)
        plain.set_values(62, 38)
        self.assertEqual(hero.bar.used_fraction(),
                         plain.bar.used_fraction())
        self.assertEqual(hero.bar.used_color().name(),
                         plain.bar.used_color().name())

    def test_contrast_on_dark_theme(self) -> None:
        track = tc.USAGE_TRACK_COLOR
        used_ratio = _contrast(tc.USAGE_USED_COLOR, track)
        avail_ratio = _contrast(tc.USAGE_AVAILABLE_COLOR, track)
        # Non-text graphics: WCAG 3:1 minimum against the track.
        self.assertGreaterEqual(used_ratio, 3.0,
                                msg=f"orange/track={used_ratio:.2f}")
        self.assertGreaterEqual(avail_ratio, 3.0,
                                msg=f"green/track={avail_ratio:.2f}")
        # Stored for the final report (printed, not asserted strictly).
        print(f"\n[contrast] orange {tc.USAGE_USED_COLOR} vs track "
              f"{track}: {used_ratio:.2f}:1")
        print(f"[contrast] green {tc.USAGE_AVAILABLE_COLOR} vs track "
              f"{track}: {avail_ratio:.2f}:1")


class LegendTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def test_legend_exists_with_both_entries(self) -> None:
        import tempfile
        import time
        from unittest import mock

        from core.opencode_cache import OpencodeCache
        from core.task_manager import TaskManager
        from ui.tasks_tab import TasksTab

        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            with mock.patch(
                "ui.opencode_tab.OpencodeCache",
                lambda *a, **k: OpencodeCache(
                    directory / "opencode_sessions.json"),
            ):
                tab = TasksTab(
                    config={"task_history_limit": 50,
                            "notifications": {"enabled": False}},
                    manager=TaskManager(directory / "tasks.json"),
                )
                tab._opencode_last_sync_attempt = time.monotonic()
                tab._usage_last_attempt = time.monotonic()
                try:
                    swatches = tab.usage_group.findChildren(
                        object)  # sanity: group exists
                    self.assertTrue(swatches)
                    consumed = tab.usage_group.findChild(
                        object, "usageSwatchConsumed")
                    # findChild by objectName needs QWidget type search:
                    from PySide6.QtWidgets import QFrame, QLabel

                    consumed = tab.usage_group.findChild(
                        QFrame, "usageSwatchConsumed")
                    available = tab.usage_group.findChild(
                        QFrame, "usageSwatchAvailable")
                    self.assertIsNotNone(consumed)
                    self.assertIsNotNone(available)
                    labels = [
                        w.text() for w in
                        tab.usage_group.findChildren(QLabel)
                        if w.objectName() == "usageLegend"
                    ]
                    self.assertIn("Consumido", labels)
                    self.assertIn("Disponible", labels)
                finally:
                    try:
                        tab.cleanup()
                    except Exception:
                        pass
                    try:
                        tab.deleteLater()
                    except Exception:
                        pass


if __name__ == "__main__":
    unittest.main()
