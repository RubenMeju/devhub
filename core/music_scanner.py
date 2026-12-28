"""Escaneo de carpeta musical (en fondo, QThread): tags,
portadas de carpeta y construcción de la lista de pistas.

Extraído de ``core.music_manager`` (Fase 3) sin cambio de
comportamiento: ``core.music_manager`` re-exporta la API.
"""

from __future__ import annotations

import logging
import hashlib
import os
import re as _re
from pathlib import Path
from typing import Any, Callable
from PySide6.QtCore import QThread, Signal
from core.music_consts import (
    AUDIO_EXTENSIONS, COVER_NAMES, KIND_TRACK, PARTIAL_SUFFIXES,
)
from core.music_schema import is_int_no_bool
from core.music_parsing import parse_music_filename, parse_track_no
from core.music_text import _norm_key

logger = logging.getLogger(__name__)
def find_folder_cover(folder: Path) -> str | None:
    """Carátula del directorio (primera que exista) o ``None``."""
    try:
        wanted = {n.lower() for n in COVER_NAMES}
        try:
            for child in folder.iterdir():
                try:
                    if child.is_file() and child.name.lower() in wanted:
                        return str(child)
                except OSError:
                    continue
        except OSError:
            pass
        for name in COVER_NAMES:
            cand = folder / name
            try:
                if cand.is_file():
                    return str(cand)
            except OSError:
                continue
        # AlbumArt*Large.jpg de Windows Media (Estopa/Bachata lo traen).
        try:
            for cand in sorted(folder.glob("AlbumArt*Large.jpg")):
                if cand.is_file():
                    return str(cand)
            # Variante insensible a mayúsculas.
            try:
                for child in folder.iterdir():
                    low = child.name.lower()
                    if child.is_file() and low.startswith("albumart") and low.endswith("large.jpg"):
                        return str(child)
            except OSError:
                pass
        except OSError:
            pass
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/music_scanner.py:find_folder_cover fallo ignorado: %r", exc)
    return None


def _stable_id(path: Path) -> str:
    try:
        return hashlib.sha1(str(path.resolve()).encode("utf-8")).hexdigest()[:16]  # noqa: S324 - SHA1 solo para IDs estables truncados, no seguridad
    except OSError:
        return hashlib.sha1(str(path).encode("utf-8")).hexdigest()[:16]  # noqa: S324 - SHA1 solo para IDs estables truncados, no seguridad


def _scan_public_name(root: Path) -> str:
    try:
        return root.name or str(root)
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/music_scanner.py:_scan_public_name fallo ignorado: %r", exc)
        return str(root)


class MusicManager:
    """Escáner síncrono de la carpeta musical (sin estado)."""

    def scan_folder(
        self,
        folder: str | Path,
        on_progress: Callable[[int, int], None] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
        *,
        cover_cache_dir: Path | None = None,
    ) -> list[dict[str, Any]]:
        tracks: list[dict[str, Any]] = []
        # Caché de portadas embebidas: DATA_DIR/music_covers por defecto.
        _tags_cover_dir: Path | None = cover_cache_dir
        if _tags_cover_dir is None:
            try:
                from core.music_tags import has_mutagen as _has_mutagen

                if _has_mutagen():
                    from core.config import DATA_DIR as _DATA_DIR

                    _tags_cover_dir = Path(_DATA_DIR) / "music_covers"
            except Exception as exc:  # noqa: BLE001 - sin tags, modo histórico
                logger.debug("core/music_scanner.py:scan_folder fallo ignorado: %r", exc)
                _tags_cover_dir = None
        root = Path(folder).expanduser()
        if not root.exists() or not root.is_dir():
            return []
        try:
            readable = os.access(str(root), os.R_OK | os.X_OK)
        except OSError:
            readable = False
        if not readable:
            return []

        history_by_path: dict[str, dict[str, Any]] = {}
        try:
            from core.media_manager import MediaManager

            for rec in MediaManager().get_history(limit=5000):
                if isinstance(rec, dict) and rec.get("path"):
                    history_by_path[str(rec.get("path"))] = rec
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/music_scanner.py:scan_folder fallo ignorado: %r", exc)

        seen = 0
        # Portada embebida memoizada por (carpeta, álbum): la ruta si
        # la primera pista del álbum tenía cover; None si se comprobó
        # que no tiene (antes el negativo no se guardaba y CADA pista
        # sin cover volvía a parsear dos veces con mutagen).
        _embedded_cover_memo: dict[str, str | None] = {}
        for directory, _, files in os.walk(root):
            if is_cancelled is not None and is_cancelled():
                break
            for name in sorted(files):
                seen += 1
                if is_cancelled is not None and seen % 200 == 0 and is_cancelled():
                    break
                # Parciales ANTES del filtro de extensión: tras él,
                # «canción.mp3.part» nunca llegaba aquí (su sufijo es
                # .part, no de audio) y el chequeo era inalcanzable.
                if name.lower().endswith(PARTIAL_SUFFIXES):
                    continue
                suffix = Path(name).suffix.lower()
                if suffix not in AUDIO_EXTENSIONS:
                    if on_progress is not None and seen % 200 == 0:
                        on_progress(seen, len(tracks))
                    continue
                audio_path = Path(directory) / name
                track_no, stem_for_parse = parse_track_no(Path(name).stem)
                try:
                    if track_no is not None:
                        artist, title, year = parse_music_filename(
                            audio_path.parent / (stem_for_parse + audio_path.suffix)
                        )
                    else:
                        artist, title, year = parse_music_filename(audio_path)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("core/music_scanner.py:scan_folder fallo ignorado: %r", exc)
                    artist, title, year = "", audio_path.stem, None
                # Tags del fichero (si hay lector): mandan sobre el nombre.
                tags: dict[str, Any] = {}
                album_tag = ""
                album_artist_tag = ""
                genre_tag = ""
                disc_no_tag: int | None = None
                try:
                    from core.music_tags import read_music_tags

                    if is_cancelled is not None and seen % 200 == 0 and is_cancelled():
                        break
                    # Portada embebida POR ÁLBUM: primera lectura sin
                    # portada (barata); la extracción (bytes+sha+disco)
                    # solo se repite para la primera pista de cada
                    # (carpeta, álbum de tags). Así las recopilaciones
                    # con portada distinta por canción no heredan la
                    # portada de la primera pista de la carpeta.
                    _memo_rel = ""
                    try:
                        _memo_rel = str(audio_path.parent.relative_to(root).as_posix())
                        if _memo_rel == ".":
                            _memo_rel = ""
                    except Exception:  # noqa: BLE001 - sin memo si falla
                        _memo_rel = ""
                    tags = read_music_tags(audio_path, cover_cache_dir=None)
                    _memo_key = _memo_rel + "|" + _norm_key(str(tags.get("album") or ""))
                    if _memo_key in _embedded_cover_memo:
                        _memo_cover = _embedded_cover_memo[_memo_key]
                        if _memo_cover:
                            tags["cover_path"] = _memo_cover
                    elif _tags_cover_dir is not None:
                        _tags_cover = read_music_tags(
                            audio_path, cover_cache_dir=_tags_cover_dir
                        )
                        _found_cover = _tags_cover.get("cover_path")
                        # Memoizar también el negativo: la inmensa
                        # mayoría de álbumes no trae cover embebida y
                        # sin esto cada pista pagaba la doble lectura.
                        # (Una recopilación con portada distinta por
                        # canción hereda la de la primera pista —como
                        # ya pasaba con el memo positivo— y el
                        # descargador de portadas rellena lo que falte.)
                        _embedded_cover_memo[_memo_key] = (
                            str(_found_cover) if _found_cover else None
                        )
                        if _found_cover:
                            tags["cover_path"] = _found_cover
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    # Warning (no debug): la pista queda sin tags en
                    # silencio (título/artista por heurística); si el
                    # lector falla en masa debe verse en producción.
                    logger.warning("core/music_scanner.py:scan_folder fallo ignorado: %r", exc)
                    tags = {}
                if tags.get("has_tags"):
                    if str(tags.get("artist") or "").strip():
                        artist = str(tags["artist"]).strip()
                    album_artist_tag = str(tags.get("album_artist") or "").strip()
                    if album_artist_tag and not str(tags.get("artist") or "").strip():
                        artist = album_artist_tag
                    tag_title = str(tags.get("title") or "").strip()
                    if tag_title and not _re.fullmatch(r"(?i)track\s*\d+", tag_title):
                        _tn, tag_title_clean = parse_track_no(tag_title)
                        title = tag_title_clean or tag_title
                    if isinstance(tags.get("year"), int):
                        year = tags["year"]
                    if isinstance(tags.get("track_no"), int) and tags["track_no"] > 0:
                        track_no = tags["track_no"]
                    if isinstance(tags.get("disc_no"), int) and tags["disc_no"] > 0:
                        disc_no_tag = tags["disc_no"]
                    album_tag = str(tags.get("album") or "").strip()
                    genre_tag = str(tags.get("genre") or "").strip()
                record = history_by_path.get(str(audio_path))
                try:
                    rel_dir = str(audio_path.parent.relative_to(root).as_posix())
                except ValueError:
                    rel_dir = ""
                if rel_dir == ".":
                    rel_dir = ""
                try:
                    depth = 0 if not rel_dir else len(Path(rel_dir).parts)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("core/music_scanner.py:scan_folder fallo ignorado: %r", exc)
                    depth = 0
                embedded_cover = str(tags.get("cover_path") or "") or None
                tag_duration = tags.get("duration_ms")
                item = {
                    "id": _stable_id(audio_path),
                    "path": str(audio_path),
                    "title": title or audio_path.stem,
                    "artist": artist,
                    "album_artist": album_artist_tag,
                    "album": album_tag,
                    "genre": genre_tag,
                    "disc_no": disc_no_tag,
                    "tags": bool(tags.get("has_tags")),
                    "kind": KIND_TRACK,
                    "folder": audio_path.parent.name or _scan_public_name(root),
                    "rel_dir": rel_dir,
                    "depth": depth,
                    "track_no": track_no,
                    "poster": embedded_cover,
                    "cover": embedded_cover,
                    "year": year,
                    "subtitle": artist,
                    "progress_ms": record.get("progress_ms") if record else None,
                    "duration_ms": (
                        tag_duration if is_int_no_bool(tag_duration) and tag_duration > 0
                        else (record.get("duration_ms") if record else None)
                        ),
                    "watched_at": record.get("watched_at") if record else None,
                }
                tracks.append(item)
                if on_progress is not None and seen % 50 == 0:
                    on_progress(seen, len(tracks))
        # Carátulas por carpeta (un stat por directorio, no por pista).
        try:
            cover_cache: dict[str, str | None] = {}
            for t in tracks:
                if t.get("cover"):
                    # Portada embebida (tags): manda sobre la de carpeta.
                    t["poster"] = t["cover"]
                    continue
                rel = str(t.get("rel_dir") or "")
                if rel in cover_cache:
                    t["cover"] = cover_cache[rel]
                    if cover_cache[rel] and not t.get("poster"):
                        t["poster"] = cover_cache[rel]
                    continue
                try:
                    folder = root / rel if rel else root
                    cover = find_folder_cover(folder)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("core/music_scanner.py:scan_folder fallo ignorado: %r", exc)
                    cover = None
                cover_cache[rel] = cover
                t["cover"] = cover
                if cover and not t.get("poster"):
                    t["poster"] = cover
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/music_scanner.py:scan_folder fallo ignorado: %r", exc)
        tracks.sort(key=lambda t: (
            str(t.get("artist") or "").lower(),
            str(t.get("title") or "").lower(),
        ))
        return tracks

class MusicScanThread(QThread):
    """Escaneo musical en fondo (mismo patrón que MediaScanThread).

    Resultados en ``.results`` (lista), error en la señal como ``str|None``.
    """

    progress = Signal(int, int)  # files_seen, tracks_found
    scan_completed = Signal(object)  # error: str | None

    def __init__(self, folder: str | Path, parent=None):
        super().__init__(parent)
        self._folder = Path(folder).expanduser()
        self.results: list[dict[str, Any]] | None = None

    def run(self) -> None:  # noqa: D401 - Qt API
        try:
            tracks = MusicManager().scan_folder(
                self._folder,
                on_progress=lambda seen, found: self.progress.emit(seen, found),
                is_cancelled=self.isInterruptionRequested,
            )
        except Exception as exc:  # pragma: no cover - defensivo  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/music_scanner.py:run fallo ignorado: %r", exc)
            self.results = []
            try:
                self.scan_completed.emit(f"Error al escanear música: {exc}")
            except RuntimeError:
                pass
            return
        if self.isInterruptionRequested():
            # Siempre emitir el fin: el consumidor limpia spinner y
            # referencia del hilo en este slot; sin señal quedaba
            # colgada hasta el siguiente escaneo.
            try:
                self.scan_completed.emit("cancelado")
            except RuntimeError:
                pass
            return
        self.results = tracks
        try:
            self.scan_completed.emit(None)
        except RuntimeError:
            pass


class MusicCacheLoadThread(QThread):
    """Carga el índice musical persistido fuera del hilo GUI.

    Leer + parsear el JSON (hasta 128 MB) en el arranque congelaba
    la UI con bibliotecas grandes: aquí solo se lee/parsea
    (``core.music_cache.load_music_library``); aplicar la lista
    (construir grupos) sigue en el hilo GUI vía ``load_completed``,
    como con el escaneo manual. Resultados en ``.results`` (``None``
    si no hay caché válida), error en la señal como ``str|None``.
    """

    load_completed = Signal(object)  # error: str | None

    def __init__(self, folder: str, parent=None):
        super().__init__(parent)
        self._folder = str(folder or "")
        self.results: list[dict[str, Any]] | None = None

    def run(self) -> None:  # noqa: D401 - Qt API
        try:
            from core.music_cache import load_music_library

            tracks = load_music_library(self._folder)
        except Exception as exc:  # pragma: no cover - defensivo  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/music_scanner.py:MusicCacheLoadThread fallo ignorado: %r", exc)
            self.results = None
            try:
                self.load_completed.emit(f"Error al cargar la caché musical: {exc}")
            except RuntimeError:
                pass
            return
        if self.isInterruptionRequested():
            # Siempre emitir el fin (mismo protocolo que el escaneo):
            # el consumidor limpia la referencia del hilo en el slot.
            try:
                self.load_completed.emit("cancelado")
            except RuntimeError:
                pass
            return
        self.results = tracks
        try:
            self.load_completed.emit(None)
        except RuntimeError:
            pass


class MusicBuildThread(QThread):
    """Construye la biblioteca (grupos/artistas/colecciones) en fondo.

    Agrupar miles de pistas + el ``rglob`` de playlists en el hilo GUI
    congelaba la ventana tras escanear/cargar caché (F3). Aquí solo se
    construye; publicar (asignar modelos, página, Home) sigue en el
    hilo GUI vía ``build_completed``. Resultados en ``.results`` como
    tupla ``(albums, artists, collections)``; ``._tracks``/``._mode``
    los lee el consumidor. Con ``load_playlists=False`` (modo
    portadas) no se releen las .m3u del disco.
    """

    build_completed = Signal()

    def __init__(
        self, tracks: Any, folder: str, *, load_playlists: bool = True,
        mode: str = "scan", parent=None,
    ):
        super().__init__(parent)
        self._tracks = [dict(t) for t in (tracks or []) if isinstance(t, dict)]
        self._folder = str(folder or "")
        self._load_playlists = bool(load_playlists)
        self._mode = str(mode or "scan")
        self.results: tuple[list, list, list] | None = None

    def run(self) -> None:  # noqa: D401 - Qt API
        groups: list = []
        artists: list = []
        collections: list = []
        try:
            root = Path(self._folder).name or "Música"
            try:
                from core.music_library import build_music_library

                lib = build_music_library(self._tracks, root_name=root)
                artists = [
                    dict(a) for a in (lib.get("artists") or [])
                    if isinstance(a, dict)]
                collections = [
                    dict(c) for c in (lib.get("collections") or [])
                    if isinstance(c, dict)]
                groups = [
                    dict(g) for g in (lib.get("albums") or [])
                    if isinstance(g, dict)]
            except Exception:  # noqa: BLE001 - fallback a grupos por carpeta
                try:
                    from core.music_library import build_music_groups

                    groups = build_music_groups(self._tracks, root_name=root)
                except Exception as exc:  # noqa: BLE001 - sin biblioteca si falla
                    logger.debug(
                        "core/music_scanner.py:MusicBuildThread fallo ignorado: %r", exc)
        except Exception as exc:  # pragma: no cover - defensivo  # noqa: BLE001 - nunca lanza
            logger.debug("core/music_scanner.py:MusicBuildThread fallo ignorado: %r", exc)
        if (
            self._load_playlists and self._folder
            and not self.isInterruptionRequested()
        ):
            try:
                from core.music_playlists import load_music_playlists

                collections.extend(
                    load_music_playlists(self._folder, self._tracks))
            except Exception as exc:  # noqa: BLE001 - nunca lanza: playlists extra
                logger.debug(
                    "core/music_scanner.py:MusicBuildThread playlists "
                    "fallo ignorado: %r", exc)
        self.results = (groups, artists, collections)
        try:
            self.build_completed.emit()
        except RuntimeError:
            pass


class MusicPlaylistsThread(QThread):
    """Relee solo las playlists .m3u/.m3u8 del disco en fondo.

    El ``rglob`` sobre la carpeta de música tras guardar/renombrar/
    borrar una lista corría en el hilo GUI. Resultados en
    ``.results`` (lista de tarjetas ``musicplaylist``).
    """

    playlists_loaded = Signal()

    def __init__(self, folder: str, tracks: Any, parent=None):
        super().__init__(parent)
        self._folder = str(folder or "")
        self._tracks = [dict(t) for t in (tracks or []) if isinstance(t, dict)]
        self.results: list = []

    def run(self) -> None:  # noqa: D401 - Qt API
        try:
            from core.music_playlists import load_music_playlists

            self.results = load_music_playlists(self._folder, self._tracks) or []
        except Exception as exc:  # noqa: BLE001 - nunca lanza: sin refresco
            logger.debug(
                "core/music_scanner.py:MusicPlaylistsThread fallo ignorado: %r", exc)
            self.results = []
        try:
            self.playlists_loaded.emit()
        except RuntimeError:
            pass


class MusicPersistThread(QThread):
    """Persiste la caché musical y poda portadas huérfanas en fondo.

    El volcado JSON completo + los recorridos de las cachés de
    portadas corrían en el hilo GUI al terminar el escaneo. El
    conjunto ``keep`` (rutas de portada referenciadas) lo calcula el
    llamante en memoria; ``keep=None`` omite la poda (biblioteca
    vacía: el comportamiento histórico solo podaba con pistas).
    """

    persist_completed = Signal()

    def __init__(self, tracks: Any, folder: str, keep: Any, parent=None):
        super().__init__(parent)
        self._tracks = list(tracks or [])
        self._folder = str(folder or "")
        self._keep = set(keep) if keep is not None else None

    def run(self) -> None:  # noqa: D401 - Qt API
        try:
            from core.music_cache import save_music_library

            save_music_library(self._tracks, self._folder)
        except Exception as exc:  # noqa: BLE001 - caché accionable: visible
            # Fallo accionable (disco lleno/sin permisos): la biblioteca
            # en memoria sigue, pero sin caché el próximo arranque
            # reescanea; que se vea en warning, no solo en debug.
            logger.warning(
                "core/music_scanner.py:MusicPersistThread no se pudo "
                "guardar la caché musical: %r", exc)
        if self._keep is not None:
            try:
                from core.config import DATA_DIR, MEDIA_POSTERS_DIR
                from core.music_tags import prune_orphan_covers

                prune_orphan_covers(Path(DATA_DIR) / "music_covers", self._keep)
                prune_orphan_covers(
                    Path(MEDIA_POSTERS_DIR), self._keep, name_prefix="music_")
            except Exception as exc:  # noqa: BLE001 - la limpieza nunca bloquea
                logger.debug(
                    "core/music_scanner.py:MusicPersistThread limpieza "
                    "portadas fallo ignorado: %r", exc)
        try:
            self.persist_completed.emit()
        except RuntimeError:
            pass
