"""Construcción y agrupación de la biblioteca musical:
fusión de discos/duplicados, colecciones y grupos.

Extraído de ``core.music_manager`` (Fase 3) sin cambio de
comportamiento: ``core.music_manager`` re-exporta la API.
"""

from __future__ import annotations

import logging
import re as _re
import unicodedata as _unicodedata
from pathlib import Path
from typing import Any
from core.textutils import albums_label, songs_label
from core.music_consts import (
    KIND_ALBUM, KIND_ARTIST, KIND_COLLECTION, KIND_TRACK,
)
from core.music_schema import is_int_no_bool, item_cover
from core.music_parsing import (
    _merged_track_order, _own_artist, resolve_track_artist,
)
from core.music_text import (
    _GENERIC_FOLDERS, _artist_key, _clean_album_display_name, _clean_artist_name, _folder_artist_candidate, _is_disc_segment, _is_junk_artist_key, _norm_key, _strip_container_words, _years_in_leaf,
)

logger = logging.getLogger(__name__)
# Raíces de catálogo que son colección/género y no un cantante, cuando
# no hay tags suficientes para deducirlo por diversidad de artistas.
_COLLECTION_TOPS = frozenset({
    "dance", "bachata", "reggaeton", "regueton", "technorumba",
    "techno rumba", "flamenco", "musikeo", "verano", "marzo",
})

_DISC_SUFFIX_RE = _re.compile(r"(?i)\s*(?:cd|disco?|dvd)\s*\d{1,2}\s*$")


def _disc_merge_key(rel_dir: str) -> tuple[str, int, str] | None:
    """(clave_grupo, nº disco, prefijo) si la carpeta es/sufijo de disco.

    "2003 - EN CONCIERTO/CD 1" -> (padre, 1, "2003 - EN CONCIERTO");
    "Dj Marta Vol1 Cd2" -> (padre, 2, "Dj Marta Vol1"). None si no aplica.
    """
    try:
        rel = str(rel_dir or "")
        if not rel:
            return None
        parts = list(Path(rel).parts)
        leaf = parts[-1]
        parent = "/".join(parts[:-1])
        if _is_disc_segment(leaf):
            m = _re.search(r"\d+", leaf)
            return (parent, int(m.group(0)) if m else 1, Path(parent).name if parent else leaf)
        m = _DISC_SUFFIX_RE.search(leaf)
        if m:
            prefix = leaf[: m.start()].strip(" -–—·")
            if prefix:
                num_m = _re.search(r"\d+\s*$", leaf)
                return (parent, int(num_m.group(0)) if num_m else 1, prefix)
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/music_library.py:_disc_merge_key fallo ignorado: %r", exc)
    return None


def _merge_disc_albums(albums: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Fusiona álbumes que solo difieren en el disco (CD1/CD2…).

    Un álbum con sufijo de disco en solitario se renombra sin el sufijo
    ("DJ Marta Vol. 2 CD1" -> "DJ Marta Vol. 2") pero no se fusiona.
    """
    try:
        groups: dict[str, list[dict[str, Any]]] = {}
        order: list[str] = []
        singles: list[dict[str, Any]] = []
        for album in albums:
            info = _disc_merge_key(str(album.get("rel_dir") or ""))
            if info is None:
                singles.append(album)
                continue
            parent, _disc_n, prefix = info
            gkey = parent + "|" + _norm_key(prefix)
            if gkey not in groups:
                groups[gkey] = []
                order.append(gkey)
            groups[gkey].append(album)
        out: list[dict[str, Any]] = list(singles)
        for gkey in order:
            members = groups[gkey]
            if len(members) == 1:
                album = members[0]
                info = _disc_merge_key(str(album.get("rel_dir") or ""))
                if info and info[2]:
                    album = dict(album)
                    album["title"] = _clean_album_display_name(info[2])
                out.append(album)
                continue
            tracks_merged: list[dict[str, Any]] = []
            for member in members:
                # Nº de disco desde la carpeta ("CD 2" -> 2) cuando la
                # pista no trae disc de tags: sin esto, el nº de pista
                # (que se reinicia en cada disco) intercala CD1/CD2.
                _info = _disc_merge_key(str(member.get("rel_dir") or ""))
                disc_n = _info[1] if _info else None
                for t in (member.get("tracks") or []):
                    track = dict(t)
                    if disc_n and not (
                        isinstance(track.get("disc_no"), int)
                        and not isinstance(track.get("disc_no"), bool)
                        and int(track.get("disc_no") or 0) > 0
                    ):
                        track["disc_no"] = disc_n
                    tracks_merged.append(track)
            tracks_merged.sort(key=_merged_track_order)
            first = dict(members[0])
            parent, _n, prefix = _disc_merge_key(str(first.get("rel_dir") or "")) or ("", 1, "")
            first["tracks"] = tracks_merged
            first["track_count"] = len(tracks_merged)
            first["rel_dir"] = parent
            first["disc_dirs"] = [str(m.get("rel_dir") or "") for m in members]
            first["title"] = _clean_album_display_name(prefix or str(first.get("title") or ""))
            first["subtitle"] = f"🎵 {songs_label(len(tracks_merged))}"
            cover = next((t.get("cover") for t in tracks_merged if t.get("cover")), None)
            if cover:
                first["cover"] = cover
                first["poster"] = cover
            out.append(first)
        out.sort(key=lambda a: (str(a.get("rel_dir") or "") != "", str(a.get("rel_dir") or "").lower()))
        return out
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        # Warning (no debug): un fallo aquí deja álbumes duplicados
        # visibles sin ninguna pista en producción.
        logger.warning("core/music_library.py:_merge_disc_albums fallo ignorado: %r", exc)
        return albums


def _regroup_by_album_tag(albums: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Fusiona por (artista propio, álbum de tags) entre carpetas.

    Solo fusiona cuando el mismo álbum-tag aparece en >=2 carpetas
    distintas (p. ej. el mismo disco descargado dos veces o partido
    en subcarpetas). Si todo está en una carpeta, no toca nada: el
    álbum por carpeta ya coincide con el de tags.
    """
    try:
        buckets: dict[tuple[str, str], dict[str, Any]] = {}
        for album in albums:
            rel = str(album.get("rel_dir") or "")
            for t in (album.get("tracks") or []):
                tag = str(t.get("album") or "").strip()
                if not tag:
                    continue
                akey, adisp = _own_artist(t)
                if not akey:
                    akey, adisp = resolve_track_artist(t)
                bkey = (akey or "", _norm_key(tag))
                if not bkey[1]:
                    continue
                bucket = buckets.setdefault(bkey, {
                    "tracks": [], "rels": set(), "tag": tag, "artist": adisp,
                })
                bucket["tracks"].append(t)
                bucket["rels"].add(rel)
                bucket["tag"] = tag
        def _bucket_years_ok(bucket: dict[str, Any]) -> bool:
            years: set[int] = set()
            for rel_name in bucket["rels"]:
                years |= _years_in_leaf(str(rel_name))
            return len(years) <= 1

        multi = {
            k: v for k, v in buckets.items()
            if len(v["rels"]) >= 2 and _bucket_years_ok(v)
        }
        if not multi:
            return albums
        taken: set[str] = set()
        for bucket in multi.values():
            for t in bucket["tracks"]:
                taken.add(str(t.get("path") or ""))
        out: list[dict[str, Any]] = []
        for album in albums:
            kept = [t for t in (album.get("tracks") or []) if str(t.get("path") or "") not in taken]
            if not kept:
                continue
            clone = dict(album)
            clone["tracks"] = kept
            clone["track_count"] = len(kept)
            out.append(clone)
        for (akey, ntag), bucket in multi.items():
            ordered = sorted(bucket["tracks"], key=_merged_track_order)
            # Carpetas duplicadas del mismo disco: la misma pista dos
            # veces (mismo disco/nº/título) se queda una sola. Un
            # reprise legítimo se distingue por su nº de pista.
            tracks_merged = []
            seen_keys: set[tuple] = set()
            dropped_paths: list[str] = []
            for t in ordered:
                tno = t.get("track_no")
                dno = t.get("disc_no")
                dkey = (
                    int(dno) if is_int_no_bool(dno) else 1,
                    int(tno) if is_int_no_bool(tno) else None,
                    _norm_key(str(t.get("title") or "")),
                )
                if dkey[1] is not None and dkey in seen_keys:
                    # Copia duplicada descartada: se marca para que el
                    # fallback de sueltas no la resurrecte en "Varios".
                    dropped_paths.append(str(t.get("path") or ""))
                    continue
                seen_keys.add(dkey)
                tracks_merged.append(t)
            cover = next((t.get("cover") for t in tracks_merged if t.get("cover")), None)
            out.append({
                "id": f"musicalbum:{akey or 'varios'}:{ntag}",
                "kind": KIND_ALBUM,
                "title": str(bucket["tag"]),
                "album_tag": str(bucket["tag"]),
                "rel_dir": sorted(bucket["rels"])[0],
                "subtitle": f"🎵 {songs_label(len(tracks_merged))}",
                "track_count": len(tracks_merged),
                "tracks": tracks_merged,
                "dropped_paths": dropped_paths,
                "poster": cover,
                "cover": cover,
                "artist_key": akey,
                "artist": str(bucket["artist"] or ""),
            })
        out.sort(key=lambda a: (str(a.get("rel_dir") or "") != "", str(a.get("rel_dir") or "").lower()))
        return out
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        # Warning (no debug): un fallo aquí deja álbumes duplicados
        # visibles sin ninguna pista en producción.
        logger.warning("core/music_library.py:_regroup_by_album_tag fallo ignorado: %r", exc)
        return albums


def _collection_tops(tracks: list[dict[str, Any]]) -> dict[str, str]:
    """{norm_key(top): display} de raíces que son colección/género.

    Por nombre conocido (Dance, Bachata…) o por diversidad: >=8 pistas
    con >=4 artistas propios distintos cubiertos en >=50 % de pistas.
    Los contenedores genéricos (Cantantes, Discografias) nunca lo son.
    """
    try:
        known = {_norm_key(x) for x in _COLLECTION_TOPS}
        stats: dict[str, dict[str, Any]] = {}
        for t in tracks or []:
            rel = str(t.get("rel_dir") or "")
            if not rel:
                continue
            top = Path(rel).parts[0] if Path(rel).parts else ""
            if not top or _norm_key(top) in _GENERIC_FOLDERS:
                continue
            entry = stats.setdefault(_norm_key(top), {
                "display": top, "total": 0, "own": set(), "covered": 0, "counter": {},
            })
            entry["total"] += 1
            akey, _ad = _own_artist(t)
            if akey and not _is_junk_artist_key(akey):
                entry["own"].add(akey)
                entry["covered"] += 1
                counter = entry["counter"]
                counter[akey] = int(counter.get(akey) or 0) + 1
        known_tokens = {
            "dance", "bachata", "reggaeton", "regueton", "flamenco",
            "musikeo", "verano", "marzo",
        }
        result: dict[str, str] = {}
        for nkey, entry in stats.items():
            total = int(entry["total"] or 0)
            own_counter: dict[str, int] = entry.get("counter") or {}
            covered: int = int(entry.get("covered") or 0)
            top_share = (
                (max(own_counter.values()) / covered) if own_counter and covered else 1.0
            )
            # Nombre conocido por token ("verano 2011", "2018 flamenco"):
            # solo cuenta si además no hay un artista dominante, para
            # no tragarse artistas reales con una palabra de género.
            disp_folded = _unicodedata.normalize(
                "NFKD", str(entry.get("display") or "")
            )
            disp_ascii = "".join(
                c for c in disp_folded if not _unicodedata.combining(c)
            ).lower()
            tokens = set(_re.findall(r"[a-z0-9]+", disp_ascii))
            token_known = bool(tokens & known_tokens) and top_share < 0.4
            # Diversa Y no concentrada: un artista real con invitados
            # (Fito: 60 % suyo) no es colección; Dance/Bachata sí
            # (su artista más frecuente baja del 40 % de lo cubierto).
            diverse = (
                total >= 8
                and len(entry["own"]) >= 4
                and total > 0
                and (covered / total) >= 0.5
                and top_share < 0.4
            )
            if nkey in known or diverse or token_known:
                # Nombre visible: conserva el año si no va delante
                # ("verano 2011"), quita basura de release.
                disp = (
                    _clean_album_display_name(str(entry["display"]))
                    or str(entry["display"])
                )
                result[nkey] = disp
        return result
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/music_library.py:_collection_tops fallo ignorado: %r", exc)
        return {}


def _merge_duplicate_albums(albums: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Fusiona álbumes duplicados del mismo artista con el mismo título.

    Cubre la carpeta duplicada con tags intercambiadas (p. ej. las dos
    copias de «Los sueños locos» de Fito): mismo `artist_key`, mismo
    título limpio y año compatible → un álbum, pistas deduplicadas
    por (disco, nº, título). Mismo título con años distintos se
    respeta como ediciones separadas.
    """
    try:
        groups: dict[tuple[str, str, tuple], list[dict[str, Any]]] = {}
        order: list[tuple[str, str, tuple]] = []
        passthrough: list[dict[str, Any]] = []
        for album in albums:
            akey = str(album.get("artist_key") or "")
            rel = str(album.get("rel_dir") or "")
            # Clave de título con plegado mínimo (sh→s, th→t, k→c) y
            # sin año final: "Los Suenos lokos" y "Los sueños locos"
            # son el mismo disco; "Thalia" y "Thalia (2002)", también.
            title_key = (
                _norm_key(_clean_album_display_name(str(album.get("title") or "")))
                .replace("sh", "s").replace("th", "t").replace("k", "c")
            )
            title_key = _re.sub(r"(?:19|20)\d{2}$", "", title_key)
            if not akey or not rel or not title_key:
                passthrough.append(album)
                continue
            # Firma de año: homónimos de años distintos ("Thalia"
            # 1990/2002/2003) no comparten grupo; solo se fusionan
            # copias con la misma firma (año de pistas o de carpeta).
            eff_years = set(_years_in_leaf(rel))
            ay = album.get("album_year")
            if is_int_no_bool(ay):
                eff_years.add(int(ay))
            gkey = (akey, title_key, tuple(sorted(eff_years)))
            if gkey not in groups:
                groups[gkey] = []
                order.append(gkey)
            groups[gkey].append(album)
        out: list[dict[str, Any]] = list(passthrough)
        for gkey in order:
            members = groups[gkey]
            if len(members) == 1:
                out.append(members[0])
                continue
            years = {
                int(a["album_year"]) for a in members
                if is_int_no_bool(a.get("album_year"))
            }
            for member in members:
                years |= _years_in_leaf(str(member.get("rel_dir") or ""))
            if len(years) > 1:
                # Homónimos de años distintos (p. ej. "Thalia (2002)"
                # y "Thalia (2003)"): ediciones distintas, no duplicado.
                out.extend(members)
                continue
            members_sorted = sorted(members, key=lambda a: str(a.get("rel_dir") or ""))
            merged = dict(members_sorted[0])
            tracks: list[dict[str, Any]] = []
            dropped_paths: list[str] = []

            def _disc(track: dict[str, Any]) -> int:
                d = track.get("disc_no")
                return int(d) if is_int_no_bool(d) else 1

            def _tno(track: dict[str, Any]) -> int | None:
                n = track.get("track_no")
                return int(n) if is_int_no_bool(n) else None

            def _dup_title_key(track: dict[str, Any]) -> str:
                # Título para dedupe: sin artículo inicial ("A la luna…"
                # y "La luna…" son la misma pista en rips distintos).
                folded = _unicodedata.normalize(
                    "NFKD", str(track.get("title") or "")
                )
                ascii_txt = "".join(
                    c for c in folded if not _unicodedata.combining(c)
                ).lower()
                words = _re.findall(r"[a-z0-9]+", ascii_txt)
                while words and words[0] in {
                    "el", "la", "los", "las", "a", "un", "una",
                }:
                    words.pop(0)
                return "".join(words)

            for member in members_sorted:
                for t in (member.get("tracks") or []):
                    track = dict(t)
                    # Duplicada si ya hay una copia con mismo disco y
                    # título y (mismo nº, o alguna de las dos sin nº):
                    # la copia buena a veces no lleva nº en el nombre.
                    is_dup = any(
                        _disc(kept) == _disc(track)
                        and _dup_title_key(kept) == _dup_title_key(track)
                        and (
                            _tno(kept) is None
                            or _tno(track) is None
                            or _tno(kept) == _tno(track)
                        )
                        for kept in tracks
                    )
                    if is_dup:
                        dropped_paths.append(str(track.get("path") or ""))
                        continue
                    tracks.append(track)
            tracks.sort(key=_merged_track_order)
            merged["tracks"] = tracks
            if dropped_paths:
                merged["dropped_paths"] = dropped_paths
            merged["track_count"] = len(tracks)
            merged["subtitle"] = f"🎵 {songs_label(len(tracks))}"
            merged["disc_dirs"] = [
                str(m.get("rel_dir") or "") for m in members_sorted
            ]
            cover = next((t.get("cover") for t in tracks if t.get("cover")), None)
            if cover:
                merged["cover"] = cover
                merged["poster"] = cover
            fy = next(
                (m.get("folder_year") for m in members_sorted
                 if is_int_no_bool(m.get("folder_year"))),
                None,
            )
            if fy:
                merged["folder_year"] = fy
            out.append(merged)
        out.sort(
            key=lambda a: (
                str(a.get("rel_dir") or "") != "",
                str(a.get("rel_dir") or "").lower(),
            )
        )
        return out
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        # Warning (no debug): un fallo aquí deja álbumes duplicados
        # visibles sin ninguna pista en producción.
        logger.warning("core/music_library.py:_merge_duplicate_albums fallo ignorado: %r", exc)
        return albums


def build_music_library(
    tracks: list[dict[str, Any]],
    root_name: str = "",
) -> dict[str, Any]:
    """Agrupa por cantante: ``{artists, collections, singles, albums}``.

    - ``artists``: 1 tarjeta por cantante real con sus álbumes (grupos
      ``musicdir``) ordenados por año y sus sueltas.
    - ``collections``: tarjetas ``musiccollection`` por raíz-género
      (Dance, Bachata, Reggaeton…): mismos campos que un cantante pero
      sin fingir que son una persona. Se detectan por nombre conocido
      o por diversidad de artistas propios (tags/nombre) en la carpeta.
    - ``singles``: pistas sin cantante resolvible fuera de todo álbum
      (normalmente la raíz). Suelen ser pocas.
    - ``albums``: todos los grupos ``musicdir`` (compatibilidad),
      con CD1/CD2 fusionados y álbumes reagrupados por tag si el mismo
      disco aparece en varias carpetas.
    """
    albums = build_music_groups(tracks, root_name=root_name)
    albums = _regroup_by_album_tag(albums)
    albums = _merge_disc_albums(albums)
    collection_tops = _collection_tops(tracks)

    # Año del álbum = año más común de sus pistas.
    for album in albums:
        years: list[int] = []
        for t in (album.get("tracks") or []):
            try:
                y = t.get("year")
                if is_int_no_bool(y) and 1900 <= y <= 2100:
                    years.append(y)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("core/music_library.py:build_music_library fallo ignorado: %r", exc)
                continue
        if years:
            album["album_year"] = max(set(years), key=years.count)
        else:
            fy = album.get("folder_year")
            album["album_year"] = (
                fy if is_int_no_bool(fy) and 1900 <= fy <= 2100 else None
            )

    # Clave de cantante por álbum (voto mayoritario de sus pistas).
    for album in albums:
        votes: dict[str, int] = {}
        display: dict[str, str] = {}
        for t in (album.get("tracks") or []):
            try:
                key, disp = resolve_track_artist(t)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("core/music_library.py:build_music_library fallo ignorado: %r", exc)
                continue
            if key:
                votes[key] = votes.get(key, 0) + 1
                display.setdefault(key, disp)
        if votes:
            best = max(sorted(votes), key=lambda k: votes[k])
            album["artist_key"] = best
            album["artist"] = display.get(best, best)
        else:
            album["artist_key"] = ""
            album["artist"] = ""

    # Álbumes duplicados del mismo artista (carpeta copia): uno solo.
    albums = _merge_duplicate_albums(albums)

    # Artista visible por pista: muchas pistas no traen artista propio
    # (sin tag ni "Artista -" en el nombre) y sin esto la vista de
    # Canciones y su buscador no pueden mostrarlo ni encontrarlo.
    # Se anota el resuelto del álbum cuando coincide con el de la
    # pista; en su defecto, el resuelto propio de la pista.
    for album in albums:
        akey = str(album.get("artist_key") or "")
        adisp = str(album.get("artist") or "")
        for t in (album.get("tracks") or []):
            try:
                if t.get("display_artist"):
                    continue
                tk, tdisp = resolve_track_artist(t)
                chosen = ""
                if tk and tk == akey and tdisp:
                    chosen = tdisp
                elif adisp and tk and tk == akey:
                    chosen = adisp
                elif tdisp and tk == akey:
                    chosen = tdisp
                elif not akey and tdisp:
                    chosen = tdisp
                if chosen:
                    t["display_artist"] = chosen
            except Exception as exc:  # noqa: BLE001 - nunca lanza: pista sin anotar
                logger.debug("core/music_library.py:display_artist fallo ignorado: %r", exc)
                continue

    # Pistas sueltas de la raíz sin cantante -> "Varios".
    artists_map: dict[str, dict[str, Any]] = {}
    collections_map: dict[str, dict[str, Any]] = {}
    singles: list[dict[str, Any]] = []

    def _ensure(key: str, disp: str, *, collection: bool = False) -> dict[str, Any]:
        target = collections_map if collection else artists_map
        if key not in target:
            kind = KIND_COLLECTION if collection else KIND_ARTIST
            target[key] = {
                "id": f"{kind}:{key}",
                "kind": kind,
                "title": disp or key,
                "artist_key": key,
                "artist": disp or key,
                "albums": [],
                "loose_tracks": [],
                "track_count": 0,
                "album_count": 0,
                "duration_ms": None,
                "poster": None,
                "cover": None,
            }
        return target[key]

    for album in albums:
        rel = str(album.get("rel_dir") or "")
        key = str(album.get("artist_key") or "")
        if not key:
            # Álbum huérfano: la carpeta manda (p. ej. "Estopa").
            try:
                leaf = Path(rel).name if rel else ""
                key, disp = _folder_artist_candidate(leaf)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("core/music_library.py:build_music_library fallo ignorado: %r", exc)
                key, disp = "", ""
            if key:
                album["artist_key"] = key
                album["artist"] = disp
        if not key:
            # Sin cantante: si es la raíz, a sueltas; si no, artista=carpeta top.
            if not rel:
                for t in (album.get("tracks") or []):
                    singles.append(t)
                continue
            try:
                top = Path(rel).parts[0]
                key = _artist_key(_strip_container_words(top)) or _artist_key(top)
                disp = _strip_container_words(top) or top
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("core/music_library.py:build_music_library fallo ignorado: %r", exc)
                key, disp = "", ""
            if key:
                album["artist_key"] = key
                album["artist"] = disp
            else:
                continue
        # Raíz-género (Dance/Bachata/…): colección, no cantante. El álbum
        # conserva su artista propio votado si lo tiene; si el voto era
        # la propia colección, se vacía para no fingir una persona.
        top_key = _norm_key(Path(rel).parts[0]) if rel and Path(rel).parts else ""
        if rel and top_key in collection_tops:
            if str(album.get("artist_key") or "") == top_key:
                album["artist_key"] = ""
                album["artist"] = ""
            entry = _ensure(top_key, collection_tops[top_key], collection=True)
            entry["albums"].append(album)
            continue
        entry = _ensure(key, str(album.get("artist") or disp or key))
        if not rel:
            # Grupo raíz: sus pistas son sueltas del artista si lo tiene.
            for t in (album.get("tracks") or []):
                try:
                    tk, _ = resolve_track_artist(t)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("core/music_library.py:build_music_library fallo ignorado: %r", exc)
                    tk = ""
                if tk == key:
                    entry["loose_tracks"].append(t)
                else:
                    singles.append(t)
            continue
        entry["albums"].append(album)

    # Pistas sueltas fuera de todo álbum (raíz sin grupo).
    grouped_paths = set()
    for album in albums:
        for t in (album.get("tracks") or []):
            try:
                grouped_paths.add(str(t.get("path") or ""))
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("core/music_library.py:build_music_library fallo ignorado: %r", exc)
                continue
        # Copias descartadas al fusionar duplicados: ya están
        # representadas por su copia buena; no resurrectarlas.
        for dropped in (album.get("dropped_paths") or []):
            grouped_paths.add(str(dropped or ""))
    for t in (tracks or []):
        try:
            if str(t.get("path") or "") not in grouped_paths:
                singles.append(t)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/music_library.py:build_music_library fallo ignorado: %r", exc)
            continue

    # Sueltas sin album: anotar su artista resuelto propio si falta.
    for t in singles:
        try:
            if not t.get("display_artist"):
                _tk, _tdisp = resolve_track_artist(t)
                if _tdisp:
                    t["display_artist"] = _tdisp
        except Exception as exc:  # noqa: BLE001 - nunca lanza: pista sin anotar
            logger.debug("core/music_library.py:display_artist fallo ignorado: %r", exc)
            continue

    # Sueltas sin cantante (raíz u huérfanas) -> tarjeta "Varios".
    if singles:
        varios = _ensure("varios", "Varios")
        varios["loose_tracks"].extend(singles)

    def _finish(entries: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
        finished: list[dict[str, Any]] = []
        for _key, entry in entries.items():
            entry["albums"].sort(
                key=lambda a: (
                    0 if a.get("album_year") is not None else 1,
                    int(a.get("album_year") or 9999),
                    str(a.get("title") or "").lower(),
                )
            )
            flat: list[dict[str, Any]] = list(entry["loose_tracks"])
            for album in entry["albums"]:
                flat.extend(album.get("tracks") or [])
            entry["track_count"] = len(flat)
            entry["album_count"] = len(entry["albums"])
            # Duración total solo si hay duraciones reales conocidas.
            total_ms = 0
            known = 0
            for t in flat:
                d = t.get("duration_ms")
                if is_int_no_bool(d) and d > 0:
                    total_ms += d
                    known += 1
            entry["duration_ms"] = total_ms if known else None
            # Nombre visible = variante más frecuente entre sus pistas
            # (con la clave ya unificada: "Kiko & Shara" 11 gana a
            # "KiKo Y SaRa" 10). Solo cantantes reales, no colecciones.
            try:
                if entry.get("kind") == KIND_ARTIST and _key and _key != "varios":
                    counts: dict[str, int] = {}
                    first_seen: dict[str, int] = {}
                    for t in flat:
                        for cand in (
                            t.get("artist"), t.get("album_artist"), t.get("display_artist"),
                        ):
                            name = _clean_artist_name(str(cand or ""))
                            if name and _artist_key(name) == _key:
                                if name not in counts:
                                    first_seen[name] = len(first_seen)
                                counts[name] = counts.get(name, 0) + 1
                                break
                    if counts:
                        best = max(counts, key=lambda n: (counts[n], -first_seen[n]))
                        entry["title"] = best
                        entry["artist"] = best
            except Exception as exc:  # noqa: BLE001 - nunca lanza: se queda el primer nombre
                logger.debug("core/music_library.py:_finish fallo ignorado: %r", exc)
            n_alb = entry["album_count"]
            n_tr = entry["track_count"]
            icon = "📁" if entry.get("kind") == KIND_COLLECTION else "🎤"
            if n_alb and n_tr:
                entry["subtitle"] = (
                    f"{icon} {albums_label(n_alb)} · 🎵 {songs_label(n_tr)}"
                )
            elif n_alb:
                entry["subtitle"] = f"{icon} {albums_label(n_alb)}"
            else:
                entry["subtitle"] = f"🎵 {songs_label(n_tr)}"
            for album in entry["albums"]:
                cover = item_cover(album)
                if cover and not entry.get("cover"):
                    entry["cover"] = cover
                    entry["poster"] = cover
                    break
            finished.append(entry)
        finished.sort(key=lambda a: str(a.get("title") or "").lower())
        return finished

    artists = _finish(artists_map)
    collections = _finish(collections_map)
    return {
        "artists": artists,
        "collections": collections,
        "singles": singles,
        "albums": albums,
    }

def _group_display_name(rel_dir: str, root_name: str = "") -> str:
    """Nombre visible de la carpeta: última parte o raíz."""
    try:
        if not rel_dir:
            return root_name or "Música"
        leaf = Path(rel_dir).name or rel_dir
        return _clean_album_display_name(leaf, root_name)
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/music_library.py:_group_display_name fallo ignorado: %r", exc)
        return rel_dir or "Música"


def build_music_groups(
    tracks: list[dict[str, Any]],
    root_name: str = "",
) -> list[dict[str, Any]]:
    """Agrupa pistas planas en una tarjeta por carpeta exacta (``rel_dir``).

    1 tarjeta = 1 directorio real (incluida la raíz como grupo propio).
    Pistas ordenadas por ``track_no`` y luego título estable. Sin
    fusión por nombre: dos carpetas homónimas en rutas distintas son
    dos tarjetas.
    """
    by_dir: dict[str, list[dict[str, Any]]] = {}
    for t in tracks or []:
        if not isinstance(t, dict) or t.get("kind") != KIND_TRACK:
            continue
        rel = str(t.get("rel_dir") or "")
        if rel == ".":
            rel = ""
        by_dir.setdefault(rel, []).append(t)

    def _track_order(item: dict[str, Any]) -> tuple:
        no = item.get("track_no")
        try:
            has_no = 0 if (no is not None and int(no) > 0) else 1
            num = int(no) if no is not None else 10**6
        except (TypeError, ValueError):
            has_no, num = 1, 10**6
        return (
            has_no,
            num,
            str(item.get("title") or "").lower(),
            str(item.get("path") or ""),
        )

    groups: list[dict[str, Any]] = []
    for rel in sorted(by_dir, key=lambda r: (r != "", r.lower())):
        items = sorted(by_dir[rel], key=_track_order)
        if not items:
            continue
        cover = next((i.get("cover") for i in items if i.get("cover")), None)
        if cover is None:
            cover = next((i.get("poster") for i in items if i.get("poster")), None)
        gid = f"{KIND_ALBUM}:{rel or '.'}"
        if cover is None:
            # Respaldo: portada descargada en MEDIA_POSTERS_DIR por el
            # botón «Descargar portadas → Música» (si existe).
            try:
                from core.music_cover_downloader import downloaded_music_cover

                cover = downloaded_music_cover(gid)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: sin respaldo
                logger.debug(
                    "core/music_library.py:downloaded_music_cover fallo ignorado: %r", exc
                )
                cover = None
        count = len(items)
        # Año de la carpeta ("1994 - LAGRIMAS…") como reserva: el título
        # visible lo limpia, pero el año no debe perderse si ninguna
        # pista trae año propio.
        folder_year: int | None = None
        try:
            _ym = _re.match(r"\s*((?:19|20)\d{2})\b", Path(rel).name) if rel else None
            folder_year = int(_ym.group(1)) if _ym else None
        except Exception:  # noqa: BLE001 - sin año de carpeta si falla
            folder_year = None
        groups.append(
            {
                "id": gid,
                "kind": KIND_ALBUM,
                "title": _group_display_name(rel, root_name),
                "folder_year": folder_year,
                "rel_dir": rel,
                "subtitle": f"🎵 {songs_label(count)}",
                "track_count": count,
                "tracks": items,
                "poster": cover,
                "cover": cover,
            }
        )
    return groups
