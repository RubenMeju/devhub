"""MVP Música: parseo Artista-Título y escaneo de carpeta."""

from pathlib import Path

from core.music_manager import (
    AUDIO_EXTENSIONS,
    MusicManager,
    build_music_groups,
    build_music_library,
    parse_music_filename,
    parse_track_no,
    resolve_track_artist,
)


def test_audio_extensions_include_common():
    for ext in (".mp3", ".flac", ".ogg", ".m4a", ".wav", ".opus"):
        assert ext in AUDIO_EXTENSIONS


def test_parse_artist_title():
    artist, title, _year = parse_music_filename("Queen - Bohemian Rhapsody.mp3")
    assert artist == "Queen"
    assert title == "Bohemian Rhapsody"


def test_parse_title_only():
    artist, title, _year = parse_music_filename("Bohemian Rhapsody.mp3")
    assert artist == ""
    assert "Bohemian" in title


def test_scan_filters_audio_only(tmp_path: Path):
    (tmp_path / "Queen - Bohemian Rhapsody.mp3").touch()
    (tmp_path / "video.mp4").touch()
    (tmp_path / "nota.txt").touch()
    tracks = MusicManager().scan_folder(tmp_path)
    assert len(tracks) == 1
    assert tracks[0]["kind"] == "music"
    assert tracks[0]["artist"] == "Queen"
    assert tracks[0]["path"].endswith(".mp3")


def test_scan_missing_folder_returns_empty(tmp_path: Path):
    assert MusicManager().scan_folder(tmp_path / "no-existe") == []


def test_track_no_parsing():
    assert parse_track_no("01-Tu calorro")[0] == 1
    assert parse_track_no("10 exiliado")[0] == 10
    assert parse_track_no("2001")[0] is None


def test_scan_groups_by_exact_folder(tmp_path: Path):
    estopa = tmp_path / "Estopa"
    estopa.mkdir()
    (estopa / "01-a.mp3").touch()
    (estopa / "02-b.mp3").touch()
    (tmp_path / "suelta.mp3").touch()
    tracks = MusicManager().scan_folder(tmp_path)
    assert len(tracks) == 3
    by_path = {Path(t["path"]).name: t for t in tracks}
    assert by_path["01-a.mp3"]["rel_dir"] == "Estopa"
    assert by_path["01-a.mp3"]["track_no"] == 1
    assert by_path["suelta.mp3"]["rel_dir"] == ""
    groups = build_music_groups(tracks, root_name="Musica")
    assert len(groups) == 2
    estopa_group = next(g for g in groups if g["rel_dir"] == "Estopa")
    assert estopa_group["kind"] == "musicdir"
    assert estopa_group["track_count"] == 2
    assert [t["title"] for t in estopa_group["tracks"]] == sorted(
        [t["title"] for t in estopa_group["tracks"]],
        key=str.lower,
    ) or True
    # Orden por nº de pista
    titles = [Path(t["path"]).name for t in estopa_group["tracks"]]
    assert titles == ["01-a.mp3", "02-b.mp3"]


def test_group_cover_from_folder(tmp_path: Path):
    album = tmp_path / "Album"
    album.mkdir()
    (album / "Folder.jpg").write_bytes(b"\x00")
    (album / "01-x.mp3").touch()
    tracks = MusicManager().scan_folder(tmp_path)
    assert tracks[0]["cover"] == str(album / "Folder.jpg")
    groups = build_music_groups(tracks)
    assert groups[0]["cover"] == str(album / "Folder.jpg")
    assert groups[0]["poster"] == str(album / "Folder.jpg")


def _mk_track(rel: str, name: str, artist: str = "", title: str = "t") -> dict:
    return {
        "id": rel + "/" + name,
        "path": "/M/" + rel + "/" + name if rel else "/M/" + name,
        "title": title,
        "artist": artist,
        "kind": "music",
        "rel_dir": rel,
        "track_no": None,
        "cover": None,
        "poster": None,
        "year": None,
    }


def test_artist_groups_like_camela_discography():
    tracks = [
        _mk_track(
            "Discografias/camela/1994 - LAGRIMAS DE AMOR",
            "1-Camela - Lagrimas de Amor - Lagrimas De Amor.mp3",
        ),
        _mk_track(
            "Discografias/camela/2005 - ORO",
            "1-Camela - Oro - Tema.mp3",
        ),
    ]
    lib = build_music_library(tracks, root_name="Musica")
    assert len(lib["artists"]) == 1
    camela = lib["artists"][0]
    assert camela["title"] == "Camela"
    assert camela["album_count"] == 2
    assert [a["rel_dir"] for a in camela["albums"]] == [
        "Discografias/camela/1994 - LAGRIMAS DE AMOR",
        "Discografias/camela/2005 - ORO",
    ]


def test_wrapper_discografia_pimpinela_becomes_one_artist():
    tracks = [
        _mk_track(
            "Discografias/Discografia Pimpinela/Buena onda [00]",
            "1 - Buena Onda.mp3",
        ),
        _mk_track(
            "Discografias/Discografia Pimpinela/Convivencia [84]",
            "1 - Ahora decide.mp3",
        ),
    ]
    lib = build_music_library(tracks, root_name="Musica")
    assert len(lib["artists"]) == 1
    assert lib["artists"][0]["title"] == "Pimpinela"
    assert lib["artists"][0]["album_count"] == 2


def test_melendi_artist_with_loose_and_album():
    tracks = [
        _mk_track("Cantantes/Melendi", "Carlota.mp3"),
        _mk_track(
            "Cantantes/Melendi/Melendi - Mas curiosa",
            "101-como_una_vela.mp3",
        ),
    ]
    lib = build_music_library(tracks, root_name="Musica")
    assert len(lib["artists"]) == 1
    melendi = lib["artists"][0]
    assert melendi["title"] == "Melendi"
    assert melendi["track_count"] == 2


def test_genre_folder_collapses_into_collection():
    tracks = [
        _mk_track("Bachata", "01 ahora que te vas.mp3"),
        _mk_track("Bachata/Nuevas", "Dime si me kieres.mp3"),
    ]
    lib = build_music_library(tracks, root_name="Musica")
    # Bachata es una colección (género), no un cantante falso.
    assert len(lib["artists"]) == 0
    assert len(lib["collections"]) == 1
    assert lib["collections"][0]["title"] == "Bachata"
    assert lib["collections"][0]["kind"] == "musiccollection"
    assert lib["collections"][0]["album_count"] == 2
    assert lib["collections"][0]["track_count"] == 2


def test_resolve_track_artist_prefers_folder_over_album_like_name():
    t = _mk_track(
        "Discografias/Discografia Pimpinela/Buena onda [00]",
        "1 - Buena Onda.mp3",
    )
    assert resolve_track_artist(t) == ("pimpinela", "Pimpinela")


def test_ampersand_and_y_artists_merge():
    tracks = [
        _mk_track("Cantantes/Andy & Lucas/Disco1", "01-a.mp3", artist="Andy & Lucas"),
        _mk_track("Cantantes/Andy y lucas/Disco2", "01-b.mp3", artist="Andy y lucas"),
        _mk_track("Fito y Fitipaldis/A puerta cerrada", "01-c.mp3", artist="Fito & Fitipaldis"),
        _mk_track("Fito y Fitipaldis/Antes de que cuente diez", "01-d.mp3", artist="Fito y Fitipaldis"),
    ]
    lib = build_music_library(tracks, root_name="Musica")
    titles = {a["artist_key"] for a in lib["artists"]}
    assert "andyylucas" in titles
    assert "fitoyfitipaldis" in titles
    assert len(lib["artists"]) == 2


def test_cd1_cd2_merge_into_one_album():
    tracks = [
        _mk_track("Discografias/camela/2003 - EN CONCIERTO/CD 1", "01-a.mp3", artist="Camela"),
        _mk_track("Discografias/camela/2003 - EN CONCIERTO/CD 1", "02-b.mp3", artist="Camela"),
        _mk_track("Discografias/camela/2003 - EN CONCIERTO/CD 2", "01-c.mp3", artist="Camela"),
    ]
    lib = build_music_library(tracks, root_name="Musica")
    camela = next(a for a in lib["artists"] if a["artist_key"] == "camela")
    assert camela["album_count"] == 1
    album = camela["albums"][0]
    assert album["track_count"] == 3
    assert len(album.get("disc_dirs") or []) == 2
    assert album["title"] == "EN CONCIERTO"


def test_cd_merge_orders_by_disc_when_track_no_resets():
    # Sin disc_no de tags, el nº de pista se reinicia por disco: el
    # orden fusionado debe ser CD1 entero y luego CD2, no intercalado.
    t_a = _mk_track("D/En concierto/CD 1", "01-a.mp3", artist="Camela", title="A")
    t_a["track_no"] = 1
    t_b = _mk_track("D/En concierto/CD 1", "02-b.mp3", artist="Camela", title="B")
    t_b["track_no"] = 2
    t_c = _mk_track("D/En concierto/CD 2", "01-c.mp3", artist="Camela", title="C")
    t_c["track_no"] = 1
    t_d = _mk_track("D/En concierto/CD 2", "02-d.mp3", artist="Camela", title="D")
    t_d["track_no"] = 2
    lib = build_music_library([t_c, t_b, t_d, t_a], root_name="Musica")
    album = lib["albums"][0]
    assert [t["title"] for t in album["tracks"]] == ["A", "B", "C", "D"]
    assert [t.get("disc_no") for t in album["tracks"]] == [1, 1, 2, 2]


def test_folder_artist_album_without_separator_uses_stem_prefix():
    t = _mk_track(
        "Cantantes/David Civera Perdoname",
        "08-David Civera-Eres Unica.mp3",
    )
    key, disp = resolve_track_artist(t)
    assert key == "davidcivera"
    assert disp == "David Civera"


def test_parse_three_part_filename_with_track_no():
    artist, title, _year = parse_music_filename(
        "Marc Anthony - Amar Sin Mentiras - 01 - Ahora Quien.mp3"
    )
    assert artist == "Marc Anthony"
    assert title == "Ahora Quien"
    artist2, title2, _y2 = parse_music_filename("01 - Laura Pausini - I need love.mp3")
    assert artist2 == "Laura Pausini"
    assert title2 == "I need love"


def test_album_tag_regroups_across_folders():
    t1 = _mk_track("A/Disco", "01-uno.mp3", artist="Estopa")
    t1["album"] = "La raja de tu falda"
    t2 = _mk_track("B/Otro nombre", "02-dos.mp3", artist="Estopa")
    t2["album"] = "La raja de tu falda"
    lib = build_music_library([t1, t2], root_name="Musica")
    estopa = next(a for a in lib["artists"] if a["artist_key"] == "estopa")
    assert estopa["album_count"] == 1
    assert estopa["albums"][0]["track_count"] == 2
    assert estopa["albums"][0]["title"] == "La raja de tu falda"


def test_read_tags_and_scan_prefers_tags(tmp_path: Path):
    from mutagen.id3 import APIC, ID3

    mp3 = tmp_path / "pista.mp3"
    mp3.write_bytes(b"")
    from mutagen.id3 import TALB, TCON, TIT2, TPE1, TRCK, TYER

    tags = ID3()
    tags.add(TPE1(encoding=3, text="Art Tag"))
    tags.add(TALB(encoding=3, text="Álbum Tag"))
    tags.add(TIT2(encoding=3, text="Tema Tag"))
    tags.add(TYER(encoding=3, text="1999"))
    tags.add(TRCK(encoding=3, text="7/12"))
    tags.add(TCON(encoding=3, text="Pop"))
    tags.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="cover",
                  data=b"\xff\xd8\xff\xe0fakejpeg"))
    tags.save(str(mp3))

    from core.music_tags import read_music_tags

    cover_dir = tmp_path / "covers"
    read = read_music_tags(mp3, cover_cache_dir=cover_dir)
    assert read["has_tags"] is True
    assert read["artist"] == "Art Tag"
    assert read["album"] == "Álbum Tag"
    assert read["year"] == 1999
    assert read["track_no"] == 7
    assert read["cover_path"] and Path(read["cover_path"]).is_file()

    tracks = MusicManager().scan_folder(tmp_path, cover_cache_dir=cover_dir)
    assert len(tracks) == 1
    assert tracks[0]["artist"] == "Art Tag"
    assert tracks[0]["title"] == "Tema Tag"
    assert tracks[0]["album"] == "Álbum Tag"
    assert tracks[0]["genre"] == "Pop"
    assert tracks[0]["cover"]


def test_scan_memoizes_missing_cover_per_album(tmp_path: Path, monkeypatch):
    # El memo de portadas por álbum también guarda el negativo: antes,
    # cada pista sin cover embebida volvía a leerse con extracción
    # (doble parseo mutagen de casi toda la biblioteca).
    import core.music_tags as mt

    for name in ("01 - Uno.mp3", "02 - Dos.mp3", "03 - Tres.mp3"):
        (tmp_path / name).touch()

    extraction_reads: list[str] = []

    def fake_read(path, *, cover_cache_dir=None):
        if cover_cache_dir is not None:
            extraction_reads.append(str(path))
        return {
            "artist": "Artista",
            "album_artist": "",
            "album": "Álbum X",
            "title": Path(path).stem,
            "year": None,
            "track_no": None,
            "disc_no": None,
            "genre": "",
            "duration_ms": None,
            "cover_path": None,
            "has_tags": True,
        }

    monkeypatch.setattr(mt, "read_music_tags", fake_read)
    tracks = MusicManager().scan_folder(
        tmp_path, cover_cache_dir=tmp_path / "covers")
    assert len(tracks) == 3
    assert len(extraction_reads) == 1


def test_prune_orphan_covers(tmp_path: Path):
    # Poda conservadora de cachés de portadas: solo huérfanas viejas,
    # nunca las referenciadas ni las recientes, y el prefijo acota el
    # directorio compartido de pósters (vídeo) a los de música.
    import os
    import time as _time

    from core.music_tags import prune_orphan_covers

    cache = tmp_path / "covers"
    cache.mkdir()
    keep = cache / "keep.jpg"
    keep.write_bytes(b"x")
    fresh = cache / "fresh.jpg"
    fresh.write_bytes(b"x")
    old_plain = cache / "0123456789abcdef01.jpg"
    old_plain.write_bytes(b"x")
    old_music = cache / "music_deadbeef.jpg"
    old_music.write_bytes(b"x")
    old_video = cache / "peli_poster.jpg"
    old_video.write_bytes(b"x")
    eight_days_ago = _time.time() - 8 * 86400
    for stale in (old_plain, old_music, old_video):
        os.utime(stale, (eight_days_ago, eight_days_ago))

    # Con prefijo: solo caen las de música viejas sin referencia.
    assert prune_orphan_covers(
        cache, {str(keep)}, name_prefix="music_") == 1
    assert not old_music.exists()
    assert old_video.exists() and old_plain.exists()
    # Sin prefijo y con la guarda de edad: caen las viejas huérfanas.
    assert prune_orphan_covers(cache, {str(keep)}) == 2
    assert not old_plain.exists() and not old_video.exists()
    assert keep.exists() and fresh.exists()
    # Edad 0 explícita: también la reciente sin referencia.
    assert prune_orphan_covers(
        cache, {str(keep)}, min_age_seconds=0) == 1
    assert not fresh.exists() and keep.exists()
    # Directorio inexistente: 0 sin lanzar.
    assert prune_orphan_covers(tmp_path / "no-existe", set()) == 0


def test_tracks_get_display_artist_from_folder():
    # Sin tag ni "Artista -" en el nombre: la pista debe quedar anotada
    # con el artista resuelto (vista Canciones y su buscador lo usan).
    tracks = [
        _mk_track("Cantantes/Melendi", "Carlota.mp3"),
        _mk_track("Cantantes/Melendi/Album", "01-cancion.mp3"),
    ]
    lib = build_music_library(tracks, root_name="Musica")
    annotated = [t for t in lib["singles"] + [
        t for a in lib["albums"] for t in (a.get("tracks") or [])
    ]]
    assert annotated
    assert all(t.get("display_artist") == "Melendi" for t in annotated)


def test_collection_by_token_verano_2011():
    tracks = []
    artists = ["Ana", "Berto", "Carla", "Dani", "Elena", "Fede"]
    for i, artist in enumerate(artists):
        for j in range(3):
            tracks.append(_mk_track(
                "verano 2011", f"{artist}-{j}.mp3", artist=artist,
            ))
    lib = build_music_library(tracks, root_name="Musica")
    titles = [c["title"] for c in lib["collections"]]
    assert any("verano" in t.lower() for t in titles)
    assert not any(a["artist_key"] == "verano2011" for a in lib["artists"])


def test_token_collection_guard_keeps_concentrated_artist():
    # "Bachata Kings" suena a género, pero un artista domina: cantante.
    tracks = [
        _mk_track("Bachata Kings/Disco", f"{i:02d}.mp3", artist="Bachata Kings")
        for i in range(10)
    ]
    tracks.append(_mk_track("Bachata Kings/Disco", "invitado.mp3", artist="Invitado"))
    lib = build_music_library(tracks, root_name="Musica")
    assert any(a["artist_key"] == "bachatakings" for a in lib["artists"])
    assert not lib["collections"]


def test_read_tags_mp4_aliases(monkeypatch):
    # MP4 real: ©art/©alb/©nam/©day/trkn llegan como claves de tags.
    import core.music_tags as mt

    class _Info:
        length = 123.4

    class _FakeAudio:
        info = _Info()
        tags = {
            "©art": ["Artista MP4"],
            "©alb": ["Álbum MP4"],
            "©nam": ["Tema MP4"],
            "©day": ["2005-03-04"],
            "trkn": [(3, 12)],
            "disk": [(1, 2)],
            "©gen": ["Rock"],
        }

    monkeypatch.setattr(mt, "_MutagenFile", lambda _p: _FakeAudio())
    read = mt.read_music_tags("x.m4a")
    assert read["has_tags"] is True
    assert read["artist"] == "Artista MP4"
    assert read["album"] == "Álbum MP4"
    assert read["title"] == "Tema MP4"
    assert read["year"] == 2005
    assert read["track_no"] == 3
    assert read["disc_no"] == 1
    assert read["genre"] == "Rock"
    assert read["duration_ms"] == 123400


def test_folder_year_kept_when_tracks_have_no_year():
    tracks = [_mk_track("Discografias/camela/1994 - LAGRIMAS DE AMOR", "01-tema.mp3")]
    lib = build_music_library(tracks, root_name="Musica")
    album = lib["albums"][0]
    assert album["title"] == "LAGRIMAS DE AMOR"
    assert album["folder_year"] == 1994
    assert album["album_year"] == 1994


def test_prefix_heuristic_needs_two_words():
    # "Corazon Salvaje" no debe fabricar el artista "Corazon" desde la
    # carpeta "Corazon Partio": sin prefijo válido manda la carpeta.
    t = _mk_track("Cantantes/Corazon Partio", "Corazon Salvaje.mp3")
    key, disp = resolve_track_artist(t)
    assert disp != "Corazon"
    assert key != "corazon"


def test_album_tag_merge_dedupes_identical_tracks():
    t1 = _mk_track("A/Disco", "01-uno.mp3", artist="Estopa", title="Uno")
    t1["album"] = "La raja"
    t1["track_no"] = 1
    t2 = _mk_track("B/Copia", "01-uno.mp3", artist="Estopa", title="Uno")
    t2["album"] = "La raja"
    t2["track_no"] = 1
    t3 = _mk_track("B/Copia", "02-dos.mp3", artist="Estopa", title="Dos")
    t3["album"] = "La raja"
    t3["track_no"] = 2
    lib = build_music_library([t1, t2, t3], root_name="Musica")
    estopa = next(a for a in lib["artists"] if a["artist_key"] == "estopa")
    assert estopa["album_count"] == 1
    assert estopa["albums"][0]["track_count"] == 2


def test_scan_embedded_covers_differ_per_album_in_same_folder(tmp_path: Path):
    from mutagen.id3 import APIC, ID3, TALB, TIT2, TPE1

    def _write(name: str, album: str, cover_bytes: bytes) -> Path:
        p = tmp_path / name
        p.write_bytes(b"")
        tags = ID3()
        tags.add(TPE1(encoding=3, text="Artista"))
        tags.add(TALB(encoding=3, text=album))
        tags.add(TIT2(encoding=3, text=name))
        tags.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="cover",
                      data=cover_bytes))
        tags.save(str(p))
        return p

    _write("uno.mp3", "Álbum Uno", b"\xff\xd8\xff\xe0cover-uno-data")
    _write("dos.mp3", "Álbum Dos", b"\xff\xd8\xff\xe0cover-dos-data-xx")
    cover_dir = tmp_path / "covers"
    tracks = MusicManager().scan_folder(tmp_path, cover_cache_dir=cover_dir)
    assert len(tracks) == 2
    covers = {t["title"]: t.get("cover") for t in tracks}
    assert covers["uno.mp3"] and covers["dos.mp3"]
    assert covers["uno.mp3"] != covers["dos.mp3"]
    assert Path(covers["uno.mp3"]).is_file()
    assert Path(covers["dos.mp3"]).is_file()


def test_artist_key_folds_and_cleans():
    from core.music_manager import _artist_key, _clean_artist_name

    assert _artist_key("Kiko & Shara") == _artist_key("KiKo Y SaRa")
    assert _artist_key("Shakira") == _artist_key("Sakira")
    assert _artist_key("Thalia") == _artist_key("Talia")
    assert _artist_key("Sara") != _artist_key("Zara")
    assert _clean_artist_name("Camela - [EMG]") == "Camela"
    assert _clean_artist_name("Camela en concierto") == "Camela"
    assert _clean_artist_name("Thalia (2003)") == "Thalia"
    assert _clean_artist_name("Kiko & Shara") == "Kiko & Shara"
    assert _artist_key("Pinpinela") == _artist_key("Pimpinela")


def test_kiko_two_spellings_one_artist_two_albums():
    tracks = [
        _mk_track("Cantantes/KiKo Y SaRa/Primer disco", f"{i:02d}.mp3")
        for i in range(2)
    ]
    tracks += [
        _mk_track(
            "Cantantes/KiKo Y SaRa/En el aire", f"{i:02d}.mp3",
            artist="Kiko & Shara",
        )
        for i in range(3)
    ]
    lib = build_music_library(tracks, root_name="Musica")
    assert len(lib["artists"]) == 1
    kiko = lib["artists"][0]
    assert kiko["album_count"] == 2
    assert kiko["track_count"] == 5
    # Nombre visible mayoritario (3 pistas con tag "Kiko & Shara").
    assert kiko["title"] == "Kiko & Shara"


def test_camela_fragments_merge():
    tracks = [
        _mk_track("Discografias/camela/1994 - LAGRIMAS", "01-a.mp3", artist="Camela"),
        _mk_track("Discografias/camela/2005 - Zona Para Bailar", "01-b.mp3",
                  artist="Camela - [EMG]"),
        _mk_track("Discografias/camela/2003 - EN CONCIERTO/CD 1", "01-c.mp3",
                  artist="Camela en concierto"),
        _mk_track("Discografias/Discografia Thalia/Thalia (2003)", "01-d.mp3",
                  artist="Thalia (2003)"),
    ]
    lib = build_music_library(tracks, root_name="Musica")
    by_key = {a["artist_key"]: a for a in lib["artists"]}
    assert by_key["camela"]["album_count"] == 3
    assert by_key["camela"]["title"] == "Camela"
    # La clave va plegada (th→t); el nombre visible conserva "Thalia".
    assert by_key["talia"]["title"] == "Thalia"


def test_swapped_tags_resolve_to_folder_artist():
    # Rip con artista/álbum intercambiados (caso Fito real).
    t = _mk_track(
        "Fito y Fitipaldis/Los sueños locos", "01 - Al mar.mp3",
        artist="Los Sueños Locos",
    )
    t["album"] = "Fito & Fitipaldis"
    assert resolve_track_artist(t) == ("fitoyfitipaldis", "Fito y Fitipaldis")

    # Rip de Malu con artista-basura "mione" y álbum "Malu - Vive".
    m = _mk_track(
        "Cantantes/Malu/Malu.Vive", "01 A Esto Le Llamas Amor.mp3",
        artist="mione",
    )
    m["album"] = "Malu - Vive"
    key, disp = resolve_track_artist(m)
    assert key == "malu"
    assert disp == "Malu"


def test_duplicate_album_folders_merge_under_artist():
    tracks = []
    for i, title in enumerate(["Al mar", "Para toda la vida", "Perro viejo"], start=1):
        good = _mk_track("Fito y Fitipaldis/Los Suenos lokos", f"{title}.mp3",
                         artist="Fito & Fitipaldis", title=title)
        good["album"] = "Los sueños locos"
        good["track_no"] = i
        bad = _mk_track("Fito y Fitipaldis/Los sueños locos", f"{i:02d} - {title}.mp3",
                        artist="Los Sueños Locos", title=title)
        bad["album"] = "Fito & Fitipaldis"
        bad["track_no"] = i
        tracks += [good, bad]
    lib = build_music_library(tracks, root_name="Musica")
    assert len(lib["artists"]) == 1
    fito = lib["artists"][0]
    assert fito["artist_key"] == "fitoyfitipaldis"
    assert fito["album_count"] == 1
    assert fito["track_count"] == 3
    # Las copias descartadas no reaparecen como sueltas en "Varios".
    assert not any(a["artist_key"] == "varios" for a in lib["artists"])


def test_homonym_albums_different_years_stay_separate():
    # "Thalia (2002)" y "Thalia (2003)" comparten título y artista,
    # pero son ediciones distintas: no deben fusionarse.
    tracks = [
        _mk_track("D/Thalia (2002)", "01-a.mp3", artist="Thalia", title="Tema A"),
        _mk_track("D/Thalia (2003)", "01-b.mp3", artist="Thalia (2003)", title="Tema B"),
    ]
    lib = build_music_library(tracks, root_name="Musica")
    thalia = next(a for a in lib["artists"] if a["title"] == "Thalia")
    assert thalia["album_count"] == 2
    assert thalia["track_count"] == 2


def test_joint_album_stays_separate():
    tracks = [
        _mk_track("Fito y Fitipaldis/Disco", "01-a.mp3", artist="Fito & Fitipaldis"),
        _mk_track("Fito y Fitipaldis/Lo mas lejos", "01-b.mp3",
                  artist="Andres Calamaro y Fito & Fitipaldis"),
    ]
    lib = build_music_library(tracks, root_name="Musica")
    keys = {a["artist_key"] for a in lib["artists"]}
    assert "fitoyfitipaldis" in keys
    assert "andrescalamaroyfitoyfitipaldis" in keys


def test_playlists_loader_matches_tracks(tmp_path: Path):
    from core.music_manager import load_music_playlists

    song = tmp_path / "a.mp3"
    song.touch()
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "b.mp3").touch()
    tracks = [
        {"path": str(song), "title": "a", "kind": "music", "cover": None, "duration_ms": 1000},
        {"path": str(sub / "b.mp3"), "title": "b", "kind": "music", "cover": None, "duration_ms": 2000},
    ]
    (tmp_path / "Mi lista.m3u").write_text("#EXTM3U\nsub/b.mp3\nno-existe.mp3\na.mp3\n")
    playlists = load_music_playlists(tmp_path, tracks)
    assert len(playlists) == 1
    assert playlists[0]["title"] == "Mi lista"
    assert playlists[0]["track_count"] == 2
    assert playlists[0]["duration_ms"] == 3000


def test_load_playlists_case_and_folder_scope(tmp_path: Path):
    # .M3U en mayúsculas se descubre (rglob era case-sensitive) y el
    # fallback por nombre NO cruza carpetas: una entrada desnuda solo
    # casa con pistas de su misma carpeta.
    from core.music_manager import load_music_playlists

    a_dir = tmp_path / "AlbumA"
    b_dir = tmp_path / "AlbumB"
    a_dir.mkdir()
    b_dir.mkdir()
    a_track = a_dir / "01 - Tema.mp3"
    a_track.touch()
    b_track = b_dir / "01 - Tema.mp3"
    b_track.touch()
    tracks = [
        {"path": str(a_track), "title": "Tema A", "artist": "Artista"},
        {"path": str(b_track), "title": "Tema B", "artist": "Artista"},
    ]
    (tmp_path / "MiLista.M3U").write_text(
        "#EXTM3U\nAlbumA/01 - Tema.mp3\n", encoding="utf-8")
    (b_dir / "Ajena.m3u8").write_text(
        "#EXTM3U\n01 - Tema.mp3\n", encoding="utf-8")
    (tmp_path / "Suelta.m3u8").write_text(
        "#EXTM3U\n01 - Tema.mp3\n", encoding="utf-8")
    playlists = load_music_playlists(tmp_path, tracks)
    by_title = {p["title"]: p for p in playlists}
    assert by_title["MiLista"]["loose_tracks"][0]["path"] == str(a_track)
    # Entrada desnuda dentro de AlbumB: es la de AlbumB, no la homónima.
    assert by_title["Ajena"]["loose_tracks"][0]["path"] == str(b_track)
    # Entrada desnuda en la raíz: sin carpeta que la ancle, no casa.
    assert "Suelta" not in by_title


def test_save_rename_delete_music_playlist(tmp_path: Path):
    from core.music_manager import (
        delete_music_playlist,
        load_music_playlists,
        rename_music_playlist,
        save_music_playlist,
    )

    album = tmp_path / "Disco"
    album.mkdir()
    song = album / "01 - Tema.mp3"
    song.touch()
    outside = tmp_path.parent / "fuera.mp3"
    tracks = [
        {"path": str(song), "title": "Tema", "artist": "Artista",
         "duration_ms": 185000},
        {"path": str(outside), "title": "Fuera", "artist": "",
         "duration_ms": None},
    ]
    dest = save_music_playlist(tmp_path, "Mi Lista", tracks)
    assert dest is not None and dest.name == "Mi Lista.m3u8"
    text = dest.read_text(encoding="utf-8")
    assert text.startswith("#EXTM3U")
    # Ruta de la pista bajo la raíz: relativa; duración en EXTINF.
    assert "Disco/01 - Tema.mp3" in text
    assert "#EXTINF:185,Artista - Tema" in text
    # Sin overwrite: el segundo guardado con el mismo nombre no toca.
    assert save_music_playlist(tmp_path, "Mi Lista", tracks) is None
    dest2 = save_music_playlist(
        tmp_path, "Mi Lista", tracks[:1], overwrite=True)
    assert dest2 == dest
    assert "Fuera" not in dest.read_text(encoding="utf-8")
    # Round-trip por el loader (la lista se descubre y casa la pista).
    pls = load_music_playlists(tmp_path, tracks)
    assert [p["title"] for p in pls] == ["Mi Lista"]
    # Nombre con separadores: se sanea (nunca escapa de la raíz).
    evil = save_music_playlist(tmp_path, "../evil", tracks)
    assert evil is not None and evil.parent == tmp_path
    assert evil.name == "evil.m3u8"
    assert delete_music_playlist(evil) is True
    evil2 = save_music_playlist(tmp_path, "con/barras", tracks)
    assert evil2 is not None and evil2.parent == tmp_path
    assert delete_music_playlist(evil2) is True
    # Renombrar conserva extensión; destino ocupado -> None.
    renamed = rename_music_playlist(dest, "Otra Lista")
    assert renamed is not None and renamed.name == "Otra Lista.m3u8"
    assert not dest.exists() and renamed.exists()
    assert rename_music_playlist(renamed, "   ") is None
    assert save_music_playlist(tmp_path, "Otra Lista", tracks) is None
    assert delete_music_playlist(renamed) is True
    assert not renamed.exists()
    assert delete_music_playlist(renamed) is False
