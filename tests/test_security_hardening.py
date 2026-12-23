"""Regresiones de la auditoría de seguridad (Fase 1).

Cubre: allowlist de URLs de carátulas (SSRF), deadline total de
descarga, labels de títulos en texto plano (sin rich-text Qt) y
escrituras atómicas/caps de los módulos de música. Sin red: todo
lo que tocaría la red se corta antes de abrir la conexión.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class HostAllowlistTests(unittest.TestCase):
    def test_exact_suffix_and_rejections(self) -> None:
        from core.http_body import host_is_allowed

        allowed = ("itunes.apple.com", "*.mzstatic.com", "*.dzcdn.net")
        self.assertTrue(host_is_allowed("itunes.apple.com", allowed))
        self.assertTrue(host_is_allowed("is1-ssl.mzstatic.com", allowed))
        self.assertTrue(host_is_allowed("e-cdns-images.dzcdn.net", allowed))
        # El dominio pelado no casa con la regla de sufijo…
        self.assertFalse(host_is_allowed("mzstatic.com", allowed))
        # …ni un sufijo pegado a un dominio atacante.
        self.assertFalse(host_is_allowed("mzstatic.com.evil.example", allowed))
        self.assertFalse(host_is_allowed("evil-mzstatic.com", allowed))
        self.assertFalse(host_is_allowed("169.254.169.254", allowed))
        self.assertFalse(host_is_allowed("", allowed))


class CoverUrlValidationTests(unittest.TestCase):
    def test_rejects_http_and_foreign_hosts_before_network(self) -> None:
        from core.music_cover_downloader import _check_cover_url

        for bad in (
            "http://is1-ssl.mzstatic.com/cover.jpg",
            "https://evil.example/cover.jpg",
            "https://169.254.169.254/latest/meta-data",
            "https://localhost:8765/admin",
        ):
            with self.assertRaises(ValueError, msg=bad):
                _check_cover_url(bad)

    def test_accepts_known_cdns(self) -> None:
        from core.music_cover_downloader import _check_cover_url

        for good in (
            "https://api.deezer.com/search/album?q=x",
            "https://itunes.apple.com/search?term=x",
            "https://is2-ssl.mzstatic.com/image/thumb/x.jpg",
            "https://e-cdns-images.dzcdn.net/images/cover/x.jpg",
        ):
            self.assertEqual(_check_cover_url(good), good)

    def test_past_deadline_raises_without_network(self) -> None:
        import time

        from core.music_cover_downloader import _http_get_bytes

        with self.assertRaises(TimeoutError):
            _http_get_bytes(
                "https://api.deezer.com/search/album?q=x",
                timeout=5.0,
                deadline=time.monotonic() - 1,
            )


class MusicWriteHardeningTests(unittest.TestCase):
    def test_save_cover_replaces_symlink_instead_of_following(self) -> None:
        from core.music_cover_downloader import (
            downloaded_music_cover,
            music_cover_filename,
            save_music_cover,
        )

        with tempfile.TemporaryDirectory(prefix="devhub-cover-") as tmp:
            base = Path(tmp)
            victim = base / "victim.txt"
            victim.write_text("no tocar", encoding="utf-8")
            dest = base / music_cover_filename("album-symlink")
            dest.symlink_to(victim)
            saved = save_music_cover("album-symlink", b"\xff\xd8\xff\xe0data", base)
            self.assertEqual(saved, str(dest))
            self.assertEqual(victim.read_text(encoding="utf-8"), "no tocar")
            self.assertFalse(dest.is_symlink())
            self.assertEqual(downloaded_music_cover("album-symlink", base=base), saved)
            # Sin temporales residuales tras la escritura atómica.
            self.assertEqual(list(base.glob(".atomic-*")), [])

    def test_music_cache_load_rejects_oversized_file(self) -> None:
        import core.music_cache as mc

        with tempfile.TemporaryDirectory(prefix="devhub-cache-") as tmp:
            base = Path(tmp) / "music_library.json"
            base.write_text('{"version": 1}', encoding="utf-8")
            original = mc._MAX_CACHE_BYTES
            mc._MAX_CACHE_BYTES = 4
            try:
                self.assertIsNone(mc.load_music_library(tmp, base=base))
            finally:
                mc._MAX_CACHE_BYTES = original

    def test_embedded_cover_rejects_garbage_and_oversize(self) -> None:
        import core.music_tags as mt

        with tempfile.TemporaryDirectory(prefix="devhub-tags-") as tmp:
            cache_dir = Path(tmp)
            self.assertIsNone(mt._store_cover(b"esto no es una imagen", "", cache_dir))
            original = mt._MAX_EMBEDDED_COVER_BYTES
            mt._MAX_EMBEDDED_COVER_BYTES = 4
            try:
                fake_jpeg = b"\xff\xd8\xff\xe0" + b"0" * 32
                self.assertIsNone(mt._store_cover(fake_jpeg, "image/jpeg", cache_dir))
            finally:
                mt._MAX_EMBEDDED_COVER_BYTES = original


class PlainTextLabelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def test_media_card_title_is_plain_text_and_tooltip_escaped(self) -> None:
        from PySide6.QtCore import Qt

        from ui.media_card import MediaCard

        malicious = '<img src="http://169.254.169.254/x"> Título'
        card = MediaCard(item_id="", title=malicious, kind="movie", poster_path=None)
        self.addCleanup(card.deleteLater)
        self.assertEqual(
            card.title_label.textFormat(), Qt.TextFormat.PlainText
        )
        self.assertEqual(card.title_label.text(), malicious)
        # El tooltip es rich-text en Qt: el título va escapado.
        self.assertNotIn("<img", card.toolTip())
        self.assertIn("&lt;img", card.toolTip())


if __name__ == "__main__":
    unittest.main()
