"""Portadas de música: diálogo, buscador iTunes y respaldo en el escaneo."""

from __future__ import annotations

import json
from pathlib import Path

from tests.helpers import qapp as ensure_qapp


def test_poster_dialog_music_only_filter():
    ensure_qapp()
    from ui.poster_dialog import PosterDownloadDialog

    dialog = PosterDownloadDialog(
        None, movies_count=10, series_count=4, downloads_count=2, music_count=7
    )
    sel = dialog.selections()
    assert sel["music"] is True
    assert sel["movies"] is True

    dialog.chk_movies.setChecked(False)
    dialog.chk_series.setChecked(False)
    dialog.chk_downloads.setChecked(False)
    sel = dialog.selections()
    assert sel["music"] is True
    assert not sel["movies"] and not sel["series"] and not sel["downloads"]
    assert "7 elementos" in dialog.info_label.text()
    dialog.close()


def test_pick_best_result_matching():
    from core.music_cover_downloader import pick_best_result

    results = [
        {"collectionName": "Otro Disco", "artistName": "Camela",
         "artworkUrl100": "https://img/otro.jpg"},
        {"collectionName": "Lagrimas de Amor", "artistName": "Camela",
         "artworkUrl100": "https://img/100x100bb.jpg"},
    ]
    best = pick_best_result(results, "Lágrimas de amor", "Camela")
    assert best is not None
    assert best["collectionName"] == "Lagrimas de Amor"
    # Sin coincidencia suficiente no se descarga nada (no otro disco).
    assert pick_best_result(results, "Disco Inexistente XYZ", "Nadie") is None


def test_upgrade_artwork_url():
    from core.music_cover_downloader import upgrade_artwork_url

    url = "https://is1-ssl.mzstatic.com/image/thumb/Music/100x100bb.jpg"
    assert upgrade_artwork_url(url).endswith("600x600bb.jpg")
    assert upgrade_artwork_url("https://img/cover.png") == "https://img/cover.png"


def test_search_itunes_cover_with_fake_http(monkeypatch):
    import core.music_cover_downloader as mc

    seen_urls: list[str] = []

    def fake_get(url: str, timeout: float, deadline: float | None = None) -> bytes:
        seen_urls.append(url)
        if "itunes.apple.com/search" in url:
            payload = {"results": [{
                "collectionName": "En el aire",
                "artistName": "Kiko & Shara",
                "artworkUrl100": "https://img.example/100x100bb.jpg",
            }]}
            return json.dumps(payload).encode("utf-8")
        return b"\xff\xd8\xff\xe0fake-jpeg-data"

    monkeypatch.setattr(mc, "_http_get_bytes", fake_get)
    data = mc.search_itunes_cover("En el aire", "Kiko & Shara")
    assert data is not None and data[:3] == b"\xff\xd8\xff"
    assert any("600x600bb.jpg" in u for u in seen_urls)  # carátula grande


def test_save_and_lookup_roundtrip(tmp_path: Path):
    from core.music_cover_downloader import (
        downloaded_music_cover,
        music_cover_filename,
        save_music_cover,
    )

    album_id = "musicdir:Cantantes/KiKo Y SaRa/En el aire"
    assert downloaded_music_cover(album_id, base=tmp_path) is None
    saved = save_music_cover(album_id, b"\xff\xd8\xffdata", tmp_path)
    assert saved is not None and Path(saved).is_file()
    assert Path(saved).name == music_cover_filename(album_id)
    assert downloaded_music_cover(album_id, base=tmp_path) == saved
    # Id distinto -> fichero distinto (sin colisión por carpeta).
    assert music_cover_filename("musicdir:Otro") != music_cover_filename(album_id)


def test_pick_deezer_exact_and_year_rescue_and_reject():
    from core.music_cover_downloader import pick_deezer_result

    baute = [
        {"title": "Tranqui", "artist": {"name": "Carlos Baute"},
         "release_date": "2019-01-01", "cover_xl": "https://cdns/tranqui.jpg"},
        {"title": "Baute", "artist": {"name": "Carlos Baute"},
         "release_date": "2005-01-01", "cover_xl": "https://cdns/baute.jpg"},
    ]
    best = pick_deezer_result(baute, "Baute", "Carlos Baute", year=2005)
    assert best is not None and best["title"] == "Baute"

    # Título de carpeta inútil ("Orozco"): rescata el único álbum del
    # artista en el año buscado.
    orozco = [
        {"title": "El Principio Del Comienzo",
         "artist": {"name": "Antonio Orozco"}, "release_date": "2004-01-01"},
        {"title": "Cadizfornia", "artist": {"name": "Antonio Orozco"},
         "release_date": "2006-01-01"},
    ]
    rescued = pick_deezer_result(orozco, "Orozco", "Antonio Orozco", year=2006)
    assert rescued is not None and rescued["title"] == "Cadizfornia"

    # Basura de buscador (artista equivocado): sin certeza -> None.
    junk = [
        {"title": "La Casa en el Aire", "artist": {"name": "Ëda Diaz"},
         "release_date": "2020-01-01"},
    ]
    assert pick_deezer_result(junk, "En el aire", "Kiko & Shara") is None


def test_search_deezer_cover_fake_http(monkeypatch):
    import core.music_cover_downloader as mc

    seen: list[str] = []

    def fake_get(url: str, timeout: float) -> bytes:
        seen.append(url)
        if "api.deezer.com" in url:
            payload = {"data": [{
                "title": "Baute", "artist": {"name": "Carlos Baute"},
                "release_date": "2005-01-01",
                "cover_xl": "https://cdns-images.dzcdn.net/baute.jpg",
            }]}
            return json.dumps(payload).encode("utf-8")
        return b"\xff\xd8\xff\xe0deezer-jpeg"

    monkeypatch.setattr(mc, "_http_get_bytes_retry", fake_get)
    data = mc.search_deezer_cover("Baute", "Carlos Baute", year=2005)
    assert data is not None and data[:3] == b"\xff\xd8\xff"
    assert any("dzcdn" in u for u in seen)


def test_search_deezer_year_rescue_via_artist_albums(monkeypatch):
    import core.music_cover_downloader as mc

    def fake_get(url: str, timeout: float) -> bytes:
        if "search/artist" in url:
            return json.dumps({"data": [{"id": 12142, "name": "Antonio Orozco"}]}).encode()
        if "/artist/12142/albums" in url:
            return json.dumps({"data": [
                {"title": "El Principio Del Comienzo", "artist": {"name": "Antonio Orozco"},
                 "release_date": "2004-01-01", "cover_xl": "https://cdns/2004.jpg"},
                {"title": "Cadizfornia", "artist": {"name": "Antonio Orozco"},
                 "release_date": "2006-10-26", "cover_xl": "https://cdns/cadiz.jpg"},
                {"title": "Cadizfornia", "artist": {"name": "Antonio Orozco"},
                 "release_date": "2006-01-01", "cover_xl": "https://cdns/cadiz2.jpg"},
            ]}).encode()
        if "search/album" in url:
            return json.dumps({"data": []}).encode()
        return b"\xff\xd8\xff\xe0cadizfornia-jpeg"

    monkeypatch.setattr(mc, "_http_get_bytes_retry", fake_get)
    data = mc.search_deezer_cover("Orozco", "Antonio Orozco", year=2006)
    assert data is not None and data[:3] == b"\xff\xd8\xff"


def test_itunes_retry_after_403(monkeypatch):
    import urllib.error

    import core.music_cover_downloader as mc

    calls = {"n": 0}

    def flaky(url: str, timeout: float, deadline: float | None = None) -> bytes:
        if "itunes.apple.com/search" in url:
            calls["n"] += 1
            if calls["n"] == 1:
                raise urllib.error.HTTPError(url, 403, "Forbidden", {}, None)
            payload = {"results": [{
                "collectionName": "En el aire", "artistName": "Kiko & Shara",
                "artworkUrl100": "https://img/100x100bb.jpg",
            }]}
            return json.dumps(payload).encode("utf-8")
        return b"\xff\xd8\xff\xe0itunes-jpeg"

    monkeypatch.setattr(mc, "_http_get_bytes", flaky)
    monkeypatch.setattr("time.sleep", lambda _s: None)
    data = mc.search_itunes_cover("En el aire", "Kiko & Shara")
    assert data is not None and data[:3] == b"\xff\xd8\xff"
    assert calls["n"] == 2  # reintentó tras el 403


def test_best_album_tag_and_enrich():
    from core.music_cover_downloader import best_album_tag, enrich_album_search_fields

    album = {
        "id": "musicdir:x", "title": "Carlos Baute", "artist": "Carlos Baute",
        "album_year": 2005,
        "tracks": [
            {"album": "Baute"}, {"album": "Baute"}, {"album": ""}, {"album": "Otro"},
        ],
    }
    assert best_album_tag(album) == "Baute"
    enriched = enrich_album_search_fields(album)
    assert enriched["search_title"] == "Baute"
    assert enriched["year"] == 2005
    assert enriched["title"] == "Carlos Baute"  # el visible no cambia


def test_build_groups_uses_downloaded_cover_fallback(tmp_path: Path, monkeypatch):
    import core.music_cover_downloader as mc
    from core.music_manager import build_music_groups

    fake = tmp_path / "fake-cover.jpg"
    fake.write_bytes(b"\xff\xd8\xffx")
    monkeypatch.setattr(
        mc, "downloaded_music_cover", lambda gid, base=None: str(fake)
    )
    tracks = [{
        "id": "t1", "kind": "music", "title": "Tema", "artist": "Artista",
        "path": "/M/Artista/Disco/01.mp3", "rel_dir": "Artista/Disco",
        "track_no": 1, "cover": None, "poster": None,
    }]
    groups = build_music_groups(tracks)
    assert len(groups) == 1
    assert groups[0]["cover"] == str(fake)
    assert groups[0]["poster"] == str(fake)


def test_cover_batch_total_failure_warns(caplog, tmp_path):
    # Fallo total del lote (sin red/servicios caídos) debe verse a
    # nivel warning, no esconderse en debug.
    import logging
    from unittest import mock

    ensure_qapp()
    from core import music_cover_downloader as mcd

    thread = mcd.MusicCoverDownloaderThread(
        [{"id": "a1", "title": "Disco", "artist": "Artista"}],
        tmp_path,
    )
    payloads = []
    thread.completed.connect(payloads.append)
    with mock.patch.object(mcd, "search_deezer_cover", return_value=None), \
            mock.patch.object(mcd, "search_itunes_cover", return_value=None), \
            caplog.at_level(
                logging.WARNING, logger="core.music_cover_downloader"):
        thread.run()
    assert payloads and payloads[0]["errors"] == ["a1"]
    assert any("ninguna conseguida" in r.message for r in caplog.records)
