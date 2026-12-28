"""Scrobbling a ListenBrainz: token en bóveda, cola persistente y worker.

Diseño (sin dependencias nuevas: solo ``urllib`` de la stdlib):

- El token de usuario vive cifrado en la bóveda (``app_data``
  ``["listenbrainz"]["token"]``, vía los métodos espejo de TMDB en
  ``VaultManager`` + :class:`ListenBrainzKeyStore`).
- Los envíos (``playing_now`` y listens) nunca tocan la red en el
  hilo GUI: se encolan y los procesa un hilo daemon propio, al estilo
  de la cola de guardados del historial (``media_manager``).
- Los listens pendientes se persisten en ``DATA_DIR`` (JSON acotado
  a 500) para sobrevivir reinicios y cortes de red; ante fallos
  transitorios se reintentan con backoff y enfriamiento, sin perder
  nada ni bloquear la reproducción. Si la bóveda está bloqueada, el
  worker espera (los listens quedan en disco).
- Nunca lanza hacia el llamante: todo fallo es log + descarte o
  reintento acotado, jamás una interrupción de la reproducción.

Regla clásica de scrobble (la aplica el llamante, aquí helpers):
una escucha cuenta al llegar al 50 % de la pista o a los 240 s
(lo primero), solo en pistas de >= 30 s.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

from core.music_schema import visible_artist

logger = logging.getLogger(__name__)

LISTENBRAINZ_API = "https://api.listenbrainz.org/1"
_SUBMIT_URL = LISTENBRAINZ_API + "/submit-listens"
_VALIDATE_URL = LISTENBRAINZ_API + "/validate-token"

MAX_QUEUE_ENTRIES = 500
_MAX_TOKEN_LENGTH = 512
_TOKEN_RE = re.compile(r"[A-Za-z0-9._-]+")

# Atajo de tipos del remitente inyectable (tests): (token, payload) -> bool.
Sender = Callable[[str, dict[str, Any]], bool]


def _default_queue_path() -> Path:
    from core.config import DATA_DIR

    return Path(DATA_DIR) / "listenbrainz_queue.json"


def _normalize_track(track: dict[str, Any]) -> dict[str, Any] | None:
    """Extrae artist/title/album de una pista; None si falta lo esencial."""
    try:
        if not isinstance(track, dict):
            return None
        title = str(track.get("title") or "").strip()
        # Cascada única (core.music_schema): misma que ve el usuario.
        artist = visible_artist(track)
        if not title or not artist:
            return None
        return {
            "artist": artist,
            "title": title,
            "album": str(track.get("album") or "").strip(),
        }
    except Exception:  # noqa: BLE001 - pista ilegible = sin envío
        return None


def _listen_payload(
    entries: list[dict[str, Any]], *, playing_now: bool
) -> dict[str, Any]:
    """Construye el cuerpo de ``/submit-listens`` (ListenBrainz API)."""
    payload: list[dict[str, Any]] = []
    for entry in entries:
        metadata: dict[str, Any] = {
            "artist_name": entry["artist"],
            "track_name": entry["title"],
            "music_service": "DevHub",
        }
        if entry.get("album"):
            metadata["release_name"] = entry["album"]
        listen: dict[str, Any] = {"track_metadata": metadata}
        if not playing_now:
            listen["listened_at"] = int(entry["listened_at"])
        payload.append(listen)
    return {
        "listen_type": "playing_now" if playing_now else "single",
        "payload": payload,
    }


def _http_send(token: str, payload: dict[str, Any], *, timeout: float = 10.0) -> bool:
    """POST a ListenBrainz. True si aceptó (2xx); False ante cualquier fallo."""
    try:
        body = json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(  # noqa: S310 - URL constante HTTPS de ListenBrainz
            _SUBMIT_URL,
            data=body,
            method="POST",
            headers={
                "Authorization": f"Token {token}",
                "Content-Type": "application/json",
            },
        )
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - URL constante HTTPS de ListenBrainz
            return 200 <= int(getattr(response, "status", 0)) < 300
    except Exception as exc:  # noqa: BLE001 - red caída = False, reintento luego
        logger.debug("core/scrobbler.py:_http_send fallo ignorado: %r", exc)
        return False


def validate_listenbrainz_token(
    token: str, *, timeout: float = 8.0, opener: Any = None
) -> tuple[bool, str]:
    """Valida un token contra ListenBrainz. Devuelve (válido, usuario_o_motivo).

    Sin red o con token inválido devuelve ``(False, motivo)`` sin
    lanzar. ``opener`` inyectable para tests (callable url→response).
    """
    cleaned = str(token or "").strip()
    if not cleaned:
        return False, "Token vacío."
    url = f"{_VALIDATE_URL}?token={urllib.parse.quote(cleaned)}"
    try:
        open_fn = opener or (lambda u: urllib.request.urlopen(u, timeout=timeout))  # noqa: S310 - URL constante HTTPS de ListenBrainz
        with open_fn(url) as response:
            data = json.loads(response.read().decode("utf-8", errors="ignore"))
        if isinstance(data, dict) and data.get("valid"):
            return True, str(data.get("user_name") or "")
        return False, "ListenBrainz no reconoce este token."
    except urllib.error.HTTPError as exc:
        return False, f"ListenBrainz respondió HTTP {exc.code}."
    except Exception as exc:  # noqa: BLE001 - nunca lanza
        logger.debug("core/scrobbler.py:validate fallo ignorado: %r", exc)
        return False, "No se pudo contactar con ListenBrainz."


class ListenBrainzKeyStore:
    """Acceso controlado al token de ListenBrainz guardado en la bóveda.

    Espejo mínimo de ``TmdbKeyStore``: no retiene el token (cada
    lectura va a la bóveda), valida el formato al guardar y nunca
    incluye el valor en los mensajes de error.
    """

    def __init__(self, vault: Any):
        self._vault = vault
        self._lock = threading.Lock()

    @property
    def vault(self) -> Any:
        """El VaultManager asociado (solo lectura, para verificar identidad)."""
        return self._vault

    @property
    def is_available(self) -> bool:
        """True si la bóveda está desbloqueada (el token puede o no existir)."""
        try:
            return bool(self._vault.is_unlocked)
        except Exception:  # noqa: BLE001 - sin bóveda usable = no disponible
            return False

    def has_token(self) -> bool:
        """True si existe token. False si bloqueada (sin lanzar)."""
        try:
            with self._lock:
                return bool(self._vault.has_listenbrainz_token())
        except Exception:  # noqa: BLE001 - bloqueada/ilegible = sin token
            return False

    def get_token(self) -> str | None:
        """El token vigente, o None si no hay/bóveda bloqueada. Nunca lanza."""
        try:
            with self._lock:
                if not self._vault.is_unlocked:
                    return None
                return self._vault.get_listenbrainz_token()
        except Exception as exc:  # noqa: BLE001 - nunca lanza hacia el player
            logger.debug("core/scrobbler.py:get_token fallo ignorado: %r", exc)
            return None

    @staticmethod
    def _validate(raw: object) -> str:
        if not isinstance(raw, str):
            raise ValueError("El token debe ser una cadena de texto.")
        cleaned = raw.strip()
        if not cleaned:
            raise ValueError("El token no puede estar vacío.")
        if len(cleaned) > _MAX_TOKEN_LENGTH:
            raise ValueError("El token excede la longitud máxima.")
        if not _TOKEN_RE.fullmatch(cleaned):
            raise ValueError("El token contiene caracteres no válidos.")
        return cleaned

    def set_token(self, raw: str) -> None:
        """Valida y guarda el token (lanza ValueError/excepciones de bóveda)."""
        cleaned = self._validate(raw)
        with self._lock:
            self._vault.set_listenbrainz_token(cleaned)

    def delete_token(self) -> bool:
        """Elimina el token. True si existía. Lanza si la bóveda está bloqueada."""
        with self._lock:
            return bool(self._vault.delete_listenbrainz_token())


class Scrobbler:
    """Cola de envíos a ListenBrainz con worker en segundo plano.

    ``submit_now_playing``/``submit_scrobble`` solo encolan (rápidos,
    sin red). El worker envía en lotes de hasta 10 con reintentos y
    enfriamiento; los listens persisten en disco entre sesiones.
    Sin token (o bóveda bloqueada) no envía nada y no pierde lo
    encolado: al desbloquearse/configurarse, drena solo.
    """

    def __init__(
        self,
        key_store: ListenBrainzKeyStore | None,
        *,
        queue_path: str | Path | None = None,
        sender: Sender | None = None,
    ) -> None:
        self._store = key_store
        self._queue_path = Path(queue_path) if queue_path else _default_queue_path()
        self._sender: Sender = sender or _http_send
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._pending_now: list[dict[str, Any]] = []
        self._queue: list[dict[str, Any]] = self._load_queue()

    # -- persistencia de la cola ----------------------------------------

    def _load_queue(self) -> list[dict[str, Any]]:
        try:
            raw = self._queue_path.read_text(encoding="utf-8")
            data = json.loads(raw)
            if isinstance(data, list):
                return [
                    dict(e) for e in data[-MAX_QUEUE_ENTRIES:]
                    if isinstance(e, dict) and e.get("title") and e.get("artist")
                ]
        except FileNotFoundError:
            return []
        except Exception as exc:  # noqa: BLE001 - cola corrupta = empezar vacío
            logger.debug("core/scrobbler.py:_load_queue fallo ignorado: %r", exc)
        return []

    def _save_queue_locked(self) -> None:
        try:
            from core.atomic_write import atomic_write_bytes

            self._queue_path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_bytes(
                self._queue_path,
                json.dumps(self._queue[-MAX_QUEUE_ENTRIES:]).encode("utf-8"),
            )
        except Exception as exc:  # noqa: BLE001 - la cola en memoria sigue viva
            logger.debug("core/scrobbler.py:_save_queue fallo ignorado: %r", exc)

    # -- ciclo de vida ---------------------------------------------------

    def _ensure_thread_locked(self) -> None:
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(
                target=self._worker_loop,
                name="listenbrainz-scrobbler",
                daemon=True,
            )
            self._thread.start()

    def shutdown(self, timeout: float = 2.0) -> None:
        """Detiene el worker (idempotente, sin esperar envíos largos)."""
        try:
            self._stop.set()
            self._wake.set()
            thread = self._thread
            if thread is not None and thread is not threading.current_thread():
                thread.join(timeout=timeout)
        except Exception as exc:  # noqa: BLE001 - nunca lanza al apagar
            logger.debug("core/scrobbler.py:shutdown fallo ignorado: %r", exc)

    # -- API de envío ----------------------------------------------------

    def submit_now_playing(self, track: dict[str, Any]) -> None:
        """Avisa «sonando ahora» (fire-and-forget, sin persistir)."""
        try:
            entry = _normalize_track(track)
            if entry is None:
                return
            with self._lock:
                self._ensure_thread_locked()
                self._pending_now.append(entry)
            self._wake.set()
        except Exception as exc:  # noqa: BLE001 - nunca bloquea la reproducción
            logger.debug("core/scrobbler.py:submit_now_playing fallo ignorado: %r", exc)

    def submit_scrobble(self, track: dict[str, Any], listened_at: float) -> None:
        """Encola una escucha completada (persistente, sobrevive reinicios)."""
        try:
            entry = _normalize_track(track)
            if entry is None:
                return
            entry["listened_at"] = int(listened_at)
            with self._lock:
                self._ensure_thread_locked()
                self._queue.append(entry)
                if len(self._queue) > MAX_QUEUE_ENTRIES:
                    self._queue = self._queue[-MAX_QUEUE_ENTRIES:]
                self._save_queue_locked()
            self._wake.set()
        except Exception as exc:  # noqa: BLE001 - nunca bloquea la reproducción
            logger.debug("core/scrobbler.py:submit_scrobble fallo ignorado: %r", exc)

    def pending_count(self) -> int:
        """Escuchas persistidas aún no enviadas (diagnóstico/tests)."""
        with self._lock:
            return len(self._queue)

    # -- worker -----------------------------------------------------------

    def _current_token(self) -> str | None:
        try:
            if self._store is None:
                return None
            return self._store.get_token()
        except Exception:  # noqa: BLE001 - sin token = esperar sin perder
            return None

    def _send_with_retries(self, token: str, payload: dict[str, Any]) -> bool:
        attempts = 0
        while not self._stop.is_set():
            try:
                if self._sender(token, payload):
                    return True
            except Exception as exc:  # noqa: BLE001 - un sender que lanza = fallo más
                logger.debug("core/scrobbler.py:send fallo ignorado: %r", exc)
            attempts += 1
            if attempts >= 3:
                return False
            time.sleep(min(2.0 ** attempts, 9.0))
        return False

    def _worker_loop(self) -> None:
        while not self._stop.is_set():
            self._wake.wait(timeout=1.0)
            self._wake.clear()
            if self._stop.is_set():
                return
            token = self._current_token()
            if not token:
                # Sin token o bóveda bloqueada: no perder nada; el
                # siguiente submit/arranque reintenta (timeout de 1 s
                # del wait mantiene el hilo atento sin girar en vacío).
                continue
            # 1) «Sonando ahora» pendientes (efímeros).
            with self._lock:
                now_batch = list(self._pending_now)
                self._pending_now.clear()
            if now_batch:
                self._send_with_retries(
                    token, _listen_payload(now_batch, playing_now=True))
            # 2) Escuchas persistidas, en lotes pequeños.
            while not self._stop.is_set():
                with self._lock:
                    batch = list(self._queue[:10])
                if not batch:
                    break
                token = self._current_token()
                if not token:
                    break
                if self._send_with_retries(
                        token, _listen_payload(batch, playing_now=False)):
                    with self._lock:
                        del self._queue[: len(batch)]
                        self._save_queue_locked()
                else:
                    # Red caída: enfriamiento largo y reintento del
                    # lote en el siguiente ciclo (nada se descarta).
                    logger.warning(
                        "core/scrobbler.py:envíos pendientes sin éxito; "
                        "se reintentará en segundo plano")
                    time.sleep(30.0)
                    break


def should_scrobble(position_ms: int, duration_ms: int) -> bool:
    """Regla clásica: >=50 % escuchado o 240 s, en pistas de >= 30 s."""
    try:
        if duration_ms < 30000:
            return False
        return position_ms >= min(duration_ms // 2, 240000)
    except Exception:  # noqa: BLE001 - nunca lanza
        return False
