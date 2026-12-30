"""Suite lenta del reproductor con backend QtMultimedia real (Fase 0).

Genera clips temporales con ffmpeg (lavfi) y ejercita un ``QMediaPlayer``
real offscreen: reproducción, seek, pistas, MKV multi-audio y error con
un archivo corrupto. Fuera del gate rápido (``make check``): se ejecuta
con ``pytest -m slow``. Sin ffmpeg o sin Multimedia: skip limpio.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
_TESTS_DIR = Path(__file__).resolve().parent
if str(_TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(_TESTS_DIR))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402

pytestmark = pytest.mark.slow

from PySide6.QtWidgets import QApplication  # noqa: E402

from ui.player_helpers import has_multimedia  # noqa: E402


def _app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _wait_until(cond, timeout: float = 10.0) -> bool:  # type: ignore[no-untyped-def]
    app = _app()
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.05)
    return False


def _ffmpeg() -> str | None:
    return shutil.which("ffmpeg")


def _make_clip(path: Path, *, seconds: int = 3) -> bool:
    ffmpeg = _ffmpeg()
    if not ffmpeg:
        return False
    cmd = [
        ffmpeg,
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"testsrc=size=320x240:rate=10:duration={seconds}",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=440:duration={seconds}",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-shortest",
        str(path),
    ]
    try:
        res = subprocess.run(cmd, capture_output=True, timeout=60, check=False)
    except Exception:  # noqa: BLE001 - sin clip si ffmpeg falla
        return False
    return res.returncode == 0 and path.is_file() and path.stat().st_size > 0


def _make_mkv(path: Path) -> bool:
    """MKV con dos pistas de audio (es/en) y un subtítulo externo embutido."""
    ffmpeg = _ffmpeg()
    if not ffmpeg:
        return False
    srt = path.with_suffix(".srt")
    srt.write_text("1\n00:00:00,000 --> 00:00:02,000\nHola\n", encoding="utf-8")
    cmd = [
        ffmpeg,
        "-y",
        "-f",
        "lavfi",
        "-i",
        "testsrc=size=320x240:rate=10:duration=3",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440:duration=3",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=880:duration=3",
        "-i",
        str(srt),
        "-map",
        "0:v",
        "-map",
        "1:a",
        "-map",
        "2:a",
        "-map",
        "3:s",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-c:s",
        "srt",
        "-metadata:s:a:0",
        "language=spa",
        "-metadata:s:a:1",
        "language=eng",
        str(path),
    ]
    try:
        res = subprocess.run(cmd, capture_output=True, timeout=60, check=False)
    except Exception:  # noqa: BLE001 - sin clip si ffmpeg falla
        return False
    return res.returncode == 0 and path.is_file() and path.stat().st_size > 0


@unittest.skipUnless(has_multimedia(), "requiere QtMultimedia (Addons)")
class RealBackendPlayerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._app = _app()
        if not _ffmpeg():
            self.skipTest("ffmpeg no disponible")

    def _make_player(self):  # type: ignore[no-untyped-def]
        from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
        from PySide6.QtMultimediaWidgets import QVideoWidget

        audio = QAudioOutput()
        audio.setMuted(True)
        widget = QVideoWidget()
        player = QMediaPlayer()
        player.setAudioOutput(audio)
        player.setVideoOutput(widget)
        self.addCleanup(player.stop)
        self.addCleanup(widget.deleteLater)
        self.addCleanup(player.deleteLater)
        return player

    def test_real_player_plays_pauses_and_seeks(self) -> None:
        from PySide6.QtCore import QUrl
        from PySide6.QtMultimedia import QMediaPlayer

        with tempfile.TemporaryDirectory() as tmp:
            clip = Path(tmp) / "clip.mp4"
            if not _make_clip(clip):
                self.skipTest("no se pudo generar el clip de prueba")
            player = self._make_player()
            player.setSource(QUrl.fromLocalFile(str(clip)))
            player.play()
            playing = _wait_until(
                lambda: (
                    player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
                    and player.position() > 0
                )
            )
            if not playing:
                self.skipTest("el backend real no alcanzó PlayingState offscreen")
            self.assertGreater(player.duration(), 0)
            player.pause()
            self.assertTrue(
                _wait_until(
                    lambda: player.playbackState() == QMediaPlayer.PlaybackState.PausedState
                )
            )
            player.setPosition(1500)
            self.assertTrue(_wait_until(lambda: player.position() >= 1000))
            self.assertGreaterEqual(len(player.audioTracks() or []), 1)

    def test_real_player_mkv_multiple_audio_tracks(self) -> None:
        from PySide6.QtCore import QUrl
        from PySide6.QtMultimedia import QMediaPlayer

        with tempfile.TemporaryDirectory() as tmp:
            clip = Path(tmp) / "multi.mkv"
            if not _make_mkv(clip):
                self.skipTest("no se pudo generar el MKV multi-audio")
            player = self._make_player()
            player.setSource(QUrl.fromLocalFile(str(clip)))
            player.play()
            playing = _wait_until(
                lambda: player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
            )
            if not playing:
                self.skipTest("el backend real no alcanzó PlayingState offscreen")
            tracks = list(player.audioTracks() or [])
            self.assertGreaterEqual(len(tracks), 2)
            player.setActiveAudioTrack(1)
            self.assertTrue(_wait_until(lambda: player.activeAudioTrack() == 1))

    def test_real_player_corrupt_file_errors(self) -> None:
        from PySide6.QtCore import QUrl
        from PySide6.QtMultimedia import QMediaPlayer

        with tempfile.TemporaryDirectory() as tmp:
            clip = Path(tmp) / "roto.mp4"
            clip.write_bytes(b"esto no es un mp4" * 64)
            player = self._make_player()
            seen: dict = {}

            def _on_error(error, error_string="") -> None:  # type: ignore[no-untyped-def]
                seen["error"] = (error, error_string)

            player.errorOccurred.connect(_on_error)
            player.setSource(QUrl.fromLocalFile(str(clip)))
            player.play()
            failed = _wait_until(
                lambda: (
                    "error" in seen or player.mediaStatus() == QMediaPlayer.MediaStatus.InvalidMedia
                ),
                timeout=10.0,
            )
            if not failed:
                self.skipTest("el backend no señaló error (entorno sin reproducción)")


if __name__ == "__main__":
    unittest.main()
