"""Tests de la Fase 1: máquina de estados, política de resume y diagnóstico.

Módulos puros de ``core/`` (sin Qt): transiciones contempladas y forzadas,
tolerancia/clamp del resume y composición del texto de diagnóstico.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.playback_diagnostics import build_playback_diagnostics  # noqa: E402
from core.playback_state import (  # noqa: E402
    EVENTS,
    PlaybackState,
    allowed_transitions,
    forced_transition,
    transition,
)
from core.resume_policy import (  # noqa: E402
    clamp_resume_target,
    position_confirms_resume,
    resume_tolerance_ms,
)


class PlaybackStateTests(unittest.TestCase):
    def test_happy_path_transitions(self) -> None:
        state = PlaybackState.IDLE
        state, ok = transition(state, "load_started")
        self.assertTrue(ok)
        self.assertEqual(state, PlaybackState.LOADING)
        state, ok = transition(state, "resume_pending")
        self.assertTrue(ok)
        self.assertEqual(state, PlaybackState.RESUMING)
        state, ok = transition(state, "resume_confirmed")
        self.assertTrue(ok)
        self.assertEqual(state, PlaybackState.PLAYING)
        state, ok = transition(state, "paused")
        self.assertTrue(ok)
        self.assertEqual(state, PlaybackState.PAUSED)
        state, ok = transition(state, "playing")
        self.assertTrue(ok)
        self.assertEqual(state, PlaybackState.PLAYING)
        state, ok = transition(state, "ended")
        self.assertTrue(ok)
        self.assertEqual(state, PlaybackState.ENDED)

    def test_global_exits_everywhere(self) -> None:
        for state in PlaybackState:
            dest, ok = transition(state, "stop")
            self.assertTrue(ok, state)
            self.assertEqual(dest, PlaybackState.STOPPING)
            dest, ok = transition(state, "error")
            self.assertTrue(ok, state)
            self.assertEqual(dest, PlaybackState.ERROR)
            dest, ok = transition(state, "cleared")
            self.assertTrue(ok, state)
            self.assertEqual(dest, PlaybackState.IDLE)

    def test_uncontemplated_transition_reported(self) -> None:
        dest, ok = transition(PlaybackState.IDLE, "playing")
        self.assertFalse(ok)
        self.assertEqual(dest, PlaybackState.IDLE)
        forced, ok2 = forced_transition(PlaybackState.IDLE, "playing")
        self.assertFalse(ok2)
        self.assertEqual(forced, PlaybackState.PLAYING)

    def test_unknown_event_and_state(self) -> None:
        dest, ok = transition(PlaybackState.PLAYING, "evento_raro")
        self.assertFalse(ok)
        self.assertEqual(dest, PlaybackState.PLAYING)
        dest, ok = transition("no_existe", "load_started")
        self.assertTrue(ok)
        self.assertEqual(dest, PlaybackState.LOADING)

    def test_allowed_transitions_include_exits(self) -> None:
        allowed = allowed_transitions(PlaybackState.PAUSED)
        self.assertIn(PlaybackState.PLAYING, allowed)
        self.assertIn(PlaybackState.STOPPING, allowed)
        self.assertIn(PlaybackState.ERROR, allowed)
        for event in EVENTS:
            forced, _ok = forced_transition(PlaybackState.IDLE, event)
            self.assertIsInstance(forced, PlaybackState)

    def test_repeated_backend_events_are_contemplated(self) -> None:
        for state, event in (
            (PlaybackState.PLAYING, "playing"),
            (PlaybackState.PAUSED, "paused"),
            (PlaybackState.BUFFERING, "buffering"),
            (PlaybackState.ENDED, "ended"),
        ):
            dest, ok = transition(state, event)
            self.assertTrue(ok, (state, event))
            self.assertEqual(dest, state)
        # El backend puede emitir StoppedState desde cualquier estado
        # (cambio de fuente/cierre): siempre es una salida contemplada.
        for state in PlaybackState:
            dest, ok = transition(state, "stopped")
            self.assertTrue(ok, state)
            self.assertEqual(dest, PlaybackState.IDLE)


class ResumePolicyTests(unittest.TestCase):
    def test_tolerance_base_and_ratio(self) -> None:
        self.assertEqual(resume_tolerance_ms(0), 500)
        self.assertEqual(resume_tolerance_ms(10_000), 500)
        self.assertEqual(resume_tolerance_ms(100_000), 2_000)
        self.assertEqual(resume_tolerance_ms(3_600_000), 72_000)

    def test_tolerance_garbage(self) -> None:
        self.assertEqual(resume_tolerance_ms("basura"), 500)
        self.assertEqual(resume_tolerance_ms(None), 500)
        self.assertEqual(resume_tolerance_ms(100_000, base_ms="x"), 2_000)

    def test_position_confirms_boundary(self) -> None:
        self.assertTrue(position_confirms_resume(100_400, 100_000))
        self.assertTrue(position_confirms_resume(102_000, 100_000))
        self.assertFalse(position_confirms_resume(102_001, 100_000))
        self.assertFalse(position_confirms_resume("x", 100_000))

    def test_clamp_target(self) -> None:
        self.assertEqual(clamp_resume_target(5_000, 60_000), 5_000)
        self.assertEqual(clamp_resume_target(90_000, 60_000), 60_000)
        self.assertEqual(clamp_resume_target(-5, 60_000), 0)
        self.assertIsNone(clamp_resume_target(5_000, 0))
        self.assertIsNone(clamp_resume_target("x", 60_000))
        self.assertIsNone(clamp_resume_target(5_000, None))


class DiagnosticsBuilderTests(unittest.TestCase):
    def test_builds_all_fields(self) -> None:
        text = build_playback_diagnostics(
            qt_version="6.12.0",
            platform="wayland",
            backend="QtMultimedia",
            screens=2,
            state="playing",
            audio_output="Auriculares (sistema)",
            volume_percent=85,
            muted=False,
            last_error="",
            item_kind="movie",
            duration_ms=3_600_000,
            position_ms=61_000,
        )
        self.assertIn("Qt: 6.12.0", text)
        self.assertIn("Plataforma: wayland", text)
        self.assertIn("Pantallas: 2", text)
        self.assertIn("Estado: playing", text)
        self.assertIn("Volumen: 85 %", text)
        self.assertIn("Contenido: movie", text)
        self.assertIn("Último error: ninguno", text)

    def test_garbage_values_never_raise(self) -> None:
        text = build_playback_diagnostics(
            volume_percent="basura",
            screens="x",  # type: ignore[arg-type]
            last_error="Formato no compatible",
        )
        self.assertIn("Formato no compatible", text)
        self.assertNotIn("Volumen:", text)

    def test_last_error_redacts_paths_and_urls(self) -> None:
        text = build_playback_diagnostics(
            last_error=(
                "No se pudo abrir /home/usuario/privado/peli.mkv "
                "(file:///tmp/secreto.mp4) o C:\\Users\\Ana\\video.mkv"
            ),
        )
        self.assertIn("Último error:", text)
        self.assertNotIn("/home/usuario", text)
        self.assertNotIn("secreto.mp4", text)
        self.assertNotIn("video.mkv", text)
        self.assertIn("<ruta>", text)
        self.assertIn("<url>", text)


if __name__ == "__main__":
    unittest.main()
