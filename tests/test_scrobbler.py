"""Scrobbling ListenBrainz: token en bóveda, cola persistente y hooks.

Sin red: el sender HTTP se sustituye por uno falso que registra los
payloads; la validación de token usa un opener falso.
"""

from __future__ import annotations

import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.scrobbler import (  # noqa: E402
    ListenBrainzKeyStore,
    Scrobbler,
    should_scrobble,
    validate_listenbrainz_token,
)
from core.vault_manager import VaultManager  # noqa: E402

FAKE_PASSWORD = "ficticia-maestra-12345-harness"
FAKE_TOKEN = "c0ffee00-1234-5678-9abc-def012345678"


def _make_vault(tmp: Path) -> VaultManager:
    manager = VaultManager(tmp / "vault.enc")
    manager.create(FAKE_PASSWORD)
    return manager


class _FakeSender:
    """Registra envíos; ``fail_times`` primeros fallan."""

    def __init__(self, fail_times: int = 0) -> None:
        self.calls: list[tuple[str, dict]] = []
        self._fail = fail_times

    def __call__(self, token: str, payload: dict) -> bool:
        self.calls.append((token, payload))
        if self._fail > 0:
            self._fail -= 1
            return False
        return True


def _wait_for(predicate, timeout: float = 8.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return predicate()


class KeyStoreTests(unittest.TestCase):
    def test_token_roundtrip_in_vault(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            vault = _make_vault(Path(tmp))
            store = ListenBrainzKeyStore(vault)
            self.assertTrue(store.is_available)
            self.assertFalse(store.has_token())
            self.assertIsNone(store.get_token())
            store.set_token(FAKE_TOKEN)
            self.assertTrue(store.has_token())
            self.assertEqual(store.get_token(), FAKE_TOKEN)
            self.assertTrue(store.delete_token())
            self.assertFalse(store.has_token())

    def test_set_token_validates_format(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = ListenBrainzKeyStore(_make_vault(Path(tmp)))
            with self.assertRaises(ValueError):
                store.set_token("  ")
            with self.assertRaises(ValueError):
                store.set_token("con espacios malos")
            with self.assertRaises(ValueError):
                store.set_token("x" * 600)

    def test_locked_vault_yields_no_token(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            vault = _make_vault(Path(tmp))
            store = ListenBrainzKeyStore(vault)
            store.set_token(FAKE_TOKEN)
            vault.lock()
            self.assertFalse(store.is_available)
            self.assertIsNone(store.get_token())
            self.assertFalse(store.has_token())


class ScrobblerWorkerTests(unittest.TestCase):
    def _scrobbler(self, tmp: Path, sender, token: str | None = FAKE_TOKEN):
        vault = _make_vault(tmp)
        store = ListenBrainzKeyStore(vault)
        if token:
            store.set_token(token)
        scr = Scrobbler(store, queue_path=tmp / "queue.json", sender=sender)
        self.addCleanup(scr.shutdown)
        return scr

    def test_scrobble_persists_and_sends(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sender = _FakeSender()
            scr = self._scrobbler(Path(tmp), sender)
            scr.submit_scrobble(
                {"title": "Tema", "artist": "Artista", "album": "Disco"},
                1700000000.0)
            self.assertTrue(_wait_for(lambda: len(sender.calls) >= 1))
            token, payload = sender.calls[0]
            self.assertEqual(token, FAKE_TOKEN)
            self.assertEqual(payload["listen_type"], "single")
            listen = payload["payload"][0]
            self.assertEqual(listen["listened_at"], 1700000000)
            meta = listen["track_metadata"]
            self.assertEqual(meta["artist_name"], "Artista")
            self.assertEqual(meta["track_name"], "Tema")
            self.assertEqual(meta["release_name"], "Disco")
            self.assertTrue(_wait_for(lambda: scr.pending_count() == 0))

    def test_now_playing_has_no_listened_at(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sender = _FakeSender()
            scr = self._scrobbler(Path(tmp), sender)
            scr.submit_now_playing({"title": "Tema", "artist": "Artista"})
            self.assertTrue(_wait_for(lambda: len(sender.calls) >= 1))
            payload = sender.calls[0][1]
            self.assertEqual(payload["listen_type"], "playing_now")
            self.assertNotIn("listened_at", payload["payload"][0])

    def test_retry_then_success_keeps_entry_until_sent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sender = _FakeSender(fail_times=2)
            scr = self._scrobbler(Path(tmp), sender)
            scr.submit_scrobble(
                {"title": "Tema", "artist": "Artista"}, 1700000000.0)
            self.assertTrue(_wait_for(lambda: len(sender.calls) >= 3))
            self.assertTrue(_wait_for(lambda: scr.pending_count() == 0))

    def test_queue_survives_restart(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vault = _make_vault(root)
            store = ListenBrainzKeyStore(vault)
            store.set_token(FAKE_TOKEN)
            queue_path = root / "queue.json"
            scr1 = Scrobbler(store, queue_path=queue_path, sender=_FakeSender())
            scr1.submit_scrobble(
                {"title": "Tema", "artist": "Artista"}, 1700000000.0)
            scr1.shutdown()
            scr2 = Scrobbler(store, queue_path=queue_path, sender=_FakeSender())
            self.addCleanup(scr2.shutdown)
            self.assertEqual(scr2.pending_count(), 1)

    def test_no_token_keeps_queue_without_sending(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sender = _FakeSender()
            scr = self._scrobbler(Path(tmp), sender, token=None)
            scr.submit_scrobble(
                {"title": "Tema", "artist": "Artista"}, 1700000000.0)
            time.sleep(0.4)
            self.assertEqual(sender.calls, [])
            self.assertEqual(scr.pending_count(), 1)


class _FakeResponse:
    def __init__(self, body: bytes) -> None:
        self._body = body

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> "_FakeResponse":
        return self

    def __exit__(self, *args: object) -> bool:
        return False


class ValidateTokenTests(unittest.TestCase):
    def test_validate_ok_and_invalid(self) -> None:
        def ok_opener(url):
            return _FakeResponse(
                json.dumps({"valid": True, "user_name": "yo"}).encode())

        self.assertEqual(
            validate_listenbrainz_token(FAKE_TOKEN, opener=ok_opener),
            (True, "yo"))

        def bad_opener(url):
            return _FakeResponse(json.dumps({"valid": False}).encode())

        ok, _detail = validate_listenbrainz_token(FAKE_TOKEN, opener=bad_opener)
        self.assertFalse(ok)
        self.assertEqual(validate_listenbrainz_token(""), (False, "Token vacío."))

    def test_should_scrobble_rule(self) -> None:
        self.assertTrue(should_scrobble(100000, 200000))    # 50 %
        self.assertTrue(should_scrobble(240000, 900000))    # 240 s cap
        self.assertFalse(should_scrobble(99999, 200000))
        self.assertFalse(should_scrobble(20000, 25000))     # pista < 30 s


class HookTests(unittest.TestCase):
    """Hooks del puente: begin/umbral/EOF sin red (scrobbler falso)."""

    @classmethod
    def setUpClass(cls) -> None:
        import os

        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def _make_tab(self, tmp: str):
        from core.media_manager import MediaManager
        from ui.ocio_tab import OcioTab

        root = Path(tmp)
        media = {
            "movies_folder": str(root / "pelis"),
            "series_folder": str(root / "series"),
            "download_folders": [str(root / "dl")],
            "scan_on_startup": False,
            "music_folder": tmp,
        }
        tab = OcioTab(config={"media": media})
        tab._media_manager = MediaManager(str(root / "history.json"))
        self.addCleanup(lambda: (tab.cleanup(), tab.deleteLater(),
                                 self._app.processEvents()))
        return tab

    @staticmethod
    def _fake_scrobbler():
        calls = {"now": [], "scrobbles": []}
        fake = SimpleNamespace(
            submit_now_playing=lambda item: calls["now"].append(item),
            submit_scrobble=lambda item, ts: calls["scrobbles"].append((item, ts)),
            shutdown=lambda: None,
        )
        return fake, calls

    def test_begin_and_threshold_submit_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            fake, calls = self._fake_scrobbler()
            tab._scrobbler = fake
            item = {"path": "/m/tema.mp3", "kind": "music",
                    "title": "Tema", "artist": "Artista",
                    "duration_ms": 200000}
            tab._scrobble_begin(item)
            self.assertEqual(len(calls["now"]), 1)
            # Antes del umbral: nada.
            tab._scrobble_check_state(
                {"kind": "music", "position_ms": 50000, "duration_ms": 200000})
            self.assertEqual(calls["scrobbles"], [])
            # Cruce del 50 %: un envío.
            tab._scrobble_check_state(
                {"kind": "music", "position_ms": 110000, "duration_ms": 200000})
            self.assertEqual(len(calls["scrobbles"]), 1)
            # Seguir avanzando no duplica.
            tab._scrobble_check_state(
                {"kind": "music", "position_ms": 180000, "duration_ms": 200000})
            self.assertEqual(len(calls["scrobbles"]), 1)

    def test_repeat_restart_and_eof_finish(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            fake, calls = self._fake_scrobbler()
            tab._scrobbler = fake
            item = {"path": "/m/tema.mp3", "kind": "music",
                    "title": "Tema", "artist": "Artista",
                    "duration_ms": 200000}
            tab._scrobble_begin(item)
            tab._scrobble_check_state(
                {"kind": "music", "position_ms": 150000, "duration_ms": 200000})
            self.assertEqual(len(calls["scrobbles"]), 1)
            # Repeat-one: la posición vuelve a ~0 -> la escucha cuenta de nuevo.
            tab._scrobble_check_state(
                {"kind": "music", "position_ms": 0, "duration_ms": 200000})
            tab._scrobble_check_state(
                {"kind": "music", "position_ms": 120000, "duration_ms": 200000})
            self.assertEqual(len(calls["scrobbles"]), 2)
            # EOF sin umbral previo (salto al final): cuenta al terminar.
            tab._scrobble_begin(item)
            tab._scrobble_maybe_finish(item)
            self.assertEqual(len(calls["scrobbles"]), 3)
            # Pista corta (<30 s): nunca cuenta.
            short = dict(item, path="/m/corto.mp3", duration_ms=20000)
            tab._scrobble_begin(short)
            tab._scrobble_maybe_finish(short)
            self.assertEqual(len(calls["scrobbles"]), 3)


if __name__ == "__main__":
    unittest.main()
