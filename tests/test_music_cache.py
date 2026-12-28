"""Caché musical persistida + escaneo solo manual.

- La biblioteca de música se carga desde ``music_library.json`` al
  abrir (sin escanear): una pestaña nueva con caché nace poblada.
- ``_start_scan`` (vídeo) y el arranque ya no lanzan el escaneo
  musical; solo ``start_music_scan()`` (botón en la página Música).
- Cambiar la carpeta de música invalida caché y memoria.
"""

from __future__ import annotations

import time

import pytest

from tests.helpers import pump, qapp as ensure_qapp
from tests.test_music_page import _sample


def test_cache_roundtrip_folder_version_and_corruption(tmp_path):
    from core.music_cache import (
        MUSIC_CACHE_VERSION,
        delete_music_library,
        load_music_library,
        save_music_library,
    )

    base = tmp_path / "music_library.json"
    folder = str(tmp_path / "music")
    tracks = [{"path": "/music/a.mp3", "title": "Tema", "artist": "Cantante"}]
    assert save_music_library(tracks, folder, base)
    assert not list(tmp_path.glob("*.tmp-*"))
    assert load_music_library(folder, base) == tracks
    assert load_music_library(str(tmp_path / "otra"), base) is None

    # Versión distinta: caché ignorada.
    import json

    data = json.loads(base.read_text(encoding="utf-8"))
    data["version"] = MUSIC_CACHE_VERSION + 99
    base.write_text(json.dumps(data), encoding="utf-8")
    assert load_music_library(folder, base) is None

    # Corrupto: ignorado sin lanzar.
    base.write_text("{no json", encoding="utf-8")
    assert load_music_library(folder, base) is None

    assert delete_music_library(base)
    assert not base.exists()
    assert load_music_library(folder, base) is None


@pytest.fixture()
def make_tab(tmp_path, monkeypatch):
    ensure_qapp()
    cache_file = tmp_path / "music_library.json"
    monkeypatch.setattr("core.config.MUSIC_LIBRARY_FILE", cache_file)
    tabs = []

    def _make(media_extra: dict | None = None):
        from core.media_manager import MediaManager
        from ui.ocio_tab import OcioTab

        media = {
            "movies_folder": "",
            "series_folder": "",
            "download_folders": [],
            "scan_on_startup": True,
            "music_folder": str(tmp_path / "music"),
        }
        if media_extra:
            media.update(media_extra)
        tab = OcioTab(config={"media": media})
        tab._media_manager = MediaManager(str(tmp_path / "history.json"))
        tabs.append(tab)
        return tab

    yield _make, cache_file, tmp_path

    for tab in tabs:
        try:
            tab.cleanup()
        except Exception:  # noqa: BLE001 - teardown de test
            pass
        try:
            tab.deleteLater()
        except Exception:  # noqa: BLE001 - teardown de test
            pass
    pump()


def _wait_until(predicate, timeout: float = 20.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        pump()
        if predicate():
            return True
        time.sleep(0.02)
    return predicate()


def test_startup_never_scans_music(make_tab):
    make, _cache, _tmp = make_tab
    tab = make()
    calls: list = []
    tab._start_music_scan = lambda folder: calls.append(folder) or True  # type: ignore[method-assign]
    # Solo carpeta de música: el arranque no debe escanear nada.
    assert tab.maybe_start_scan_on_startup() is False
    assert calls == []
    assert getattr(tab, "_music_thread", None) is None


def test_video_start_scan_does_not_touch_music(make_tab):
    make, _cache, tmp = make_tab
    movies = tmp / "pelis"
    movies.mkdir()
    tab = make({"movies_folder": str(movies)})
    calls: list = []
    tab._start_music_scan = lambda folder: calls.append(folder) or True  # type: ignore[method-assign]
    assert tab._start_scan() is True
    assert calls == []
    thread = getattr(tab, "_scan_thread", None)
    assert thread is not None
    assert _wait_until(lambda: not tab._is_scanning)


def test_manual_music_scan_populates_and_caches(make_tab):
    make, cache_file, tmp = make_tab
    music = tmp / "music"
    music.mkdir()
    (music / "Tema Uno.mp3").write_bytes(b"fake-audio")
    tab = make()
    assert tab.start_music_scan() is True
    # F3: tras el escaneo, construcción y persistencia corren en
    # fondo; esperar a los tres hilos antes de asertar.
    assert _wait_until(
        lambda: getattr(tab, "_music_thread", None) is None
        and getattr(tab, "_music_build_thread", None) is None
        and getattr(tab, "_music_persist_thread", None) is None)
    assert len(tab._music_items) == 1
    assert cache_file.is_file()

    from core.music_cache import load_music_library

    cached = load_music_library(str(music), cache_file)
    assert cached is not None and len(cached) == 1


def test_fresh_tab_loads_from_cache_without_scanning(make_tab):
    make, cache_file, tmp = make_tab
    music = tmp / "music"
    music.mkdir()
    artist, album, tracks, _c = _sample()
    tab = make()
    tab._apply_music_tracks(tracks, str(music))
    from core.music_cache import save_music_library

    assert save_music_library(tracks, str(music), cache_file)

    fresh = make()
    # __init__ arranca la carga de caché en un hilo (arranque sin
    # bloquear la GUI): esperar a que el slot la aplique (y a que la
    # construcción en fondo F3 publique).
    assert _wait_until(lambda: getattr(fresh, "_music_cache_thread", None) is None
                       and getattr(fresh, "_music_build_thread", None) is None)
    # Sin hilo de escaneo en marcha.
    assert getattr(fresh, "_music_thread", None) is None
    assert {t["path"] for t in fresh._music_items} == {t["path"] for t in tracks}
    assert len(fresh._music_artists) == 1
    assert fresh._home_stack.music_page.model_size() == 1


def test_folder_changed_invalidates_cache(make_tab):
    make, cache_file, tmp = make_tab
    music = tmp / "music"
    music.mkdir()
    _artist, _album, tracks, _c = _sample()
    tab = make()
    tab._apply_music_tracks(tracks, str(music))
    from core.music_cache import save_music_library

    assert save_music_library(tracks, str(music), cache_file)
    assert cache_file.is_file()

    tab.config["media"]["music_folder"] = ""
    tab._music_folder_changed()
    assert not cache_file.exists()
    assert tab._music_items == []
    assert tab._music_artists == []
    assert tab._home_stack.music_page.model_size() == 0


def test_start_music_scan_without_folder_explains(make_tab):
    make, _cache, _tmp = make_tab
    tab = make({"music_folder": ""})
    assert tab.start_music_scan() is False
    assert "Ajustes" in tab.scan_label.text()


def test_music_page_scan_button_and_busy():
    ensure_qapp()
    from ui.music_page import MusicPage

    page = MusicPage()
    hits: list = []
    page.scan_music_requested.connect(lambda: hits.append(True))
    page.btn_scan_music.click()
    assert hits == [True]
    assert page.btn_scan_music.accessibleName() == "Buscar música nueva"
    page.set_scan_busy(True)
    assert not page.btn_scan_music.isEnabled()
    assert "Buscando" in page.btn_scan_music.text()
    page.set_scan_busy(False)
    assert page.btn_scan_music.isEnabled()
    page.close()
