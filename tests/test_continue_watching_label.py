"""Etiqueta Reproducir vs Continuar viendo (Ocio).

Cubre con datos ficticios y entorno temporal (sin biblioteca ni historial
real): sin progreso -> Reproducir; progreso <95% -> Continuar viendo;
>=95% -> comportamiento de completado (Reproducir); series no pierden el
progreso en _history_display; HistoryCard y MediaDetailDialog coherentes;
el clic conserva el flujo de reanudación existente (el item emitido es el
original, la posición la resuelve _resume_position_ms sin modificar).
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
from ui import ocio_tab as ocio_mod  # noqa: E402
from ui.history_card import HistoryCard, HistoryListWidget, action_text_for  # noqa: E402
from ui.media_detail_dialog import MediaDetailDialog, _play_action_text  # noqa: E402


def _app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _close(widget) -> None:
    try:
        widget.deleteLater()
    except RuntimeError:
        return
    try:
        from PySide6.QtCore import QCoreApplication, QEvent

        QCoreApplication.sendPostedEvents(widget, QEvent.Type.DeferredDelete)
    except RuntimeError:
        pass


def _make_tab(series_episodes=None, movies=None):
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


def _card_buttons(widget):
    from PySide6.QtWidgets import QPushButton

    return [b.text() for b in widget.findChildren(QPushButton)]


class ActionTextTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()

    def tearDown(self) -> None:
        from ui import history_card as hc

        hc._PIXMAP_CACHE.clear()

    def test_sin_progreso_reproducir(self) -> None:
        display = {
            "item": {"path": "/a.mkv", "kind": "movie", "title": "Peli"},
            "progress": {"state": "pendiente", "label": "Pendiente", "percent": None},
        }
        self.assertEqual(action_text_for(display), "▶ Reproducir")
        self.assertEqual(
            _play_action_text({"kind": "movie", "title": "Peli"}), "▶ Reproducir"
        )

    def test_abierta_sin_duracion_reproducir(self) -> None:
        display = {
            "item": {"path": "/a.mkv", "watched_at": "2026-11-21T10:00:00+00:00"},
            "progress": {"state": "abierta", "label": "Abierta", "percent": None},
        }
        self.assertEqual(action_text_for(display), "▶ Reproducir")

    def test_progreso_parcial_continuar(self) -> None:
        display = {
            "item": {"path": "/a.mkv"},
            "progress": {"state": "en_progreso", "label": "En progreso", "percent": 30},
        }
        self.assertEqual(action_text_for(display), "▶ Continuar viendo")
        self.assertEqual(
            _play_action_text(
                {
                    "kind": "movie",
                    "progress_ms": 300000,
                    "duration_ms": 1000000,
                    "watched_at": "2026-11-21T10:00:00+00:00",
                }
            ),
            "▶ Continuar viendo",
        )

    def test_completado_conserva_reproducir(self) -> None:
        display = {
            "item": {"path": "/a.mkv"},
            "progress": {"state": "vista", "label": "Vista", "percent": 100},
        }
        self.assertEqual(action_text_for(display), "▶ Reproducir")
        self.assertEqual(
            _play_action_text(
                {
                    "kind": "movie",
                    "progress_ms": 95000,
                    "duration_ms": 100000,
                    "watched_at": "2026-11-21T10:00:00+00:00",
                }
            ),
            "▶ Reproducir",
        )

    def test_fallback_desde_item_sin_progress_en_display(self) -> None:
        # Displays construidos a mano sin "progress": se resuelve desde el item.
        display = {
            "item": {
                "path": "/b.mkv",
                "progress_ms": 600000,
                "duration_ms": 2400000,
                "watched_at": "2026-11-21T10:00:00+00:00",
            }
        }
        self.assertEqual(action_text_for(display), "▶ Continuar viendo")


class HistoryDisplaySeriesTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()
        from ui import history_card as hc

        hc._PIXMAP_CACHE.clear()

    def _episodes(self):
        eps = []
        for season, episode in [(1, 2), (1, 3)]:
            video = self.root / f"Show.S{season:02d}E{episode:02d}.mkv"
            video.write_bytes(b"video")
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

    def test_serie_conserva_progreso_y_metadatos(self) -> None:
        eps = self._episodes()
        tab = _make_tab(series_episodes=eps)
        record = {
            "path": eps[0]["path"],
            "kind": "series",
            "title": "Show",
            "subtitle": "S01E02 · Piloto",
            "progress_ms": 600000,
            "duration_ms": 2400000,
            "watched_at": "2026-11-21T10:00:00+00:00",
        }
        display = ocio_mod.OcioTab._history_display(tab, record)
        self.assertEqual(display["progress"]["state"], "en_progreso")
        self.assertEqual(display["progress"]["percent"], 25)
        # Metadatos de serie intactos.
        self.assertEqual(display["series"]["line"], "Temporada 1 · Episodio 2")
        self.assertIsNotNone(display["next_item"])
        self.assertEqual(display["next_item"]["path"], eps[1]["path"])
        self.assertEqual(action_text_for(display), "▶ Continuar viendo")

    def test_serie_sin_progreso_reproducir(self) -> None:
        eps = self._episodes()
        tab = _make_tab(series_episodes=eps)
        record = {"path": eps[0]["path"], "kind": "series", "title": "Show"}
        display = ocio_mod.OcioTab._history_display(tab, record)
        self.assertEqual(display["progress"]["state"], "pendiente")
        self.assertEqual(action_text_for(display), "▶ Reproducir")

    def test_pelicula_conserva_comportamiento(self) -> None:
        tab = _make_tab()
        record = {
            "path": "/tmp/fake/peli.mkv",
            "kind": "movie",
            "title": "Peli",
            "progress_ms": 30000,
            "duration_ms": 100000,
            "watched_at": "2026-11-21T10:00:00+00:00",
        }
        display = ocio_mod.OcioTab._history_display(tab, record)
        self.assertEqual(display["progress"]["state"], "en_progreso")
        self.assertEqual(action_text_for(display), "▶ Continuar viendo")


class HistoryCardWidgetTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()

    def tearDown(self) -> None:
        from ui import history_card as hc

        hc._PIXMAP_CACHE.clear()

    def _display(self, **over):
        base = {
            "item": {"path": "/a.mkv", "kind": "movie", "title": "Peli"},
            "title": "Peli",
            "kind": "movie",
            "year": None,
            "date_text": "21/11/2026 10:00",
            "poster": None,
            "progress": {"state": "pendiente", "label": "Pendiente", "percent": None},
            "series": None,
            "next_item": None,
        }
        base.update(over)
        return base

    def test_boton_y_barra_en_progreso(self) -> None:
        from PySide6.QtWidgets import QProgressBar

        card = HistoryCard(
            self._display(
                progress={"state": "en_progreso", "label": "En progreso", "percent": 30}
            )
        )
        try:
            self.assertIn("▶ Continuar viendo", _card_buttons(card))
            self.assertEqual(len(card.findChildren(QProgressBar)), 1)
        finally:
            _close(card)

    def test_boton_vista_sin_continuar(self) -> None:
        card = HistoryCard(
            self._display(progress={"state": "vista", "label": "Vista", "percent": 100})
        )
        try:
            self.assertIn("▶ Reproducir", _card_buttons(card))
            self.assertNotIn("▶ Continuar viendo", _card_buttons(card))
        finally:
            _close(card)

    def test_serie_con_progreso_muestra_barra_y_continuar(self) -> None:
        from PySide6.QtWidgets import QProgressBar

        card = HistoryCard(
            self._display(
                item={
                    "path": "/b.mkv",
                    "kind": "series",
                    "title": "Show",
                    "subtitle": "S01E02",
                },
                kind="series",
                title="Show",
                progress={"state": "en_progreso", "label": "En progreso", "percent": 25},
                series={
                    "line": "Temporada 1 · Episodio 2",
                    "tracking": {"state": "en_curso", "label": "En curso"},
                },
            )
        )
        try:
            self.assertIn("▶ Continuar viendo", _card_buttons(card))
            self.assertEqual(len(card.findChildren(QProgressBar)), 1)
        finally:
            _close(card)

    def test_clic_emite_item_original_para_reanudar(self) -> None:
        item = {
            "path": "/a.mkv",
            "kind": "movie",
            "title": "Peli",
            "progress_ms": 300000,
            "duration_ms": 1000000,
            "watched_at": "2026-11-21T10:00:00+00:00",
        }
        widget = HistoryListWidget()
        try:
            widget.set_items(
                [
                    {
                        "item": item,
                        "title": "Peli",
                        "kind": "movie",
                        "date_text": "—",
                        "poster": None,
                        "progress": {
                            "state": "en_progreso",
                            "label": "En progreso",
                            "percent": 30,
                        },
                        "series": None,
                        "next_item": None,
                    }
                ]
            )
            played: list[dict] = []
            widget.play_requested.connect(played.append)
            cards = widget.findChildren(HistoryCard)
            self.assertEqual(len(cards), 1)
            # Simula el clic en Continuar viendo: emite el item original.
            cards[0].play_requested.emit(dict(item))
            self.assertEqual(played[0]["path"], "/a.mkv")
            self.assertEqual(played[0]["progress_ms"], 300000)
        finally:
            _close(widget)


class MediaDetailDialogTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()

    def test_episodio_a_medias_continuar(self) -> None:
        dlg = MediaDetailDialog(
            item={
                "path": "/tmp/fake/Show S01E02.mkv",
                "title": "Show",
                "kind": "series",
                "subtitle": "S01E02 · Piloto",
                "progress_ms": 600000,
                "duration_ms": 2400000,
                "watched_at": "2026-11-21T10:00:00+00:00",
            },
            tmdb=None,
            tmdb_status="locked",
            parent=None,
            worker_registry=None,
        )
        try:
            self.assertEqual(dlg.btn_play.text(), "▶ Continuar viendo")
        finally:
            _close(dlg)

    def test_sin_progreso_reproducir(self) -> None:
        dlg = MediaDetailDialog(
            item={"path": "/tmp/fake/peli.mkv", "title": "Peli", "kind": "movie"},
            tmdb=None,
            tmdb_status="locked",
            parent=None,
            worker_registry=None,
        )
        try:
            self.assertEqual(dlg.btn_play.text(), "▶ Reproducir")
        finally:
            _close(dlg)

    def test_completado_reproducir(self) -> None:
        dlg = MediaDetailDialog(
            item={
                "path": "/tmp/fake/peli.mkv",
                "title": "Peli",
                "kind": "movie",
                "progress_ms": 95000,
                "duration_ms": 100000,
                "watched_at": "2026-11-21T10:00:00+00:00",
            },
            tmdb=None,
            tmdb_status="locked",
            parent=None,
            worker_registry=None,
        )
        try:
            self.assertEqual(dlg.btn_play.text(), "▶ Reproducir")
        finally:
            _close(dlg)

    def test_clic_conserva_item_para_flujo_existente(self) -> None:
        item = {
            "path": "/tmp/fake/Show S01E02.mkv",
            "title": "Show",
            "kind": "series",
            "progress_ms": 600000,
            "duration_ms": 2400000,
            "watched_at": "2026-11-21T10:00:00+00:00",
        }
        dlg = MediaDetailDialog(
            item=dict(item),
            tmdb=None,
            tmdb_status="locked",
            parent=None,
            worker_registry=None,
        )
        try:
            emitted: list[dict] = []
            dlg.play_requested.connect(emitted.append)
            dlg._on_play()
            self.assertEqual(emitted, [item])
        finally:
            _close(dlg)


class ResumeFlowPreservedTests(unittest.TestCase):
    """La reanudación no se rediseña: mismo lookup por path, mismo umbral."""

    def setUp(self) -> None:
        _app()
        self.tmp = tempfile.TemporaryDirectory()
        self.history_file = Path(self.tmp.name) / "media_history.json"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_resume_devuelve_posicion_guardada(self) -> None:
        manager = MediaManager(history_path=self.history_file)
        tab = _make_tab()
        tab._media_manager = manager
        tab._restart_paths = set()
        manager.mark_watched(
            path="/tmp/fake/Show S01E02.mkv",
            title="Show",
            kind="series",
            progress_ms=600000,
            duration_ms=2400000,
            subtitle="S01E02 · Piloto",
        )
        item = {"path": "/tmp/fake/Show S01E02.mkv", "kind": "series", "title": "Show"}
        self.assertEqual(ocio_mod.OcioTab._resume_position_ms(tab, item), 600000)

    def test_resume_completado_reinicia(self) -> None:
        manager = MediaManager(history_path=self.history_file)
        tab = _make_tab()
        tab._media_manager = manager
        tab._restart_paths = set()
        manager.mark_watched(
            path="/tmp/fake/peli.mkv",
            title="Peli",
            kind="movie",
            progress_ms=95000,
            duration_ms=100000,
        )
        self.assertIsNone(
            ocio_mod.OcioTab._resume_position_ms(
                tab, {"path": "/tmp/fake/peli.mkv", "kind": "movie"}
            )
        )


if __name__ == "__main__":
    unittest.main()
