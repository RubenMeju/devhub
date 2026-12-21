"""OpenCode Go subscription usage (Fase 2.1, read-only remote query).

Queries the Go subscription quota endpoint and normalises the three
usage windows (monthly, weekly, 5-hour rolling). Shows the consumption
*reported by OpenCode*, never estimated from session tokens or costs.

Endpoint (community-verified, not officially documented; verified live
to answer 403 EntitlementError for keys without a Go subscription)::

    GET https://opencode.ai/zen/go/v1/usage
    Authorization: Bearer <opencode-go key>

    200 {"usage": {"rolling"|"weekly"|"monthly":
        {"status": "ok"|"rate-limited", "percent": 0-100, "resetsAt": ISO}}}
    401 authentication failure, 403 no Go subscription for this key.

Credential rules (mandatory):

- The existing ``opencode-go`` key from OpenCode's own ``auth.json`` is
  read only at query time and lives exclusively in memory.
- It is never copied to DevHub config, caches, logs, temp files or DBs.
- It is sent only as an ``Authorization: Bearer`` header to the exact
  endpoint above, never to any other destination.
- It is never shown in errors or in the UI.
- ``auth.json`` and the DevHub vault are never modified or unlocked.
- No provider other than OpenCode Go is ever queried.

Limitations: unofficial endpoint (shape may change -> defensive
parsing); ``percent`` is a floored integer that may sit ~1 point below
the dashboard; monthly window anchors on the subscription anniversary;
Zen has no keyed usage endpoint. Only total percentages are used — no
per-session, per-model or monetary data exists on this endpoint.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

USAGE_URL = "https://opencode.ai/zen/go/v1/usage"
REQUEST_TIMEOUT_S = 15
MAX_USAGE_BYTES = 1024 * 1024
USER_AGENT = "devhub/1.0"

AUTH_FILENAME = "auth.json"
GO_PROVIDER_ID = "opencode-go"

#: Canonical window keys in display order: monthly, weekly, 5h rolling.
WINDOW_KEYS = ("monthly", "weekly", "rolling")
WINDOW_LABELS = {
    "monthly": "Mensual",
    "weekly": "Semanal",
    "rolling": "Ventana de 5 horas",
}

PLAN_LABEL = "OpenCode Go"


class UsageError(Exception):
    """Base class; ``kind`` maps to the UI state. Never carries secrets."""

    kind = "error"


class UsageNoCredential(UsageError):
    kind = "no_credential"


class UsageAuthError(UsageError):
    kind = "auth"


class UsageForbiddenError(UsageError):
    kind = "forbidden"


class UsageNetworkError(UsageError):
    kind = "network"


class UsageServerError(UsageError):
    kind = "server"


class UsageFormatError(UsageError):
    kind = "format"


def auth_file_path() -> Path:
    """Return OpenCode's own credential file (never created or modified)."""
    base = os.environ.get("XDG_DATA_HOME") or str(
        Path.home() / ".local" / "share"
    )
    return Path(base) / "opencode" / AUTH_FILENAME


def load_go_key(path: Path | str | None = None) -> str | None:
    """Return the in-memory OpenCode Go key, or ``None`` when unavailable.

    Reads OpenCode's ``auth.json`` at call time. Returns ``None`` (never
    raises) when the file is missing, unreadable, malformed, or has no
    usable ``opencode-go`` key. The value must only live in memory.
    """
    try:
        raw = Path(path).expanduser().read_bytes() if path else \
            auth_file_path().read_bytes()
    except OSError:
        return None
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    entry = data.get(GO_PROVIDER_ID)
    if not isinstance(entry, dict):
        return None
    key = entry.get("key")
    if not isinstance(key, str) or not key.strip():
        return None
    return key


def _clamp_percent(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number or number < 0:  # NaN o negativo: inválido
        return None
    return min(100, int(number))


def parse_resets_at(value: Any) -> str | None:
    """Normalise a reset instant to ISO-8601 UTC, or ``None``.

    Accepts ISO strings and epoch seconds/milliseconds. Anything else
    (including missing values) yields ``None`` -> "No disponible".
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        if number != number or number < 0:
            return None
        stamp_ms = int(number * 1000) if number < 1e12 else int(number)
        try:
            moment = datetime.fromtimestamp(stamp_ms / 1000,
                                            tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
        return moment.isoformat(timespec="seconds")
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        if text.replace(".", "", 1).lstrip("+-").isdigit():
            return parse_resets_at(float(text))
        candidate = text[:-1] + "+00:00" if text.endswith("Z") else text
        try:
            moment = datetime.fromisoformat(candidate)
        except ValueError:
            return None
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        return moment.astimezone(timezone.utc).isoformat(timespec="seconds")
    return None


def parse_window(raw: Any) -> dict[str, Any] | None:
    """Normalise one usage window; ``None`` when unusable/missing.

    Returns ``{"used","remaining","resets_at","status"}``. ``percent``
    is the *used* share; ``remaining`` is derived as ``100 - used``.
    """
    if not isinstance(raw, dict):
        return None
    used = _clamp_percent(raw.get("percent"))
    if used is None:
        return None
    status = raw.get("status")
    status_text = str(status).strip() if isinstance(status, str) \
        and str(status).strip() else "desconocido"
    return {
        "used": used,
        "remaining": 100 - used,
        "resets_at": parse_resets_at(raw.get("resetsAt")),
        "status": status_text,
    }


def normalize_usage(payload: Any) -> dict[str, Any]:
    """Normalise a ``/zen/go/v1/usage`` payload into a snapshot.

    ``{"windows": {key: window|None}, "fetched_at": iso}``. Missing or
    null windows stay ``None`` -> "No disponible". Raises
    :class:`UsageFormatError` when the payload has no usable shape at
    all (no dict, or ``usage`` is not a dict).
    """
    if not isinstance(payload, dict):
        raise UsageFormatError("Respuesta de uso sin formato válido.")
    usage = payload.get("usage")
    if not isinstance(usage, dict):
        raise UsageFormatError("Respuesta de uso sin bloque «usage».")
    windows = {key: parse_window(usage.get(key)) for key in WINDOW_KEYS}
    return {
        "plan": PLAN_LABEL,
        "windows": windows,
        "fetched_at": datetime.now(timezone.utc).isoformat(
            timespec="seconds"),
    }


def fetch_usage_snapshot(key: str,
                         timeout: int = REQUEST_TIMEOUT_S) -> dict[str, Any]:
    """GET the usage endpoint with an in-memory key; return a snapshot.

    The key travels only in the ``Authorization`` header to
    ``USAGE_URL``. HTTP 401/403 map to auth/forbidden states; network
    failures, other HTTP statuses and malformed bodies map to their
    own error kinds. Messages never echo credentials.
    """
    if not isinstance(key, str) or not key:
        raise UsageNoCredential("Sin credencial de OpenCode Go.")
    request = urllib.request.Request(
        USAGE_URL,
        headers={"Authorization": "Bearer " + key,
                 "Accept": "application/json",
                 "User-Agent": USER_AGENT},
        method="GET",
    )
    try:
        # Redirects revalidados: la clave viaja en Authorization y un
        # 302 no debe poder reenviarla a otro host.
        from core.http_body import deadline_after, open_allowed_url

        with open_allowed_url(
            request, timeout=timeout, allowed_hosts={"opencode.ai"}
        ) as response:
            from core.http_body import read_body_bounded

            raw = read_body_bounded(
                response, MAX_USAGE_BYTES, deadline=deadline_after(timeout * 3)
            )
            if len(raw) > MAX_USAGE_BYTES:
                raise UsageFormatError(
                    "La respuesta de consumo es demasiado grande.")
    except urllib.error.HTTPError as exc:
        if exc.code == 401:
            raise UsageAuthError(
                "La credencial fue rechazada (401).") from None
        if exc.code == 403:
            raise UsageForbiddenError(
                "La credencial no tiene suscripción Go asociada.") \
                from None
        if 500 <= exc.code <= 599:
            raise UsageServerError(
                f"El servidor devolvió el error {exc.code}.") from None
        raise UsageServerError(
            f"Respuesta inesperada del servidor ({exc.code}).") from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        reason = getattr(exc, "reason", None)
        detail = str(reason)[:80] if reason else ""
        raise UsageNetworkError(
            "No se pudo conectar al servicio de consumo."
            + (f" {detail}" if detail else "")) from None
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise UsageFormatError(
            "La respuesta de consumo no es JSON válido.") from exc
    return normalize_usage(payload)


def fetch_usage(timeout: int = REQUEST_TIMEOUT_S) -> dict[str, Any]:
    """Load the Go key (memory only) and return a normalised snapshot.

    Raises :class:`UsageNoCredential` when no usable key exists, so the
    UI can show the informative state without any network attempt.
    """
    key = load_go_key()
    if key is None:
        raise UsageNoCredential(
            "Sin credencial de OpenCode Go configurada.")
    try:
        return fetch_usage_snapshot(key, timeout=timeout)
    finally:
        # Drop the reference as soon as the request is done.
        del key
