"""Lectura de cuerpos HTTP con tope duro y redirects validados.

Los servicios que consulta DevHub (TMDB, Open-Meteo, GitHub, consumo
OpenCode Go) devuelven JSON o imágenes pequeñas; un servidor hostil o
comprometido no debe poder agotar la memoria con una respuesta
infinita. ``read_body_bounded`` lee como mucho ``limit + 1`` bytes
(el ``+1`` es la señal de exceso para el llamante) sin fiarse de
``Content-Length``, y acepta un ``deadline`` monotónico total: el
``timeout=`` de urllib es por operación de socket, así que un servidor
que gotee 1 byte por conexión siempre puede retener el hilo hasta que
el deadline corte la lectura.

La lectura es por trozos de ``_CHUNK_BYTES``: nunca se pide más de
``limit + 1`` bytes en total a una respuesta que acepta ``read(n)``
(``http.client.HTTPResponse`` / ``urllib`` en producción), así que un
flujo infinito se corta en cuanto se alcanza el tope sin haber
acumulado más que eso en memoria. Un trozo más corto que lo pedido se
interpreta como EOF: es el comportamiento de los lectores
bufferizados reales (``HTTPResponse`` solo devuelve un trozo corto en
EOF), que son los únicos que producen ``urlopen``/``opener.open``.

Un ``response.read`` que no acepta tamaño (``TypeError``) NO tiene
fallback: leerlo sin tamaño rompería el tope duro antes de poder
recortar, así que se propaga el error tipado y el llamante aplica su
degradación habitual. Inalcanzable con respuestas reales de urllib.

Redirects: el handler por defecto de urllib copia cabeceras —incluida
``Authorization``— al host de destino y admite downgrade a ``http``.
``AllowlistRedirectHandler`` revalida CADA salto (HTTPS estricto, host
en la allowlist, máximo de saltos) y retira ``Authorization`` cuando
el host cambia, aunque el nuevo host esté permitido.
"""

from __future__ import annotations

import time
import urllib.parse
import urllib.request
from collections.abc import Collection

_CHUNK_BYTES = 65536


def host_is_allowed(host: str, allowed_hosts: Collection[str]) -> bool:
    """True si ``host`` casa con la allowlist (entradas exactas o ``*.dominio``).

    Las entradas ``*.mzstatic.com`` / ``*.dzcdn.net`` cubren los CDN de
    imágenes de Apple/Deezer, cuyos subdominios varían por petición;
    un sufijo sin el punto inicial o el dominio pelado no casan.
    """
    candidate = str(host or "").lower()
    if not candidate:
        return False
    for entry in allowed_hosts:
        rule = str(entry or "").lower().strip()
        if not rule:
            continue
        if rule.startswith("*."):
            if candidate.endswith(rule[1:]):  # ".mzstatic.com"
                return True
        elif candidate == rule:
            return True
    return False


class AllowlistRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Revalida scheme/host en cada redirect antes de seguirlo.

    Devuelve ``None`` (urllib convierte eso en ``HTTPError``) ante
    cualquier salto no permitido: esquema no-HTTPS, host fuera de la
    allowlist o exceso de saltos. Si el host cambia, ``Authorization``
    se retira del nuevo ``Request`` aunque el destino esté permitido.
    """

    def __init__(
        self,
        allowed_hosts: Collection[str],
        max_redirects: int = 3,
    ) -> None:
        super().__init__()
        self._allowed = tuple(
            str(h).lower() for h in allowed_hosts if str(h or "").strip()
        )
        self._max_redirects = max(0, int(max_redirects))
        self._count = 0

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        self._count += 1
        if self._count > self._max_redirects:
            return None
        parsed = urllib.parse.urlparse(newurl)
        if parsed.scheme.lower() != "https":
            return None
        new_host = (parsed.hostname or "").lower()
        if not host_is_allowed(new_host, self._allowed):
            return None
        try:
            orig_host = (
                urllib.parse.urlparse(req.full_url).hostname or ""
            ).lower()
        except (AttributeError, TypeError, ValueError):
            orig_host = ""
        keep_auth = new_host == orig_host
        new_headers = {
            key: value
            for key, value in req.header_items()
            if keep_auth or key.lower() != "authorization"
        }
        return urllib.request.Request(  # noqa: S310 - destino ya validado https+allowlist en redirect_request
            newurl, headers=new_headers, method="GET"
        )


def open_allowed_url(request, timeout, allowed_hosts, max_redirects=3):
    """``opener.open`` con el handler de redirects de allowlist instalado.

    Creando un opener por petición, el contador de saltos del handler
    es por petición y no hay estado compartido entre hilos.
    """
    opener = urllib.request.build_opener(
        AllowlistRedirectHandler(allowed_hosts, max_redirects=max_redirects)
    )
    return opener.open(request, timeout=timeout)


def host_of(url: str) -> str:
    """Hostname (minúsculas) de una URL, o "" si no tiene."""
    try:
        return (urllib.parse.urlparse(str(url)).hostname or "").lower()
    except (AttributeError, TypeError, ValueError):
        return ""


def deadline_after(seconds: float) -> float:
    """Instante monotónico ``seconds`` en el futuro (para ``deadline=``)."""
    return time.monotonic() + max(0.0, float(seconds))


def image_signature_ok(data) -> bool:
    """Firma completa JPEG/PNG/GIF/WebP (nunca ``RIFF`` a secas).

    ``RIFF`` sin el subtipo en el offset 8 aceptaba WAV/AVI como
    póster; ``\\x89PNG`` con solo el prefijo aceptaba truncados que no
    son PNG. Exige la firma entera de cada formato.
    """
    try:
        raw = bytes(data[:12])
    except (TypeError, ValueError):
        return False
    if len(raw) < 12:
        return False
    return (
        raw[:3] == b"\xff\xd8\xff"
        or raw[:8] == b"\x89PNG\r\n\x1a\n"
        or raw[:6] in (b"GIF87a", b"GIF89a")
        or (raw[:4] == b"RIFF" and raw[8:12] == b"WEBP")
    )


def read_body_bounded(response, limit: int, deadline: float | None = None) -> bytes:
    """Lee el cuerpo de ``response`` hasta ``limit + 1`` bytes.

    Devuelve como mucho ``limit + 1`` bytes; el llamante detecta el
    exceso comparando la longitud con su ``limit``. Si ``deadline``
    (monotónico, ver ``deadline_after``) vence antes de terminar la
    lectura, lanza ``TimeoutError`` sin devolver datos parciales.
    """
    target = max(0, int(limit)) + 1
    buf = bytearray()
    while len(buf) < target:
        if deadline is not None and time.monotonic() > deadline:
            raise TimeoutError("lectura HTTP fuera de plazo")
        want = min(_CHUNK_BYTES, target - len(buf))
        chunk = response.read(want)
        if not chunk:
            break
        buf += chunk
        if len(chunk) < want:
            # EOF en lectores bufferizados reales (ver docstring).
            break
    return bytes(buf[:target])
