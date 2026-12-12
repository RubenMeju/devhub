"""Menú contextual de pistas del reproductor (Ocio).

Cubre, sin interacción manual con la interfaz:
- Apertura (vista integrada y pantalla completa) vía
  ``customContextMenuRequested`` con ``QMenu.exec`` simulado.
- Pistas reales y etiquetas honestas (``_track_label``).
- Marca de pista activa (audio y subtítulos / Desactivados).
- Cambio efectivo: la acción llama al setter real del backend.
- Ausencia de pistas / metadatos, etiquetas duplicadas.
- Ausencia de los antiguos selectores (sin atributos fantasma).
- Aperturas repetidas sin conexiones duplicadas.
- Cierre correcto y no alteración del progreso/reproducción.
"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QMenu  # noqa: E402

from ui import player_widget as pw  # noqa: E402
from ui.player_widget import PlayerWidget  # noqa: E402


def _app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _make_widget(player_mock=None) -> PlayerWidget:
    _app()
    widget = PlayerWidget()
    if player_mock is not None:
        widget._player = player_mock
    return widget


def _teardown(widget: PlayerWidget) -> None:
    try:
        widget.shutdown()
    except Exception:
        pass
    try:
        widget.deleteLater()
    except Exception:
        pass
    _app().processEvents()


def _mock_player(audio=(), subs=(), active_audio=None, active_subs=None):
    player = mock.Mock()
    player.audioTracks.return_value = list(audio)
    player.subtitleTracks.return_value = list(subs)
    player.activeAudioTrack.return_value = (
        -1 if active_audio is None else active_audio
    )
    player.activeSubtitleTrack.return_value = (
        -1 if active_subs is None else active_subs
    )
    return player


def _submenu_by_title(menu: QMenu, title: str):
    for action in menu.actions():
        sub = action.menu()
        if sub is not None and action.text() == title:
            return action, sub
    return None, None


class TrackMenuStructureTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()

    def tearDown(self) -> None:
        _app().processEvents()

    def test_no_legacy_selectors(self) -> None:
        w = _make_widget()
        try:
            self.assertFalse(hasattr(w, "audio_combo"))
            self.assertFalse(hasattr(w, "subs_combo"))
            for name in ("audio_label", "subs_label"):
                self.assertFalse(hasattr(w, name), name)
            # El área de vídeo sí existe y pide menú personalizado.
            self.assertEqual(
                w.video_container.contextMenuPolicy(),
                Qt.ContextMenuPolicy.CustomContextMenu,
            )
        finally:
            _teardown(w)

    def test_real_tracks_and_active_marks(self) -> None:
        if not pw.HAS_MULTIMEDIA:
            self.skipTest("Qt Multimedia unavailable")
        audio = [
            SimpleNamespace(label="Español (AC3)"),
            SimpleNamespace(label="English"),
        ]
        subs = [SimpleNamespace(label="Español"), SimpleNamespace(label="English")]
        player = _mock_player(audio, subs, active_audio=1, active_subs=0)
        w = _make_widget(player)
        try:
            menu = w._build_track_menu()
            try:
                _, audio_menu = _submenu_by_title(menu, "Audio")
                _, subs_menu = _submenu_by_title(menu, "Subtítulos")
                self.assertIsNotNone(audio_menu)
                self.assertIsNotNone(subs_menu)
                assert audio_menu is not None and subs_menu is not None
                self.assertTrue(audio_menu.isEnabled())
                audio_labels = [a.text() for a in audio_menu.actions()]
                self.assertEqual(audio_labels, ["Español (AC3)", "English"])
                checked = [a for a in audio_menu.actions() if a.isChecked()]
                self.assertEqual(len(checked), 1)
                self.assertEqual(checked[0].text(), "English")
                subs_actions = subs_menu.actions()
                texts = [a.text() for a in subs_actions if not a.isSeparator()]
                self.assertEqual(texts[0], "Desactivados")
                self.assertIn("Español", texts)
                checked_subs = [
                    a for a in subs_actions if a.isCheckable() and a.isChecked()
                ]
                self.assertEqual(len(checked_subs), 1)
                self.assertEqual(checked_subs[0].text(), "Español")
            finally:
                menu.deleteLater()
        finally:
            _teardown(w)

    def test_select_audio_calls_real_setter(self) -> None:
        if not pw.HAS_MULTIMEDIA:
            self.skipTest("Qt Multimedia unavailable")
        player = _mock_player(
            [SimpleNamespace(label="A1"), SimpleNamespace(label="A2")],
            [],
            active_audio=0,
            active_subs=None,
        )
        w = _make_widget(player)
        try:
            menu = w._build_track_menu()
            try:
                _, audio_menu = _submenu_by_title(menu, "Audio")
                assert audio_menu is not None
                target = [
                    a for a in audio_menu.actions() if a.text() == "A2"
                ][0]
                target.trigger()
                player.setActiveAudioTrack.assert_called_once_with(1)
            finally:
                menu.deleteLater()
        finally:
            _teardown(w)

    def test_select_subtitle_and_off(self) -> None:
        if not pw.HAS_MULTIMEDIA:
            self.skipTest("Qt Multimedia unavailable")
        player = _mock_player(
            [], [SimpleNamespace(label="S1")], active_subs=None
        )
        w = _make_widget(player)
        try:
            menu = w._build_track_menu()
            try:
                _, subs_menu = _submenu_by_title(menu, "Subtítulos")
                assert subs_menu is not None
                by_text = {
                    a.text(): a
                    for a in subs_menu.actions()
                    if not a.isSeparator()
                }
                # Con subs desactivados, «Desactivados» va marcada.
                self.assertTrue(by_text["Desactivados"].isChecked())
                by_text["S1"].trigger()
                player.setActiveSubtitleTrack.assert_called_once_with(0)
            finally:
                menu.deleteLater()
            player.setActiveSubtitleTrack.reset_mock()
            w._select_subtitle_track(-1)
            player.setActiveSubtitleTrack.assert_called_once_with(-1)
        finally:
            _teardown(w)

    def test_no_audio_tracks_disables_section(self) -> None:
        player = _mock_player([], [], active_audio=None, active_subs=None)
        w = _make_widget(player)
        try:
            menu = w._build_track_menu()
            try:
                audio_action, audio_menu = _submenu_by_title(menu, "Audio")
                _, subs_menu = _submenu_by_title(menu, "Subtítulos")
                self.assertIsNotNone(audio_menu)
                assert audio_action is not None and subs_menu is not None
                self.assertFalse(audio_action.isEnabled())
                # Subtítulos conserva como mínimo «Desactivados».
                texts = [
                    a.text()
                    for a in subs_menu.actions()
                    if not a.isSeparator()
                ]
                self.assertEqual(texts, ["Desactivados"])
                off = [
                    a for a in subs_menu.actions() if a.text() == "Desactivados"
                ][0]
                self.assertTrue(off.isChecked())
            finally:
                menu.deleteLater()
        finally:
            _teardown(w)

    def test_missing_metadata_uses_neutral_index(self) -> None:
        if not pw.HAS_MULTIMEDIA:
            self.skipTest("Qt Multimedia unavailable")
        player = _mock_player(
            [object()], [object()], active_audio=0, active_subs=None
        )
        w = _make_widget(player)
        try:
            audio, subs, active_a, active_s = w._current_track_data()
            self.assertEqual(audio, [(0, "Audio 1")])
            self.assertEqual(subs, [(0, "Subtítulo 1")])
            self.assertEqual(active_a, 0)
            self.assertIsNone(active_s)
        finally:
            _teardown(w)

    def test_duplicate_labels_disambiguated_only_when_needed(self) -> None:
        w = _make_widget()
        try:
            unique = PlayerWidget._unique_track_labels(
                [(0, "Español"), (1, "English")]
            )
            self.assertEqual(unique, [(0, "Español"), (1, "English")])
            dupes = PlayerWidget._unique_track_labels(
                [(0, "Español"), (1, "Español"), (2, "Español")]
            )
            texts = [label for _, label in dupes]
            self.assertEqual(len(set(texts)), 3)
            self.assertTrue(all(t.startswith("Español") for t in texts))
        finally:
            _teardown(w)

    def test_single_track_no_misleading_options(self) -> None:
        if not pw.HAS_MULTIMEDIA:
            self.skipTest("Qt Multimedia unavailable")
        player = _mock_player(
            [SimpleNamespace(label="Única")], [], active_audio=0
        )
        w = _make_widget(player)
        try:
            menu = w._build_track_menu()
            try:
                _, audio_menu = _submenu_by_title(menu, "Audio")
                assert audio_menu is not None
                actions = audio_menu.actions()
                self.assertEqual(len(actions), 1)
                self.assertTrue(actions[0].isChecked())
            finally:
                menu.deleteLater()
        finally:
            _teardown(w)


class TrackMenuWiringTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()

    def tearDown(self) -> None:
        _app().processEvents()

    def _exec_spy(self, widget: PlayerWidget):
        calls: list = []
        real_build = widget._build_track_menu

        def fake_build(*_args, **_kwargs):
            menu = real_build()
            orig_exec = menu.exec

            def spy_exec(pos):
                calls.append(pos)
                return None

            menu.exec = spy_exec  # type: ignore[method-assign]
            orig_delete = menu.deleteLater
            menu.deleteLater = lambda *a, **k: orig_delete()  # type: ignore[method-assign]
            return menu

        return fake_build, calls

    def test_context_menu_request_opens_menu_embedded(self) -> None:
        player = _mock_player([SimpleNamespace(label="A1")], [])
        w = _make_widget(player)
        try:
            fake_build, calls = self._exec_spy(w)
            with mock.patch.object(
                PlayerWidget, "_build_track_menu", fake_build
            ):
                w.video_container.customContextMenuRequested.emit(QPoint(7, 9))
                _app().processEvents()
            self.assertEqual(len(calls), 1)
            expected = w.video_container.mapToGlobal(QPoint(7, 9))
            self.assertEqual(calls[0], expected)
        finally:
            _teardown(w)

    def test_context_menu_on_fs_video_widget(self) -> None:
        if not pw.HAS_MULTIMEDIA:
            self.skipTest("Qt Multimedia unavailable")
        player = _mock_player([SimpleNamespace(label="A1")], [])
        w = _make_widget(player)
        try:
            self.assertTrue(w._ensure_fs_window())
            fs_video = w._fs_window.video_widget
            self.assertIsNotNone(fs_video)
            assert fs_video is not None
            self.assertEqual(
                fs_video.contextMenuPolicy(),
                Qt.ContextMenuPolicy.CustomContextMenu,
            )
            fake_build, calls = self._exec_spy(w)
            with mock.patch.object(
                PlayerWidget, "_build_track_menu", fake_build
            ):
                fs_video.customContextMenuRequested.emit(QPoint(3, 4))
                _app().processEvents()
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0], fs_video.mapToGlobal(QPoint(3, 4)))
        finally:
            _teardown(w)

    def test_repeated_installs_do_not_duplicate(self) -> None:
        player = _mock_player([], [])
        w = _make_widget(player)
        try:
            for _ in range(3):
                w._install_track_menu(w.video_container)
            calls: list = []
            with mock.patch.object(
                PlayerWidget, "_build_track_menu",
                side_effect=lambda: calls.append(1) or QMenu(w),
            ):
                w.video_container.customContextMenuRequested.emit(QPoint(1, 1))
                _app().processEvents()
            # Una sola conexión: una sola construcción por emisión.
            self.assertEqual(calls, [1])
        finally:
            _teardown(w)

    def test_menu_does_not_alter_progress_or_playback(self) -> None:
        if not pw.HAS_MULTIMEDIA:
            self.skipTest("Qt Multimedia unavailable")
        player = _mock_player(
            [SimpleNamespace(label="A1"), SimpleNamespace(label="A2")],
            [SimpleNamespace(label="S1")],
            active_audio=0,
            active_subs=-1,
        )
        w = _make_widget(player)
        try:
            w._item = {"path": "/tmp/x.mp4", "title": "X", "kind": "movie"}
            w._position_ms = 4242
            w._duration_ms = 9000
            saved: list = []
            w.save_progress.connect(saved.append)
            menu = w._build_track_menu()
            try:
                _, audio_menu = _submenu_by_title(menu, "Audio")
                assert audio_menu is not None
                [a for a in audio_menu.actions() if a.text() == "A2"][0].trigger()
            finally:
                menu.deleteLater()
            _app().processEvents()
            self.assertEqual(w._position_ms, 4242)
            self.assertEqual(w._duration_ms, 9000)
            self.assertEqual(saved, [])
            player.setActiveAudioTrack.assert_called_once_with(1)
        finally:
            _teardown(w)

    def test_tracks_changed_refreshes_cache_without_saving(self) -> None:
        if not pw.HAS_MULTIMEDIA:
            self.skipTest("Qt Multimedia unavailable")
        player = _mock_player([SimpleNamespace(label="A1")], [])
        w = _make_widget(player)
        try:
            saved: list = []
            w.save_progress.connect(saved.append)
            w._on_tracks_changed()
            self.assertEqual(
                w._cached_audio_entries, [(0, "A1")]
            )
            self.assertEqual(saved, [])
        finally:
            _teardown(w)

    def test_shutdown_closes_cleanly(self) -> None:
        player = _mock_player([], [])
        w = _make_widget(player)
        try:
            if pw.HAS_MULTIMEDIA:
                try:
                    w._ensure_fs_window()
                except Exception:
                    pass
            w.shutdown()  # no raise, ventanas fs destruidas
            self.assertIsNone(w._item)
        finally:
            try:
                w.deleteLater()
            except Exception:
                pass
            _app().processEvents()


if __name__ == "__main__":
    unittest.main()
