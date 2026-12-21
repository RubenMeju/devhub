"""Parser único del envelope ``vault.enc`` (manager + backups).

Antes, ``VaultManager._read_envelope`` y
``vault_backup._validate_envelope_dict`` duplicaban las reglas con
defaults divergentes (sin ``iterations``: 600.000 en uno, 10.000 en
otro; ``version``/``kdf`` ni se miraban en el manager). Una copia
"válida" para el backup podía ser indescifrable para la bóveda y
diagnosticarse como contraseña incorrecta.

Semántica única (fail-closed, sin adivinar costes KDF):

- ``version`` ausente → 1 (legacy); presente y distinta de 1 →
  incompatible. ``kdf`` ausente → el esperado; presente y distinto →
  incompatible.
- ``iterations`` es OBLIGATORIO y debe estar en
  ``[MIN_ITERATIONS, MAX_ITERATIONS]``. El escritor de la app lo
  incluye desde el primer commit, así que exigirlo no rompe ninguna
  bóveda real; adivinarlo (600k/10k) solo ocultaba manipulaciones
  como "contraseña incorrecta".
- ``salt`` base64 válido con longitud >= ``SALT_BYTES`` y ``token``
  ASCII no vacío, sin límite de tamaño propio (lo acota el lector).

Los lectores deben acotar el tamaño del fichero al leer
(``MAX_ENVELOPE_BYTES``); este módulo solo parsea dicts ya leídos.
Módulo puro: sin PySide6 ni cross-imports con manager/backup.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass
from typing import Any

VAULT_VERSION = 1
KDF_NAME = "pbkdf2-hmac-sha256"
MIN_ITERATIONS = 10_000
MAX_ITERATIONS = 2_000_000
SALT_BYTES = 16
# Tope generoso para una bóveda personal (~32 MiB de envelope); un
# fichero mayor es ilegítimo a efectos prácticos y no debe cargarse
# entero en memoria sin límite.
MAX_ENVELOPE_BYTES = 32 * 1024 * 1024


class EnvelopeError(ValueError):
    """Envelope no válido. ``kind``: "corrupt" | "incompatible"."""

    def __init__(self, message: str, *, kind: str = "corrupt") -> None:
        super().__init__(message)
        self.kind = kind


@dataclass(frozen=True)
class ParsedEnvelope:
    salt: bytes
    iterations: int
    token_bytes: bytes
    version: int


def parse_envelope_dict(envelope: Any) -> ParsedEnvelope:
    """Valida un envelope ya parseado. Lanza :class:`EnvelopeError`."""
    if not isinstance(envelope, dict):
        raise EnvelopeError("el archivo no es un JSON objeto")

    version_raw = envelope.get("version", VAULT_VERSION)
    if isinstance(version_raw, bool):
        raise EnvelopeError("versión no numérica")
    try:
        version = int(version_raw)
    except (TypeError, ValueError) as exc:
        raise EnvelopeError("versión no numérica") from exc
    if version != VAULT_VERSION:
        raise EnvelopeError(f"versión no soportada: {version}", kind="incompatible")

    kdf = envelope.get("kdf", KDF_NAME)
    if kdf != KDF_NAME:
        raise EnvelopeError(f"KDF no soportado: {kdf!r}", kind="incompatible")

    salt_b64 = envelope.get("salt")
    token = envelope.get("token")
    if not isinstance(salt_b64, str) or not isinstance(token, str) or not token:
        raise EnvelopeError("faltan datos de cifrado (salt/token)")
    try:
        salt = base64.b64decode(salt_b64, validate=True)
    except (ValueError, TypeError) as exc:
        raise EnvelopeError("sal no es base64 válida") from exc

    if "iterations" not in envelope:
        raise EnvelopeError("faltan las iteraciones KDF del envelope")
    iterations_raw = envelope.get("iterations")
    if isinstance(iterations_raw, bool):
        raise EnvelopeError("iteraciones KDF no numéricas")
    try:
        iterations = int(iterations_raw)  # type: ignore[arg-type]
    except (TypeError, ValueError) as exc:
        raise EnvelopeError("iteraciones KDF no numéricas") from exc
    if len(salt) < SALT_BYTES or not (
        MIN_ITERATIONS <= iterations <= MAX_ITERATIONS
    ):
        raise EnvelopeError("parámetros de cifrado fuera de rango")

    try:
        token_bytes = token.encode("ascii")
    except UnicodeEncodeError as exc:
        raise EnvelopeError("token no ASCII") from exc

    return ParsedEnvelope(
        salt=salt,
        iterations=iterations,
        token_bytes=token_bytes,
        version=version,
    )
