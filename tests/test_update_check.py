"""Tests de core/update_check.py (informativo, sin red real)."""

from __future__ import annotations

import io
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core import update_check as uc  # noqa: E402
from core.version import __version__  # noqa: E402


def _fake_opener(payload: dict, error: Exception | None = None):  # type: ignore[no-untyped-def]
    def opener(_request: object, timeout: object = None):
        if error is not None:
            raise error
        return io.BytesIO(json.dumps(payload).encode("utf-8"))

    return opener


class UpdateCheckTests(unittest.TestCase):
    def test_version_is_single_source(self) -> None:
        import re

        text = (PROJECT_ROOT / "core" / "version.py").read_text(encoding="utf-8")
        self.assertRegex(text, r'__version__\s*=\s*"[0-9]+\.[0-9]+\.[0-9]+"')
        self.assertEqual(__version__, "0.1.0")

    def test_is_newer_comparison(self) -> None:
        self.assertTrue(uc.is_newer("v0.2.0", "0.1.0"))
        self.assertTrue(uc.is_newer("0.1.1", "0.1.0"))
        self.assertFalse(uc.is_newer("0.1.0", "0.1.0"))
        self.assertFalse(uc.is_newer("v0.0.9", "0.1.0"))

    def test_new_release_detected(self) -> None:
        opener = _fake_opener({
            "tag_name": "v9.9.9",
            "html_url": "https://example.invalid/r",
        })
        info = uc.check_for_updates(current="0.1.0", opener=opener)
        self.assertTrue(info.available)
        self.assertEqual(info.latest, "v9.9.9")
        self.assertEqual(info.url, "https://example.invalid/r")
        self.assertIsNone(info.error)

    def test_same_version_no_update(self) -> None:
        opener = _fake_opener({"tag_name": "v0.1.0", "html_url": "x"})
        info = uc.check_for_updates(current="0.1.0", opener=opener)
        self.assertFalse(info.available)
        self.assertIsNone(info.error)

    def test_network_error_never_raises(self) -> None:
        opener = _fake_opener({}, error=OSError("sin red ficticia"))
        info = uc.check_for_updates(current="0.1.0", opener=opener)
        self.assertFalse(info.available)
        self.assertIsNone(info.latest)
        self.assertIsNotNone(info.error)

    def test_missing_tag_reports_error(self) -> None:
        opener = _fake_opener({"html_url": "x"})
        info = uc.check_for_updates(current="0.1.0", opener=opener)
        self.assertFalse(info.available)
        self.assertIsNotNone(info.error)


if __name__ == "__main__":
    unittest.main()
