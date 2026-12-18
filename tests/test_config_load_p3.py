"""P3: lectura segura de configuración (sintético, tmp, sin reales).

Cubre: inexistente, válido, vacío, truncado, inválido, raíz no-dict,
campos ausentes, tipos incorrectos, permisos/E-S, error lectura,
codificación inválida y versión desconocida. Verifica que un archivo
corrupto nunca se sobrescribe con defaults y que load_config_ex
distingue estados sin tocar el original.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import core.config as C
from core.config_lock import ConfigMalformedError, ConfigReadError


def _write(path: Path, data: bytes) -> None:
    path.write_bytes(data)


class LoadConfigP3Tests(unittest.TestCase):
    def _load_with(self, tmp: str, payload: bytes | None) -> Path:
        cfg = Path(tmp) / "config.json"
        if payload is not None:
            _write(cfg, payload)
        return cfg

    def test_missing_returns_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "no-existe.json"
            with mock.patch.object(C, "CONFIG_FILE", cfg):
                res = C.load_config_ex()
                self.assertEqual(res.status, "MISSING")
                self.assertEqual(res.config["close_to_tray"], True)
                out = C.load_config()
                self.assertEqual(out["close_to_tray"], True)

    def test_valid_json_merges(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._load_with(tmp, json.dumps({"close_to_tray": False}).encode())
            with mock.patch.object(C, "CONFIG_FILE", cfg):
                res = C.load_config_ex()
                self.assertEqual(res.status, "OK")
                self.assertFalse(res.config["close_to_tray"])
                # default no tocado se conserva
                self.assertIn("media", res.config)

    def test_empty_is_malformed_and_preserved(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._load_with(tmp, b"")
            before = cfg.read_bytes()
            with mock.patch.object(C, "CONFIG_FILE", cfg):
                with self.assertRaises(ConfigMalformedError):
                    C.load_config_ex()
                with self.assertRaises(ConfigMalformedError):
                    C.load_config()
            self.assertEqual(cfg.read_bytes(), before)

    def test_whitespace_only_is_malformed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._load_with(tmp, b"   \n  ")
            with mock.patch.object(C, "CONFIG_FILE", cfg):
                with self.assertRaises(ConfigMalformedError):
                    C.load_config()

    def test_truncated_is_malformed_and_preserved(self) -> None:
        raw = b'{"close_to_tray": tru'
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._load_with(tmp, raw)
            with mock.patch.object(C, "CONFIG_FILE", cfg):
                with self.assertRaises(ConfigMalformedError):
                    C.load_config()
            self.assertEqual(cfg.read_bytes(), raw)

    def test_invalid_json_is_malformed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._load_with(tmp, b"{no json}")
            with mock.patch.object(C, "CONFIG_FILE", cfg):
                with self.assertRaises(ConfigMalformedError):
                    C.load_config_ex()

    def test_non_dict_root_is_malformed(self) -> None:
        for payload in (b"[]", b'"x"', b"123", b"null"):
            with tempfile.TemporaryDirectory() as tmp:
                cfg = self._load_with(tmp, payload)
                with mock.patch.object(C, "CONFIG_FILE", cfg):
                    with self.assertRaises(ConfigMalformedError):
                        C.load_config()

    def test_missing_fields_keep_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._load_with(tmp, json.dumps({"close_to_tray": False}).encode())
            with mock.patch.object(C, "CONFIG_FILE", cfg):
                cfg_out = C.load_config()
                self.assertFalse(cfg_out["close_to_tray"])
                self.assertEqual(
                    cfg_out["monitor_interval_ms"],
                    C.DEFAULT_CONFIG["monitor_interval_ms"],
                )

    def test_wrong_types_preserved_without_crash(self) -> None:
        # Compatibilidad: no validamos estrictamente; se conserva el valor.
        payload = json.dumps({"monitor_interval_ms": "abc"}).encode()
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._load_with(tmp, payload)
            with mock.patch.object(C, "CONFIG_FILE", cfg):
                res = C.load_config_ex()
                self.assertEqual(res.status, "OK")
                self.assertEqual(res.config["monitor_interval_ms"], "abc")

    def test_permission_error_raises_read_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "config.json"
            cfg.write_text("{}", encoding="utf-8")
            with (
                mock.patch.object(C, "CONFIG_FILE", cfg),
                mock.patch.object(Path, "read_bytes", side_effect=PermissionError("EACCES ficticio")),
            ):
                with self.assertRaises(ConfigReadError):
                    C.load_config()

    def test_read_error_raises_read_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "config.json"
            cfg.write_text("{}", encoding="utf-8")
            with (
                mock.patch.object(C, "CONFIG_FILE", cfg),
                mock.patch.object(Path, "read_bytes", side_effect=OSError("EIO ficticio")),
            ):
                with self.assertRaises(ConfigReadError):
                    C.load_config_ex()

    def test_invalid_encoding_is_malformed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._load_with(tmp, b"\xff\xfe\x00bad")
            with mock.patch.object(C, "CONFIG_FILE", cfg):
                with self.assertRaises(ConfigMalformedError):
                    C.load_config()

    def test_unknown_version_preserved(self) -> None:
        payload = json.dumps({"version": 999, "close_to_tray": False}).encode()
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._load_with(tmp, payload)
            with mock.patch.object(C, "CONFIG_FILE", cfg):
                res = C.load_config_ex()
                self.assertEqual(res.status, "UNKNOWN_VERSION")
                self.assertFalse(res.config["close_to_tray"])
                self.assertEqual(res.config["version"], 999)

    def test_corrupt_never_overwritten_with_defaults(self) -> None:
        raw = b'{"close_to_tray":'
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._load_with(tmp, raw)
            with mock.patch.object(C, "CONFIG_FILE", cfg):
                with self.assertRaises(ConfigMalformedError):
                    C.load_config()
                # update_config también debe rechazar sin escribir
                from core.config import update_config

                from core.config_lock import ConfigMalformedError as CME

                with self.assertRaises(CME):
                    update_config(lambda c: c.__setitem__("close_to_tray", True))
            self.assertEqual(cfg.read_bytes(), raw)

    def test_explicit_path_param(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "otro.json"
            cfg.write_text(json.dumps({"close_to_tray": False}), encoding="utf-8")
            res = C.load_config_ex(cfg)
            self.assertEqual(res.status, "OK")
            self.assertFalse(res.config["close_to_tray"])


class UiConfigTests(unittest.TestCase):
    """Rescatado de test_fase4_appearance_storage (poda Fase 0): defaults
    y saneado de la sección ``ui`` — lógica pura de config, sin GUI."""

    def test_defaults(self) -> None:
        from core.config import DEFAULT_CONFIG, UI_DEFAULT_DENSITY, UI_DEFAULT_THEME

        self.assertEqual(DEFAULT_CONFIG["ui"]["theme"], UI_DEFAULT_THEME)
        self.assertEqual(DEFAULT_CONFIG["ui"]["density"], UI_DEFAULT_DENSITY)

    def test_sanitize_valid(self) -> None:
        from core.config import sanitize_ui_settings

        self.assertEqual(
            sanitize_ui_settings(
                {"theme": "dark-high-contrast", "density": "compact"}
            ),
            ("dark-high-contrast", "compact"),
        )

    def test_sanitize_invalid_falls_back(self) -> None:
        from core.config import sanitize_ui_settings

        self.assertEqual(sanitize_ui_settings(None), ("dark", "comfortable"))
        self.assertEqual(
            sanitize_ui_settings({"theme": "light", "density": "huge"}),
            ("dark", "comfortable"),
        )
        self.assertEqual(
            sanitize_ui_settings({"theme": "dark"}), ("dark", "comfortable")
        )

    def test_legacy_config_without_ui_loads(self) -> None:
        from core.config import load_config_ex

        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "config.json"
            cfg.write_text(json.dumps({"close_to_tray": True}), encoding="utf-8")
            result = load_config_ex(cfg)
            self.assertEqual(result.status, "OK")
            self.assertEqual(result.config["ui"]["theme"], "dark")


if __name__ == "__main__":
    unittest.main()
