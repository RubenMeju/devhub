"""Tests de los saltos de ±20 s del reproductor (sin datos reales).

Cubre, en offscreen y con ficheros sintéticos temporales:
- Cálculo de destino (clamp inferior 0, superior a duración conocida,
  sin límite superior con duración desconocida).
- Conservación de estado Playing/Paused, volumen y mute.
- Ignorado durante ``_seeking_resume`` (sin abandonar resume ni guardar).
- Botones normales ``btn_back20``/``btn_fwd20`` y overlay
  ``btn_back20``/``btn_fwd20`` + señal ``skip_requested``.
- Conexión única al reutilizar el overlay y sincronización normal↔FS.

Aislamiento: HOME y XDG_* / DEVHUB_* apuntan a directorios temporales;
no se usa la configuración real ni el vault.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from PySide6.QtWidgets import QApplication  # noqa: E402

from ui import player_widget as pw  # noqa: E402
from ui.player_overlay import ControlOverlay  # noqa: E402
from ui.player_widget import SKIP_MS, PlayerWidget  # noqa: E402


def _app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _playback_states():  # type: ignore[no-untyped-def]
    """(Playing, Paused) sin exigir que QtMultimedia importe.

    En el runner CI el import de QtMultimedia falla (sin backend del
    sistema) y el reproductor trabaja con dobles; los estados solo
    viajan opacos por _FakePlayer, así que valen dos centinelas.
    """
    try:
        from PySide6.QtMultimedia import QMediaPlayer as _P

        return _P.PlaybackState.PlayingState, _P.PlaybackState.PausedState
    except ImportError:
        return 1, 2


class _FakePlayer:
    """Sustituto mínimo de QMediaPlayer: registra seeks sin reproducir."""

    def __init__(self, state):
        self._state = state
        self.positions: list[int] = []
        self.play_calls = 0
        self.pause_calls = 0
        self.stop_calls = 0

    def setPosition(self, pos: int) -> None:  # noqa: N802
        self.positions.append(int(pos))

    def playbackState(self):  # noqa: N802
        return self._state

    def play(self) -> None:  # noqa: N802
        self.play_calls += 1

    def pause(self) -> None:  # noqa: N802
        self.pause_calls += 1

    def stop(self) -> None:  # noqa: N802
        self.stop_calls += 1


class _FakeAudio:
    def __init__(self) -> None:
        self.volume = 0.7
        self.muted = False

    def isMuted(self) -> bool:  # noqa: N802
        return self.muted

    def setMuted(self, m: bool) -> None:  # noqa: N802
        self.muted = bool(m)

    def setVolume(self, v: float) -> None:  # noqa: N802
        self.volume = float(v)


class _Base(unittest.TestCase):
    def setUp(self) -> None:
        _app()
        # Aislamiento total de configuración real.
        self._tmp_home = tempfile.TemporaryDirectory()
        self._tmp_cfg = tempfile.TemporaryDirectory()
        self._tmp_data = tempfile.TemporaryDirectory()
        self._patch = mock.patch.dict(
            os.environ,
            {
                "HOME": self._tmp_home.name,
                "XDG_CONFIG_HOME": self._tmp_cfg.name,
                "XDG_DATA_HOME": self._tmp_data.name,
                "DEVHUB_CONFIG_DIR": self._tmp_cfg.name,
                "DEVHUB_DATA_DIR": self._tmp_data.name,
            },
        )
        self._patch.start()
        self.addCleanup(self._patch.stop)
        self.addCleanup(self._tmp_home.cleanup)
        self.addCleanup(self._tmp_cfg.cleanup)
        self.addCleanup(self._tmp_data.cleanup)
        # Fichero sintético existente (los saves exigen path real).
        fd, name = tempfile.mkstemp(suffix=".mp4")
        os.close(fd)
        self._fake_file = name
        self.addCleanup(lambda: Path(name).unlink(missing_ok=True))

    def _widget(self, pos: int = 0, dur: int = 0, playing: bool = True) -> PlayerWidget:
        _playing, _paused = _playback_states()

        w = PlayerWidget()
        state = _playing if playing else _paused
        w._player = _FakePlayer(state)
        w._audio = _FakeAudio()
        w._item = {"path": self._fake_file, "title": "X", "kind": "movie"}
        w._position_ms = pos
        w._duration_ms = dur
        if dur > 0:
            w.seek_slider.setRange(0, dur)
            try:
                w.seek_slider.setValue(min(pos, dur))
            except Exception:
                pass
        w._seeking_resume = False
        w._stopping = False
        self.addCleanup(w.deleteLater)
        return w


class SkipConstantTests(_Base):
    def test_skip_ms_is_20000(self) -> None:
        self.assertEqual(SKIP_MS, 20000)
        self.assertEqual(pw.SKIP_MS, 20000)


class SkipMathTests(_Base):
    def test_back_from_middle(self) -> None:
        w = self._widget(pos=60000, dur=300000)
        w.seek_by(-SKIP_MS)
        self.assertEqual(w._player.positions, [40000])

    def test_back_below_zero_clamps(self) -> None:
        w = self._widget(pos=10000, dur=300000)
        w.seek_by(-SKIP_MS)
        self.assertEqual(w._player.positions, [0])

    def test_fwd_from_middle(self) -> None:
        w = self._widget(pos=60000, dur=300000)
        w.seek_by(SKIP_MS)
        self.assertEqual(w._player.positions, [80000])

    def test_fwd_near_end_clamps_to_duration(self) -> None:
        w = self._widget(pos=290000, dur=300000)
        w.seek_by(SKIP_MS)
        self.assertEqual(w._player.positions, [300000])

    def test_unknown_duration_fwd_unbounded(self) -> None:
        w = self._widget(pos=10000, dur=0)
        w.seek_by(SKIP_MS)
        self.assertEqual(w._player.positions, [30000])

    def test_unknown_duration_back_clamps_zero(self) -> None:
        w = self._widget(pos=5000, dur=0)
        w.seek_by(-SKIP_MS)
        self.assertEqual(w._player.positions, [0])


class SkipSideEffectsTests(_Base):
    def test_keeps_playing_state(self) -> None:
        _playing, _ = _playback_states()

        w = self._widget(pos=60000, dur=300000, playing=True)
        w.seek_by(SKIP_MS)
        self.assertEqual(w._player.playbackState(), _playing)
        self.assertEqual(w._player.play_calls, 0)
        self.assertEqual(w._player.pause_calls, 0)

    def test_keeps_paused_state(self) -> None:
        _, _paused = _playback_states()

        w = self._widget(pos=60000, dur=300000, playing=False)
        w.seek_by(-SKIP_MS)
        self.assertEqual(w._player.playbackState(), _paused)
        self.assertEqual(w._player.play_calls, 0)
        self.assertEqual(w._player.pause_calls, 0)

    def test_preserves_volume_and_mute(self) -> None:
        w = self._widget(pos=60000, dur=300000)
        w._audio.volume = 0.42
        w._audio.muted = True
        w.seek_by(SKIP_MS)
        self.assertAlmostEqual(w._audio.volume, 0.42)
        self.assertTrue(w._audio.muted)

    def test_ignored_during_resume(self) -> None:
        w = self._widget(pos=2000, dur=300000)
        w._seeking_resume = True
        w._resume_target_ms = 2000
        w._pending_resume_ms = 2000
        saves: list[dict] = []
        w.save_progress.connect(saves.append)
        w.seek_by(SKIP_MS)
        self.assertEqual(w._player.positions, [])
        self.assertEqual(w._resume_target_ms, 2000)
        self.assertEqual(w._pending_resume_ms, 2000)
        self.assertTrue(w._seeking_resume)
        self.assertEqual(saves, [])

    def test_ignored_during_stopping(self) -> None:
        w = self._widget(pos=60000, dur=300000)
        w._stopping = True
        w.seek_by(SKIP_MS)
        self.assertEqual(w._player.positions, [])


class NormalButtonsTests(_Base):
    def test_buttons_exist_and_wired(self) -> None:
        w = self._widget(pos=60000, dur=300000)
        for name in ("btn_back20", "btn_fwd20"):
            self.assertTrue(hasattr(w, name), name)
        # Sin .click(): se emite la señal clicked y debe delegar en seek_by.
        with mock.patch.object(w, "seek_by") as sp:
            w.btn_back20.clicked.emit()
            sp.assert_called_once_with(-SKIP_MS)
        with mock.patch.object(w, "seek_by") as sp:
            w.btn_fwd20.clicked.emit()
            sp.assert_called_once_with(SKIP_MS)

    def test_unavailable_disables_skip_buttons(self) -> None:
        w = self._widget()
        w._show_unavailable()
        self.assertFalse(w.btn_back20.isEnabled())
        self.assertFalse(w.btn_fwd20.isEnabled())


class OverlaySkipTests(_Base):
    def test_overlay_buttons_and_signal(self) -> None:
        ov = ControlOverlay()
        self.addCleanup(ov.deleteLater)
        self.assertTrue(hasattr(ov, "btn_back20"))
        self.assertTrue(hasattr(ov, "btn_fwd20"))
        seen: list[int] = []
        ov.skip_requested.connect(seen.append)
        ov.skip_requested.emit(-20000)
        ov.skip_requested.emit(20000)
        self.assertEqual(seen, [-20000, 20000])

    def test_overlay_skip_drives_player_once(self) -> None:
        if not pw.has_multimedia():
            self.skipTest("Qt Multimedia no disponible")
        w = self._widget(pos=60000, dur=300000)
        self.assertTrue(w._ensure_fs_window())
        try:
            self.assertTrue(w._ensure_fs_window())  # reutilización
            ov = w._fs_overlay
            with mock.patch.object(w, "seek_by") as sp:
                ov.skip_requested.emit(-20000)
                sp.assert_called_once_with(-20000)
            # Segundo ensure no duplica: una emisión = una llamada.
            with mock.patch.object(w, "seek_by") as sp:
                ov.skip_requested.emit(20000)
                self.assertEqual(sp.call_count, 1)
        finally:
            w._cleanup_fs()

    def test_fs_skip_syncs_overlay_position(self) -> None:
        if not pw.has_multimedia():
            self.skipTest("Qt Multimedia no disponible")
        w = self._widget(pos=60000, dur=300000)
        self.assertTrue(w._ensure_fs_window())
        try:
            w._is_fullscreen = True
            w._on_fs_skip(SKIP_MS)  # 60000 -> 80000 vía _on_slider_moved
            self.assertEqual(w._player.positions, [80000])
            self.assertEqual(w._position_ms, 80000)
            # El overlay se sincroniza en el propio seek; el slider normal
            # lo hace con el eco de posición del backend (simulado aquí).
            self.assertEqual(w._fs_overlay.seek_slider.value(), 80000)
            self.assertEqual(w.time_current.text(), "1:20")
            w._on_position_changed(80000)
            self.assertEqual(w.seek_slider.value(), 80000)
            self.assertEqual(w._fs_overlay.seek_slider.value(), 80000)
        finally:
            w._is_fullscreen = False
            w._cleanup_fs()


if __name__ == "__main__":
    unittest.main()
