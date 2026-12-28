"""Estado de la cola musical: único dueño de los invariantes.

Antes, la cola eran 10 atributos sueltos en OcioTab y cada método
debía mantener a mano invariantes como «invalidar la permutación
shuffle al mutar la cola» o «la pila de anterior sigue a la cola
al quitar/reordenar» — y se rompieron varias veces (hay
comentarios históricos en ui/ocio_music). Aquí viven juntos y las
transiciones estructurales son métodos. La clase es pura (sin
Qt): el mixin delega el estado aquí y conserva la sincronización
de UI (panel, mini, toasts, reproducir).

El mixin expone los nombres históricos como propiedades sobre
esta clase (`_music_queue`, `_music_queue_pos`, ...), así que
tests y código externo que asignan esos atributos siguen
funcionando sin cambios.
"""

from __future__ import annotations

import logging
import random
import time
from pathlib import Path
from typing import Any

from core.music_schema import is_int_no_bool

logger = logging.getLogger(__name__)


class MusicQueueState:
    """Cola + posición + shuffle + historial + caché de existencia."""

    def __init__(self) -> None:
        self.queue: list[dict[str, Any]] = []
        self.pos: int = -1
        self.active: bool = False
        self.shuffle_order: list[int] | None = None
        self.detached_pos: int | None = None
        self.play_history: list[int] = []
        self.exists_cache: dict[str, tuple[float, bool]] = {}
        self.repeat: str = "off"
        self.shuffle: bool = False
        self.ambient: bool = True

    # -- lectura básica -------------------------------------------------
    def pos_int(self) -> int:
        try:
            return int(self.pos) if self.pos is not None else -1
        except (TypeError, ValueError):
            return -1

    def path_exists(self, path: str) -> bool:
        """Existencia en disco con caché TTL de 30 s (acotada).

        Sin esto, reproducir un artista/álbum en NAS/red hacía
        cientos de ``stat()`` síncronos al filtrar la cola.
        Durante la ventana TTL una pista recién borrada «parece»
        existir; se resuelve al abrir (la cola salta borradas
        perezosamente y ``_play_item`` avisa si ya no está).
        """
        try:
            key = str(path or "")
            if not key:
                return False
            now = time.monotonic()
            hit = self.exists_cache.get(key)
            if hit is not None:
                checked_at, exists = hit
                if now - checked_at < 30.0:
                    return bool(exists)
            exists = Path(key).is_file()
            self.exists_cache[key] = (now, bool(exists))
            if len(self.exists_cache) > 8192:
                # Acotar: sin poda, la caché crecía toda la sesión
                # (TTL de 30 s pero sin expiración real). Se conservan
                # solo las entradas aún vigentes.
                fresh = {
                    k: v for k, v in self.exists_cache.items()
                    if now - v[0] < 30.0
                }
                self.exists_cache.clear()
                self.exists_cache.update(fresh)
            return bool(exists)
        except Exception:  # noqa: BLE001 - nunca lanza: sin existencia si falla
            return False

    def track_exists(self, track: Any) -> bool:
        try:
            path = str(track.get("path") or "") if isinstance(track, dict) else ""
            return self.path_exists(path)
        except Exception:  # noqa: BLE001 - nunca lanza
            return False

    # -- historial «anterior» -------------------------------------------
    def note_played(self, index: int) -> None:
        """Anota una reproducción en la pila de «anterior» (acotada)."""
        try:
            idx = int(index)
        except (TypeError, ValueError):
            return
        hist = self.play_history
        if not isinstance(hist, list):
            hist = []
            self.play_history = hist
        if not hist or hist[-1] != idx:
            hist.append(idx)
            del hist[:-200]

    def reset_history(self) -> None:
        try:
            self.play_history.clear()
        except Exception:  # noqa: BLE001 - sin pila si no es lista
            self.play_history = []

    def prev_from_history(self) -> int | None:
        """«Anterior» SEGÚN LO ESCUCHADO (no el orden): consume la pila.

        Descarta la pista actual y devuelve la anterior reproducida
        que siga en la cola y en disco. Solo si la cima de la pila
        es la posición actual (invariante mantenido al reproducir);
        en caso contrario el llamante cae al orden efectivo.
        """
        hist = self.play_history
        pos = self.pos_int()
        if not isinstance(hist, list) or len(hist) < 2 or hist[-1] != pos:
            return None
        queue = self.queue
        hist.pop()
        while hist:
            cand = hist[-1]
            if 0 <= cand < len(queue) and self.track_exists(queue[cand]):
                return cand
            hist.pop()
        return None

    # -- orden efectivo y navegación -------------------------------------
    def effective_order(self, shuffle_enabled: bool) -> list[int]:
        """Orden de reproducción: secuencial o permutación shuffle."""
        queue = self.queue
        n = len(queue)
        if n == 0:
            return []
        if not shuffle_enabled:
            return list(range(n))
        order: list[int] = list(self.shuffle_order or [])
        valid = (
            isinstance(order, list)
            and len(order) == n
            and set(order) == set(range(n))
        )
        if not valid:
            order = list(range(n))
            random.shuffle(order)
            # La pista actual primero: al activar shuffle a mitad de
            # cola, «siguiente» recorre el resto sin repetirla.
            cur_i = self.pos_int()
            if cur_i in order:
                order.remove(cur_i)
                order.insert(0, cur_i)
            self.shuffle_order = list(order)
        return list(order)

    def walk(
        self,
        direction: int,
        from_pos: int | None,
        *,
        shuffle_enabled: bool,
        repeat_mode: str,
    ) -> int | None:
        """Siguiente (+1) / anterior (−1) en el orden efectivo.

        Salta archivos ausentes; repeat "all" envuelve al extremo
        opuesto. Repeat "one" se trata como "off" (lo resuelve el
        fin de tema). El llamante (mixin) envuelve en try → None.
        """
        if not self.active or not self.queue:
            return None
        queue = self.queue
        cur = self.pos_int() if from_pos is None else int(from_pos)
        order = self.effective_order(shuffle_enabled)
        if direction >= 0:
            candidates = (
                order[order.index(cur) + 1:] if cur in order else list(order))
            wrap = list(order)
        else:
            if cur in order:
                start = order.index(cur) - 1
                candidates = (
                    list(reversed(order[: start + 1])) if start >= 0 else [])
            else:
                candidates = list(reversed(order))
            wrap = list(reversed(order))
        for idx in candidates:
            if 0 <= idx < len(queue) and self.track_exists(queue[idx]):
                return idx
        if repeat_mode == "all":
            for idx in wrap:
                if 0 <= idx < len(queue) and self.track_exists(queue[idx]):
                    return idx
        return None

    def has_nav(
        self, *, shuffle_enabled: bool, repeat_mode: str,
    ) -> tuple[bool, bool]:
        """(hay siguiente, hay anterior) según el orden EFECTIVO.

        Sin tocar disco: solo posición en la permutación/orden
        secuencial y repeat-all. La existencia real la valida el
        avance al pulsar.
        """
        if not self.active or not self.queue:
            return False, False
        order = self.effective_order(shuffle_enabled)
        if not order:
            return False, False
        pos = self.pos_int()
        repeat_all = repeat_mode == "all"
        if pos in order:
            idx = order.index(pos)
            return (
                bool(idx + 1 < len(order) or repeat_all),
                bool(idx > 0 or repeat_all),
            )
        return bool(order), bool(order)

    # -- transiciones estructurales --------------------------------------
    def start(
        self, tracks: Any, pos: int = 0,
    ) -> dict[str, Any] | None:
        """Cola nueva: reemplaza todo, historial fresco.

        Devuelve la pista a reproducir (copia de ``queue[pos]``)
        o ``None`` si no hay pistas utilizables.
        """
        queue = [dict(t) for t in (tracks or []) if isinstance(t, dict)]
        if not queue:
            return None
        try:
            start = int(pos)
        except (TypeError, ValueError):
            start = 0
        start = max(0, min(start, len(queue) - 1))
        self.queue = queue
        self.pos = start
        self.active = True
        self.shuffle_order = None
        self.detached_pos = None
        self.play_history = []
        self.note_played(start)
        return dict(queue[start])

    # -- posicionamiento (única puerta de escritura de ``pos``) --------
    def go_to(
        self, idx: int, *, note: bool = True, activate: bool = False,
        clear_detached: bool = False,
    ) -> bool:
        """Mueve la posición a ``idx`` manteniendo los invariantes.

        Antes, cada call-site (gapless, EOF, anterior, salto, avance)
        escribía ``pos``/``active``/``detached_pos`` a pelo y anotaba
        el historial a mano — exactamente los bugs que esta clase
        existe para evitar. Devuelve False si ``idx`` no vale.
        """
        try:
            target = int(idx)
        except (TypeError, ValueError):
            return False
        if not (0 <= target < len(self.queue)):
            return False
        self.pos = target
        if activate:
            self.active = True
        if clear_detached:
            self.detached_pos = None
        if note:
            self.note_played(target)
        return True

    def deactivate(self) -> None:
        """Marca la cola inactiva (``pos = -1``); no toca lo demás."""
        self.active = False
        self.pos = -1

    def take_detached(self) -> int | None:
        """Lee y limpia ``detached_pos`` (consumo en el EOF)."""
        detached = self.detached_pos
        self.detached_pos = None
        return detached if is_int_no_bool(detached) else None

    def remove_at(self, idx: int) -> bool:
        """Quita la pista ``idx``; la que suena no se detiene.

        Si era la actual, queda «desacoplada» (sigue sonando hasta
        el final) y su sucesora ocupa el hueco: el EOF la
        reproducirá a ella (posición en ``detached_pos``).
        """
        queue = self.queue
        if not (0 <= idx < len(queue)):
            return False
        queue.pop(idx)
        # La permutación shuffle era de la cola anterior: descartar
        # (si luego se encola otra, la longitud volvería a coincidir
        # y la permutación vieja parecería válida).
        self.shuffle_order = None
        # La pila de «anterior» sigue a la cola: fuera el índice
        # quitado y recoloca los posteriores.
        try:
            self.play_history = [
                (i - 1 if i > idx else i)
                for i in self.play_history
                if i != idx
            ]
        except (TypeError, ValueError) as exc:
            # Lógica propia sobre datos propios: si la pila está
            # corrupta es un bug nuestro, no del usuario/disco
            # (estratificación F0: visible en warning, no debug).
            # Reset consistente: conservar índices viejos tras el
            # pop apuntaría a pistas equivocadas.
            logger.warning(
                "ui/music_queue_state.py:remove_at play_history corrupta, se reinicia: %r", exc,
            )
            self.play_history = []
        pos = self.pos_int()
        detached = self.detached_pos
        if not queue:
            self.active = False
            self.pos = -1
            self.detached_pos = None
        elif idx < pos:
            self.pos = pos - 1
            if isinstance(detached, int) and idx < detached:
                self.detached_pos = detached - 1
        elif idx == pos:
            if idx < len(queue):
                self.pos = idx
                self.detached_pos = idx
            else:
                self.pos = len(queue) - 1
                self.detached_pos = None
        elif isinstance(detached, int) and idx == detached:
            # Se quita también la sucesora de la desacoplada: la que
            # ocupe el hueco (si queda alguien) será la siguiente.
            self.detached_pos = idx if idx < len(queue) else None
        return True

    def reorder(self, order: Any) -> bool:
        """Permutación arrastrada (``order[i]`` = índice viejo en ``i``).

        La pista actual se sigue por identidad (nueva posición = su
        sitio en la permutación) y el shuffle se invalida. False si
        la permutación no cuadra con la cola.
        """
        queue = self.queue
        if not queue:
            return False
        try:
            new_order = [int(i) for i in (order or [])]
        except (TypeError, ValueError):
            return False
        if sorted(new_order) != list(range(len(queue))):
            return False
        old_pos = self.pos_int()
        self.queue = [dict(queue[i]) for i in new_order]
        if 0 <= old_pos < len(queue):
            self.pos = new_order.index(old_pos)
        self.shuffle_order = None
        self.detached_pos = None
        try:
            inverse = {old: new for new, old in enumerate(new_order)}
            self.play_history = [
                inverse[i] for i in self.play_history if i in inverse
            ]
        except (KeyError, TypeError, ValueError) as exc:
            # Idem remove_at: estado propio corrupto = bug nuestro.
            logger.warning(
                "ui/music_queue_state.py:reorder play_history corrupta, se reinicia: %r", exc,
            )
            self.play_history = []
        return True

    def clear(self) -> None:
        """Deja solo la canción actual (o la cola vacía si no hay)."""
        queue = self.queue
        pos = self.pos_int()
        if queue and 0 <= pos < len(queue):
            self.queue = [dict(queue[pos])]
            self.pos = 0
            self.active = True
        else:
            self.queue = []
            self.pos = -1
            self.active = False
        self.shuffle_order = None
        self.detached_pos = None
        self.play_history = []
        if self.queue:
            self.note_played(0)
