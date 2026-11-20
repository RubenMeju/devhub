"""Mi lista de Ocio (Fase 2A): persistencia local de películas y series.

Independiente del historial y del progreso: ver algo nunca añade nada aquí.
Cada entrada tiene identidad propia inmutable (``entry_id`` UUID); el ancla
canónica es ``(kind, tmdb_id)`` cuando existe TMDB. Las rutas locales son
asociaciones separadas de la identidad: una entrada puede tener varias, el
cambio de ruta no duplica y el archivo ausente no borra (marca
``available=false`` y conserva ``last_seen_path``).

Casos ambiguos (colisión de ``show_key``, mismo ancla TMDB en dos entradas)
nunca se fusionan destructivamente: se conservan y se marcan con ``flags``
para resolución explícita posterior.

Persistencia en ``DATA_DIR/media_mylist.json`` con el patrón seguro del
proyecto: directorio restrictivo, bloqueo de archivo, escritura temporal,
``os.replace`` atómico, ``chmod 0600`` y ``fsync``. Lectura tolerante: si
el fichero falta se parte de vacío; si está corrupto se respalda y se parte
de vacío sin borrar silenciosamente lo recuperable.
"""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from core.filelock import fdopen_owning, file_lock

FORMAT_VERSION = 1
KINDS = ("movie", "series")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _default_path() -> Path:
    from core.config import MEDIA_MYLIST_FILE

    return Path(MEDIA_MYLIST_FILE)


def _norm_path(value: Any) -> str | None:
    try:
        text = str(value or "").strip()
    except Exception:
        return None
    if not text:
        return None
    try:
        return os.path.abspath(os.path.expanduser(text))
    except (OSError, ValueError):
        return None


def _norm_paths(values: Any) -> list[str]:
    out: list[str] = []
    try:
        items = list(values or [])
    except TypeError:
        return out
    for value in items:
        norm = _norm_path(value)
        if norm and norm not in out:
            out.append(norm)
    return out


def _as_tmdb_anchor(kind: str, tmdb_id: Any, tmdb_kind: Any = None) -> dict[str, Any] | None:
    try:
        tid = int(tmdb_id)
    except (TypeError, ValueError):
        return None
    if tid <= 0:
        return None
    tk = str(tmdb_kind or "").strip().lower() or None
    if tk not in (None, "movie", "tv"):
        return None
    if tk is None:
        tk = "tv" if kind == "series" else "movie"
    # Coherencia básica: movie<->movie, series<->tv.
    if (kind == "series") != (tk == "tv"):
        return None
    return {"tmdb_id": tid, "kind": tk}


def _blank_entry(
    kind: str,
    title: str,
    year: Any,
    poster: Any,
    paths: list[str],
    tmdb: dict[str, Any] | None,
    series_key: Any,
) -> dict[str, Any]:
    now = _now_iso()
    available: bool | None = None
    if paths:
        try:
            available = any(os.path.exists(p) for p in paths)
        except (OSError, ValueError):
            available = None
    entry: dict[str, Any] = {
        "entry_id": uuid.uuid4().hex,
        "kind": kind,
        "tmdb": dict(tmdb) if tmdb else None,
        "series_key": str(series_key).strip() or None if series_key else None,
        "snapshot": {
            "title": str(title or "Sin título"),
            "year": year if isinstance(year, int) and not isinstance(year, bool) else None,
            "poster": str(poster) if poster else None,
        },
        "paths": list(paths),
        "preferred_path": paths[0] if paths else None,
        "status": {
            "available": available,
            "last_seen_path": paths[0] if paths and available else None,
            "last_seen_at": now if paths and available else None,
        },
        "flags": {},
        "added_at": now,
    }
    try:
        y = int(year)
        if 1900 <= y <= 2100:
            entry["snapshot"]["year"] = y
    except (TypeError, ValueError):
        pass
    return entry


class MyListStore:
    """Store de Mi lista con RMW atómico bajo doble bloqueo."""

    def __init__(self, path: Path | str | None = None):
        self.path = Path(path) if path is not None else _default_path()
        self._thread_lock = threading.RLock()

    # ------------------------------------------------------------------
    # Bajo nivel: lectura/escritura segura (mismo patrón que MediaManager)
    # ------------------------------------------------------------------
    @contextlib.contextmanager
    def _locked(self):  # type: ignore[no-untyped-def]
        from core.platform_utils import is_windows as _is_win

        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if not _is_win():
            try:
                self.path.parent.chmod(0o700)
            except OSError:
                pass
        with self._thread_lock:
            with file_lock(self.path.with_name(self.path.name + ".lock")):
                yield

    def _read_unlocked(self) -> dict[str, Any]:
        if not self.path.exists():
            return self._empty_document()
        try:
            raw = self.path.read_text(encoding="utf-8")
        except OSError:
            return self._empty_document()
        if not raw.strip():
            return self._empty_document()
        try:
            document = json.loads(raw)
        except json.JSONDecodeError:
            self._backup_corrupt_unlocked()
            return self._empty_document()
        if not isinstance(document, dict) or not isinstance(document.get("items"), list):
            self._backup_corrupt_unlocked()
            return self._empty_document()
        items = [i for i in document["items"] if isinstance(i, dict) and i.get("entry_id")]
        return {
            "version": document.get("version") or FORMAT_VERSION,
            "updated_at": document.get("updated_at") or _now_iso(),
            "items": items,
        }

    def _backup_corrupt_unlocked(self) -> None:
        try:
            backup = self.path.with_name(
                f"{self.path.name}.corrupt.{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')}"
            )
            os.replace(str(self.path), str(backup))
            if os.name != "nt":
                try:
                    os.chmod(backup, 0o600)
                except OSError:
                    pass
        except OSError:
            pass

    def _write_unlocked(self, document: dict[str, Any]) -> None:
        payload = json.dumps(
            {
                "version": FORMAT_VERSION,
                "updated_at": _now_iso(),
                "items": document.get("items", []),
            },
            indent=2,
            ensure_ascii=False,
        ) + "\n"
        descriptor, temporary = tempfile.mkstemp(
            prefix=f".{self.path.name}.", suffix=".tmp", dir=str(self.path.parent)
        )
        try:
            with fdopen_owning(descriptor, "w", encoding="utf-8") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            if os.name != "nt":
                try:
                    os.chmod(temporary, 0o600)
                except OSError:
                    pass
            os.replace(temporary, self.path)
            if os.name != "nt":
                try:
                    self.path.chmod(0o600)
                except OSError:
                    pass
        except BaseException:
            try:
                os.unlink(temporary)
            except OSError:
                pass
            raise

    @staticmethod
    def _empty_document() -> dict[str, Any]:
        return {"version": FORMAT_VERSION, "updated_at": _now_iso(), "items": []}

    # ------------------------------------------------------------------
    # API pública (cada operación es RMW atómico)
    # ------------------------------------------------------------------
    def list_entries(self) -> list[dict[str, Any]]:
        with self._locked():
            return [dict(e) for e in self._read_unlocked()["items"]]

    def get(self, entry_id: str) -> dict[str, Any] | None:
        with self._locked():
            for entry in self._read_unlocked()["items"]:
                if entry.get("entry_id") == entry_id:
                    return dict(entry)
        return None

    def find_by_tmdb(self, kind: str, tmdb_id: Any) -> dict[str, Any] | None:
        try:
            tid = int(tmdb_id)
        except (TypeError, ValueError):
            return None
        with self._locked():
            for entry in self._read_unlocked()["items"]:
                anchor = entry.get("tmdb") or {}
                if entry.get("kind") == kind and anchor.get("tmdb_id") == tid:
                    return dict(entry)
        return None

    def find_by_path(self, path: Any) -> dict[str, Any] | None:
        norm = _norm_path(path)
        if not norm:
            return None
        with self._locked():
            for entry in self._read_unlocked()["items"]:
                if norm in (entry.get("paths") or []):
                    return dict(entry)
        return None

    def add(
        self,
        kind: str,
        title: Any = None,
        year: Any = None,
        poster: Any = None,
        paths: Any = None,
        tmdb_id: Any = None,
        tmdb_kind: Any = None,
        series_key: Any = None,
    ) -> dict[str, Any]:
        """Añade o reutiliza idempotentemente una entrada.

        - Con TMDB válido: la identidad canónica es (kind, tmdb_id); si ya
          existe se fusionan rutas y se refresca el snapshot con lo aportado.
        - Sin TMDB: solo se reutiliza por intersección de rutas. Nunca se
          fusiona por similitud de título ni de ``series_key``: una
          coincidencia de ``series_key`` sin rutas comunes crea una entrada
          nueva marcada con ``possible_duplicate_of``.
        """
        if kind not in KINDS:
            raise ValueError(f"kind debe ser 'movie' o 'series', recibido: {kind!r}")
        new_paths = _norm_paths(paths)
        anchor = _as_tmdb_anchor(kind, tmdb_id, tmdb_kind)
        skey = str(series_key).strip() if series_key else None
        with self._locked():
            document = self._read_unlocked()
            items = document["items"]
            if anchor is not None:
                for entry in items:
                    current = entry.get("tmdb") or {}
                    if entry.get("kind") == kind and current.get("tmdb_id") == anchor["tmdb_id"]:
                        self._merge_into(entry, new_paths, title, year, poster)
                        self._write_unlocked(document)
                        return dict(entry)
            elif new_paths:
                for entry in items:
                    if entry.get("kind") == kind and any(
                        p in (entry.get("paths") or []) for p in new_paths
                    ):
                        self._merge_into(entry, new_paths, title, year, poster)
                        self._write_unlocked(document)
                        return dict(entry)
            entry = _blank_entry(kind, title, year, poster, new_paths, anchor, skey)
            if anchor is None and kind == "series" and skey:
                for other in items:
                    if (
                        other.get("kind") == "series"
                        and (other.get("series_key") or None) == skey
                        and not any(p in (other.get("paths") or []) for p in new_paths)
                    ):
                        entry.setdefault("flags", {})["possible_duplicate_of"] = [
                            other.get("entry_id")
                        ]
                        break
            items.append(entry)
            self._write_unlocked(document)
            return dict(entry)

    @staticmethod
    def _merge_into(
        entry: dict[str, Any], new_paths: list[str], title: Any, year: Any, poster: Any
    ) -> None:
        for path in new_paths:
            if path not in (entry.get("paths") or []):
                entry.setdefault("paths", []).append(path)
        if entry.get("preferred_path") not in (entry.get("paths") or []):
            entry["preferred_path"] = (entry.get("paths") or [None])[0]
        snapshot = entry.setdefault("snapshot", {})
        if title and str(title).strip():
            snapshot["title"] = str(title)
        try:
            y = int(year) if year is not None else None
            if y is not None and 1900 <= y <= 2100:
                snapshot["year"] = y
        except (TypeError, ValueError):
            pass
        if poster and str(poster).strip() and not snapshot.get("poster"):
            snapshot["poster"] = str(poster)
        # Reafirmar disponibilidad si alguna ruta asociada existe.
        try:
            if any(os.path.exists(p) for p in (entry.get("paths") or [])):
                status = entry.setdefault("status", {})
                status["available"] = True
        except (OSError, ValueError):
            pass

    def remove(self, entry_id: str) -> bool:
        """Elimina por acción explícita. True si existía."""
        with self._locked():
            document = self._read_unlocked()
            items = document["items"]
            for index, entry in enumerate(items):
                if entry.get("entry_id") == entry_id:
                    del items[index]
                    self._write_unlocked(document)
                    return True
        return False

    def clear(self) -> int:
        with self._locked():
            document = self._read_unlocked()
            removed = len(document["items"])
            document["items"] = []
            self._write_unlocked(document)
            return removed

    def link_tmdb(
        self, entry_id: str, kind: str, tmdb_id: Any, tmdb_kind: Any = None
    ) -> dict[str, Any]:
        """Vincula a posteriori un ancla TMDB con comprobación de conflictos.

        Si otra entrada ya posee la misma ancla canónica, no fusiona: marca
        ``flags.tmdb_anchor_conflict`` en ambas y devuelve el conflicto para
        resolución explícita posterior.
        """
        anchor = _as_tmdb_anchor(kind, tmdb_id, tmdb_kind)
        if anchor is None:
            raise ValueError("ancla TMDB inválida o incoherente con kind")
        with self._locked():
            document = self._read_unlocked()
            target = None
            for entry in document["items"]:
                if entry.get("entry_id") == entry_id:
                    target = entry
            if target is None:
                raise KeyError(f"entrada inexistente: {entry_id!r}")
            if target.get("kind") != kind:
                raise ValueError("el kind del ancla no coincide con la entrada")
            for other in document["items"]:
                if other is target:
                    continue
                current = other.get("tmdb") or {}
                if other.get("kind") == kind and current.get("tmdb_id") == anchor["tmdb_id"]:
                    target.setdefault("flags", {})["tmdb_anchor_conflict"] = other.get("entry_id")
                    other.setdefault("flags", {})["tmdb_anchor_conflict"] = target.get("entry_id")
                    self._write_unlocked(document)
                    return {"ok": False, "conflict_with": other.get("entry_id"), "entry": dict(target)}
            target["tmdb"] = dict(anchor)
            target.get("flags", {}).pop("tmdb_anchor_conflict", None)
            self._write_unlocked(document)
            return {"ok": True, "entry": dict(target)}

    def add_path(self, entry_id: str, path: Any) -> dict[str, Any] | None:
        norm = _norm_path(path)
        if not norm:
            return None
        with self._locked():
            document = self._read_unlocked()
            for entry in document["items"]:
                if entry.get("entry_id") == entry_id:
                    if norm not in (entry.get("paths") or []):
                        entry.setdefault("paths", []).append(norm)
                        if not entry.get("preferred_path"):
                            entry["preferred_path"] = norm
                    self._write_unlocked(document)
                    return dict(entry)
        return None

    def refresh_availability(
        self, exists: Callable[[str], bool] | None = None
    ) -> list[dict[str, Any]]:
        """Recalcula disponibilidad; persiste solo si algo cambió.

        Nunca elimina entradas: marca ``available`` true/false y conserva
        ``last_seen_path`` / ``last_seen_at``.
        """
        check = exists or os.path.exists
        changed: list[dict[str, Any]] = []
        with self._locked():
            document = self._read_unlocked()
            dirty = False
            for entry in document["items"]:
                paths = entry.get("paths") or []
                try:
                    live = [p for p in paths if check(p)]
                except (OSError, ValueError):
                    live = []
                status = entry.setdefault("status", {})
                if live:
                    if status.get("available") is not True:
                        dirty = True
                    status["available"] = True
                    status["last_seen_path"] = live[0]
                    status["last_seen_at"] = _now_iso()
                else:
                    if status.get("available") is not False and paths:
                        dirty = True
                    if paths:
                        status["available"] = False
                changed.append(dict(entry))
            if dirty:
                self._write_unlocked(document)
        return changed


def entry_to_item(entry: dict[str, Any]) -> dict[str, Any]:
    """Convierte una entrada en dict apto para tarjetas/rails.

    ``id`` es ``mylist:<entry_id>`` (estable ante cambios de ruta);
    ``mylist_entry_id`` permite resolver la entrada para quitar o
    reproducir vía ``preferred_path``.
    """
    snapshot = entry.get("snapshot") or {}
    status = entry.get("status") or {}
    paths = entry.get("paths") or []
    preferred = entry.get("preferred_path") or (paths[0] if paths else None)
    item: dict[str, Any] = {
        "id": f"mylist:{entry.get('entry_id')}",
        "mylist_entry_id": entry.get("entry_id"),
        "kind": "series" if entry.get("kind") == "series" else "movie",
        "title": snapshot.get("title") or "Sin título",
        "year": snapshot.get("year"),
        "poster": snapshot.get("poster"),
        "path": preferred,
        "available": status.get("available"),
    }
    if item["available"] is False:
        item["subtitle"] = "📦 No disponible"
    elif item["kind"] == "series":
        item["subtitle"] = "📺 Serie"
    else:
        item["subtitle"] = "🎬 Película"
    return item
