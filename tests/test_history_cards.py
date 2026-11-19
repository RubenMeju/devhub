"""Tests for the Fase 8 "Últimos vistos" redesign (Ocio tab).

Covers posters (local/cache/missing/corrupt/reuse), the next-episode
button (opens without recording) and the card list behaviour. Uses only
temporary directories and fictitious data; never touches the real vault,
user config or ``media_history.json``. Qt runs offscreen.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from PySide6.QtWidgets import QApplication  # noqa: E402

from core.media_manager import MediaManager  # noqa: E402
from ui import history_card as hc  # noqa: E402
from ui import ocio_tab as ocio_mod  # noqa: E402
from ui.history_card import HistoryCard, HistoryListWidget  # noqa: E402


def _app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _close(widget) -> None:
    """Destrucción controlada de widgets huérfanos (Etapa 1).

    Sin exec(), ``processEvents()`` no entrega el DeferredDelete en
    este entorno (comprobado: ni un QWidget plano se destruía); los
    widgets sin padre sobrevivían hasta el apagado del intérprete y
    colapsaban en ``destroyQCoreApplication`` (SIGBUS nativo, sin
    frame Python). La entrega dirigida por objeto sí es determinista.
    """
    try:
        widget.deleteLater()
    except RuntimeError:
        return
    try:
        from PySide6.QtCore import QCoreApplication, QEvent

        QCoreApplication.sendPostedEvents(
            widget, QEvent.Type.DeferredDelete
        )
    except RuntimeError:
        pass


def _write(path: Path, data: bytes = b"") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


# Minimal valid PNG (1x1) so QPixmap can decode it.
_PNG_1PX = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\x0f\x00"
    b"\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _make_poster(path: Path) -> Path:
    """Generate a tiny but valid image with Qt itself (never hand bytes)."""
    from PySide6.QtGui import QPixmap

    _app()
    path.parent.mkdir(parents=True, exist_ok=True)
    pixmap = QPixmap(8, 8)
    pixmap.fill("#3b9dff")
    assert pixmap.save(str(path), "PNG"), f"could not write {path}"
    return path


def _make_tab(
    series_episodes: list[dict] | None = None,
    movies: list[dict] | None = None,
) -> ocio_mod.OcioTab:
    """Build an OcioTab without running __init__ (no real config/history)."""
    tab = ocio_mod.OcioTab.__new__(ocio_mod.OcioTab)
    tab._series_episodes = list(series_episodes or [])
    tab.movies_grid = SimpleNamespace(_all_items=list(movies or []))
    tab._history_lib_by_path = {}
    tab._history_lib_by_show = {}
    tab._history_poster_cache = {}
    tab._active_series_dialog = None
    tab._media_manager = mock.Mock()
    tab._load_history = mock.Mock()
    ocio_mod.OcioTab._rebuild_history_library_index(tab)
    return tab


class PosterResolutionTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()
        hc._PIXMAP_CACHE.clear()

    def test_portada_local_junto_al_video(self) -> None:
        video = _write(self.root / "movies" / "Avatar (2009).mkv", b"video")
        poster = _make_poster(self.root / "movies" / "poster.jpg")
        tab = _make_tab()
        found = ocio_mod.OcioTab._resolve_history_poster(
            tab, {"path": str(video), "kind": "movie", "title": "Avatar"}
        )
        self.assertEqual(found, str(poster))

    def test_portada_de_cache_de_serie(self) -> None:
        video = _write(self.root / "shows" / "Show.S02E04.mkv", b"video")
        show_poster = _make_poster(self.root / "art" / "show.jpg")
        ep = {
            "path": str(video),
            "kind": "series",
            "title": "Show",
            "show_key": "show",
            "season": 2,
            "episode": 4,
            "poster": str(show_poster),
        }
        tab = _make_tab(series_episodes=[ep])
        found = ocio_mod.OcioTab._resolve_history_poster(
            tab, {"path": str(video), "kind": "series", "title": "Show"}
        )
        self.assertEqual(found, str(show_poster))

    def test_portada_inexistente_devuelve_none(self) -> None:
        tab = _make_tab()
        found = ocio_mod.OcioTab._resolve_history_poster(
            tab, {"path": "/no/existe.mkv", "kind": "movie", "title": "X"}
        )
        self.assertIsNone(found)

    def test_imagen_corrupta_no_rompe_y_usa_placeholder(self) -> None:
        bad = _write(self.root / "bad.jpg", b"esto no es una imagen")
        self.assertIsNone(hc._poster_pixmap(str(bad)))
        card = HistoryCard(
            {
                "item": {},
                "title": "Sin póster",
                "kind": "movie",
                "year": None,
                "date_text": "—",
                "poster": str(bad),
                "progress": {"state": "abierta", "label": "Abierta", "percent": None},
                "series": None,
                "next_item": None,
            }
        )
        try:
            self.assertIsNotNone(card)
        finally:
            _close(card)

    def test_pixmap_cache_reutiliza_la_misma_portada(self) -> None:
        poster = _make_poster(self.root / "p.jpg")
        first = hc._poster_pixmap(str(poster))
        second = hc._poster_pixmap(str(poster))
        self.assertIsNotNone(first)
        self.assertIs(first, second)
        self.assertEqual(len(hc._PIXMAP_CACHE), 1)


class NextEpisodeButtonTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()
        hc._PIXMAP_CACHE.clear()

    def _show_episodes(self) -> list[dict]:
        eps = []
        for season, episode in [(2, 4), (2, 5), (3, 1)]:
            video = _write(self.root / f"Show.S{season:02d}E{episode:02d}.mkv", b"video")
            eps.append(
                {
                    "path": str(video),
                    "kind": "series",
                    "title": "Show",
                    "show_key": "show",
                    "season": season,
                    "episode": episode,
                }
            )
        return eps

    def test_display_identifica_siguiente_en_misma_temporada(self) -> None:
        eps = self._show_episodes()
        tab = _make_tab(series_episodes=eps)
        record = {
            "path": eps[0]["path"],
            "kind": "series",
            "title": "Show",
            "subtitle": "S02E04 · El capítulo",
        }
        display = ocio_mod.OcioTab._history_display(tab, record)
        self.assertIsNotNone(display["next_item"])
        assert display["next_item"] is not None
        self.assertEqual(display["next_item"]["path"], eps[1]["path"])
        series = display["series"]
        self.assertEqual(series["line"], "Temporada 2 · Episodio 4")
        self.assertEqual(series["next_text"], "Siguiente: Temporada 2 · Episodio 5")
        self.assertEqual(series["tracking"]["state"], "en_curso")

    def test_display_cambio_de_temporada(self) -> None:
        eps = self._show_episodes()
        tab = _make_tab(series_episodes=eps)
        record = {"path": eps[1]["path"], "kind": "series", "title": "Show"}
        display = ocio_mod.OcioTab._history_display(tab, record)
        self.assertIsNotNone(display["next_item"])
        assert display["next_item"] is not None
        self.assertEqual(
            (display["next_item"]["season"], display["next_item"]["episode"]), (3, 1)
        )

    def test_ultimo_episodio_sin_boton(self) -> None:
        eps = self._show_episodes()
        tab = _make_tab(series_episodes=eps)
        record = {"path": eps[2]["path"], "kind": "series", "title": "Show"}
        display = ocio_mod.OcioTab._history_display(tab, record)
        self.assertIsNone(display["next_item"])
        self.assertEqual(display["series"]["tracking"]["state"], "al_dia")

    def test_serie_desconocida_estado_neutral(self) -> None:
        tab = _make_tab(series_episodes=[])
        record = {
            "path": "/viejo/otra.mkv",
            "kind": "series",
            "title": "Serie Perdida",
            "subtitle": "S01E02 · Piloto",
        }
        display = ocio_mod.OcioTab._history_display(tab, record)
        self.assertIsNone(display["next_item"])
        self.assertEqual(display["series"]["tracking"]["state"], "desconocido")

    def test_boton_abre_sin_registrar_y_no_toca_historial(self) -> None:
        history_file = self.root / "media_history.json"
        manager = MediaManager(history_path=history_file)
        watched = _write(self.root / "visto.mkv", b"video")
        manager.mark_watched(path=str(watched), title="Visto", kind="movie")
        before = history_file.read_bytes()

        nxt = _write(self.root / "Show.S02E05.mkv", b"video")
        tab = _make_tab()
        tab._media_manager = manager
        opened: list[str] = []
        tab._open_media_file = lambda p: opened.append(p) or True  # type: ignore[method-assign]
        tab._load_history = mock.Mock()  # type: ignore[method-assign]

        ocio_mod.OcioTab._on_next_requested(tab, {"path": str(nxt), "kind": "series"})

        self.assertEqual(opened, [str(nxt)])
        # No new record, no watched_at change, file untouched.
        self.assertEqual(history_file.read_bytes(), before)
        self.assertEqual(len(manager.get_history()), 1)
        tab._load_history.assert_not_called()

    def test_play_normal_sigue_registrando(self) -> None:
        history_file = self.root / "media_history2.json"
        manager = MediaManager(history_path=history_file)
        tab = _make_tab()
        tab._media_manager = manager
        tab._open_media_file = lambda p: True  # type: ignore[method-assign]
        tab._load_history = mock.Mock()  # type: ignore[method-assign]
        tab._watched_paths = lambda limit=5000: set()  # type: ignore[method-assign]
        video = _write(self.root / "peli.mkv", b"video")

        ocio_mod.OcioTab._play_item(tab, {"path": str(video), "title": "Peli", "kind": "movie"})

        entries = manager.get_history()
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["title"], "Peli")

    def test_play_con_record_false_no_registra(self) -> None:
        history_file = self.root / "media_history3.json"
        manager = MediaManager(history_path=history_file)
        tab = _make_tab()
        tab._media_manager = manager
        opened: list[str] = []
        tab._open_media_file = lambda p: opened.append(p) or True  # type: ignore[method-assign]
        tab._load_history = mock.Mock()  # type: ignore[method-assign]
        video = _write(self.root / "otro.mkv", b"video")

        ocio_mod.OcioTab._play_item(
            tab, {"path": str(video), "title": "Otro", "kind": "movie"}, record_watched=False
        )

        self.assertEqual(opened, [str(video)])
        self.assertEqual(manager.get_history(), [])
        tab._load_history.assert_not_called()

    def test_archivo_inexistente_avisa_y_no_abre(self) -> None:
        tab = _make_tab()
        opened: list[str] = []
        tab._open_media_file = lambda p: opened.append(p) or True  # type: ignore[method-assign]
        tab._load_history = mock.Mock()  # type: ignore[method-assign]
        with mock.patch.object(ocio_mod.QMessageBox, "information") as info:
            ocio_mod.OcioTab._on_next_requested(tab, {"path": "/no/existe.mkv"})
        self.assertEqual(opened, [])
        info.assert_called_once()
        tab._load_history.assert_called_once()


class HistoryListWidgetTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()

    def tearDown(self) -> None:
        hc._PIXMAP_CACHE.clear()

    def _displays(self) -> list[dict]:
        return [
            {
                "item": {"path": "/a.mkv", "kind": "movie", "title": "Peli"},
                "title": "Peli",
                "kind": "movie",
                "year": 1998,
                "date_text": "18/11/2026 10:00",
                "poster": None,
                "progress": {"state": "en_progreso", "label": "En progreso", "percent": 42},
                "series": None,
                "next_item": None,
            },
            {
                "item": {"path": "/b.mkv", "kind": "series", "title": "Show", "subtitle": "S02E04"},
                "title": "Show",
                "kind": "series",
                "year": None,
                "date_text": "18/11/2026 11:00",
                "poster": None,
                "progress": None,
                "series": {
                    "line": "Temporada 2 · Episodio 4",
                    "episode_title": None,
                    "next_text": "Siguiente: Temporada 2 · Episodio 5",
                    "tracking": {"state": "en_curso", "label": "En curso"},
                },
                "next_item": {"path": "/c.mkv", "kind": "series", "season": 2, "episode": 5},
            },
        ]

    def test_lista_compacta_con_acciones(self) -> None:
        from PySide6.QtWidgets import QProgressBar, QPushButton

        widget = HistoryListWidget()
        try:
            widget.set_items(self._displays())
            cards = widget.findChildren(HistoryCard)
            self.assertEqual(len(cards), 2)
            for card in cards:
                self.assertLessEqual(card.minimumHeight(), 140)
            buttons = [b.text() for b in widget.findChildren(QPushButton)]
            self.assertEqual(buttons.count("▶ Reproducir"), 2)
            self.assertEqual(buttons.count("▶ Siguiente episodio"), 1)
            self.assertEqual(len(widget.findChildren(QProgressBar)), 1)
        finally:
            _close(widget)

    def test_sin_siguiente_no_hay_boton(self) -> None:
        from PySide6.QtWidgets import QPushButton

        displays = self._displays()
        displays[1]["next_item"] = None
        displays[1]["series"] = {
            "line": "Temporada 3 · Episodio 1",
            "episode_title": None,
            "next_text": None,
            "tracking": {"state": "al_dia", "label": "Al día"},
        }
        widget = HistoryListWidget()
        try:
            widget.set_items(displays)
            buttons = [b.text() for b in widget.findChildren(QPushButton)]
            self.assertNotIn("▶ Siguiente episodio", buttons)
        finally:
            _close(widget)

    def test_lista_vacia(self) -> None:
        widget = HistoryListWidget()
        try:
            widget.set_items([])
            self.assertEqual(widget.findChildren(HistoryCard), [])
        finally:
            _close(widget)

    def test_senales_reemiten_item_correcto(self) -> None:
        widget = HistoryListWidget()
        try:
            played: list[dict] = []
            nexted: list[dict] = []
            widget.play_requested.connect(played.append)
            widget.next_requested.connect(nexted.append)
            widget.set_items(self._displays())
            cards = widget.findChildren(HistoryCard)
            cards[0].play_requested.emit(cards[0]._display["item"])
            cards[1].next_requested.emit(cards[1]._display["next_item"])
            self.assertEqual(played[0]["title"], "Peli")
            self.assertEqual(nexted[0]["path"], "/c.mkv")
        finally:
            _close(widget)


if __name__ == "__main__":
    unittest.main()
