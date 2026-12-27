"""Comportamiento visual del reproductor de música (Fase 1).

Cubre lo que antes era solo estructura de datos: QSS de música
registrado en el tema, estado visible en el transport, marcador
«sonando ahora», helper único de portadas y diálogos legacy.
"""

from __future__ import annotations

from types import SimpleNamespace

from tests.helpers import qapp as ensure_qapp
from tests.test_music_page import _sample


def _png(path: str, w: int = 120, h: int = 40) -> str:
    from PySide6.QtGui import QColor, QPixmap

    pix = QPixmap(w, h)
    pix.fill(QColor(200, 30, 30))
    assert pix.save(path)
    return path


def test_music_qss_registered_in_theme_variants():
    app = ensure_qapp()
    from ui.theme import (
        MUSIC_COMPACT_QSS,
        MUSIC_HC_QSS,
        MUSIC_QSS,
        apply_theme,
    )

    for needle in ("musicTrackList", "musicQueueList", "#musicStatus",
                   "#musicNowTitle", 'repeat_one="true"'):
        assert needle in MUSIC_QSS
    apply_theme(app, "dark-high-contrast", "compact")
    sheet = app.styleSheet()
    assert "musicTrackList" in sheet
    assert MUSIC_HC_QSS.strip().splitlines()[0] in sheet
    assert "musicDetailTitle" in MUSIC_COMPACT_QSS
    apply_theme(app, "dark", "comfortable")


def test_music_page_segment_and_buttons_use_theme_styles():
    ensure_qapp()
    from ui.music_page import MusicPage

    artist, album, tracks, _c = _sample()
    page = MusicPage()
    page.set_library(artists=[artist], albums=[album], tracks=tracks, collections=[])
    for btn in (page._seg_artists, page._seg_albums, page._seg_tracks):
        assert btn.objectName() == "segmentButton"
        assert btn.isCheckable()
    assert page._seg_artists.isChecked()
    page.show_artist(artist)
    assert page._btn_artist_play.objectName() == "primaryButton"
    assert page._btn_artist_enqueue.objectName() == "ghostButton"
    page.close()


def test_music_page_now_playing_marker_and_empty_view():
    ensure_qapp()
    from ui.music_page import MusicPage

    artist, album, tracks, _c = _sample()
    page = MusicPage()
    page.set_library(artists=[artist], albums=[album], tracks=tracks, collections=[])
    page.resize(1000, 700)
    page._set_view("tracks")

    def _row_for(title: str):
        for row in range(page.track_list.count()):
            if title in page.track_list.item(row).toolTip():
                return page.track_list.item(row)
        raise AssertionError(f"sin fila para {title}")

    page.set_now_playing("/m/c1.mp3", True)
    row = _row_for("Tema Uno")
    assert row.text().startswith("▶ ")
    assert "Tema Uno" in row.toolTip()
    page.set_now_playing("/m/c1.mp3", False)
    assert row.text().startswith("❚❚ ")
    page.set_now_playing("", False)
    assert not row.text().startswith(("▶", "❚❚"))

    page.search_edit.setText("no existe")
    page._search_timer.timeout.emit()  # debounce de búsqueda (180 ms)
    assert page._current_count == 0
    assert not page._view_empty_label.isHidden()
    assert "no existe" in page._view_empty_label.text()
    page.search_edit.setText("")
    page._search_timer.timeout.emit()
    assert page._view_empty_label.isHidden()
    page.close()


def test_music_page_track_rows_have_icon_slot_and_tooltip():
    ensure_qapp()
    from ui.music_page import MusicPage

    artist, album, tracks, _c = _sample()
    page = MusicPage()
    page.set_library(artists=[artist], albums=[album], tracks=tracks, collections=[])
    page._set_view("tracks")
    assert page.track_list.count() == 2
    for row in range(page.track_list.count()):
        item = page.track_list.item(row)
        assert not item.icon().isNull()  # hueco reservado sin cover
        assert item.toolTip()
    assert page.track_list.iconSize().width() == 36
    page.close()


def test_music_page_artist_disabled_and_heights():
    ensure_qapp()
    from ui.music_page import MusicPage

    artist, album, _tracks, _c = _sample()
    page = MusicPage()
    page.set_library(artists=[artist], albums=[album], tracks=[], collections=[])
    page.show_artist(artist)
    assert page._btn_artist_play.isEnabled()
    assert 0 < page._artist_albums_list.height() <= 320

    empty = dict(artist, id="musicartist:empty", albums=[], loose_tracks=[], track_count=0)
    page.show_artist(empty)
    assert not page._btn_artist_play.isEnabled()
    assert not page._btn_artist_enqueue.isEnabled()
    page.close()


def test_music_page_grid_has_progress():
    ensure_qapp()
    from ui.music_page import MusicPage

    page = MusicPage()
    assert callable(getattr(page._card_grid, "_progress_of", None))
    page.close()


def test_mini_transport_status_sliders_and_modes():
    ensure_qapp()
    from ui.music_mini_player import MusicMiniPlayer

    mini = MusicMiniPlayer(variant="transport")
    payload = {
        "active": True, "playing": True, "paused": False,
        "title": "Tema Uno", "artist": "Cantante Uno", "cover": "",
        "duration_ms": 0, "position_ms": 0, "volume": 70, "muted": True,
        "shuffle": True, "repeat": "one", "status": "Cargando…",
        "has_prev": True, "has_next": True,
    }
    mini.set_state(payload)
    assert mini.status_label.isVisible()
    assert mini.status_label.text() == "Cargando…"
    assert not mini.seek_slider.isEnabled()  # duración 0
    assert "::groove" in mini.seek_slider.styleSheet()
    assert "::groove" in mini.volume_slider.styleSheet()
    assert "#3b9dff" in mini.btn_play.styleSheet().lower()
    assert mini.btn_repeat.property("repeat_one") == "true"
    assert mini.btn_repeat.objectName() == "musicRepeatBtn"
    assert "activado" in mini.btn_shuffle.toolTip()
    assert mini.btn_mute.toolTip().startswith("Activar sonido")
    assert mini.btn_stop.objectName() == "musicStopBtn"
    assert mini.btn_play.accessibleName()
    mini.close()


def test_queue_playing_marker_toggle():
    ensure_qapp()
    from ui.music_queue_panel import QueueListWidget

    tracks = [
        {"title": "Uno", "path": "/1.mp3"},
        {"title": "Dos", "path": "/2.mp3"},
    ]
    lst = QueueListWidget()
    lst.set_queue(tracks, 1, playing=True)
    assert lst.item(1).text().startswith("▶ ")
    assert lst.item(1).toolTip()
    lst.set_playing(False)
    assert lst.item(1).text().startswith("❚❚ ")
    lst.set_playing(True)
    assert lst.item(1).text().startswith("▶ ")
    assert not lst.item(0).text().startswith(("▶", "❚❚"))
    lst.close()


def test_queue_panel_drag_emits_reorder():
    # El drop interno de Qt (super().dropEvent) no se puede completar
    # con un QDrag sintético offscreen (no mueve los ítems); se
    # reproduce su EFECTO (mover el ítem como hace el modelo) y se
    # dispara el dropEvent real del widget: la lógica propia
    # (leer UserRole por fila + validar permutación + emitir) es lo
    # que se ejercita de verdad.
    ensure_qapp()
    from PySide6.QtCore import QEvent, Qt, QMimeData
    from PySide6.QtGui import QDropEvent

    from ui.music_queue_panel import QueueListWidget

    tracks = [
        {"title": c, "path": f"/m/{c}.mp3"} for c in ("a", "b", "c")
    ]
    lst = QueueListWidget()
    lst.set_queue(tracks, 0, playing=True)
    lst.resize(320, 200)
    lst.show()
    orders: list = []
    lst.reorder_requested.connect(orders.append)
    # «a» (fila 0) arrastrada tras «c»: el modelo la deja al final.
    lst.insertItem(2, lst.takeItem(0))
    event = QDropEvent(
        lst.rect().center(), Qt.DropAction.MoveAction, QMimeData(),
        Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
        QEvent.Type.Drop,
    )
    lst.dropEvent(event)
    assert orders, "sin emisión tras el drop"
    order = orders[0]
    assert order == [1, 2, 0]
    row_roles = [lst.item(r).data(Qt.ItemDataRole.UserRole)
                 for r in range(lst.count())]
    assert row_roles == order
    lst.close()


def test_cover_helper_crop_round_placeholder_cache(tmp_path):
    ensure_qapp()
    from ui.music_covers import (
        cover_pixmap,
        placeholder_pixmap,
        rounded_cover_pixmap,
    )

    path = _png(str(tmp_path / "cover.png"))
    pix = cover_pixmap(path, 32, 2.0)
    assert pix is not None and pix.size().width() == 64 and pix.size().height() == 64
    assert pix.devicePixelRatio() == 2.0
    assert cover_pixmap(path, 32, 2.0) is pix  # caché por clave

    rounded = rounded_cover_pixmap(path, 32, 6, 1.0)
    assert rounded is not None and rounded.size().width() == 32
    img = rounded.toImage()
    assert img.pixelColor(0, 0).alpha() == 0
    assert img.pixelColor(16, 16).alpha() == 255

    ph = placeholder_pixmap("Hola Mundo", 40, 1.0)
    assert ph is not None and ph.size().width() == 40
    assert ph.toImage().pixelColor(0, 0).alpha() == 0
    assert cover_pixmap(str(tmp_path / "missing.png"), 16) is None


def test_player_snapshot_carries_status_album_year():
    ensure_qapp()
    from PySide6.QtWidgets import QLabel

    from ui.player_widget import PlayerWidget

    fake = PlayerWidget.__new__(PlayerWidget)
    fake._item = {
        "kind": "music", "title": "Tema", "artist": "Cantante",
        "album": "Disco", "year": 2001, "cover": "", "path": "/m/x.mp3",
    }
    fake._player = None
    fake._audio = None
    fake._seeking_resume = False
    fake._position_ms = 0
    fake._duration_ms = 0
    fake._ended = False
    fake._volume_percent = 70
    fake._next_item = None
    fake.status_label = QLabel("Cargando…")
    snap = PlayerWidget.playback_snapshot(fake)
    assert snap["status"] == "Cargando…"
    assert snap["album"] == "Disco"
    assert snap["year"] == 2001


def test_volume_zero_mutes():
    ensure_qapp()
    from ui.player_widget import PlayerWidget

    calls: list = []

    class _Audio:
        def setVolume(self, v):  # noqa: N802 - imita QAudioOutput
            calls.append(("vol", v))

        def setMuted(self, m):  # noqa: N802
            calls.append(("mute", m))

        def isMuted(self):  # noqa: N802
            return False

    fake = SimpleNamespace(
        _audio=_Audio(), _volume_percent=70, _fs_overlay=None,
        volume_changed=SimpleNamespace(emit=lambda v: None),
        _refresh_mute_icon=lambda: None,
        _emit_playback_state=lambda: None,
    )
    PlayerWidget._on_volume_changed(fake, 0)
    assert ("mute", True) in calls


def test_audio_meta_labels_from_item():
    ensure_qapp()
    from PySide6.QtWidgets import QLabel

    from ui.player_widget import PlayerWidget

    fake = PlayerWidget.__new__(PlayerWidget)
    fake._is_audio_mode = True
    fake._item = {
        "title": "Tema Uno", "artist": "Cantante Uno",
        "album": "Disco Uno", "year": 2001,
    }
    fake.audio_title_label = QLabel("")
    fake.audio_artist_label = QLabel("")
    fake.audio_album_label = QLabel("")
    PlayerWidget._refresh_audio_meta(fake)
    assert fake.audio_title_label.text() == "Tema Uno"
    assert "Disco Uno" in fake.audio_album_label.text()
    assert "2001" in fake.audio_album_label.text()


def test_legacy_dialogs_restyled_and_disabled(tmp_path):
    ensure_qapp()
    from ui.music_artist_dialog import MusicArtistDialog
    from ui.music_folder_dialog import MusicFolderDialog

    cover = _png(str(tmp_path / "folder.png"))
    group = {
        "title": "Carpeta", "kind": "musicdir", "cover": cover,
        "tracks": [], "rel_dir": "x",
    }
    dlg = MusicFolderDialog(group)
    assert dlg.btn_play_all.objectName() == "primaryButton"
    assert not dlg.btn_play_all.isEnabled()
    assert not dlg.btn_enqueue_all.isEnabled()
    names = [w.accessibleName() for w in dlg.findChildren(type(dlg.btn_play_all))]
    assert names  # botones con nombre accesible

    artist = {
        "title": "Cantante", "kind": "musicartist", "cover": cover,
        "albums": [], "loose_tracks": [], "subtitle": "",
    }
    adlg = MusicArtistDialog(artist)
    assert adlg.btn_play_all.objectName() == "primaryButton"
    assert not adlg.btn_play_all.isEnabled()
    dlg.close()
    adlg.close()


def test_sanitize_music_ambient_defaults():
    from core.config import sanitize_music_ambient

    assert sanitize_music_ambient(None) is True
    assert sanitize_music_ambient("x") is True
    assert sanitize_music_ambient(False) is False
    assert sanitize_music_ambient(True) is True


def test_dominant_color_red_gray_missing(tmp_path):
    ensure_qapp()
    from PySide6.QtGui import QColor, QPixmap

    from ui.music_covers import dominant_color

    red = _png(str(tmp_path / "red.png"))
    color = dominant_color(red)
    assert color is not None
    assert color.red() > color.green() and color.red() > 120
    assert color.saturation() > 80

    gray_path = str(tmp_path / "gray.png")
    pm = QPixmap(40, 40)
    pm.fill(QColor(128, 128, 128))
    assert pm.save(gray_path)
    gray = dominant_color(gray_path)
    assert gray is not None and gray.saturation() < 40

    assert dominant_color(str(tmp_path / "missing.png")) is None
    assert dominant_color("") is None


def test_mini_ambient_tint_and_eq(tmp_path):
    ensure_qapp()
    from tests.helpers import pump

    from ui.music_mini_player import MusicMiniPlayer

    cover = _png(str(tmp_path / "cover.png"))
    mini = MusicMiniPlayer(variant="transport")
    base = {
        "active": True, "title": "Tema", "artist": "Cantante",
        "cover": cover, "duration_ms": 1000, "position_ms": 0,
        "volume": 70, "muted": False, "shuffle": False,
        "repeat": "off", "has_prev": True, "has_next": True,
    }
    mini.set_state(dict(base, playing=True, ambient=True))
    assert "#ac2c2c" in mini.styleSheet().lower()

    # EQ: solo anima sonando y visible.
    mini.show()
    pump()
    mini._tick_eq()
    assert mini.eq_label.text() in MusicMiniPlayer._EQ_FRAMES
    mini.set_state(dict(base, playing=False, paused=True, ambient=True))
    mini._tick_eq()
    assert mini.eq_label.text() == ""

    # Ambiente desactivado: vuelve el estilo global (sin inline).
    mini.set_state(dict(base, playing=False, paused=True, ambient=False))
    assert mini.styleSheet() == ""
    mini.close()


def test_player_ambient_tint_toggle(tmp_path):
    ensure_qapp()
    from PySide6.QtWidgets import QWidget

    from ui.player_widget import PlayerWidget

    cover = _png(str(tmp_path / "cover.png"))
    fake = PlayerWidget.__new__(PlayerWidget)
    fake._item = {"kind": "music", "cover": cover}
    fake._music_ambient = True
    box = QWidget()
    box.setObjectName("musicAudioBox")
    fake.audio_box = box

    PlayerWidget.set_music_ambient(fake, True)
    assert "rgba(172,44,44,52)" in box.styleSheet()
    PlayerWidget.set_music_ambient(fake, False)
    assert box.styleSheet() == ""
    PlayerWidget.set_music_ambient(fake, True)
    assert "rgba(172,44,44,52)" in box.styleSheet()


def test_ocio_ambient_getter_default():
    from types import SimpleNamespace

    from ui.ocio_music import OcioMusicMixin

    assert OcioMusicMixin._music_ambient_enabled(SimpleNamespace()) is True
    assert OcioMusicMixin._music_ambient_enabled(
        SimpleNamespace(_music_ambient=False)) is False
