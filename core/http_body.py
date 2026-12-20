"""Lectura de cuerpos HTTP con tope duro, compartida por los clientes.

Los servicios que consulta DevHub (TMDB, Open-Meteo, GitHub, consumo
OpenCode Go) devuelven JSON o imágenes pequeñas; un servidor hostil o
comprometido no debe poder agotar la memoria con una respuesta
infinita. ``read_body_bounded`` lee como mucho ``limit + 1`` bytes
(el ``+1`` es la señal de exceso para el llamante) sin fiarse de
``Content-Length``.

La lectura es por trozos de ``_CHUNK_BYTES``: nunca se pide más de
``limit + 1`` bytes en total a una respuesta que acepta ``read(n)``
(``http.client.HTTPResponse`` / ``urllib`` en producción), así que un
flujo infinito se corta en cuanto se alcanza el tope sin haber
acumulado más que eso en memoria. Un trozo más corto que lo pedido se
interpreta como EOF (es el comportamiento de los lectores
bufferizados reales y mantiene válidos a los dobles de test sin
posición). El fallback por ``TypeError`` solo se alcanza con dobles
cuyo ``read()`` no acepta tamaño — inalcanzable con ``urlopen`` — y
recorta igualmente la salida a ``limit + 1``.
"""

from __future__ import annotations

_CHUNK_BYTES = 65536


def read_body_bounded(response, limit: int) -> bytes:
    """Lee el cuerpo de ``response`` hasta ``limit + 1`` bytes.

    Devuelve como mucho ``limit + 1`` bytes; el llamante detecta el
    exceso comparando la longitud con su ``limit``.
    """
    target = max(0, int(limit)) + 1
    buf = bytearray()
    try:
        while len(buf) < target:
            want = min(_CHUNK_BYTES, target - len(buf))
            chunk = response.read(want)
            if not chunk:
                break
            buf += chunk
            if len(chunk) < want:
                # EOF (o doble que devuelve el cuerpo entero de una
                # vez): no pedir más, un lector real ya no tiene más.
                break
    except TypeError:
        # Doble sin read(n): ver docstring del módulo.
        return bytes(response.read()[:target])
    return bytes(buf[:target])
