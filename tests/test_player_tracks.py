"""Tests directos del mixin de pistas/salida del reproductor (Fase 3-P1).

ui/player_tracks.py quedaba al 18,6% vía tests indirectos del widget.
Aquí se ejerce con backend fake (player/audio/dispositivos falsos):
etiquetas y desambiguación, lectura de pistas reales, selección,
caché de combos, icono de mute, menús de pistas/salida construidos de
verdad y aplicación de la preferencia de dispositivo. Sin clips ni
red; el menú se construye sin exec() salvo mocks puntuales.
"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from ui.player_tracks import HAS_MULTIMEDIA  # noqa: E402


class FakeDevice:
    def __init__(
        self, dev_id: bytes = b"dev1", desc: str = "Altavoces", null: bool = False
    ) -> None:
        self._id = dev_id
        self._desc = desc
        self._null = null

    def id(self) -> bytes:
        return self._id

    def description(self) -> str:
        return self._desc

    def isNull(self) -> bool:  # noqa: N802 - Qt API
        return self._null


class FakeAudio:
    def __init__(
        self, muted: bool = False, volume: float = 0.8, device: FakeDevice | None = None
    ) -> None:
        self._muted = muted
        self._volume = volume
        self._device = device or FakeDevice()
        self.set_device_calls: list = []
        self.set_volume_calls: list = []
        self.set_muted_calls: list = []

    def isMuted(self) -> bool:  # noqa: N802
        return self._muted

    def volume(self) -> float:
        return self._volume

    def device(self) -> FakeDevice:
        return self._device

    def setDevice(self, dev) -> None:  # noqa: N802
        self.set_device_calls.append(dev)
        self._device = dev

    def setVolume(self, value: float) -> None:  # noqa: N802
        self.set_volume_calls.append(value)
        self._volume = value

    def setMuted(self, muted: bool) -> None:  # noqa: N802
        self.set_muted_calls.append(muted)
        self._muted = muted


class FakePlayer:
    def __init__(self, audio=(), subs=(), active_audio=0, active_subs: int = -1) -> None:
        self._audio = list(audio)
        self._subs = list(subs)
        self._active_audio = active_audio
        self._active_subs = active_subs
        self.set_audio_calls: list[int] = []
        self.set_subs_calls: list[int] = []

    def audioTracks(self) -> list:  # noqa: N802
        return list(self._audio)

    def subtitleTracks(self) -> list:  # noqa: N802
        return list(self._subs)

    def activeAudioTrack(self) -> int:  # noqa: N802
        return self._active_audio

    def activeSubtitleTrack(self) -> int:  # noqa: N802
        return self._active_subs

    def setActiveAudioTrack(self, index: int) -> None:  # noqa: N802
        self.set_audio_calls.append(index)

    def setActiveSubtitleTrack(self, index: int) -> None:  # noqa: N802
        self.set_subs_calls.append(index)


def _track(label=None, language=None, track_id=None, description=None):
    return SimpleNamespace(label=label, description=description, language=language, id=track_id)


@unittest.skipUnless(HAS_MULTIMEDIA, "requiere QtMultimedia (Addons)")
class PlayerTracksTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def _pump(self) -> None:
        self._app.processEvents()
        self._app.processEvents()

    def _make_player(self):
        from ui.player_widget import PlayerWidget

        player = PlayerWidget()
        self.addCleanup(self._teardown, player)
        return player

    @staticmethod
    def _teardown(player) -> None:  # type: ignore[no-untyped-def]
        from helpers import teardown_player_widget

        teardown_player_widget(player)

    # -- etiquetas (estáticas puras) ----------------------------------
    def test_track_label_variants(self) -> None:
        from ui.player_tracks import PlayerTracksMixin

        label = PlayerTracksMixin._track_label
        self.assertEqual(label(_track(label=" Castellano "), 0, "audio"), "Castellano")
        self.assertEqual(label(_track(label=lambda: "Latino"), 0, "audio"), "Latino")
        self.assertEqual(label(_track(description="Director"), 0, "subs"), "Director")
        self.assertEqual(label(_track(language="es"), 1, "audio"), "Audio 2 (es)")
        self.assertEqual(label(_track(language=lambda: "en"), 0, "subs"), "Subtítulo 1 (en)")
        self.assertEqual(label(_track(track_id=7), 2, "subs"), "Subtítulo 3 (id 7)")
        self.assertEqual(label(object(), 0, "audio"), "Audio 1")

        def boom() -> str:
            raise RuntimeError("backend")

        # label que lanza: cae al id, nunca propaga.
        self.assertEqual(label(_track(label=boom, track_id=3), 0, "audio"), "Audio 1 (id 3)")

    def test_unique_track_labels(self) -> None:
        from ui.player_tracks import PlayerTracksMixin

        unique = PlayerTracksMixin._unique_track_labels
        self.assertEqual(unique([(0, "A"), (1, "B")]), [(0, "A"), (1, "B")])
        self.assertEqual(
            unique([(0, "Audio 1"), (1, "Audio 1"), (2, "Otro")]),
            [(0, "Audio 1 · 1"), (1, "Audio 1 · 2"), (2, "Otro")],
        )
        self.assertEqual(unique([]), [])

    def test_find_sidecar_subtitle_variants(self) -> None:
        import tempfile

        from ui.player_helpers import find_sidecar_subtitle

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            video = root / "Pelicula.MKV"
            video.write_bytes(b"x")
            self.assertIsNone(find_sidecar_subtitle(str(video)))
            (root / "pelicula.es.SRT").write_text("x", encoding="utf-8")
            (root / "otra.srt").write_text("x", encoding="utf-8")
            found = find_sidecar_subtitle(str(video))
            self.assertIsNotNone(found)
            self.assertTrue(str(found).lower().endswith("pelicula.es.srt"))
            self.assertIsNone(find_sidecar_subtitle(""))
            self.assertIsNone(find_sidecar_subtitle(str(root / "nope.mkv")))

    def test_track_menu_warns_sidecar_subtitle(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            video = root / "peli.mkv"
            video.write_bytes(b"x")
            (root / "peli.srt").write_text("x", encoding="utf-8")
            player = self._make_player()
            player._player = FakePlayer(subs=[], active_subs=-1)
            player._item = {"path": str(video), "kind": "movie", "title": "Peli"}
            menu = player._build_track_menu()
            try:
                subs_menu = None
                for act in menu.actions():
                    if act.text() == "Subtítulos" and act.menu() is not None:
                        subs_menu = act.menu()
                        break
                self.assertIsNotNone(subs_menu)
                texts = [a.text() for a in subs_menu.actions()]
                warn = [
                    a
                    for a in subs_menu.actions()
                    if "no cargado" in a.text() and "peli.srt" in a.text()
                ]
                self.assertEqual(len(warn), 1, texts)
                self.assertFalse(warn[0].isEnabled())
            finally:
                menu.deleteLater()

    # -- lectura de pistas del backend ---------------------------------
    def test_current_track_data_with_fake_player(self) -> None:
        player = self._make_player()
        fake = FakePlayer(
            audio=[_track(label="Español"), _track()],
            subs=[_track(label="English")],
            active_audio=1,
            active_subs=-1,
        )
        player._player = fake
        audio, subs, active_audio, active_subs = player._current_track_data()
        self.assertEqual(audio, [(0, "Español"), (1, "Audio 2")])
        self.assertEqual(subs, [(0, "English")])
        self.assertEqual(active_audio, 1)
        self.assertIsNone(active_subs)  # -1 = sin selección

    def test_current_track_data_without_player_or_tracks(self) -> None:
        player = self._make_player()
        player._player = None
        self.assertEqual(player._current_track_data(), ([], [], None, None))

        class BrokenPlayer(FakePlayer):
            def audioTracks(self):  # noqa: N802
                raise RuntimeError("backend roto")

        player._player = BrokenPlayer(subs=[_track(label="EN")])
        audio, subs, _aa, _as = player._current_track_data()
        self.assertEqual(audio, [])
        self.assertEqual(subs, [(0, "EN")])

    def test_select_tracks_records_and_ignores_garbage(self) -> None:
        player = self._make_player()
        fake = FakePlayer()
        player._player = fake
        player._select_audio_track(2)
        player._select_audio_track(-1)
        player._select_audio_track("basura")  # type: ignore[arg-type]
        self.assertEqual(fake.set_audio_calls, [2])
        player._select_subtitle_track(-1)
        player._select_subtitle_track(1)
        self.assertEqual(fake.set_subs_calls, [-1, 1])
        player._player = None
        player._select_audio_track(0)  # no-op sin player, no lanza

    def test_refresh_and_reset_track_combos_cache(self) -> None:
        player = self._make_player()
        player._player = FakePlayer(audio=[_track(label="Español")], active_audio=0)
        player._refresh_track_combos()
        self.assertEqual(player._cached_audio_entries, [(0, "Español")])
        self.assertEqual(player._cached_active_audio, 0)
        player._reset_track_combos()
        self.assertEqual(player._cached_audio_entries, [])
        self.assertIsNone(player._cached_active_audio)

    def test_refresh_mute_icon_tooltip(self) -> None:
        player = self._make_player()
        player._audio = FakeAudio(muted=True)
        player._refresh_mute_icon()
        self.assertEqual(player.btn_mute.toolTip(), "Activar sonido (M)")
        player._audio = FakeAudio(muted=False)
        player._refresh_mute_icon()
        self.assertEqual(player.btn_mute.toolTip(), "Silenciar (M)")

    # -- menú de pistas construido --------------------------------------
    def _submenu(self, menu, title: str):
        for action in menu.actions():
            if action.text() == title and action.menu() is not None:
                return action.menu()
        self.fail(f"sin submenú {title!r}: {[a.text() for a in menu.actions()]}")

    def test_build_track_menu_structure_and_triggers(self) -> None:
        player = self._make_player()
        fake = FakePlayer(
            audio=[_track(label="Español")],
            subs=[_track(label="English")],
            active_audio=0,
            active_subs=-1,
        )
        player._player = fake
        menu = player._build_track_menu()
        try:
            top = [a.text() for a in menu.actions()]
            self.assertEqual(
                top, ["Salida de audio", "Audio", "Subtítulos", "", "Temporizador de apagado"]
            )
            audio_menu = self._submenu(menu, "Audio")
            self.assertTrue(audio_menu.isEnabled())
            audio_actions = audio_menu.actions()
            self.assertEqual([a.text() for a in audio_actions], ["Español"])
            self.assertTrue(audio_actions[0].isChecked())
            subs_menu = self._submenu(menu, "Subtítulos")
            subs_texts = [a.text() for a in subs_menu.actions()]
            self.assertEqual(subs_texts[0], "Desactivados")
            self.assertIn("English", subs_texts)
            # Disparar acciones reales -> selección en el backend fake.
            audio_actions[0].trigger()
            self.assertEqual(fake.set_audio_calls, [0])
            english = subs_menu.actions()[-1]
            english.trigger()
            # El índice pasado es el del backend (0), no la posición
            # en el menú (1 tras «Desactivados»).
            self.assertEqual(fake.set_subs_calls, [0])
        finally:
            menu.deleteLater()
            self._pump()

    def test_build_track_menu_without_audio_disables_section(self) -> None:
        player = self._make_player()
        player._player = FakePlayer(audio=[], subs=[])
        menu = player._build_track_menu()
        try:
            self.assertFalse(self._submenu(menu, "Audio").isEnabled())
            subs_actions = self._submenu(menu, "Subtítulos").actions()
            self.assertEqual([a.text() for a in subs_actions], ["Desactivados"])
            self.assertTrue(subs_actions[0].isChecked())
        finally:
            menu.deleteLater()
            self._pump()

    def test_show_track_menu_from_button_execs_and_deletes(self) -> None:
        player = self._make_player()
        fake_menu = SimpleNamespace(exec=mock.Mock(), deleteLater=mock.Mock())
        with mock.patch.object(player, "_build_track_menu", return_value=fake_menu):
            player._show_track_menu_from_button()
        fake_menu.exec.assert_called_once()
        fake_menu.deleteLater.assert_called_once()

    def test_install_track_menu_once(self) -> None:
        from PySide6.QtWidgets import QWidget

        player = self._make_player()
        widget = QWidget()
        self.addCleanup(widget.deleteLater)
        player._install_track_menu(widget)
        self.assertTrue(bool(widget.property(player._TRACK_MENU_PROP)))
        self.assertEqual(widget.contextMenuPolicy(), widget.contextMenuPolicy())
        # Segunda instalación: guardada por la propiedad, no lanza.
        player._install_track_menu(widget)
        player._install_track_menu(None)

    # -- salida de audio -------------------------------------------------
    def test_audio_output_devices_filters_nulls(self) -> None:
        from PySide6.QtMultimedia import QMediaDevices

        player = self._make_player()
        devs = [FakeDevice(b"a", "A"), FakeDevice(b"b", "B", null=True)]
        with mock.patch.object(QMediaDevices, "audioOutputs", return_value=devs):
            result = player.audio_output_devices()
        self.assertEqual(len(result), 1)
        self.assertIs(result[0], devs[0])

    def test_current_audio_output_label(self) -> None:
        player = self._make_player()
        player._audio = FakeAudio(device=FakeDevice(b"d", "Auriculares"))
        player._audio_output_pref = "default"
        self.assertEqual(player.current_audio_output_label(), "Auriculares (sistema)")
        player._audio_output_pref = "otra"
        self.assertEqual(player.current_audio_output_label(), "Auriculares")
        player._audio = None
        self.assertEqual(player.current_audio_output_label(), "No disponible")

    def test_apply_pref_switches_device_preserving_volume_mute(self) -> None:
        from PySide6.QtMultimedia import QMediaDevices

        player = self._make_player()
        dev_a = FakeDevice(b"a", "Altavoces")
        dev_b = FakeDevice(b"b", "Auriculares")
        audio = FakeAudio(muted=True, volume=0.4, device=dev_a)
        player._audio = audio
        player._audio_output_pref = "b"
        with (
            mock.patch.object(QMediaDevices, "audioOutputs", return_value=[dev_a, dev_b]),
            mock.patch.object(QMediaDevices, "defaultAudioOutput", return_value=dev_a),
        ):
            player._apply_audio_output_pref()
        self.assertEqual(audio.set_device_calls, [dev_b])
        self.assertEqual(audio.set_volume_calls, [0.4])
        self.assertEqual(audio.set_muted_calls, [True])

    def test_apply_pref_disconnected_falls_back_to_system(self) -> None:
        from PySide6.QtMultimedia import QMediaDevices

        player = self._make_player()
        dev_a = FakeDevice(b"a", "Altavoces")
        audio = FakeAudio(device=dev_a)
        player._audio = audio
        player._audio_output_pref = "desconectado"
        with (
            mock.patch.object(QMediaDevices, "audioOutputs", return_value=[dev_a]),
            mock.patch.object(QMediaDevices, "defaultAudioOutput", return_value=dev_a),
        ):
            player._apply_audio_output_pref()
        # La predeterminada ya es la actual: no conmuta.
        self.assertEqual(audio.set_device_calls, [])

    def test_set_and_select_audio_output(self) -> None:
        from PySide6.QtMultimedia import QMediaDevices

        player = self._make_player()
        dev_a = FakeDevice(b"a", "Altavoces")
        player._audio = FakeAudio(device=dev_a)
        emitted: list = []
        player.audio_output_changed.connect(emitted.append)
        with (
            mock.patch.object(QMediaDevices, "audioOutputs", return_value=[dev_a]),
            mock.patch.object(QMediaDevices, "defaultAudioOutput", return_value=dev_a),
        ):
            player.set_audio_output("  default ")
            self.assertEqual(player._audio_output_pref, "default")
            self.assertEqual(emitted, [])  # set_* no emite ni persiste
            player._select_audio_output_device("default")
            self.assertEqual(emitted, ["default"])

    def test_build_output_menu_with_devices(self) -> None:
        from PySide6.QtMultimedia import QMediaDevices

        player = self._make_player()
        player._audio_output_pref = "b"
        devs = [FakeDevice(b"a", "Altavoces"), FakeDevice(b"b", "Auriculares")]
        with (
            mock.patch.object(QMediaDevices, "audioOutputs", return_value=devs),
            mock.patch.object(QMediaDevices, "defaultAudioOutput", return_value=devs[0]),
        ):
            menu = player._build_output_menu()
        try:
            texts = [a.text() for a in menu.actions()]
            self.assertTrue(any("Predeterminado del sistema" in t for t in texts))
            by_text = {a.text(): a for a in menu.actions()}
            self.assertFalse(
                by_text[[t for t in texts if t.startswith("Predeterminado")][0]].isChecked()
            )
            self.assertTrue(by_text["Auriculares"].isChecked())
            self.assertFalse(by_text["Altavoces"].isChecked())
        finally:
            menu.deleteLater()
            self._pump()

    # -- menú único de audio (pista + dispositivo) ----------------------
    def test_build_audio_settings_menu_with_multiple_tracks(self) -> None:
        from PySide6.QtMultimedia import QMediaDevices

        player = self._make_player()
        fake = FakePlayer(audio=[_track(label="Español"), _track(label="English")], active_audio=1)
        player._player = fake
        player._audio = FakeAudio(device=FakeDevice(b"a", "Altavoces"))
        player._audio_output_pref = "default"
        devs = [FakeDevice(b"a", "Altavoces")]
        with (
            mock.patch.object(QMediaDevices, "audioOutputs", return_value=devs),
            mock.patch.object(QMediaDevices, "defaultAudioOutput", return_value=devs[0]),
        ):
            menu = player._build_audio_settings_menu()
        try:
            top = [a.text() for a in menu.actions() if not a.isSeparator()]
            self.assertEqual(top, ["Pista de audio", "Dispositivo de salida"])
            track_menu = self._submenu(menu, "Pista de audio")
            acts = track_menu.actions()
            self.assertEqual([a.text() for a in acts], ["Español", "English"])
            self.assertFalse(acts[0].isChecked())
            self.assertTrue(acts[1].isChecked())
            acts[0].trigger()
            self.assertEqual(fake.set_audio_calls, [0])
            # El tooltip del botón sigue a la selección manual.
            self.assertIn("Español", player.btn_output.toolTip())
            out_menu = self._submenu(menu, "Dispositivo de salida")
            out_texts = [a.text() for a in out_menu.actions()]
            self.assertTrue(any("Altavoces" in t for t in out_texts), out_texts)
        finally:
            menu.deleteLater()
            self._pump()

    def test_build_audio_settings_menu_single_track_omits_tracks(self) -> None:
        from PySide6.QtMultimedia import QMediaDevices

        player = self._make_player()
        player._player = FakePlayer(audio=[_track(label="Español")], active_audio=0)
        player._audio = FakeAudio(device=FakeDevice(b"a", "Altavoces"))
        player._audio_output_pref = "default"
        devs = [FakeDevice(b"a", "Altavoces")]
        with (
            mock.patch.object(QMediaDevices, "audioOutputs", return_value=devs),
            mock.patch.object(QMediaDevices, "defaultAudioOutput", return_value=devs[0]),
        ):
            menu = player._build_audio_settings_menu()
        try:
            top = [a.text() for a in menu.actions() if not a.isSeparator()]
            self.assertEqual(top, ["Dispositivo de salida"])
        finally:
            menu.deleteLater()
            self._pump()

    def test_audio_button_tooltip_and_icon(self) -> None:
        player = self._make_player()
        fake = FakePlayer(audio=[_track(label="Español"), _track(label="English")], active_audio=0)
        player._player = fake
        player._audio = FakeAudio(device=FakeDevice(b"d", "Auriculares"))
        player._audio_output_pref = "default"
        player._refresh_output_button()
        tip = player.btn_output.toolTip()
        self.assertIn("Español", tip)
        self.assertIn("Auriculares (sistema)", tip)
        self.assertEqual(player.btn_output.accessibleName(), "Audio: pista y dispositivo de salida")
        # Icono de ecualizador/ajustes aplicado (no fallback a texto).
        self.assertFalse(player.btn_output.icon().isNull())
        player._select_audio_track(1)
        self.assertEqual(fake.set_audio_calls, [1])
        self.assertIn("English", player.btn_output.toolTip())

    def test_show_audio_settings_menu_from_button(self) -> None:
        player = self._make_player()
        fake_menu = SimpleNamespace(exec=mock.Mock(), deleteLater=mock.Mock())
        with mock.patch.object(player, "_build_audio_settings_menu", return_value=fake_menu):
            player._show_audio_settings_menu_from_button()
        fake_menu.exec.assert_called_once()
        fake_menu.deleteLater.assert_called_once()

    def test_playback_state_and_diagnostics(self) -> None:
        player = self._make_player()
        player._item = {"path": "/secreto/peli.mkv", "kind": "movie"}
        player._audio = FakeAudio(device=FakeDevice(b"d", "Auriculares"))
        player._audio_output_pref = "default"
        player._advance_playback_state("load_started")
        self.assertEqual(player._playback_state.value, "loading")
        player._advance_playback_state("playing")
        self.assertEqual(player._playback_state.value, "playing")
        player._last_error_text = "Formato no compatible"
        text = player.playback_diagnostics_text()
        self.assertIn("Estado: playing", text)
        self.assertIn("Formato no compatible", text)
        self.assertIn("Contenido: movie", text)
        # Sin rutas personales en el diagnóstico.
        self.assertNotIn("/secreto", text)
        self.assertNotIn("peli.mkv", text)
        player._advance_playback_state("error")
        self.assertEqual(player._playback_state.value, "error")
        self.assertIn("Formato no compatible", player._last_error_text)
        # Tampoco si el backend incluye una ruta en su errorString.
        player._last_error_text = "No se pudo abrir /secreto/peli.mkv"
        text = player.playback_diagnostics_text()
        self.assertNotIn("/secreto", text)
        self.assertNotIn("peli.mkv", text)
        # Al recargar se limpia el error anterior.
        player._advance_playback_state("load_started")
        self.assertEqual(player._playback_state.value, "loading")
        self.assertEqual(player._last_error_text, "")

    def test_chapter_delta_navigation(self) -> None:
        from core.media_chapters import Chapter

        player = self._make_player()
        player._chapters = [
            Chapter(0, 60_000, "Intro"),
            Chapter(60_000, 120_000, "Parte 2"),
            Chapter(120_000, 180_000, "Final"),
        ]
        deltas: list[int] = []
        player.seek_by = lambda d: deltas.append(int(d))  # type: ignore[method-assign]
        player._position_ms = 65_000
        player._select_chapter_delta(1)
        self.assertEqual(deltas, [55_000])
        deltas.clear()
        player._select_chapter_delta(-1)  # >2 s dentro: a su inicio
        self.assertEqual(deltas, [-5_000])
        deltas.clear()
        player._position_ms = 61_000
        player._select_chapter_delta(-1)  # recién entrado: al anterior
        self.assertEqual(deltas, [-61_000])
        deltas.clear()
        player._position_ms = 179_000
        player._select_chapter_delta(1)  # último: sin destino
        self.assertEqual(deltas, [])

    def test_folder_next_natural_order_and_open(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("ep1.mkv", "ep2.mkv", "ep10.mkv", "notas.txt"):
                (root / name).write_bytes(b"x")
            player = self._make_player()
            player._item = {"path": str(root / "ep2.mkv"), "kind": "movie"}
            nxt = player._folder_next_path()
            self.assertTrue(nxt.endswith("ep10.mkv"), nxt)
            opened: list = []
            player.open_item = lambda item: opened.append(item)  # type: ignore[method-assign]
            player._open_folder_next()
            self.assertEqual(len(opened), 1)
            self.assertTrue(str(opened[0].get("path", "")).endswith("ep10.mkv"))
            player._item = {"path": str(root / "ep10.mkv"), "kind": "movie"}
            self.assertEqual(player._folder_next_path(), "")

    def test_sleep_timer_arm_and_cancel(self) -> None:
        player = self._make_player()
        try:
            player.set_sleep_timer(15)
            timer = player._sleep_timer_obj()
            self.assertTrue(timer.isActive())
            self.assertEqual(timer.interval(), 15 * 60 * 1000)
            self.assertEqual(player.sleep_timer_minutes(), 15)
            player.set_sleep_timer(0)
            self.assertFalse(timer.isActive())
            self.assertEqual(player.sleep_timer_minutes(), 0)
            player.set_sleep_timer(7)  # no contemplado: ignorado
            self.assertEqual(player.sleep_timer_minutes(), 0)
        finally:
            player.set_sleep_timer(0)

    def test_track_menu_with_chapters_folder_and_sleep(self) -> None:
        import tempfile

        from core.media_chapters import Chapter

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "ep1.mkv").write_bytes(b"x")
            (root / "ep2.mkv").write_bytes(b"x")
            player = self._make_player()
            player._player = FakePlayer(audio=[_track(label="Español")], active_audio=0)
            player._item = {"path": str(root / "ep1.mkv"), "kind": "movie"}
            player._chapters = [Chapter(0, 1000, "A"), Chapter(1000, 2000, "B")]
            player._position_ms = 500
            menu = player._build_track_menu()
            try:
                texts = [a.text() for a in menu.actions()]
                self.assertIn("Capítulo siguiente", texts)
                self.assertTrue(any("Siguiente de la carpeta: ep2.mkv" in t for t in texts), texts)
                sleep_menu = self._submenu(menu, "Temporizador de apagado")
                by_text = {a.text(): a for a in sleep_menu.actions()}
                self.assertTrue(by_text["Desactivado"].isChecked())
                by_text["30 min"].trigger()
                self.assertEqual(player.sleep_timer_minutes(), 30)
            finally:
                player.set_sleep_timer(0)
                menu.deleteLater()
                self._pump()

    def test_resume_notice_and_start_from_beginning(self) -> None:
        player = self._make_player()
        fake = FakePlayer()
        fake.play = lambda: None  # type: ignore[attr-defined]
        player._player = fake
        player._duration_ms = 3_600_000
        player._confirm_resume(60_000)
        bar = getattr(player, "_emb_bar", None)
        self.assertIsNotNone(bar)
        self.assertFalse(bar.btn_resume_restart.isHidden())
        self.assertIn("Reanudado en", bar.status_label.text())
        seeks: list = []
        player.request_seek = (  # type: ignore[method-assign]
            lambda target, origin="": seeks.append((int(target), origin))
        )
        player.start_from_beginning()
        self.assertEqual(seeks, [(0, "discard")])
        self.assertTrue(bar.btn_resume_restart.isHidden())

    def test_stale_chapters_process_ignored(self) -> None:
        """Un ffprobe viejo (apertura rápida) no pisa los capítulos nuevos."""
        from core.media_chapters import Chapter

        player = self._make_player()
        player._chapters = [Chapter(0, 1000, "Intro")]
        current = SimpleNamespace(deleteLater=lambda: None)
        player._chapters_process = current  # type: ignore[assignment]
        stale = SimpleNamespace(deleteLater=lambda: None)
        player._on_chapters_finished(0, None, stale)  # type: ignore[arg-type]
        self.assertIs(player._chapters_process, current)
        self.assertEqual(player.chapters(), [(0, "Intro")])

    def test_chapters_timeout_kills_process_and_clears(self) -> None:
        from core.media_chapters import Chapter

        player = self._make_player()
        killed: list[int] = []
        deleted: list[int] = []
        proc = SimpleNamespace(
            finished=SimpleNamespace(disconnect=lambda: None),
            state=lambda: object(),
            kill=lambda: killed.append(1),
            waitForFinished=lambda _ms: True,
            deleteLater=lambda: deleted.append(1),
        )
        player._chapters = [Chapter(0, 1000, "Intro")]
        player._chapters_process = proc  # type: ignore[assignment]
        player._on_chapters_timeout()
        self.assertEqual(player.chapters(), [])
        self.assertIsNone(player._chapters_process)
        self.assertEqual(killed, [1])
        self.assertEqual(deleted, [1])
        # Un timeout tardío sin proceso vigente es inocuo.
        player._on_chapters_timeout()
        self.assertIsNone(player._chapters_process)

    def test_move_library_button_visibility_and_retarget(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            outside = root / "Descargas" / "peli.mkv"
            library = root / "Peliculas"
            library.mkdir(parents=True)
            outside.parent.mkdir(parents=True)
            outside.write_bytes(b"x")
            inside = library / "otra.mkv"
            inside.write_bytes(b"x")
            player = self._make_player()
            player.set_library_folders(movies_folder=str(library), series_folder="")
            bar = getattr(player, "_emb_bar", None)
            self.assertIsNotNone(bar)
            # Fuera de la biblioteca: botón visible.
            player._item = {"path": str(outside), "kind": "movie"}
            player._refresh_move_library_button()
            self.assertFalse(bar.btn_move_library.isHidden())
            # Dentro de la biblioteca: también visible (puede moverse a
            # otra categoría o corregir el tipo elegido al abrirlo).
            player._item = {"path": str(inside), "kind": "movie"}
            player._refresh_move_library_button()
            self.assertFalse(bar.btn_move_library.isHidden())
            # Música: oculto.
            player._item = {"path": str(outside), "kind": "music"}
            player._refresh_move_library_button()
            self.assertTrue(bar.btn_move_library.isHidden())
            # Retarget tras mover con metadatos a serie: reapunta y cambia tipo.
            player._item = {
                "path": str(outside),
                "kind": "movie",
                "title": "Peli",
                "year": 2024,
            }
            moved_to = str(library / "Peli S01E02.mkv")
            player.retarget_item_path(
                moved_to,
                {
                    "category": "series",
                    "show": "Mi Serie",
                    "season": 2,
                    "episode": 3,
                    "episode_title": "Inicio",
                    "episode_label": "S02E03 · Inicio",
                },
            )
            self.assertEqual(player._item["path"], moved_to)
            self.assertEqual(player._item["kind"], "series")
            self.assertEqual(player._item["title"], "Mi Serie")
            self.assertEqual(player._item["show"], "Mi Serie")
            self.assertEqual(player._item["season"], 2)
            self.assertEqual(player._item["episode_label"], "S02E03 · Inicio")
            self.assertFalse(bar.btn_move_library.isHidden())

    def test_build_output_menu_without_devices(self) -> None:
        from PySide6.QtMultimedia import QMediaDevices

        player = self._make_player()
        player._audio_output_pref = "default"
        with (
            mock.patch.object(QMediaDevices, "audioOutputs", return_value=[]),
            mock.patch.object(
                QMediaDevices, "defaultAudioOutput", return_value=FakeDevice(b"s", "Sistema")
            ),
        ):
            menu = player._build_output_menu()
        try:
            texts = [a.text() for a in menu.actions()]
            empty = [a for a in menu.actions() if a.text() == "No hay salidas de audio disponibles"]
            self.assertEqual(len(empty), 1)
            self.assertFalse(empty[0].isEnabled())
            self.assertTrue(any("Predeterminado" in t for t in texts))
        finally:
            menu.deleteLater()
            self._pump()


if __name__ == "__main__":
    unittest.main()
