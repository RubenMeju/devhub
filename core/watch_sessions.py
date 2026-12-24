"""Registro de sesiones de visionado (Fase A).

Módulo puro: sin Qt, sin hilos, sin red. Solo ``pathlib``/``json``/``os``.

Formato (una línea JSON por sesión, append-only) en
``core.config.WATCH_SESSIONS_FILE`` (``watch_sessions.jsonl``):

- ``v``: versión de esquema (``1``).
- ``path``, ``title``, ``kind`` (``"movie"``|``"series"``|``"music"``;
  la música ya no abre sesiones desde el reproductor, pero el kind se
  conserva para que las estadísticas puedan excluirla si llegara).
- ``show`` (solo series: título de la serie), ``season``, ``episode``.
- ``started_at``: ISO 8601 con offset local. ``date``: ``YYYY-MM-DD`` local.
- ``seconds_played``: segundos reales reproducidos (``int``, suelo).

Regla de acumulación (:class:`SessionTracker.feed`): solo suma mientras
``is_playing`` es verdadero Y la posición avanza de forma coherente con
el reloj real, es decir ``0 <= dpos_ms <= dt_s*1000*1.5 + 1500``. El
factor ``1.5x`` absorbe el jitter de los timers del backend y el margen
absoluto de ``1500 ms`` cubre entregas agrupadas de ``positionChanged``.
Todo lo demás (pausa, seek adelante/atrás, rebuffering con posición
congelada, ecos transitorios, reloj detenido) re-baselina sin sumar.

Rotación (:func:`maybe_rotate`): si el fichero supera ``max_bytes``
(10 MiB), se archiva renombrándolo a
``watch_sessions.AAAA-MM-DD-HHMMSS.jsonl`` en el mismo directorio y se
empieza uno nuevo. Nunca se borra nada.
"""

from __future__ import annotations

import json
import logging
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1

#: Segundos mínimos para persistir una sesión.
MIN_SESSION_SECONDS = 10.0

#: Minutos de visionado para que un día cuente como activo (Fase B).
ACTIVE_DAY_MINUTES = 10.0

#: Tamaño a partir del cual se archiva el jsonl (sin borrar datos).
ROTATE_MAX_BYTES = 10 * 1024 * 1024

#: Tolerancia de coherencia posición/reloj (ver docstring del módulo).
_COHERENCE_RATIO = 1.5
_COHERENCE_MARGIN_MS = 1500.0

_SUBTITLE_RE = re.compile(r"^[Ss](\d{1,2})[Ee](\d{1,3})\b")


class SessionTracker:
    """Acumula tiempo realmente reproducido. Puro y testeable.

    Uso: ``feed(position_ms, is_playing, now_monotonic)`` con cada
    ``positionChanged``/``playbackStateChanged``; ``finalize(meta)``
    construye el registro (o ``None`` si < 10 s).
    """

    def __init__(self) -> None:
        self._last_pos_ms: int | None = None
        self._last_now: float | None = None
        self._total_s = 0.0

    def feed(
        self,
        position_ms: int | None,
        is_playing: bool,
        now_monotonic: float,
    ) -> float:
        """Alimenta una muestra. Devuelve los segundos sumados (0 si no)."""
        try:
            now = float(now_monotonic)
        except (TypeError, ValueError):
            return 0.0
        if not is_playing:
            # Pausa/detención: re-baselinar para no contar el hueco.
            try:
                self._last_pos_ms = (
                    int(position_ms) if position_ms is not None else None
                )
            except (TypeError, ValueError):
                self._last_pos_ms = None
            self._last_now = now
            return 0.0
        try:
            pos = int(position_ms) if position_ms is not None else None
        except (TypeError, ValueError):
            pos = None
        if pos is None or pos < 0:
            return 0.0
        last_pos = self._last_pos_ms
        last_now = self._last_now
        self._last_pos_ms = pos
        self._last_now = now
        if last_pos is None or last_now is None:
            return 0.0  # primera muestra: solo establece la base.
        dt_s = now - float(last_now)
        if dt_s <= 0:
            return 0.0
        dpos_ms = pos - int(last_pos)
        if dpos_ms < 0:
            return 0.0  # seek atrás: no suma.
        allowed_ms = dt_s * 1000.0 * _COHERENCE_RATIO + _COHERENCE_MARGIN_MS
        if float(dpos_ms) > allowed_ms:
            return 0.0  # seek adelante o salto: no suma.
        added = float(dpos_ms) / 1000.0
        self._total_s += added
        return added

    def seconds(self) -> float:
        """Segundos acumulados hasta ahora."""
        return float(self._total_s)

    def reset(self) -> None:
        """Reinicia acumulado y base (nuevo segmento, misma sesión)."""
        self._last_pos_ms = None
        self._last_now = None
        self._total_s = 0.0

    def finalize(self, meta: dict[str, Any] | None) -> dict[str, Any] | None:
        """Construye el registro o ``None`` si dura < 10 s. No hace I/O."""
        total = float(self._total_s)
        if total < MIN_SESSION_SECONDS:
            return None
        base = dict(meta or {})
        record = {
            "v": SCHEMA_VERSION,
            "path": str(base.get("path") or ""),
            "title": str(base.get("title") or ""),
            "kind": str(base.get("kind") or "movie"),
            "show": base.get("show"),
            "season": base.get("season"),
            "episode": base.get("episode"),
            "started_at": str(base.get("started_at") or ""),
            "date": str(base.get("date") or ""),
            "seconds_played": int(total),
        }
        if not record["path"] or not record["started_at"] or not record["date"]:
            return None
        return record


def build_session_meta(
    item: dict[str, Any] | None,
    started_at_iso: str,
    date_str: str,
) -> dict[str, Any]:
    """Meta de sesión desde el item del reproductor (sin I/O).

    Series: ``show`` = título de la serie; ``season``/``episode`` se
    extraen de ``episode_label``/``subtitle`` (``S08E04 ...``). Si no se
    pueden parsear quedan a ``None`` (nunca se inventan).
    """
    item = item or {}
    kind = str(item.get("kind") or "movie")
    title = str(item.get("title") or "")
    label = str(item.get("episode_label") or item.get("subtitle") or "")
    season: int | None = None
    episode: int | None = None
    try:
        match = _SUBTITLE_RE.match(label.strip())
        if match:
            season = int(match.group(1))
            episode = int(match.group(2))
    except (TypeError, ValueError):
        season = None
        episode = None
    return {
        "path": str(item.get("path") or ""),
        "title": title,
        "kind": kind if kind in ("movie", "series", "music") else "movie",
        "show": title if kind == "series" else None,
        "season": season,
        "episode": episode,
        "started_at": str(started_at_iso or ""),
        "date": str(date_str or ""),
    }


def _default_path() -> Path:
    from core.config import WATCH_SESSIONS_FILE

    return Path(WATCH_SESSIONS_FILE)


def maybe_rotate(
    path: Path | str | None = None,
    max_bytes: int = ROTATE_MAX_BYTES,
) -> Path | None:
    """Archiva el jsonl si supera ``max_bytes``. Nunca borra, nunca lanza."""
    try:
        target = Path(path) if path is not None else _default_path()
        try:
            size = target.stat().st_size
        except OSError:
            return None
        if size <= max_bytes:
            return None
        stamp = datetime.now().astimezone().strftime("%Y-%m-%d-%H%M%S")
        archived = target.with_name(f"watch_sessions.{stamp}.jsonl")
        try:
            target.rename(archived)
        except OSError:
            return None
        # Durabilidad del rename ante pérdida de energía (Fase 1).
        try:
            from core.filelock import fsync_parent_dir

            fsync_parent_dir(target.parent)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/watch_sessions.py:<módulo> fallo ignorado: %r", exc)
        return archived
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/watch_sessions.py:<módulo> fallo ignorado: %r", exc)
        return None


def _ends_without_newline(target: Path) -> bool:
    """True si el fichero existe y su último byte no es ``\\n``.

    Un crash a mitad de escritura puede dejar una línea parcial sin
    salto; el siguiente append pegaría su JSON al fragmento y el
    lector perdería ambos registros. Detectarlo permite anteponer el
    salto que falta antes de escribir (reparación, Fase 1).
    """
    try:
        with open(target, "rb") as handle:
            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0:
                return False
            handle.seek(-1, os.SEEK_END)
            return handle.read(1) != b"\n"
    except OSError:
        return False


def append_session(
    record: dict[str, Any] | None,
    path: Path | str | None = None,
) -> bool:
    """Añade una línea JSON (append bajo lock). Nunca lanza; ``False`` si falla."""
    if not record:
        return False
    try:
        target = Path(path) if path is not None else _default_path()
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/watch_sessions.py:<módulo> fallo ignorado: %r", exc)
        return False
    try:
        from core.filelock import file_lock, fsync_parent_dir

        # Lock de fichero (Fase 1): serializa appends entre procesos y
        # protege rotación+escritura como unidad. La instancia única ya
        # lo mitigaba, pero tests/procesos paralelos podían entrelazar.
        with file_lock(str(target) + ".lock"):
            try:
                maybe_rotate(target)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("core/watch_sessions.py:<módulo> fallo ignorado: %r", exc)
            existed = target.exists()
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
            except OSError:
                return False
            line = json.dumps(record, ensure_ascii=False)
            prefix = "\n" if (existed and _ends_without_newline(target)) else ""
            try:
                with open(target, "a", encoding="utf-8") as handle:
                    handle.write(prefix + line + "\n")
                    try:
                        handle.flush()
                        os.fsync(handle.fileno())
                    except OSError:
                        pass
            except OSError:
                logger.warning("watch_sessions: append falló para %s", target)
                return False
            if not existed:
                # Solo al crear: 0600 en Linux, ACL solo-usuario en Windows.
                try:
                    from core.platform_utils import secure_vault_file

                    secure_vault_file(target)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("core/watch_sessions.py:<módulo> fallo ignorado: %r", exc)
                # Durabilidad del nombre/ruta recién creado (Fase 1).
                try:
                    fsync_parent_dir(target.parent)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("core/watch_sessions.py:<módulo> fallo ignorado: %r", exc)
            return True
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/watch_sessions.py:<módulo> fallo ignorado: %r", exc)
        return False


def _archived_paths(target: Path) -> list[Path]:
    """Ficheros archivados por rotación (``base.AAAA-MM-DD-HHMMSS.jsonl``)."""
    try:
        pattern = f"{target.stem}.*{target.suffix}"
        return sorted(
            candidate
            for candidate in target.parent.glob(pattern)
            if candidate != target and candidate.is_file()
        )
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/watch_sessions.py:_archived_paths fallo ignorado: %r", exc)
        return []


def read_sessions(
    path: Path | str | None = None,
    include_archived: bool = True,
) -> list[dict[str, Any]]:
    """Lee sesiones ignorando líneas corruptas. Nunca lanza.

    Incluye por defecto los ficheros archivados por rotación para que
    las estadísticas no pierdan histórico al superar ``ROTATE_MAX_BYTES``.
    """
    try:
        target = Path(path) if path is not None else _default_path()
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/watch_sessions.py:<módulo> fallo ignorado: %r", exc)
        return []
    sources = [target]
    if include_archived:
        sources.extend(_archived_paths(target))
    sessions: list[dict[str, Any]] = []
    lines: list[str] = []
    for source in sources:
        try:
            with open(source, encoding="utf-8") as handle:
                lines.extend(handle.readlines())
        except OSError:
            continue
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/watch_sessions.py:<módulo> fallo ignorado: %r", exc)
            continue
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except (ValueError, TypeError):
            continue
        if not isinstance(obj, dict):
            continue
        try:
            seconds = int(obj.get("seconds_played") or 0)
        except (TypeError, ValueError):
            continue
        if seconds <= 0:
            continue
        date = str(obj.get("date") or "")
        started = str(obj.get("started_at") or "")
        if not date or not started:
            continue
        sessions.append(
            {
                "v": obj.get("v", 1),
                "path": str(obj.get("path") or ""),
                "title": str(obj.get("title") or ""),
                "kind": str(obj.get("kind") or "movie"),
                "show": obj.get("show"),
                "season": obj.get("season"),
                "episode": obj.get("episode"),
                "started_at": started,
                "date": date,
                "seconds_played": seconds,
            }
        )
    return sessions
