"""Piloto property-based (Fase 3-P1): invariantes, no ejemplos sueltos.

Cubre tres superficies puras donde los ejemplos escritos no llegan:
- los sanitizers de ``core/config`` (nunca lanzan, rangos/tipos siempre),
- el parseo de nombres de ``core/media_manager`` (nunca lanza, año
  plausible, título recortado),
- ``parse_envelope_dict`` de ``core/vault_envelope`` (fail-closed: o
  sobre válido en rango, o ``EnvelopeError``; nunca otra excepción).

Hermético: ``database=None`` (sin replay entre ejecuciones/CI) y
``deadline=None`` (sin flakes por carga del runner xdist).
"""

from __future__ import annotations

import base64
import sys
import unittest
from pathlib import Path

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core import config as cfg  # noqa: E402
from core.media_manager import clean_title, extract_year, parse_filename  # noqa: E402
from core.vault_envelope import (  # noqa: E402
    MAX_ITERATIONS,
    MIN_ITERATIONS,
    SALT_BYTES,
    EnvelopeError,
    parse_envelope_dict,
)

_SETTINGS = settings(
    max_examples=60,
    deadline=None,
    database=None,
    # mutmut/xdist ejecutan el mismo test desde executors distintos;
    # con database=None el replay no aplica, así que es ruido aquí.
    suppress_health_check=[HealthCheck.differing_executors],
)

_any_value = st.recursive(
    st.one_of(
        st.none(),
        st.booleans(),
        st.integers(min_value=-(10**9), max_value=10**9),
        st.floats(allow_nan=True, allow_infinity=True),
        st.text(max_size=40),
        st.binary(max_size=20),
    ),
    lambda children: st.one_of(
        st.lists(children, max_size=4),
        st.dictionaries(st.text(max_size=10), children, max_size=4),
    ),
    max_leaves=12,
)


class SanitizerPropertyTests(unittest.TestCase):
    @given(_any_value)
    @_SETTINGS
    def test_bool_sanitizers_never_raise(self, raw: object) -> None:
        assert isinstance(cfg.sanitize_autoplay_next(raw), bool)
        assert isinstance(cfg.sanitize_headset_low_setting(raw), bool)

    @given(_any_value)
    @_SETTINGS
    def test_audio_output_is_nonempty_str(self, raw: object) -> None:
        out = cfg.sanitize_audio_output(raw)
        assert isinstance(out, str) and out

    @given(_any_value)
    @_SETTINGS
    def test_player_volume_in_range(self, raw: object) -> None:
        out = cfg.sanitize_player_volume(raw)
        assert isinstance(out, int) and not isinstance(out, bool)
        assert 0 <= out <= 200  # 200: ganancia >100 en Linux/PipeWire

    @given(_any_value)
    @_SETTINGS
    def test_download_folders_always_str_list(self, raw: object) -> None:
        out = cfg.sanitize_download_folders(raw)
        assert isinstance(out, list)
        assert all(isinstance(x, str) and x.strip() for x in out)
        assert len(out) == len(set(out))  # sin duplicados

    @given(_any_value)
    @_SETTINGS
    def test_bounded_pair_sanitizers(self, raw: object) -> None:
        enabled, count = cfg.sanitize_vault_backup_settings(raw)
        assert isinstance(enabled, bool)
        assert cfg.BACKUP_MIN_COUNT <= count <= cfg.BACKUP_MAX_COUNT

        enabled, minutes = cfg.sanitize_vault_autolock_settings(raw)
        assert isinstance(enabled, bool)
        assert cfg.AUTOLOCK_MIN_MINUTES <= minutes <= cfg.AUTOLOCK_MAX_MINUTES

        enabled, expire = cfg.sanitize_notifications_settings(raw)
        assert isinstance(enabled, bool)
        assert cfg.NOTIF_MIN_EXPIRE_MS <= expire <= cfg.NOTIF_MAX_EXPIRE_MS

        enabled, hours = cfg.sanitize_update_check_settings(raw)
        assert isinstance(enabled, bool)
        assert (
            cfg.UPDATE_CHECK_MIN_INTERVAL_HOURS
            <= hours
            <= cfg.UPDATE_CHECK_MAX_INTERVAL_HOURS
        )

    @given(_any_value)
    @_SETTINGS
    def test_ui_settings_always_known_theme_density(self, raw: object) -> None:
        theme, density = cfg.sanitize_ui_settings(raw)
        assert theme in cfg.UI_THEMES
        assert density in cfg.UI_DENSITIES

    @given(_any_value)
    @_SETTINGS
    def test_weather_settings_invariants(self, raw: object) -> None:
        out = cfg.sanitize_weather_settings(raw)
        assert len(out) == 9
        enabled, place, lat, lon, minutes, *_flags = out
        assert isinstance(enabled, bool) and isinstance(place, str)
        assert len(place) <= 120
        assert cfg.WEATHER_MIN_MINUTES <= minutes <= cfg.WEATHER_MAX_MINUTES
        if lat is None or lon is None:
            assert lat is None and lon is None
            assert enabled is False
        else:
            assert -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0

    @given(_any_value)
    @_SETTINGS
    def test_network_settings_invariants(self, raw: object) -> None:
        enabled, host, port = cfg.sanitize_network_settings(raw)
        assert isinstance(enabled, bool)
        assert isinstance(host, str) and len(host) <= 253
        assert all(ord(ch) >= 32 and not ch.isspace() for ch in host)
        assert 1 <= port <= 65535


_FILENAME_ALPHABET = st.characters(
    whitelist_categories=("Ll", "Lu", "Nd", "Po"),
    whitelist_characters="._- ()[]:;|/\\+*~\"'",
    blacklist_characters="\x00",
)


class ParseFilenamePropertyTests(unittest.TestCase):
    @given(st.text(alphabet=_FILENAME_ALPHABET, max_size=90))
    @_SETTINGS
    def test_parse_filename_never_raises_and_year_sane(self, raw: str) -> None:
        title, year = parse_filename(raw)
        assert isinstance(title, str)
        assert title == title.strip()
        assert year is None or 1900 <= year <= 2100
        assert extract_year(raw) == year
        cleaned = clean_title(raw)
        assert isinstance(cleaned, str)
        if title:
            assert cleaned == title


class EnvelopePropertyTests(unittest.TestCase):
    @given(_any_value)
    @_SETTINGS
    def test_parse_envelope_only_returns_valid_or_envelope_error(
            self, raw: object) -> None:
        try:
            parsed = parse_envelope_dict(raw)
        except EnvelopeError:
            return
        assert len(parsed.salt) >= SALT_BYTES
        assert MIN_ITERATIONS <= parsed.iterations <= MAX_ITERATIONS
        assert parsed.token_bytes
        assert parsed.token_bytes.decode("ascii")

    @given(
        st.binary(min_size=SALT_BYTES, max_size=64),
        st.integers(min_value=MIN_ITERATIONS, max_value=MAX_ITERATIONS),
        st.text(alphabet=st.characters(min_codepoint=48, max_codepoint=122),
                min_size=1, max_size=40),
    )
    @_SETTINGS
    def test_parse_envelope_accepts_well_formed(self, salt: bytes,
                                                 iterations: int,
                                                 token: str) -> None:
        parsed = parse_envelope_dict({
            "salt": base64.b64encode(salt).decode("ascii"),
            "iterations": iterations,
            "token": token,
        })
        assert parsed.salt == salt
        assert parsed.iterations == iterations
        assert parsed.token_bytes == token.encode("ascii")
        assert parsed.version == 1

    def test_envelope_error_default_kind_is_corrupt(self) -> None:
        # Mutante mutmut_1 (default "XXcorruptXX") sobrevivía: nadie
        # asertaba el kind por defecto, que es API para los lectores.
        assert EnvelopeError("x").kind == "corrupt"
        assert EnvelopeError("x", kind="incompatible").kind == "incompatible"

    def test_parse_envelope_rejects_empty_token(self) -> None:
        # Mutante mutmut_50 (precedencia or/and): con salt e iteraciones
        # válidos, token "" debe rechazarse igual.
        envelope = {
            "salt": base64.b64encode(b"s" * SALT_BYTES).decode("ascii"),
            "iterations": MIN_ITERATIONS,
            "token": "",
        }
        with self.assertRaises(EnvelopeError):
            parse_envelope_dict(envelope)

    def test_parse_envelope_rejects_salt_with_invalid_b64_char(self) -> None:
        # Mutante mutmut_60 (validate=None): un "!" incrustado en un
        # salt por lo demás válido no debe decodificarse ignorándolo.
        good = base64.b64encode(b"s" * SALT_BYTES).decode("ascii")
        poisoned = good[:4] + "!" + good[4:]
        envelope = {
            "salt": poisoned,
            "iterations": MIN_ITERATIONS,
            "token": "abc",
        }
        with self.assertRaises(EnvelopeError):
            parse_envelope_dict(envelope)

    @given(st.integers(min_value=MIN_ITERATIONS, max_value=MAX_ITERATIONS))
    @_SETTINGS
    def test_parse_envelope_rejects_version_2_as_incompatible(
            self, iterations: int) -> None:
        envelope = {
            "version": 2,
            "salt": base64.b64encode(b"s" * SALT_BYTES).decode("ascii"),
            "iterations": iterations,
            "token": "abc",
        }
        try:
            parse_envelope_dict(envelope)
        except EnvelopeError as exc:
            assert exc.kind == "incompatible"
        else:  # pragma: no cover - debe fallar siempre
            raise AssertionError("version 2 aceptada")


if __name__ == "__main__":
    unittest.main()
