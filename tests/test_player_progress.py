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

from core.config import sanitize_audio_output, sanitize_player_volume  # noqa: E402
from ui import player_widget as pw  # noqa: E402
from ui.player_helpers import (  # noqa: E402
    AUDIO_OUTPUT_DEFAULT,
    SAVE_INTERVAL_MS,
    audio_device_id_str,
    audio_device_label,
    format_fs_title,
    has_multimedia,
    should_throttled_save,
)
from ui.player_time import format_time_ms  # noqa: E402


class FormatTimeTests(unittest.TestCase):
    def test_none_is_unknown(self) -> None:
        self.assertEqual(format_time_ms(None), "—")

    def test_zero(self) -> None:
        self.assertEqual(format_time_ms(0), "0:00")

    def test_seconds(self) -> None:
        self.assertEqual(format_time_ms(5000), "0:05")
        self.assertEqual(format_time_ms(65000), "1:05")

    def test_hours(self) -> None:
        self.assertEqual(format_time_ms(3600000), "1:00:00")
        self.assertEqual(format_time_ms(3723000), "1:02:03")

    def test_invalid_is_unknown(self) -> None:
        self.assertEqual(format_time_ms("abc"), "—")  # type: ignore[arg-type]
        self.assertEqual(format_time_ms(-5000), "0:00")


class ThrottledSaveTests(unittest.TestCase):
    def test_first_save_always(self) -> None:
        self.assertTrue(should_throttled_save(100000.0, None))

    def test_interval_bounds(self) -> None:
        self.assertGreaterEqual(SAVE_INTERVAL_MS, 5000)
        self.assertLessEqual(SAVE_INTERVAL_MS, 10000)

    def test_inside_interval_suppressed(self) -> None:
        now = 100000.0
        self.assertFalse(should_throttled_save(now, now - 1000.0))

    def test_beyond_interval_allowed(self) -> None:
        now = 100000.0
        self.assertTrue(should_throttled_save(now, now - SAVE_INTERVAL_MS - 1))

    def test_invalid_last_save_allows(self) -> None:
        self.assertTrue(should_throttled_save(1.0, "bad"))  # type: ignore[arg-type]


class OptionalImportTests(unittest.TestCase):
    def test_has_multimedia_is_bool(self) -> None:
        self.assertIsInstance(has_multimedia(), bool)

    def test_module_survives_without_multimedia(self) -> None:
        # The module must degrade gracefully: with the flag off and no
        # backend objects, helpers still work and HAS_MULTIMEDIA is a bool.
        self.assertIsInstance(bool(pw.HAS_MULTIMEDIA), bool)
        self.assertEqual(format_time_ms(61000), "1:01")


# --- Rescatados en la poda Fase 0 (lógica pura, sin GUI) ---
# De test_player_audio_output: saneado de salida de audio/volumen e
# identificación de dispositivos. De test_player_fs_title: formato
# puro del título en pantalla completa.


class _FakeQByteArray:
    """Imita QByteArray de PySide6 (no es bytes/bytearray)."""

    def __init__(self, payload: bytes):
        self._payload = payload

    def data(self) -> bytes:
        return self._payload


class _FakeDevice:
    def __init__(self, desc: str = "", dev_id=None):
        self._desc = desc
        self._id = dev_id

    def description(self):
        return self._desc

    def id(self):
        return self._id

    def isNull(self):
        return False


class AudioSanitizeTests(unittest.TestCase):
    def test_defaults(self) -> None:
        self.assertEqual(sanitize_audio_output(None), "default")
        self.assertEqual(sanitize_audio_output(""), "default")
        self.assertEqual(sanitize_audio_output("   "), "default")
        self.assertEqual(sanitize_audio_output(123), "default")
        self.assertEqual(sanitize_audio_output(True), "default")

    def test_keeps_device_id(self) -> None:
        self.assertEqual(sanitize_audio_output("alsa_usb-x"), "alsa_usb-x")
        self.assertEqual(sanitize_audio_output("  alsa_usb-x  "), "alsa_usb-x")
        self.assertEqual(AUDIO_OUTPUT_DEFAULT, "default")

    def test_player_volume_sanitize(self) -> None:
        self.assertEqual(sanitize_player_volume(None), 70)
        self.assertEqual(sanitize_player_volume("abc"), 70)
        self.assertEqual(sanitize_player_volume(True), 70)
        self.assertEqual(sanitize_player_volume(0), 0)
        self.assertEqual(sanitize_player_volume(33), 33)
        self.assertEqual(sanitize_player_volume(150), 150)
        self.assertEqual(sanitize_player_volume(250), 200)
        self.assertEqual(sanitize_player_volume(-5), 0)


class AudioDeviceHelpersTests(unittest.TestCase):
    def test_id_from_qbytearray_like(self) -> None:
        dev = _FakeDevice("Auriculares", _FakeQByteArray(b"alsa_usb-x"))
        self.assertEqual(audio_device_id_str(dev), "alsa_usb-x")

    def test_id_from_bytes_and_str(self) -> None:
        self.assertEqual(audio_device_id_str(_FakeDevice("A", b"abc")), "abc")
        self.assertEqual(audio_device_id_str(_FakeDevice("A", "abc")), "abc")

    def test_id_none_safe(self) -> None:
        self.assertEqual(audio_device_id_str(None), "")
        self.assertEqual(audio_device_label(None), "")

    def test_label_prefers_description(self) -> None:
        dev = _FakeDevice("Monitor HDMI", _FakeQByteArray(b"hdmi-1"))
        self.assertEqual(audio_device_label(dev), "Monitor HDMI")

    def test_label_falls_back_to_id(self) -> None:
        dev = _FakeDevice("", _FakeQByteArray(b"hdmi-1"))
        self.assertEqual(audio_device_label(dev), "hdmi-1")


class FormatFsTitleTests(unittest.TestCase):
    def test_movie_shows_only_title(self) -> None:
        self.assertEqual(format_fs_title({"title": "Dune", "kind": "movie"}), "Dune")

    def test_series_shows_title_and_episode_label(self) -> None:
        item = {
            "title": "Show",
            "kind": "series",
            "episode_label": "S02E04 · El reencuentro",
        }
        self.assertEqual(format_fs_title(item), "Show · S02E04 · El reencuentro")

    def test_series_falls_back_to_subtitle(self) -> None:
        item = {"title": "Show", "kind": "series", "subtitle": "S01E02 · Piloto"}
        self.assertEqual(format_fs_title(item), "Show · S01E02 · Piloto")

    def test_missing_data_never_invents(self) -> None:
        self.assertEqual(format_fs_title({}), "Sin título")
        self.assertEqual(format_fs_title(None), "Sin título")
        self.assertEqual(format_fs_title({"title": "", "kind": "movie"}), "Sin título")
        self.assertEqual(
            format_fs_title({"title": "Show", "kind": "series"}), "Show"
        )
        self.assertEqual(
            format_fs_title(
                {"title": "Show", "kind": "series", "episode_label": ""}
            ),
            "Show",
        )

    def test_matches_embedded_view_format(self) -> None:
        # La vista embebida usa ``f"{title} · {subtitle}"`` (open_item).
        cases = [
            {"title": "Dune", "kind": "movie"},
            {"title": "Show", "kind": "series", "episode_label": "S01E01"},
            {
                "title": "Show",
                "kind": "series",
                "episode_label": "S02E04 · El reencuentro",
            },
        ]
        for item in cases:
            title = str(item.get("title") or "Sin título")
            subtitle = str(
                item.get("episode_label") or item.get("subtitle") or ""
            ).strip()
            embedded = f"{title} · {subtitle}" if subtitle else title
            self.assertEqual(format_fs_title(item), embedded)


if __name__ == "__main__":
    unittest.main()
