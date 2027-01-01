"""Tests de ``core/media_chapters`` (ffprobe inyectado, sin tocar disco)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.media_chapters import (  # noqa: E402
    ffprobe_chapters_command,
    load_media_chapters,
    parse_ffprobe_chapters,
)

SAMPLE = """{
  "chapters": [
    {"id": 0, "time_base": "1/1000", "start": 0, "start_time": "0.000000",
     "end": 60000, "end_time": "60.000000", "tags": {"title": "Intro"}},
    {"id": 1, "time_base": "1/1000", "start": 60000, "start_time": "60.500000",
     "end": 120000, "end_time": "120.000000", "tags": {}},
    {"id": 2, "time_base": "1/1000", "start": 120000, "start_time": "120.000000",
     "end": 180000, "end_time": "180.000000", "tags": {"title": "  Final  "}}
  ]
}"""


class ParseChaptersTests(unittest.TestCase):
    def test_parse_sorted_with_fallback_titles(self) -> None:
        chapters = parse_ffprobe_chapters(SAMPLE)
        self.assertEqual(
            [(c.start_ms, c.end_ms, c.title) for c in chapters],
            [(0, 60000, "Intro"), (60500, 120000, "Capítulo 2"), (120000, 180000, "Final")],
        )

    def test_garbage_is_empty(self) -> None:
        self.assertEqual(parse_ffprobe_chapters("no json"), [])
        self.assertEqual(parse_ffprobe_chapters("{}"), [])
        self.assertEqual(parse_ffprobe_chapters('{"chapters": "x"}'), [])
        self.assertEqual(parse_ffprobe_chapters(""), [])


class LoadChaptersTests(unittest.TestCase):
    def test_command_shape(self) -> None:
        cmd = ffprobe_chapters_command("/usr/bin/ffprobe", "/tmp/x.mkv")
        self.assertIn("-show_chapters", cmd)
        self.assertIn("json", cmd)
        self.assertEqual(cmd[-1], str(Path("/tmp/x.mkv").resolve()))

    def test_input_name_cannot_be_parsed_as_option(self) -> None:
        cmd = ffprobe_chapters_command("/usr/bin/ffprobe", "-raro.mkv")
        self.assertFalse(cmd[-1].startswith("-"), cmd[-1])
        self.assertTrue(cmd[-1].endswith("raro.mkv"))

    def test_load_with_fake_runner(self) -> None:
        seen: list[list[str]] = []

        def runner(cmd):  # type: ignore[no-untyped-def]
            seen.append(list(cmd))
            return SimpleNamespace(returncode=0, stdout=SAMPLE)

        chapters = load_media_chapters(
            "/tmp/peli.mkv", runner=runner, which=lambda n: "/usr/bin/ffprobe"
        )
        self.assertEqual(len(chapters), 3)
        self.assertEqual(seen[0][-1], str(Path("/tmp/peli.mkv").resolve()))

    def test_no_ffprobe_no_chapters(self) -> None:
        def runner(cmd):  # type: ignore[no-untyped-def]
            raise AssertionError("no debería llamar al runner")

        self.assertEqual(load_media_chapters("/tmp/x.mkv", runner=runner, which=lambda n: None), [])
        self.assertEqual(load_media_chapters("", which=lambda n: "/bin/true"), [])

    def test_runner_failure_is_empty(self) -> None:
        def bad_runner(cmd):  # type: ignore[no-untyped-def]
            return SimpleNamespace(returncode=1, stdout="")

        self.assertEqual(
            load_media_chapters(
                "/tmp/x.mkv", runner=bad_runner, which=lambda n: "/usr/bin/ffprobe"
            ),
            [],
        )


if __name__ == "__main__":
    unittest.main()
