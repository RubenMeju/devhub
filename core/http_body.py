"""Lectura de cuerpos HTTP con tope duro, compartida por los clientes.

Los servicios que consulta DevHub (TMDB, Open-Meteo, GitHub, consumo
OpenCode Go) devuelven JSON o imágenes pequeñas; un servidor/hostil o
comprometido no debe poder agotar la memoria con una respuesta
infinita. ``read_body_bounded`` lee como mucho ``limit + 1`` bytes
para que el llamante detecte el exceso comparando la longitud, sin
fiarse de ``Content-Length``.
"""

from __future__ import annotations


def read_body_bounded(response, limit: int) -> bytes:
    """Lee el cuerpo de ``response`` hasta ``limit + 1`` bytes.

    Los ``http.client.HTTPResponse`` reales aceptan ``read(n)``; el
    fallback por ``TypeError`` cubre dobles de test cuyo ``read()``
    no acepta tamaño (y recorta igualmente a ``limit + 1``).
    """
    try:
        raw = response.read(limit + 1)
    except TypeError:
        raw = response.read()
    return bytes(raw[: limit + 1])
