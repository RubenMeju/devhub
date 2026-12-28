"""Página Música dedicada: sub-vistas, navegación en línea y señales."""

from __future__ import annotations

from tests.helpers import qapp as ensure_qapp


def _sample():
    track1 = {
        "id": "t1", "kind": "music", "title": "Tema Uno", "artist": "Cantante Uno",
        "album": "Disco Uno", "path": "/m/c1.mp3", "track_no": 1,
        "duration_ms": 180000, "year": 2001, "cover": None, "poster": None,
    }
    track2 = dict(track1, id="t2", title="Tema Dos", path="/m/c2.mp3", track_no=2,
                  duration_ms=120000)
    album = {
        "id": "musicdir:Disco Uno", "kind": "musicdir", "title": "Disco Uno",
        "artist": "Cantante Uno", "artist_key": "cantanteuno",
        "rel_dir": "Cantante Uno/Disco Uno", "tracks": [track1, track2],
        "track_count": 2, "album_year": 2001, "cover": None, "poster": None,
        "subtitle": "🎵 2 canciones",
    }
    artist = {
        "id": "musicartist:cantanteuno", "kind": "musicartist",
        "title": "Cantante Uno", "artist_key": "cantanteuno",
        "artist": "Cantante Uno", "albums": [album], "loose_tracks": [],
        "track_count": 2, "album_count": 1, "duration_ms": 300000,
        "cover": None, "poster": None, "subtitle": "🎤 1 álbum · 🎵 2 canciones",
    }
    collection = dict(artist, id="musiccollection:dance", kind="musiccollection",
                      title="Dance", artist_key="dance")
    return artist, album, [track1, track2], [collection]


def test_music_page_library_views_and_stats():
    ensure_qapp()
    from ui.music_page import MusicPage

    artist, album, tracks, collections = _sample()
    page = MusicPage()
    page.set_library(artists=[artist], albums=[album], tracks=tracks, collections=collections)
    page.resize(1000, 700)
    assert "1 cantantes" in page.stats_label.text()
    assert "2 canciones" in page.stats_label.text()
    assert page.model_size() == 1  # vista Cantantes

    page._set_view("albums")
    assert page.model_size() == 1
    page._set_view("tracks")
    assert page.model_size() == 2
    assert page.track_list.count() == 2
    page._set_view("collections")
    assert page.model_size() == 1
    page.close()


def test_music_page_navigation_artist_album_back():
    ensure_qapp()
    from ui.music_page import MusicPage

    artist, album, tracks, _collections = _sample()
    page = MusicPage()
    played: list[dict] = []
    page.play_track_requested.connect(played.append)
    page.set_library(artists=[artist], albums=[album], tracks=tracks, collections=[])
    page.resize(1000, 700)
    page.show()
    from PySide6.QtWidgets import QApplication

    QApplication.processEvents()
    assert page.current_view() == "library"

    page.show_artist(artist)
    QApplication.processEvents()
    assert page.current_view() == "artist"
    assert page._artist_albums_list.count() == 1

    page.show_album(album, artist=artist)
    QApplication.processEvents()
    assert page.current_view() == "album"
    assert page._album_tracks_list.count() == 2
    line = page._album_tracks_list.item(0).text()
    assert "Tema Uno" in line
    assert "3:00" in line

    # itemActivated (doble clic o Enter) reproduce desde el álbum.
    page._album_tracks_list.itemActivated.emit(page._album_tracks_list.item(0))
    assert played and played[-1]["title"] == "Tema Uno"

    page.go_back()
    QApplication.processEvents()
    assert page.current_view() == "artist"
    # Y desde el cantante, abrir un álbum es también itemActivated.
    page._artist_albums_list.itemActivated.emit(page._artist_albums_list.item(0))
    QApplication.processEvents()
    assert page.current_view() == "album"
    page.go_back()
    QApplication.processEvents()
    assert page.current_view() == "artist"
    page.go_back()
    QApplication.processEvents()
    assert page.current_view() == "library"

    # Doble clic en pista de la biblioteca -> señal de reproducción.
    # La vista está ordenada A–Z: la fila 1 es "Tema Uno" (Dos va antes).
    page._set_view("tracks")
    page._on_track_list_double(page.track_list.item(1), page.track_list)
    assert played and played[0]["title"] == "Tema Uno"
    page.close()


def test_music_page_local_search_filters():
    ensure_qapp()
    from ui.music_page import MusicPage

    artist, album, tracks, _collections = _sample()
    page = MusicPage()
    page.set_library(artists=[artist], albums=[album], tracks=tracks, collections=[])
    # La búsqueda lleva debounce (180 ms): se dispara el temporizador
    # para aplicar el filtro como haría el bucle de eventos.
    page.search_edit.setText("no existe")
    page._search_timer.timeout.emit()
    assert page.model_size() == 0
    page.search_edit.setText("cantante")
    page._search_timer.timeout.emit()
    assert page.model_size() == 1
    page.close()


def test_media_card_square_music():
    ensure_qapp()
    from ui.media_card import MediaCard

    square = MediaCard("musicartist:x", "Melendi", "musicartist", None, card_width=160, square=True)
    assert square._card_height == 160
    portrait = MediaCard("movie:x", "Peli", "movie", None, card_width=160)
    assert portrait._card_height == 240
    square.close()
    portrait.close()


def test_queue_reorder_permutes_queue():
    ensure_qapp()
    from ui.ocio_music import OcioMusicMixin

    # Instancia del mixin sin __init__: los atributos de cola son
    # propiedades sobre MusicQueueState (hacen falta setters reales).
    fake = object.__new__(OcioMusicMixin)
    fake._music_queue = [
        {"path": "/a.mp3"}, {"path": "/b.mp3"}, {"path": "/c.mp3"},
    ]
    fake._music_queue_pos = 1
    fake._music_queue_active = True
    fake._music_shuffle_order = [0, 1, 2]
    fake._refreshed = False
    fake._refresh_music_queue_panel = lambda: setattr(fake, "_refreshed", True)
    fake._music_push_state = lambda: None
    fake._music_queue_pos_int = lambda: fake._music_queue_pos
    OcioMusicMixin.music_queue_reorder(fake, [2, 0, 1])
    assert [t["path"] for t in fake._music_queue] == ["/c.mp3", "/a.mp3", "/b.mp3"]
    assert fake._music_queue_pos == 2  # /b.mp3 sigue siendo la actual
    assert fake._music_shuffle_order is None


def test_row_model_music_row_and_continue():
    from core.row_model import build_rows

    artist = {
        "id": "musicartist:x", "kind": "musicartist", "title": "Cantante",
        "albums": [{"tracks": [{
            "progress_ms": 50000, "duration_ms": 200000,
            "watched_at": "2026-01-01T10:00:00+00:00",
        }]}],
        "loose_tracks": [],
    }
    rows = build_rows([], [], [], [], music=[artist])
    ids = [r.row_id for r in rows]
    assert "music" in ids
    music_row = next(r for r in rows if r.row_id == "music")
    assert music_row.title == "Tu música"
    # La música nunca entra en «Continuar viendo» (decisión de producto):
    # una pista a medias es solo marca de escuchado, no un visionado en curso.
    assert "continue" not in ids
    # Sin music=, comportamiento histórico intacto.
    assert build_rows([], [], [], []) == []


def test_recent_ts_parses_timezones():
    # Comparar las ISO como strings ordenaba mal con zonas distintas:
    # 09:00+02:00 son las 07:00 UTC, ANTES que las 08:00 UTC.
    ensure_qapp()
    from ui.music_page import _recent_ts, _recent_ts_value

    assert _recent_ts_value("2026-01-01T09:00:00+02:00") < _recent_ts_value(
        "2026-01-01T08:00:00+00:00")
    # Naive se interpreta como UTC: mismo instante que con +00:00.
    assert _recent_ts_value("2026-01-01T08:00:00")[0] == _recent_ts_value(
        "2026-01-01T08:00:00+00:00")[0]
    assert _recent_ts_value("basura") == (0.0, "basura")
    item = {"tracks": [
        {"watched_at": "2026-01-01T09:00:00+02:00"},
        {"watched_at": "2026-01-01T08:00:00+00:00"},
    ]}
    assert _recent_ts(item) == _recent_ts_value("2026-01-01T08:00:00+00:00")


def test_music_page_search_folds_accents_and_debounces():
    ensure_qapp()
    from ui.music_page import MusicPage, _fold_search

    assert _fold_search("Canción") == "cancion"
    assert _fold_search("CANCIÓN") == "cancion"

    artist, album, tracks, collections = _sample()
    tracks = [dict(tracks[0], title="Canción Uno")] + list(tracks[1:])
    page = MusicPage()
    page.set_library(artists=[artist], albums=[album], tracks=tracks,
                     collections=collections)
    page._set_view("tracks")
    # Teclear no reconstruye al instante (debounce de 180 ms).
    page._on_search_changed("cancion")
    assert page._search == "cancion"
    assert page.track_list.count() == 2
    # Al vencer el temporizador filtra sin distinguir tildes.
    page._search_timer.timeout.emit()
    assert page.track_list.count() == 1
    # Consulta con tilde y mayúsculas: mismo resultado.
    page._on_search_changed("CANCIÓN")
    page._search_timer.timeout.emit()
    assert page.track_list.count() == 1
    # Sin resultados: el aviso muestra el texto tal cual se escribió.
    page._on_search_changed("zzz")
    page._search_timer.timeout.emit()
    assert page.track_list.count() == 0
    assert "«zzz»" in page._view_empty_label.text()
    page.close()


def test_music_page_tracks_view_emits_queue_context():
    ensure_qapp()
    from ui.music_page import MusicPage

    artist, album, tracks, collections = _sample()
    page = MusicPage()
    page.set_library(artists=[artist], albums=[album], tracks=tracks,
                     collections=collections)
    page._set_view("tracks")
    got = []
    page.play_track_requested.connect(got.append)
    item = page.track_list.item(0)
    page._on_track_list_double(item, page.track_list)
    assert got and got[0]["_queue_context"]
    visible_titles = [t["title"] for t in got[0]["_queue_context"]]
    # Orden visible de la lista (A-Z: «Dos» < «Uno»).
    assert visible_titles == ["Tema Dos", "Tema Uno"]
    page.close()
