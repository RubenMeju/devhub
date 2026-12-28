"""Listas de reproducción .m3u/.m3u8 de la biblioteca musical.

Extraído de ``core.music_manager`` (Fase 3) sin cambio de
comportamiento: ``core.music_manager`` re-exporta la API.
"""

from __future__ import annotations

import logging
import re as _re
from pathlib import Path
from typing import Any
from core.textutils import songs_label
from core.music_consts import KIND_PLAYLIST, _MAX_PLAYLIST_BYTES
from core.music_schema import is_int_no_bool
from core.music_text import _clean_album_display_name, _norm_key

logger = logging.getLogger(__name__)
def load_music_playlists(
    root: str | Path,
    tracks: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Playlists ``.m3u/.m3u8`` bajo la raíz, cruzadas con las pistas.

    Devuelve tarjetas ``musicplaylist`` (misma forma que un cantante:
    ``albums=[]``, ``loose_tracks=[…]``) para que la página de Música
    las muestre en Colecciones. Las entradas no encontradas en la
    biblioteca se ignoran; nunca lanza.
    """
    try:
        root_path = Path(root).expanduser()
        if not root_path.is_dir():
            return []
        by_path: dict[str, dict[str, Any]] = {}
        # Fallback por nombre ACOTADO a la carpeta: antes emparejaba
        # CUALQUIER pista homónima de la biblioteca («01 - Tema.mp3» de
        # otro álbum cruzaba), ni siquiera la de la carpeta de la lista.
        by_name: dict[str, dict[str, Any]] = {}
        for t in tracks or []:
            p = str(t.get("path") or "")
            if not p:
                continue
            by_path[p] = t
            by_name.setdefault(
                str(Path(p).parent) + "|" + Path(p).name.lower(), t)
        playlists: list[dict[str, Any]] = []
        seen_files: set[str] = set()
        # rglob es case-sensitive en Linux: un pase con filtro por
        # sufijo en minúsculas para cazar también .M3U/.M3U8.
        playlist_files = sorted(
            (p for p in root_path.rglob("*")
             if p.is_file() and p.suffix.lower() in (".m3u", ".m3u8")),
            key=lambda p: str(p),
        )
        for playlist_path in playlist_files:
            try:
                if str(playlist_path) in seen_files:
                    continue
                seen_files.add(str(playlist_path))
                with playlist_path.open("rb") as handle:
                    raw_playlist = handle.read(_MAX_PLAYLIST_BYTES + 1)
                if len(raw_playlist) > _MAX_PLAYLIST_BYTES:
                    continue
                text = raw_playlist.decode("utf-8", errors="ignore")
            except OSError:
                continue
            matched: list[dict[str, Any]] = []
            seen_tracks: set[str] = set()
            for line in text.splitlines():
                entry = line.strip().strip('"')
                if not entry or entry.startswith("#"):
                    continue
                candidate = Path(entry)
                if not candidate.is_absolute():
                    candidate = playlist_path.parent / candidate
                try:
                    key = str(candidate)
                    track = by_path.get(key)
                    if track is None:
                        track = by_name.get(
                            str(candidate.parent) + "|" + candidate.name.lower())
                except Exception:  # noqa: BLE001 - defensivo por línea
                    track = None
                if track is None:
                    continue
                tkey = str(track.get("path") or "")
                if tkey in seen_tracks:
                    continue
                seen_tracks.add(tkey)
                matched.append(track)
            if not matched:
                continue
            total_ms = sum(
                int(t["duration_ms"]) for t in matched
                if is_int_no_bool(t.get("duration_ms")) and t.get("duration_ms")
            )
            cover = next((t.get("cover") for t in matched if t.get("cover")), None)
            title = _clean_album_display_name(playlist_path.stem) or playlist_path.stem
            # Quitar el típico "00 - " de los .m3u de descarga.
            title = _re.sub(r"^\d{2}\s*[-–—·]\s*", "", title).strip() or playlist_path.stem
            playlists.append({
                "id": f"{KIND_PLAYLIST}:{_norm_key(title) or playlist_path.stem}",
                "kind": KIND_PLAYLIST,
                "title": title,
                "artist_key": "",
                "artist": "",
                "albums": [],
                "loose_tracks": matched,
                "track_count": len(matched),
                "album_count": 0,
                "duration_ms": total_ms or None,
                "subtitle": f"🎵 {songs_label(len(matched))}",
                "poster": cover,
                "cover": cover,
                "source_path": str(playlist_path),
            })
        playlists.sort(key=lambda p: str(p.get("title") or "").lower())
        return playlists
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        # Warning (no debug): perder TODAS las playlists en silencio
        # es accionable (disco/permisos), no ruido de desarrollo.
        logger.warning("core/music_playlists.py:load_music_playlists fallo ignorado: %r", exc)
        return []


def _sanitize_playlist_name(name: str) -> str:
    """Nombre de fichero seguro para una playlist (sin rutas ni saltos)."""
    try:
        clean = _re.sub(r'[\\/:*?"<>|\x00-\x1f]', "", str(name or "")).strip()
        clean = _re.sub(r"\s+", " ", clean).strip(" .")
        return clean[:80]
    except Exception:  # noqa: BLE001 - nunca lanza
        return ""


def save_music_playlist(
    root: str | Path,
    name: str,
    tracks: list[dict[str, Any]],
    *,
    overwrite: bool = False,
) -> Path | None:
    """Escribe ``<root>/<nombre>.m3u8`` (UTF-8) con las pistas dadas.

    Rutas relativas a ``root`` cuando la pista vive bajo ella (la
    lista sigue funcionando si se mueve la carpeta entera) y
    absolutas en caso contrario. Devuelve la ruta escrita o ``None``
    si el nombre es inválido, la raíz no existe o ya hay una lista
    con ese nombre sin ``overwrite``. Nunca lanza.
    """
    try:
        clean = _sanitize_playlist_name(name)
        if not clean:
            return None
        root_path = Path(root).expanduser()
        if not root_path.is_dir():
            return None
        dest = root_path / f"{clean}.m3u8"
        if dest.exists() and not overwrite:
            return None
        try:
            root_resolved = root_path.resolve()
        except Exception:  # noqa: BLE001 - seguir con la ruta tal cual
            root_resolved = root_path
        lines = ["#EXTM3U"]
        for t in tracks or []:
            if not isinstance(t, dict):
                continue
            raw_path = str(t.get("path") or "")
            if not raw_path:
                continue
            dur_ms = t.get("duration_ms")
            dur_s = (
                int(round(dur_ms / 1000))
                if is_int_no_bool(dur_ms) and dur_ms > 0
                else -1
            )
            artist = str(
                t.get("artist") or t.get("display_artist") or "").strip()
            title = str(t.get("title") or Path(raw_path).stem).strip()
            label = f"{artist} - {title}" if artist else title
            lines.append(f"#EXTINF:{dur_s},{label}")
            try:
                rel = Path(raw_path).resolve().relative_to(root_resolved)
                lines.append(rel.as_posix())
            except Exception:  # noqa: BLE001 - fuera de la raíz: absoluta
                lines.append(raw_path)
        # Escritura atómica (patrón del proyecto): un corte a mitad
        # no debe dejar un .m3u8 truncado que luego se carga sin dudar.
        from core.atomic_write import atomic_write_bytes

        atomic_write_bytes(dest, ("\n".join(lines) + "\n").encode("utf-8"))
        return dest
    except Exception as exc:  # noqa: BLE001 - nunca lanza: sin lista si falla
        logger.debug("core/music_playlists.py:save_music_playlist fallo ignorado: %r", exc)
        return None


def rename_music_playlist(source_path: str | Path, new_name: str) -> Path | None:
    """Renombra el fichero de una playlist conservando la extensión.

    Devuelve la ruta nueva o ``None`` (nombre inválido, origen
    inexistente o destino ocupado). Nunca lanza.
    """
    try:
        clean = _sanitize_playlist_name(new_name)
        if not clean:
            return None
        src = Path(source_path)
        if not src.is_file():
            return None
        dest = src.with_name(clean + (src.suffix or ".m3u8"))
        if dest == src:
            return src
        if dest.exists():
            return None
        src.rename(dest)
        return dest
    except Exception as exc:  # noqa: BLE001 - nunca lanza
        logger.debug("core/music_playlists.py:rename_music_playlist fallo ignorado: %r", exc)
        return None


def delete_music_playlist(source_path: str | Path) -> bool:
    """Borra el fichero de una playlist. True si se borró. Nunca lanza."""
    try:
        path = Path(source_path)
        if not path.is_file():
            return False
        path.unlink()
        return True
    except Exception as exc:  # noqa: BLE001 - nunca lanza
        logger.debug("core/music_playlists.py:delete_music_playlist fallo ignorado: %r", exc)
        return False
