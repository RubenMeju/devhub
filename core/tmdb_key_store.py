"""Almacén privado de la API key de TMDB dentro de la bóveda cifrada.

Fase 1: la clave vive en ``payload["app_data"]["tmdb"]["api_key"]``,
separada de las credenciales de usuario. Este módulo no deriva claves
criptográficas ni crea ficheros: reutiliza :class:`VaultManager`.

Sincronización y generaciones
-----------------------------
Todas las operaciones se serializan con un ``threading.Lock`` propio, de
modo que lectura, escritura y limpieza no se pisan entre sí (VaultManager
no tiene lock interno para credenciales: la UI opera en un solo hilo,
pero los workers TMDB futuros leerán desde otros hilos).

El almacén **no retiene la clave en memoria**: cada ``get_key()`` lee en
fresco desde la bóveda desbloqueada. La autoridad de generación vive en
el :class:`VaultManager` (``app_generation``) y la comparten **todas**
las instancias asociadas a la misma bóveda: ``lock()``, ``set_key()``,
``delete_key()`` y ``clear_memory()`` la invalidan. Fase 2B: para
obtener clave y generación coherentes en una sola operación coordinada
usar ``acquire_snapshot()`` y antes de iniciar una nueva petición
comprobar ``is_fresh(snapshot.generation)`` (el patrón manual
``get_key()`` + ``generation`` por separado puede sufrir carreras).

Qué garantiza y qué no: la generación evita *iniciar* trabajo nuevo con
una clave obsoleta (tras bloqueo, sustitución, borrado o limpieza).
**No** puede revocar una petición HTTP ya enviada ni borrar copias
``str`` que el llamante ya posea (cadenas inmutables, GC, swap): son
referencias fuera de este módulo. ``clear_memory()`` no promete borrado
forense.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass

from core.vault_manager import VaultError, VaultLockedError, VaultManager


class TmdbKeyNotFoundError(VaultError):
    """La bóveda está desbloqueada pero no contiene clave TMDB."""


class TmdbSnapshotStaleError(VaultError):
    """No se pudo obtener un snapshot coherente (carrera con invalidación)."""


@dataclass(frozen=True, slots=True)
class TmdbSnapshot:
    """Par coordinado (clave, generación) obtenido de forma atómica.

    Fase 2B: el consumidor debe comprobar ``store.is_fresh(snapshot.generation)``
    antes de iniciar cada operación posterior. Un snapshot no garantiza
    validez futura; solo que clave y generación eran coherentes al adquirirlo.
    """

    key: str
    generation: int


MAX_KEY_LENGTH = 512
MAX_SNAPSHOT_RETRIES = 3


class TmdbKeyStore:
    """Acceso controlado a la API key de TMDB guardada en la bóveda."""

    def __init__(self, vault: VaultManager):
        self._vault = vault
        self._lock = threading.Lock()

    @property
    def vault(self) -> VaultManager:
        """El VaultManager asociado (solo lectura, para verificar identidad)."""
        return self._vault

    # ------------------------------------------------------------------
    # Estado
    # ------------------------------------------------------------------
    @property
    def is_available(self) -> bool:
        """True si la bóveda está desbloqueada (la clave puede o no existir).

        Patrón de uso para distinguir los tres estados::

            if not store.is_available:
                # Bóveda bloqueada: pedir desbloqueo (no hay acceso).
                ...
            elif not store.has_key():
                # Desbloqueada sin clave: ofrecer configurarla.
                ...
            else:
                # Desbloqueada con clave: ``store.get_key()`` la devuelve.
                ...
        """
        return self._vault.is_unlocked

    @property
    def generation(self) -> int:
        """Generación actual (autoridad: el VaultManager; compartida)."""
        return self._vault.app_generation

    def is_fresh(self, generation: int) -> bool:
        """True si ``generation`` sigue vigente.

        Cualquier ``lock()``, ``set_key()``, ``delete_key()`` o
        ``clear_memory()`` posterior la vuelve obsoleta, en todas las
        instancias asociadas a la misma bóveda. Desbloquear de nuevo no
        revalida generaciones antiguas: el contador solo crece.
        """
        return generation == self._vault.app_generation

    # ------------------------------------------------------------------
    # Lectura
    # ------------------------------------------------------------------
    def has_key(self) -> bool:
        """True si existe clave. Lanza ``VaultLockedError`` si bloqueada."""
        with self._lock:
            return self._vault.has_tmdb_api_key()

    def get_key(self) -> str:
        """Devuelve la clave.

        Lanza ``VaultLockedError`` si la bóveda está bloqueada y
        ``TmdbKeyNotFoundError`` si está desbloqueada pero sin clave.
        El valor nunca aparece en los mensajes de error.
        """
        with self._lock:
            if not self._vault.is_unlocked:
                raise VaultLockedError("La bóveda está bloqueada.")
            key = self._vault.get_tmdb_api_key()
            if key is None:
                raise TmdbKeyNotFoundError("No hay clave TMDB almacenada.")
            return key

    def acquire_snapshot(self, max_retries: int = MAX_SNAPSHOT_RETRIES) -> TmdbSnapshot:
        """Devuelve un snapshot coordinado (clave, generación).

        Mecanismo de coherencia (Fase 2B): doble comprobación de generación
        bajo ``self._lock`` (orden de locks: ``TmdbKeyStore._lock`` →
        ``VaultManager._generation_lock``, nunca al revés):

        1. Lee la generación inicial.
        2. Obtiene la clave con el mecanismo interno existente.
        3. Lee de nuevo la generación.
        4. Si ambas difieren, no devuelve el snapshot y reintenta de forma
           acotada; si se agotan los reintentos lanza
           ``TmdbSnapshotStaleError`` (fail-closed, sin exponer la clave).
        """
        attempts = max(0, int(max_retries)) + 1
        with self._lock:
            for _ in range(attempts):
                gen_before = self._vault.app_generation
                if not self._vault.is_unlocked:
                    raise VaultLockedError("La bóveda está bloqueada.")
                key = self._vault.get_tmdb_api_key()
                if key is None:
                    raise TmdbKeyNotFoundError("No hay clave TMDB almacenada.")
                gen_after = self._vault.app_generation
                if gen_before == gen_after:
                    return TmdbSnapshot(key=key, generation=gen_before)
            raise TmdbSnapshotStaleError(
                "La bóveda cambió durante la lectura; reintenta la operación."
            )

    # ------------------------------------------------------------------
    # Escritura
    # ------------------------------------------------------------------
    @staticmethod
    def _validate(raw: object) -> str:
        if not isinstance(raw, str):
            raise VaultError("La clave TMDB debe ser una cadena de texto.")
        cleaned = raw.strip()
        if not cleaned:
            raise VaultError("La clave TMDB no puede estar vacía.")
        if len(cleaned) > MAX_KEY_LENGTH:
            raise VaultError("La clave TMDB excede la longitud máxima.")
        # Sin espacios internos ni controles: una clave así solo puede
        # fallar como genérico "error de red" en el header. Se rechaza
        # al guardar, donde el usuario puede corregirla.
        import re as _re

        if not _re.fullmatch(r"[A-Za-z0-9._-]+", cleaned):
            raise VaultError("La clave TMDB contiene caracteres no válidos.")
        return cleaned

    def set_key(self, raw: str) -> None:
        """Valida, guarda y verifica por relectura.

        Lanza ``VaultLockedError`` si bloqueada, ``VaultError`` si la clave
        es inválida o si la persistencia falla (en ese caso no hay falso
        éxito: la excepción propaga y la generación no avanza; el propio
        ``VaultManager`` la avanza solo tras guardar con éxito).
        """
        cleaned = self._validate(raw)
        with self._lock:
            self._vault.set_tmdb_api_key(cleaned)
            check = self._vault.get_tmdb_api_key()
            if check != cleaned:
                raise VaultError("No se pudo verificar la clave TMDB guardada.")

    def delete_key(self) -> bool:
        """Elimina la clave. Retorna True si existía.

        Lanza ``VaultLockedError`` si bloqueada. La generación avanza
        siempre que la operación tenga éxito, exista o no clave previa
        (el bump vive en ``VaultManager.delete_tmdb_api_key`` bajo la
        compuerta de persistencia, Fase 2C/H4), para invalidar snapshots
        entregados antes del borrado.
        """
        with self._lock:
            return self._vault.delete_tmdb_api_key()

    def persist_if_fresh(self, generation: int, fn) -> bool:
        """Ejecuta ``fn()`` solo si la generación sigue vigente (Fase 2C, H4).

        Comprobación (desbloqueo + generación) y ejecución atómicas bajo
        la compuerta de ``VaultManager`` frente a ``lock()``, rotaciones,
        eliminaciones y limpiezas. ``fn`` debe limitarse a persistencia
        local rápida (caché, ficheros); nunca red. Devuelve True si se
        ejecutó, False si se descartó. No retiene la clave ni bloquea
        durante red.
        """
        return self._vault.run_if_generation_current(generation, fn)

    # ------------------------------------------------------------------
    # Limpieza
    # ------------------------------------------------------------------
    def clear_memory(self) -> None:
        """Invalida la generación en todas las instancias asociadas.

        No borra la clave persistida en la bóveda; solo impide que
        snapshots anteriores se consideren vigentes. Llamar al cerrar
        Ocio y al apagar la app (el propio ``lock()`` ya invalida, sin
        necesidad de llamada manual previa). No falla nunca por estado
        de la bóveda.
        """
        self._vault.invalidate_app_generations()
