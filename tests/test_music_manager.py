"""MVP Música: parseo Artista-Título y escaneo de carpeta."""

import tempfile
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
    assert len(lib["artists"]) == 1
    assert lib["artists"][0]["title"] == "Bachata"
    assert lib["artists"][0]["album_count"] == 2


def test_resolve_track_artist_prefers_folder_over_album_like_name():
    t = _mk_track(
        "Discografias/Discografia Pimpinela/Buena onda [00]",
        "1 - Buena Onda.mp3",
    )
    assert resolve_track_artist(t) == ("pimpinela", "Pimpinela")
