"""Proveedor coordinado de cliente TMDB desde la bóveda (Fase 2B).

Este módulo no lee ni escribe ``config.json``. Resuelve el cliente
únicamente desde :class:`TmdbKeyStore` mediante ``acquire_snapshot()``,
de modo que clave y generación son coherentes al adquirirlos.

El proveedor no afirma validez futura: el consumidor debe comprobar
``store.is_fresh(snapshot.generation)`` antes de iniciar cada operación
posterior (las peticiones ya enviadas no son revocables).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Literal

from core.tmdb_client import TMDBClient, TMDBRequestAbortedError
from core.tmdb_key_store import (
    TmdbKeyNotFoundError,
    TmdbKeyStore,
    TmdbSnapshot,
)
from core.vault_manager import VaultLockedError

TmdbStatus = Literal["ok", "locked", "missing"]


@dataclass(frozen=True, slots=True)
class TmdbResolution:
    """Resultado de resolver el cliente TMDB."""

    client: TMDBClient | None
    snapshot: TmdbSnapshot | None
    status: TmdbStatus
    generation: int


def resolve_tmdb_client(store: TmdbKeyStore | None) -> TmdbResolution:
    """Resuelve el cliente TMDB de forma coordinada.

    - ``store is None`` → ``locked`` sin cliente ni snapshot.
    - Bóveda bloqueada → ``locked``.
    - Desbloqueada sin clave → ``missing``.
    - Con clave → ``ok`` con snapshot coordinado y ``TMDBClient``.

    Nunca lanza por los estados normales ``locked``/``missing``. Los
    errores de integridad (p. ej. ``TmdbSnapshotStaleError``) propagan
    sin exponer la clave.
    """
    if store is None:
        return TmdbResolution(
            client=None, snapshot=None, status="locked", generation=-1
        )
    try:
        snapshot = store.acquire_snapshot()
    except VaultLockedError:
        return TmdbResolution(
            client=None,
            snapshot=None,
            status="locked",
            generation=store.generation,
        )
    except TmdbKeyNotFoundError:
        return TmdbResolution(
            client=None,
            snapshot=None,
            status="missing",
            generation=store.generation,
        )
    return TmdbResolution(
        client=TMDBClient(snapshot.key),
        snapshot=snapshot,
        status="ok",
        generation=snapshot.generation,
    )


@dataclass(frozen=True, slots=True)
class TmdbContext:
    """Cliente TMDB blindado con su snapshot y su store (Fase 2C).

    El cliente lleva la guarda cooperativa instalada (``on_request``):
    cada petición HTTP comprueba vigencia antes de salir. ``store`` solo
    se usa para ``is_fresh()`` / ``persist_if_fresh()``; nunca para
    bloquear, desbloquear o invalidar.
    """

    client: TMDBClient
    snapshot: TmdbSnapshot
    store: TmdbKeyStore


def make_tmdb_guard(
    store: TmdbKeyStore,
    generation: int,
    is_interrupted: Callable[[], bool] | None = None,
) -> Callable[[], None]:
    """Construye la guarda cooperativa de peticiones (Fase 2C, H1/H5).

    Orden de comprobación (nunca se confunde un estado con otro):
    1. interrupción explícita → reason "interrupted";
    2. bóveda bloqueada → reason "locked";
    3. generación obsoleta → reason "stale".
    Una clave ausente con la bóveda desbloqueada no llega aquí: se
    detecta en resolve-time como ``missing``.
    """

    def _guard() -> None:
        if is_interrupted is not None and is_interrupted():
            raise TMDBRequestAbortedError("interrupted")
        if not store.is_available:
            raise TMDBRequestAbortedError("locked")
        if not store.is_fresh(generation):
            raise TMDBRequestAbortedError("stale")

    return _guard


def resolve_tmdb_context(
    store: TmdbKeyStore | None,
    is_interrupted: Callable[[], bool] | None = None,
) -> TmdbContext | None:
    """Resuelve un contexto TMDB listo para trabajar, o None si degradado.

    Devuelve None con bóveda bloqueada o sin clave (el llamante degrada
    a funcionamiento local). Con clave disponible, el cliente lleva la
    guarda cooperativa instalada (``on_request``): cada petición HTTP
    comprueba interrupción, bloqueo y vigencia antes de salir.
    Nunca lanza por estados normales.
    """
    resolution = resolve_tmdb_client(store)
    if resolution.status != "ok" or resolution.snapshot is None:
        return None
    if store is None:
        return None
    guard = make_tmdb_guard(store, resolution.snapshot.generation, is_interrupted)
    client = TMDBClient(resolution.snapshot.key, on_request=guard)
    return TmdbContext(
        client=client,
        snapshot=resolution.snapshot,
        store=store,
    )
