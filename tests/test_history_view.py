"""Tests de widget del rediseño del Historial (offscreen, sin red).

Cubre ``HistoryView`` (cabecera, filtros, paginación, Continuar
viendo, vacío, deshacer, cuadrícula) y la tarjeta (teclado, archivo
no encontrado, expansión de episodios).
"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from PySide6.QtCore import QEvent, Qt  # noqa: E402
from PySide6.QtGui import QKeyEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from core.history_progress import build_history_entries, movie_progress  # noqa: E402
from ui.history_card import HistoryCard, HistoryListWidget  # noqa: E402
from ui.history_view import HistoryView  # noqa: E402


def _app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _display(path, title, kind="movie", progress=0, duration=None,
             when="2026-12-20T20:00:00+00:00", *, season=None, episode=None,
             ep_title=None, next_item=None, file_exists=True):
    series = None
    if kind == "series":
        series = {
            "season": season, "episode": episode, "episode_title": ep_title,
            "line": f"Temporada {season} · Episodio {episode}" if season else "",
            "tracking": {"state": "en_curso", "label": "En curso"},
            "next_text": None,
        }
    return {
        "item": {"path": path, "title": title, "kind": kind,
                 "progress_ms": progress, "duration_ms": duration,
                 "watched_at": when, "year": 2024},
        "title": title, "kind": kind, "year": 2024, "date_text": "",
        "poster": None, "file_exists": file_exists,
        "progress": movie_progress(progress, duration, when),
        "series": series, "next_item": next_item,
    }


def _entries():
    displays = [
        _display("/s/a.mkv", "Aida", "series", 3600000, 3600000,
                 "2026-12-19T20:00:00+00:00", season=1, episode=1,
                 ep_title="Piloto",
                 next_item={"path": "/s/b.mkv", "title": "Aida", "kind": "series"}),
        _display("/s/b.mkv", "Aida", "series", 900000, 3600000,
                 "2026-12-20T20:00:00+00:00", season=1, episode=2, ep_title="Algo"),
        _display("/m/x.mkv", "Película X", progress=100000, duration=100000,
                 when="2026-12-18T20:00:00+00:00"),
        _display("/m/y.mkv", "Perdida", progress=1000, duration=2000,
                 when="2026-12-17T20:00:00+00:00", file_exists=False),
    ]
    return build_history_entries(displays)


class HistoryViewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        _app()

    def setUp(self) -> None:
        self.app = _app()
        self.view = HistoryView()
        self.view._set_mode("list")  # aislar de QSettings del equipo
        self.view.resize(1200, 850)
        self.view.set_entries(_entries())
        self.view.show()
        self.app.processEvents()

    def tearDown(self) -> None:
        try:
            self.view.set_entries([])
            self.view.close()
            self.view.deleteLater()
            self.app.processEvents()
        except Exception:
            pass

    def test_header_counts_and_continue_strip(self) -> None:
        self.assertIn("3 títulos", self.view._subtitle.text())
        self.assertIn("en curso", self.view._subtitle.text())
        self.assertTrue(self.view._continue_wrap.isVisible())
        # La serie en curso vive en la franja: no se duplica en la página.
        page_titles = [e["title"] for e in self.view.page_items()]
        self.assertNotIn("Aida", page_titles)
        self.assertIn("Película X", page_titles)

    def test_filters_kind_state_search(self) -> None:
        self.view._kind = "series"
        self.view._apply_filters(reset_page=True)
        self.app.processEvents()
        self.assertEqual([e["title"] for e in self.view.page_items()], ["Aida"])
        self.assertFalse(self.view._continue_wrap.isVisible())

        self.view.clear_filters()
        self.view.set_state_filter("continue")
        self.app.processEvents()
        # En curso: Aida (serie) y Perdida (película al 50 %), por fecha.
        self.assertEqual(
            [e["title"] for e in self.view.page_items()], ["Aida", "Perdida"]
        )

        self.view.clear_filters()
        self.view.set_search_text("pelicula x")
        self.view._apply_search_debounced()
        self.app.processEvents()
        self.assertEqual([e["title"] for e in self.view.page_items()], ["Película X"])

    def test_empty_states(self) -> None:
        home_hits: list[bool] = []
        self.view.home_requested.connect(lambda: home_hits.append(True))
        self.view.set_entries([])
        self.app.processEvents()
        self.assertIs(self.view._stack.currentWidget(), self.view._empty_state)
        self.view._on_empty_primary()
        self.assertEqual(home_hits, [True])

        self.view.set_entries(_entries())
        self.view.set_search_text("zzz inexistente")
        self.view._apply_search_debounced()
        self.app.processEvents()
        self.assertIs(self.view._stack.currentWidget(), self.view._empty_state)
        self.view._on_empty_primary()
        self.app.processEvents()
        self.assertGreater(len(self.view.page_items()), 0)

    def test_pagination_50(self) -> None:
        displays = [
            _display(f"/m/{i:03d}.mkv", f"Título {i:03d}",
                     when="2026-12-20T20:00:00+00:00")
            for i in range(120)
        ]
        self.view.set_entries(build_history_entries(displays))
        self.app.processEvents()
        self.assertEqual(self.view.total_pages(), 3)
        self.assertEqual(len(self.view.page_items()), 50)
        self.view._go_next_page()
        self.assertEqual(self.view.page(), 2)
        self.assertEqual(len(self.view.page_items()), 50)
        self.view._go_next_page()
        self.assertEqual(len(self.view.page_items()), 20)
        self.view._btn_next.click()
        self.assertEqual(self.view.page(), 3)

    def test_grid_mode_and_double_click_plays(self) -> None:
        self.view._set_mode("grid")
        self.app.processEvents()
        self.assertGreater(len(self.view._grid_cards), 0)
        plays: list[dict] = []
        self.view.play_requested.connect(lambda it: plays.append(dict(it)))
        # Doble clic en la primera tarjeta de cuadrícula (película vista).
        card = self.view._grid_cards[0]
        entry_id = card.item_id
        entry = self.view._entry_by_id(entry_id)
        self.assertIsNotNone(entry)
        self.view._on_grid_double_clicked(entry_id)
        self.assertEqual(len(plays), 1)

    def test_undo_bar_emits_restore(self) -> None:
        restored: list[list] = []
        self.view.restore_requested.connect(lambda rs: restored.append(list(rs)))
        self.view.show_undo(
            [{"path": "/m/x.mkv", "title": "Película X"}], "Quitado del historial"
        )
        self.app.processEvents()
        self.assertTrue(self.view._undo_bar.isVisible())
        self.view._on_undo_clicked()
        self.assertEqual(restored[0][0]["path"], "/m/x.mkv")
        self.assertFalse(self.view._undo_bar.isVisible())


class HistoryCardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        _app()

    def setUp(self) -> None:
        self.app = _app()

    def test_card_keyboard_activates_primary(self) -> None:
        entries = _entries()
        movie = [e for e in entries if e["title"] == "Película X"][0]
        card = HistoryCard(movie)
        card.show()
        self.app.processEvents()
        plays: list[dict] = []
        card.play_requested.connect(lambda it: plays.append(dict(it)))
        event = QKeyEvent(
            QEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier
        )
        card.keyPressEvent(event)
        self.assertEqual(plays[0]["path"], "/m/x.mkv")
        card.close()
        card.deleteLater()

    def test_missing_file_disables_primary(self) -> None:
        entries = _entries()
        lost = [e for e in entries if e["title"] == "Perdida"][0]
        card = HistoryCard(lost)
        self.assertFalse(card._btn_primary.isEnabled())
        self.assertEqual(card._btn_primary.text(), "No disponible")
        card.deleteLater()

    def test_series_card_expands_episodes(self) -> None:
        entries = _entries()
        series = [e for e in entries if e["kind"] == "series"][0]
        card = HistoryCard(series)
        card.show()
        self.app.processEvents()
        self.assertFalse(card.is_expanded())
        card.set_expanded(True)
        self.app.processEvents()
        self.assertTrue(card.is_expanded())
        self.assertTrue(card._expand_wrap.isVisible())
        card.deleteLater()

    def test_list_widget_forwards_delete_signal(self) -> None:
        widget = HistoryListWidget()
        widget.set_items(_entries())
        deleted: list[list] = []
        widget.delete_requested.connect(lambda rs: deleted.append(list(rs)))
        card = widget._cards[0]
        card.delete_requested.emit([{"path": "/m/x.mkv"}])
        self.assertEqual(deleted[0][0]["path"], "/m/x.mkv")
        widget.deleteLater()


class OcioTabHistoryIntegrationTests(unittest.TestCase):
    """Integración mínima: OcioTab real + vista nueva + MediaManager tmp."""

    @classmethod
    def setUpClass(cls) -> None:
        _app()

    def _make_tab(self, tmp: str):
        from core.media_manager import MediaManager
        from ui.ocio_tab import OcioTab

        config = {
            "media": {
                "movies_folder": str(Path(tmp) / "pelis"),
                "series_folder": str(Path(tmp) / "series"),
                "scan_on_startup": False,
            }
        }
        (Path(tmp) / "pelis").mkdir(exist_ok=True)
        (Path(tmp) / "series").mkdir(exist_ok=True)
        tab = OcioTab(config=config)
        tab._media_manager = MediaManager(history_path=tmp + "/history.json")
        return tab

    def test_load_groups_and_restart_undo_roundtrip(self) -> None:
        import tempfile

        self.app = _app()
        with tempfile.TemporaryDirectory() as tmp:
            tab = self._make_tab(tmp)
            try:
                mgr = tab._media_manager
                mgr.mark_watched(
                    "/s/a.mkv", "Aida", "series", progress_ms=500000,
                    duration_ms=1000000, subtitle="S01E01 · Piloto",
                    watched_at="2026-12-19T20:00:00+00:00",
                )
                mgr.mark_watched(
                    "/s/b.mkv", "Aida", "series", progress_ms=1000000,
                    duration_ms=1000000, subtitle="S01E02 · Algo",
                    watched_at="2026-12-20T20:00:00+00:00",
                )
                tab._load_history()
                self.app.processEvents()
                page = tab._home_stack.history_page
                # Agrupado: la serie es 1 entrada aunque haya 2 registros,
                # y está en curso (franja), no duplicada en la lista.
                self.assertEqual(len(tab._history_entries), 1)
                self.assertEqual(tab._history_entries[0]["episode_count"], 2)

                # Reiniciar el episodio a medias: desaparece y Deshacer
                # restaura el snapshot exacto (progreso y fecha).
                tab._on_history_restart({"path": "/s/a.mkv"})
                self.app.processEvents()
                paths = [r["path"] for r in mgr.get_history(limit=10)]
                self.assertNotIn("/s/a.mkv", paths)
                # La página no está visible en el test: manda el flag.
                self.assertIsNotNone(page._undo_records)
                self.assertFalse(page._undo_bar.isHidden())
                tab._on_history_restore(page._undo_records)
                self.app.processEvents()
                restored = [
                    r for r in mgr.get_history(limit=10) if r["path"] == "/s/a.mkv"
                ]
                self.assertEqual(len(restored), 1)
                self.assertEqual(restored[0]["progress_ms"], 500000)
                self.assertEqual(
                    restored[0]["watched_at"], "2026-12-19T20:00:00+00:00"
                )

                # Borrado en lote de la serie completa + restaurar.
                tab._on_history_delete(
                    [{"path": "/s/a.mkv"}, {"path": "/s/b.mkv"}]
                )
                self.app.processEvents()
                self.assertEqual(mgr.get_history(limit=10), [])
                tab._on_history_restore(page._undo_records)
                self.assertEqual(len(mgr.get_history(limit=10)), 2)
            finally:
                try:
                    tab.cleanup()
                except Exception:
                    pass
                tab.deleteLater()
                self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
