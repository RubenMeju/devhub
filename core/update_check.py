"""Comprobación de actualizaciones en modo exclusivamente informativo.

Puede: consultar el último Release estable de GitHub, comparar versiones
SemVer y localizar el asset de la plataforma (AppImage en Linux,
instalador en Windows) y su SHA256 publicado.
NO puede: descargar, ejecutar, sobrescribir ni modificar nada.

La actualización es siempre manual: el usuario descarga desde la URL
oficial de GitHub Releases. Sin tokens ni autenticación.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

from core.platform_utils import is_windows
from core.version import GITHUB_REPO, __version__

RELEASES_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
RELEASES_LIST_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases?per_page=5"
USER_AGENT = "devhub-update-check"
TIMEOUT_S = 10
NOTES_MAX_CHARS = 4000
#: Cota de lectura igual que en ``weather_client``: las releases de GitHub
#: pesan unos KB; más allá se descarta sin parsear.
MAX_BODY_BYTES = 512 * 1024

_STABLE_RE = re.compile(
    r"^[vV]?(\d+(?:\.\d+){0,2})"
    r"(?:-([0-9A-Za-z.-]+))?"
    r"(?:\+[0-9A-Za-z.-]+)?$"
)


@dataclass(frozen=True)
class ParsedVersion:
    numbers: tuple[int, ...]
    prerelease: tuple[str | int, ...] | None
    valid: bool


def parse_version(text: str) -> ParsedVersion:
    """Parsea SemVer (prefijo ``v`` opcional). Inválida si no encaja."""
    cleaned = (text or "").strip()
    match = _STABLE_RE.match(cleaned)
    if not match:
        return ParsedVersion((), None, False)
    numbers = tuple(int(n) for n in match.group(1).split("."))
    pre_raw = match.group(2)
    if not pre_raw:
        return ParsedVersion(numbers, None, True)
    identifiers: list[str | int] = []
    for ident in pre_raw.split("."):
        if not ident or not re.fullmatch(r"[0-9A-Za-z-]+", ident):
            return ParsedVersion((), None, False)
        identifiers.append(int(ident) if ident.isdigit() else ident)
    return ParsedVersion(numbers, tuple(identifiers), True)


def _parse_version(text: str) -> tuple[int, ...]:
    """Compat: tupla numérica (ignora prerelease). Solo uso interno."""
    parsed = parse_version(text)
    return parsed.numbers if parsed.valid else ()


def _compare_pre(
    left: tuple[str | int, ...] | None, right: tuple[str | int, ...] | None
) -> int:
    """-1/0/1 comparando prereleases SemVer (None = release final)."""
    if left is None and right is None:
        return 0
    if left is None:
        return 1  # release > prerelease
    if right is None:
        return -1
    for left_id, right_id in zip(left, right):
        if left_id == right_id:
            continue
        if isinstance(left_id, int) and isinstance(right_id, int):
            return -1 if left_id < right_id else 1
        if isinstance(left_id, int):
            return -1  # numérico < alfanumérico
        if isinstance(right_id, int):
            return 1
        return -1 if left_id < right_id else 1
    if len(left) == len(right):
        return 0
    return -1 if len(left) < len(right) else 1


def _pad(numbers: tuple[int, ...], length: int = 3) -> tuple[int, ...]:
    return numbers + (0,) * max(0, length - len(numbers))


def is_newer(latest: str, current: str) -> bool:
    """True si ``latest`` es estrictamente mayor que ``current`` (SemVer).

    Versiones inválidas nunca se consideran nuevas. ``1.10.0`` > ``1.9.0``
    (comparación numérica, no lexicográfica).
    """
    parsed_latest = parse_version(latest)
    parsed_current = parse_version(current)
    if not parsed_latest.valid or not parsed_current.valid:
        return False
    left = _pad(parsed_latest.numbers)
    right = _pad(parsed_current.numbers)
    if left != right:
        return left > right
    return _compare_pre(parsed_latest.prerelease, parsed_current.prerelease) > 0


def _pick_appimage_asset(assets: object) -> dict | None:
    """Mejor asset AppImage x86_64 de la lista (o None)."""
    if not isinstance(assets, list):
        return None
    candidates = []
    for asset in assets:
        if not isinstance(asset, dict):
            continue
        name = str(asset.get("name") or "")
        lowered = name.lower()
        if lowered.endswith(".appimage") and "x86_64" in lowered:
            candidates.append((name, asset))
    if not candidates:
        return None
    # Preferir el nombre canónico DevHub-*-x86_64.AppImage.
    for name, asset in sorted(candidates):
        if name.startswith("DevHub-"):
            return asset
    return sorted(candidates)[0][1]


def _pick_windows_asset(assets: object) -> dict | None:
    """Mejor instalador Windows (``DevHub-Setup-*.exe``) de la lista."""
    if not isinstance(assets, list):
        return None
    candidates = []
    for asset in assets:
        if not isinstance(asset, dict):
            continue
        name = str(asset.get("name") or "")
        lowered = name.lower()
        if not lowered.endswith(".exe"):
            continue
        if "setup" not in lowered or "devhub" not in lowered:
            continue
        candidates.append((name, asset))
    if not candidates:
        return None
    # Preferir el nombre canónico DevHub-Setup-*.exe.
    for name, asset in sorted(candidates):
        if name.lower().startswith("devhub-setup-"):
            return asset
    return sorted(candidates)[0][1]


def _is_windows_platform(platform: str | None) -> bool:
    """True para Windows. ``platform`` permite fijarlo en tests."""
    if platform is None:
        return is_windows()
    return platform.strip().lower() in {
        "win", "win32", "windows", "nt", "cygwin", "msys",
    }


def _pick_platform_asset(assets: object, platform: str | None) -> dict | None:
    if _is_windows_platform(platform):
        return _pick_windows_asset(assets)
    return _pick_appimage_asset(assets)


def _pick_hash_asset(assets: object) -> dict | None:
    """Asset con SHA256 publicado (o None si la release no lo publica)."""
    if not isinstance(assets, list):
        return None
    for asset in assets:
        if not isinstance(asset, dict):
            continue
        name = str(asset.get("name") or "")
        lowered = name.lower()
        if lowered.startswith("sha256") or lowered.endswith((".sha256", ".sha256.txt")):
            return asset
    return None


def _pick_signature_asset(assets: object, appimage_name: str | None) -> dict | None:
    """Asset ``<AppImage>.sig`` (firma Ed25519) del AppImage elegido."""
    if not isinstance(assets, list) or not appimage_name:
        return None
    wanted = f"{appimage_name}.sig"
    for asset in assets:
        if not isinstance(asset, dict):
            continue
        if str(asset.get("name") or "") == wanted:
            return asset
    return None


@dataclass(frozen=True)
class UpdateInfo:
    current: str
    latest: str | None
    available: bool
    url: str | None
    error: str | None = None
    asset_name: str | None = None
    asset_url: str | None = None
    asset_size: int | None = None
    published_at: str | None = None
    notes: str | None = None
    hash_asset_name: str | None = None
    hash_asset_url: str | None = None
    signature_asset_name: str | None = None
    signature_asset_url: str | None = None
    prerelease_only: bool = False


def _get_json(url: str, open_fn) -> tuple[object, str | None]:
    """GET JSON. Retorna (payload, error). 404 → (None, 'not_found').

    Lectura acotada a ``MAX_BODY_BYTES`` y con ``Content-Type`` JSON
    validado, igual que ``weather_client``: una respuesta enorme o con
    otro tipo se descarta sin parsear.
    """
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})  # noqa: S310 - host exacto via open_allowed_url
    if open_fn is None or open_fn is urllib.request.urlopen:
        # Producción: redirects revalidados por salto al host exacto.
        from core.http_body import host_of, open_allowed_url

        _allowed = {host_of(url)}

        def _open(request, timeout=None, _allowed=_allowed):  # type: ignore[no-untyped-def]
            return open_allowed_url(
                request, timeout=timeout, allowed_hosts=_allowed
            )

        open_fn = _open
    try:
        with open_fn(request, timeout=TIMEOUT_S) as response:
            from core.http_body import deadline_after, read_body_bounded

            raw = read_body_bounded(
                response, MAX_BODY_BYTES, deadline=deadline_after(TIMEOUT_S * 3)
            )
            if isinstance(raw, (bytes, bytearray)) and len(raw) > MAX_BODY_BYTES:
                return None, "Respuesta demasiado grande"
            try:
                content_type = str(
                    response.headers.get_content_type()
                    if hasattr(response, "headers")
                    and hasattr(response.headers, "get_content_type")
                    else (response.info().get_content_type()
                          if hasattr(response, "info") else "")
                )
            except (AttributeError, TypeError, ValueError):
                content_type = ""
            if content_type and "json" not in content_type.lower():
                return None, "Respuesta no es JSON"
            return json.loads(bytes(raw).decode("utf-8")), None
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None, "not_found"
        return None, f"HTTP {exc.code}"
    except Exception as exc:  # noqa: BLE001 - contrato: nunca lanzar, error como texto
        return None, str(exc)


def _safe_github_url(raw: object, *, allow_asset_hosts: bool = False) -> str | None:
    """URL HTTPS de GitHub (o de assets) o None si no lo es.

    ``html_url``/``browser_download_url`` vienen de la API: copiarlas
    sin validar haría que un enlace "oficial" pudiera apuntar a
    cualquier host. El updater revalida al descargar en Linux, pero
    el flujo manual (Windows) y el enlace mostrado dependen de esto.
    """
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        parsed = urllib.parse.urlparse(text)
    except (TypeError, ValueError):
        return None
    hosts = {"github.com"}
    if allow_asset_hosts:
        hosts.add("objects.githubusercontent.com")
    if parsed.scheme.lower() != "https":
        return None
    if (parsed.hostname or "").lower() not in hosts:
        return None
    return text


#: Nombre público para revalidar en la capa de presentación (defensa en
#: profundidad: ``UpdateInfo.url`` jamás se abre sin pasar por aquí).
safe_github_url = _safe_github_url


def _info_from_release(
    current: str, payload: dict, platform: str | None = None
) -> UpdateInfo:
    tag = str(payload.get("tag_name") or "").strip()
    url = _safe_github_url(payload.get("html_url"))
    if not tag:
        return UpdateInfo(current, None, False, url, "Respuesta sin tag_name")
    if not parse_version(tag).valid:
        return UpdateInfo(current, tag, False, url, f"Tag inválido: {tag!r}")
    available = is_newer(tag, current)
    assets = payload.get("assets")
    asset = _pick_platform_asset(assets, platform)
    hash_asset = _pick_hash_asset(assets)
    asset_name = str(asset.get("name")) if asset else None
    signature_asset = _pick_signature_asset(assets, asset_name)
    notes = payload.get("body")
    if isinstance(notes, str) and len(notes) > NOTES_MAX_CHARS:
        notes = notes[:NOTES_MAX_CHARS] + "…"
    published = payload.get("published_at")
    return UpdateInfo(
        current=current,
        latest=tag,
        available=available,
        url=url,
        error=None,
        asset_name=str(asset.get("name")) if asset else None,
        asset_url=_safe_github_url(
            asset.get("browser_download_url"), allow_asset_hosts=True
        )
        if asset
        else None,
        asset_size=asset.get("size") if isinstance(asset, dict) else None,
        published_at=str(published) if published else None,
        notes=notes if isinstance(notes, str) else None,
        hash_asset_name=str(hash_asset.get("name")) if hash_asset else None,
        hash_asset_url=_safe_github_url(
            hash_asset.get("browser_download_url"), allow_asset_hosts=True
        )
        if hash_asset
        else None,
        signature_asset_name=str(signature_asset.get("name"))
        if signature_asset
        else None,
        signature_asset_url=_safe_github_url(
            signature_asset.get("browser_download_url"), allow_asset_hosts=True
        )
        if signature_asset
        else None,
    )


def check_for_updates(
    current: str = __version__,
    opener: object = None,
    platform: str | None = None,
) -> UpdateInfo:
    """Consulta el último Release estable. Nunca lanza excepción ni modifica nada.

    Usa ``/releases/latest`` (GitHub excluye drafts y prereleases). Si no
    hay releases, consulta la lista para distinguir "sin releases" de
    "solo prereleases" (ambos: sin actualización disponible).

    ``platform`` (``sys.platform``; ``None`` = SO actual) decide qué asset
    se ofrece: AppImage x86_64 en Linux, ``DevHub-Setup-*.exe`` en Windows.
    """
    open_fn = opener  # None en producción: _get_json instala la allowlist
    payload, error = _get_json(RELEASES_API, open_fn)
    if payload is None:
        if error == "not_found":
            listed, list_error = _get_json(RELEASES_LIST_API, open_fn)
            if isinstance(listed, list) and any(
                isinstance(item, dict)
                and not item.get("draft")
                and not item.get("prerelease")
                and str(item.get("tag_name") or "").strip()
                for item in listed
            ):
                return UpdateInfo(
                    current, None, False, None, "Respuesta sin tag_name"
                )
            if isinstance(listed, list) and listed:
                return UpdateInfo(
                    current, None, False, None, None, prerelease_only=True
                )
            if list_error not in (None, "not_found"):
                return UpdateInfo(current, None, False, None, list_error)
            return UpdateInfo(current, None, False, None, None)
        return UpdateInfo(current, None, False, None, error)
    if not isinstance(payload, dict):
        return UpdateInfo(current, None, False, None, "Respuesta JSON inválida")
    if payload.get("draft"):
        return UpdateInfo(current, None, False, None, "El último release es un borrador")
    if payload.get("prerelease"):
        tag = str(payload.get("tag_name") or "").strip() or None
        # Mismo filtro que en releases estables: un payload prerelease
        # comprometido no puede colar un html_url a otro host/esquema.
        url = _safe_github_url(payload.get("html_url"))
        return UpdateInfo(current, tag, False, url, None, prerelease_only=True)
    return _info_from_release(current, payload, platform=platform)
