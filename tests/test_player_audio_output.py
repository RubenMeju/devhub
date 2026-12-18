"""Salida de audio del reproductor (auriculares / monitor / sistema).

- Helpers puros sin Qt: sanitize + id/label de dispositivos.
- PlayerWidget: botón dedicado, menú con predeterminada + dispositivos,
  conmutación en caliente sin recrear nada y fallback al sistema si el
  dispositivo desaparece.
- OcioTab: aplica la preferencia al abrir y la persiste al elegir.
"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from PySide6.QtWidgets import QApplication  # noqa: E402

from core.config import sanitize_audio_output, sanitize_player_volume  # noqa: E402
from ui import player_widget as pw  # noqa: E402
from ui.player_widget import (  # noqa: E402
    AUDIO_OUTPUT_DEFAULT,
    PlayerWidget,
    audio_device_id_str,
    audio_device_label,
)


def _app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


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


class SanitizeTests(unittest.TestCase):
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
        self.assertEqual(sanitize_player_volume(150), 100)
        self.assertEqual(sanitize_player_volume(-5), 0)


class DeviceHelpersTests(unittest.TestCase):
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


class OutputMenuTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()

    def _close(self, widget) -> None:
        try:
            widget.hide()
        except Exception:
            pass
        try:
            widget.deleteLater()
        except Exception:
            pass
        _app().processEvents()

    def test_button_exists_with_tooltip(self) -> None:
        if not pw.has_multimedia():
            self.skipTest("Qt Multimedia unavailable")
        widget = PlayerWidget()
        try:
            self.assertIsNotNone(getattr(widget, "btn_output", None))
            self.assertTrue(widget.btn_output.isEnabled())
            self.assertIn("Salida de audio", widget.btn_output.toolTip())
        finally:
            self._close(widget)

    def test_menu_lists_system_default_first(self) -> None:
        if not pw.has_multimedia():
            self.skipTest("Qt Multimedia unavailable")
        widget = PlayerWidget()
        try:
            menu = widget._build_output_menu()
            try:
                texts = [a.text() for a in menu.actions() if a.text()]
                self.assertTrue(
                    texts and texts[0].startswith("Predeterminado del sistema"),
                    f"primera acción debe ser el sistema: {texts}",
                )
                checked = [a for a in menu.actions() if a.isCheckable() and a.isChecked()]
                self.assertEqual(len(checked), 1)
                self.assertTrue(checked[0].text().startswith("Predeterminado"))
            finally:
                menu.deleteLater()
        finally:
            self._close(widget)

    def test_select_device_emits_and_bogus_falls_back(self) -> None:
        if not pw.has_multimedia():
            self.skipTest("Qt Multimedia unavailable")
        widget = PlayerWidget()
        emitted: list[str] = []
        widget.audio_output_changed.connect(emitted.append)
        try:
            widget._select_audio_output_device("id-inexistente-xyz")
            self.assertEqual(widget._audio_output_pref, "id-inexistente-xyz")
            self.assertEqual(emitted, ["id-inexistente-xyz"])
            # Sin ese dispositivo, lo efectivo es la predeterminada.
            from PySide6.QtMultimedia import QMediaDevices

            system_id = audio_device_id_str(QMediaDevices.defaultAudioOutput())
            self.assertTrue(system_id)
            self.assertEqual(
                audio_device_id_str(widget._audio.device()), system_id
            )
            widget._select_audio_output_device("default")
            self.assertEqual(widget._audio_output_pref, "default")
            self.assertIn("(sistema)", widget.current_audio_output_label())
        finally:
            self._close(widget)

    def test_outputs_changed_never_raises(self) -> None:
        if not pw.has_multimedia():
            self.skipTest("Qt Multimedia unavailable")
        widget = PlayerWidget()
        try:
            widget._on_audio_outputs_changed()
            widget._refresh_output_button()
        finally:
            self._close(widget)

    def test_real_device_roundtrip_when_available(self) -> None:
        if not pw.has_multimedia():
            self.skipTest("Qt Multimedia unavailable")
        widget = PlayerWidget()
        try:
            devices = widget.audio_output_devices()
            if not devices:
                self.skipTest("no audio outputs in this environment")
            dev_id = audio_device_id_str(devices[0])
            self.assertTrue(dev_id)
            widget._select_audio_output_device(dev_id)
            self.assertEqual(widget._audio_output_pref, dev_id)
            # El dispositivo elegido es el efectivo (sin "(sistema)").
            self.assertNotIn("(sistema)", widget.current_audio_output_label())
        finally:
            self._close(widget)


class VolumePersistenceTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()

    def _close(self, widget) -> None:
        try:
            widget.hide()
        except Exception:
            pass
        try:
            widget.deleteLater()
        except Exception:
            pass
        _app().processEvents()

    def test_set_volume_percent_does_not_emit(self) -> None:
        """Sincronizar el volumen guardado no debe re-guardarlo."""
        if not pw.has_multimedia():
            self.skipTest("Qt Multimedia unavailable")
        widget = PlayerWidget()
        emitted: list[int] = []
        widget.volume_changed.connect(emitted.append)
        try:
            widget.set_volume_percent(25)
            self.assertEqual(emitted, [])
            self.assertEqual(widget._volume_percent, 25)
            self.assertEqual(widget.volume_slider.value(), 25)
            self.assertAlmostEqual(widget._audio.volume(), 0.25)
        finally:
            self._close(widget)

    def test_user_volume_change_emits(self) -> None:
        if not pw.has_multimedia():
            self.skipTest("Qt Multimedia unavailable")
        widget = PlayerWidget()
        emitted: list[int] = []
        widget.volume_changed.connect(emitted.append)
        try:
            widget._on_volume_changed(40)
            self.assertEqual(emitted, [40])
            self.assertEqual(widget._volume_percent, 40)
            self.assertAlmostEqual(widget._audio.volume(), 0.40)
        finally:
            self._close(widget)


class OcioAudioWiringTests(unittest.TestCase):
    def test_open_applies_configured_output(self) -> None:
        from ui import ocio_tab as ocio_mod

        _app()
        tab = ocio_mod.OcioTab.__new__(ocio_mod.OcioTab)
        tab.config = {"media": {"audio_output": "alsa_usb-x"}}
        player = mock.Mock()
        tab._player_widget = player
        tab._player_item = None
        tab._restart_paths = set()
        tab._history_ui_last_ms = None
        tab.view_stack = mock.Mock()
        tab._resume_position_ms = lambda _item, *_a: None  # type: ignore[method-assign]
        tab._known_duration_ms = lambda _item, *_a: None  # type: ignore[method-assign]
        tab._next_for_player = lambda _item: None  # type: ignore[method-assign]
        player.open_item.return_value = True
        with (
            mock.patch.object(ocio_mod, "has_multimedia", return_value=True),
            mock.patch.object(
                ocio_mod.OcioTab, "_history_record_for", return_value=None
            ),
        ):
            tab._open_in_player(
                {"path": "/tmp/x.mp4", "title": "X", "kind": "movie"}
            )
        player.set_audio_output.assert_called_once_with("alsa_usb-x")

    def test_choice_is_persisted(self) -> None:
        from ui import ocio_tab as ocio_mod

        tab = ocio_mod.OcioTab.__new__(ocio_mod.OcioTab)
        notified: list[dict] = []
        tab._on_config_fresh = notified.append  # type: ignore[method-assign]
        fresh = {"media": {"audio_output": "alsa_usb-x"}}
        with mock.patch(
            "ui.ocio_tab.update_media_preferences",
            return_value=(fresh, mock.Mock()),
        ) as upd:
            tab._on_player_audio_output("alsa_usb-x")
        upd.assert_called_once_with(audio_output="alsa_usb-x")
        self.assertEqual(notified, [fresh])

    def test_open_applies_configured_volume(self) -> None:
        from ui import ocio_tab as ocio_mod

        _app()
        tab = ocio_mod.OcioTab.__new__(ocio_mod.OcioTab)
        tab.config = {"media": {"volume": 33, "audio_output": "default"}}
        player = mock.Mock()
        tab._player_widget = player
        tab._player_item = None
        tab._restart_paths = set()
        tab._history_ui_last_ms = None
        tab.view_stack = mock.Mock()
        tab._resume_position_ms = lambda _item, *_a: None  # type: ignore[method-assign]
        tab._known_duration_ms = lambda _item, *_a: None  # type: ignore[method-assign]
        tab._next_for_player = lambda _item: None  # type: ignore[method-assign]
        player.open_item.return_value = True
        with (
            mock.patch.object(ocio_mod, "has_multimedia", return_value=True),
            mock.patch.object(
                ocio_mod.OcioTab, "_history_record_for", return_value=None
            ),
        ):
            tab._open_in_player(
                {"path": "/tmp/x.mp4", "title": "X", "kind": "movie"}
            )
        player.set_volume_percent.assert_called_once_with(33)

    def test_player_volume_persisted_after_debounce(self) -> None:
        from ui import ocio_tab as ocio_mod

        tab = ocio_mod.OcioTab.__new__(ocio_mod.OcioTab)
        notified: list[dict] = []
        tab._on_config_fresh = notified.append  # type: ignore[method-assign]
        tab._player_volume_pending = None
        timer = mock.Mock()
        tab._player_volume_timer = timer  # type: ignore[method-assign]
        fresh = {"media": {"volume": 55}}
        with mock.patch(
            "ui.ocio_tab.update_media_preferences",
            return_value=(fresh, mock.Mock()),
        ) as upd:
            tab._on_player_volume(55)
            # Debounce: aún no se ha escrito nada.
            upd.assert_not_called()
            timer.start.assert_called_once()
            tab._save_player_volume_pending()
        upd.assert_called_once_with(volume=55)
        self.assertEqual(notified, [fresh])
        self.assertIsNone(tab._player_volume_pending)


if __name__ == "__main__":
    unittest.main()
